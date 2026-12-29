"""The cost of a one-sided order is not a fair price or a player projection."""
from datetime import datetime, timezone
import json

import pytest

import grade_every as g
from tests.test_exchange_one_way_1228 import single
from tests.test_grade_every_1223 import NOW, on, read, row


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def offer(line=19.5, wins=0, *, ask=.96, sport="nfl", side="over", book="polymarket"):
    stat, mean = ("rush_yds", 5.14) if sport == "nfl" else ("steals", 1.3)
    pid, eid = sport + ":player:espn:91", sport + ":espn:30"
    key = pid.replace(":", "")
    h = {}
    for n in (5, 10, 20):
        over = round(wins*n/20)
        h[f"l{n}"] = dict(n=n, over=over, under=n-over, push=0)
    r = row(line, sport=sport, app=book, stat=stat, line=line, over=None, under=None,
            history=h, slip_ok=False, research_only=True, point_estimate={
                "model": "history-p1", "projection": mean, "n": 20, "through": stamp(NOW-86400)[:10]})
    r["key"] = f"{sport}.{eid}.{key}.{stat}.full_game.{line}"
    r["event"].update(id=eid, teams=["T","R"], start_utc=stamp(NOW+4000), lock_utc=stamp(NOW+3000))
    r["player"].update(id=pid, key=key, opponent="R")
    r["offer"].update(seen_at=stamp(NOW-1), revision="r")
    r["offer"][side].update(offered=True, ask=ask)
    return r


def board(*records):
    g.reset()
    sport = records[0]["sport"]
    wire = json.dumps({"sport": sport, "feeds": {}, "records": records}, separators=(",", ":")).encode()
    return read(g.board_body(sport, wire))


@pytest.mark.parametrize("name", ["polymarket", "kalshi", "novig", "oddsapi:polymarket", "oddspapi:novig", "espn:kalshi"])
@pytest.mark.parametrize("one", ["0", "1"])
@pytest.mark.parametrize("side", ["over", "under"])
def test_ask_is_cost_only_on_every_path(monkeypatch, name, one, side):
    monkeypatch.setenv("SCOUT_ONE_CHANCE", one)
    for ask in (.05, .42, .96):
        r = offer(book=name, side=side, ask=ask)
        for result in (g.view(r), board(r)["o19.5"], g.member_row("nfl", r)):
            s = result["scout"]
            assert result["offer"][side]["ask"] == ask and not result["slip_ok"]
            assert s["p_over"] == .142857 and s["projection"] == 5.14
            assert s["side"] == side and s["ap"] == "form"
            assert s["grade"] in ("D","Lean") and not s["units"]
            assert "0 of the last 20" in s["validation"]["detail"]
            assert s["validation"]["basis"] == s["model_version"] == "xf-1"
            assert s["donor_until"] == NOW+3000
        # Slips use the unmodified source, never the display estimate.
        slip = g.for_slips("nfl", [r])[0]
        assert not slip["slip_ok"] and not slip["scout"].get("units")
        assert slip["scout"].get("p_side") is None and slip["scout"].get("grade") is None


def test_rushing_ladder_does_not_invent_projection_from_price():
    a = [offer(line) for line in (19.5, 24.5, 29.5, 34.5, 39.5)]
    for records in (a, a[::-1]):
        got = board(*records)
        assert len(got) == len(a)
        assert {r["scout"]["projection"] for r in got.values()} == {5.14}
        assert {r["scout"]["p_over"] for r in got.values()} == {.142857}
        assert all(not r["scout"]["units"] and not r["slip_ok"] for r in got.values())


@pytest.mark.parametrize("age", [1, 610])
def test_steals_harder_line_below_exact_payout_and_unchanged_on_withdrawal(age):
    lower, higher = offer(1.5, 5, sport="nba"), offer(2.5, 2, sport="nba")
    for r in (lower,higher):
        r["offer"]["seen_at"] = stamp(NOW-age)
    app = offer(1.5, 5, sport="nba", book="underdog")
    app["offer"]["over"] = dict(offered=True, payout=1.2)
    app["offer"]["offer_id"] = "ud"
    expected = board(app)["ud"]["scout"]["p_over"]
    assert expected == .33
    for rows in [(app, lower, higher), (higher, lower, app)]:
        got = board(*rows)
        assert got["ud"]["scout"]["p_over"] == got["o1.5"]["scout"]["p_over"] == expected
        s = got["o2.5"]["scout"]
        assert s["p_over"] == .214286 < expected and s["projection"] == 1.3
        assert not s["units"] and not got["o2.5"]["slip_ok"]


@pytest.mark.parametrize("bad", ["late", "scope", "through", "key", "identity", "team", "period", "future",
                                 "sibling", "prior", "n", "nested", "push", "boolean", "absent", "invalid", "int"])
def test_bad_log_cannot_acquire_an_exact_history_probability(bad):
    r = offer()
    h = r["history"]
    if bad == "late":
        r["history_until"] = NOW
    elif bad == "scope":
        h["scope"] = "q1"
    elif bad == "through":
        r["point_estimate"]["through"] = stamp(NOW+86400)[:10]
    elif bad == "key":
        r["key"] += "0"
    elif bad == "identity":
        r["player"]["id"] += "1"
    elif bad == "team":
        r["player"]["opponent"] = "Q"
    elif bad == "period":
        r["market"]["period"] = "first_half"
    elif bad == "future":
        r["offer"]["seen_at"] = stamp(NOW+1)
    elif bad == "sibling":
        r["offer"]["line"] += 1
    elif bad == "prior":
        h["prior_only"] = True
    elif bad == "n":
        r["point_estimate"]["n"] = 19
    elif bad == "nested":
        h["l5"].update(over=2, under=3)
    elif bad == "push":
        h["l20"].update(push=1, under=19)
    elif bad == "boolean":
        h["l20"]["over"] = False
    elif bad == "absent":
        del h["l10"]
    elif bad == "invalid":
        r["event"]["lock_utc"] = "not a date"
    else:
        r = offer(19)
    assert g._exchange_form(r, NOW) is None
    s = g.view(r)["scout"]
    assert s.get("ap") not in ("share", "payout") and s.get("p_over") != .142857
    assert not s.get("units")


def test_unsupported_ask_alone_never_creates_a_pick():
    r = offer()
    del r["point_estimate"]
    r["history"] = {}
    s = board(r)["o19.5"]["scout"]
    assert s["side"] is s["p_side"] is s["grade"] is None and not s["units"]


def test_even_evidence_does_not_pick_the_expensive_side():
    r = offer(wins=10)
    s = board(r)["o19.5"]["scout"]
    assert s["side"] is s["p_side"] is s["grade"] is None and not s["units"]
    assert s["projection"] == 5.14


def test_rollback_keeps_ask_veto(monkeypatch):
    monkeypatch.setenv("SCOUT_EXCHANGE_FORM","0")
    scores = [g.view(offer(ask=q))["scout"] for q in (.05, .96)]
    assert scores[0]["p_over"] == scores[1]["p_over"] < .5
    assert all(s["projection"] == 5.14 and not s["units"] for s in scores)


def test_existing_held_model_is_independent_of_ask_with_or_without_read(monkeypatch):
    monkeypatch.setenv("SCOUT_ONE_CHANCE","0")
    values = []
    for ask in (.07,.95):
        r = single(1, "kalshi", ask)
        r["sport"] = "cbb"
        r["scout"].update(p_over=.72, p_under=.28)
        values.append((g.soft(r, .72, now=NOW),g.view(r)["scout"]["p_over"]))
    assert values[0] == values[1]


@pytest.mark.parametrize("where", ["offer", "event"])
@pytest.mark.parametrize("flag", ["withdrawn","started","locked","cancelled","closed","suspended"])
def test_invalidated_offer_does_not_make_history_forecast(where,flag):
    r = offer()
    r[where][flag] = True
    assert g._exchange_form(r, NOW) is None


def test_expired_display_copy_is_never_its_own_forecast():
    r = offer()
    r["history_until"] = NOW + 4
    shown = g.view(r, now=NOW)
    assert shown["scout"]["donor_until"] == NOW+4
    for t in [NOW+1, NOW+3]:
        other = g.view(shown, now=t)
        assert other["scout"]["p_over"] == .142857 and not other["slip_ok"]
        assert other["scout"]["donor_until"] == NOW+4
    expired = g.view(shown, now=NOW+4)
    assert expired["scout"]["p_side"] is None and not expired["slip_ok"]
    assert not expired["scout"]["units"]
