"""An app can keep the same price while losing an extra listing's athlete and results."""
import json

import pytest

import member_coverage as audit
import site_watch as watch
from tests.test_member_watch_1226 import NOW, sample, summary


def rows(sport):
    out = []
    for i in range(20):
        r = sample(sport, rid=f"i-private-{i}")
        r.update(inventory_only=True, research_only=True, view_only=False, slip_ok=False)
        r["market"].update(stat=f"stat_{i % 5}", period="first_half")
        r["player"]["name"] = f"private-player-{i}"
        r["scout"].update(read_rev="line-only", units_model=0, ap="form")
        out.append(r)
    return out


def lose(r):
    r.update(view_only=True, history={"l10": None})
    r["player"]["id"] = "provider-id"
    r["scout"].update(ap="payout", units=0)


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_partial_losses_across_period_markets_are_confirmed_once_and_then_cleared(sport):
    state = watch.fresh_state()
    quotes = rows(sport)
    rid = "coverage_" + sport

    def read(dt):
        doc = summary(*quotes, sport=sport, at=NOW+dt)
        seen = watch._coverage({"coverage": {sport: doc}}, state["mem"], 3600, NOW+dt)[rid]
        return seen, watch.update(state, {rid: seen}, NOW+dt)

    assert read(0)[0].level == "good"
    for r in quotes[:5]:
        lose(r)
    quotes.reverse()
    seen, events = read(60)
    assert seen.level == "wrong" and seen.still and "lost history and became view-only 5" in seen.note and not events
    doc = json.dumps(state)
    assert "private-" not in doc and "provider-id" not in doc
    state = watch._loaded(json.loads(doc), NOW+70)
    assert read(360)[1] == [("wrong", rid)]
    assert not read(660)[1]
    quotes = rows(sport)
    assert read(960)[0].level == "good"
    assert read(1560)[1] == [("over", rid)]


@pytest.mark.parametrize("case", ["changed_offer", "changed_player", "line", "scope", "kickoff", "already_empty",
                                  "ladder", "reference", "no_side", "primary", "new_market", "new_player"])
def test_changed_or_unsupported_listing_cannot_prove_history_loss(case):
    old, new, mem = rows("nfl"), rows("nfl"), {}
    for a, b in zip(old[:5], new[:5]):
        lose(b)
        if case == "changed_offer":
            b["offer"]["offer_id"] += "-other"
        elif case == "changed_player":
            b["player"]["name"] += " Jr."
        elif case == "line":
            b["offer"]["line"] += 1
        elif case == "scope":
            b["market"]["period"] = "q1"
        elif case == "kickoff":
            b["event"]["start_utc"] += 60
        elif case == "already_empty":
            lose(a)
        elif case == "new_market":
            b["market"]["stat"] = "rush_td"
        elif case == "new_player":
            a["history"] = {"l10": {"n": 0}}
        else:
            for row in (a, b):
                if case == "ladder":
                    row["price_ladder_only"] = True
                elif case == "reference":
                    row["extra"] = {"reference_only": True}
                elif case == "no_side":
                    row["offer"].update(over={"offered": False}, under={"offered": False})
                elif case == "primary":
                    row.pop("inventory_only")
    for dt, quotes in ((0, old), (360, new)):
        data = summary(*quotes, sport="nfl", at=NOW+dt)
        level, note, _ = audit.assess("nfl", data, mem, NOW+dt, 3600)
        assert "became view-only" not in note and level != "wrong"


def test_one_lost_sample_is_reviewed_even_if_another_offer_gains_one():
    old, new, mem = rows("nba"), rows("nba"), {}
    lose(old[5])
    lose(new[0])
    for dt, quotes in ((0, old), (360, new)):
        data = summary(*quotes, sport="nba", at=NOW+dt)
        assert data["counts"]["history_ready"] == 19 and "eligible" not in data["counts"]
        level, note, _ = audit.assess("nba", data, mem, NOW+dt, 3600)
    assert level == "look" and "lost history and became view-only 1" in note
