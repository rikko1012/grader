"""A CS2 line does not become an alternate when the prices change."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import time

import pytest

import grade_every
import payout_modifiers
import server
import underdog
import workspace_api
from tests.workspace_fixture import row


@pytest.fixture(autouse=True)
def switches(monkeypatch):
    for name in ("SCOUT_CS2_UD_BALANCED", "SCOUT_PAYOUT_MODIFIERS", "SCOUT_GRADE_EVERY",
                 "SCOUT_STD_LINE", "SCOUT_LETTER_PAYS", "SCOUT_ONE_CHANCE"):
        monkeypatch.setenv(name, "1")


def feed(stat="headshots", oid="base", line=14.5, hi=".91", lo="1.05"):
    info = dict(appearance_id="app", match_id=7, match_type="Game", graded_by="high_score",
                stat=stat+"_on_maps_1_2", display_stat=stat.title()+" on Maps 1+2")
    ou = dict(id=oid, appearance_stat=info, category="player_prop")
    options = [dict(choice=side, status="active", payout_multiplier=pay, decimal_price=price, over_under_line_id=oid)
               for side, pay, price in (("higher", hi, "1.80"), ("lower", lo, "2.03"))]
    now = datetime.now(timezone.utc)
    return dict(games=[dict(id=7, scheduled_at=(now + timedelta(hours=2)).isoformat(), status="scheduled",
                            sport_id="CS", away_team_id=1, home_team_id=2, title="Team A vs Team B")],
                players=[dict(id="p1", last_name="player", sport_id="CS")],
                appearances=[dict(id="app", player_id="p1", team_id=1, match_id=7, match_type="Game")],
                over_under_lines=[dict(id=oid, stat_value=str(line), status="active", line_type="balanced",
                                       stable_id=oid+"|balanced", over_under_id=oid, over_under=ou, options=options)])


def available(r):
    return server.board_gradable({"underdog": {"at": time.time()}})(r, datetime.now(timezone.utc).isoformat())


@pytest.mark.parametrize("code,prop", [("headshots", "hs"), ("kills","kills")])
def test_modifier_change_keeps_base_line_and_prices_but_changes_revision(code, prop, monkeypatch):
    data = feed(code)
    r, = underdog.parse(data)
    assert not r["alt"] and available(r) and r["scope"] == "12" and r["prop"] == prop
    assert r["higher"] == .91 and r["price_higher"] == 1.8
    assert r["lower"] == 1.05 and r["price_lower"] == 2.03
    assert r["over_available"] and r["under_available"]
    original = workspace_api.offer_rev(r)
    data["over_under_lines"][0]["options"][0]["payout_multiplier"] = ".90"
    changed, = underdog.parse(data)
    assert available(changed) and workspace_api.offer_rev(changed) != original
    monkeypatch.setenv("SCOUT_CS2_UD_BALANCED", "0")
    legacy, = underdog.parse(data)
    assert legacy == dict(changed, alt=True) and not available(legacy)


@pytest.mark.parametrize("side,book_side", [("More","over"), ("Less","under")])
def test_exact_payout_on_card_and_standard_letter(side, book_side):
    r, = underdog.parse(feed())
    x = row(r["id"], "underdog", r["player"], r["team"], r["opponent"], r["line"], side, .64, 7, r["start"], prop="hs")
    x.update(r)
    rec = workspace_api.record_of(x)
    assert rec["market"]["line_type"] == "standard"
    assert grade_every.ratio(rec, "over") == .91 and grade_every.ratio(rec, "under") == 1.05
    payout_modifiers.attach(rec)
    assert rec["payout"]["multiplier"] == {"over":.91, "under":1.05}
    assert "break_even" not in rec["payout"] and "edge_vs_own_break_even" not in rec["payout"]
    sc = grade_every.view(rec)["scout"]
    assert sc["side"] == book_side and sc["p_side"] == .64
    assert bool(sc.get("pays_less")) == (side == "More")
    if side == "More":
        assert sc["grade"] != rec["scout"]["grade"]


@pytest.mark.parametrize("change", [dict(line_type="adjusted"), dict(line_type="alternate"),
                                      dict(line_type=None), dict(line_type="promo"), dict(live_event=True),
                                      dict(stable_id="base|alternate"), dict(non_discounted_stat_value=15.5)])
def test_never_promote_other_products(change):
    d = feed()
    d["over_under_lines"][0].update(change)
    assert not any(available(r) for r in underdog.parse(d))


def test_one_sided_stays_one_sided_and_active_price_wins():
    d = feed()
    options = d["over_under_lines"][0]["options"]
    options[0]["status"] = "suspended"
    r, = underdog.parse(d)
    assert available(r) and not r["over_available"] and r["higher"] is r["price_higher"] is None
    assert r["under_available"] and (r["lower"], r["price_lower"]) == (1.05, 2.03)
    options.append(dict(options[0], status="active"))
    options.reverse()
    options[-1]["payout_multiplier"] = "0.71"
    options[-1]["decimal_price"] = "1.21"
    base, = underdog.parse(d)
    assert (base["higher"], base["price_higher"]) == (.91, 1.8) and available(base)


def test_second_balanced_quote_never_creates_two_standards():
    d = feed()
    other = feed(oid="second", line=15.5, hi=".96", lo="1.02")["over_under_lines"][0]
    d["over_under_lines"].append(other)
    for prices, expected in [((".96","1.02"), "second"), ((".80","1.30"), "base"), (("1","1"), "second")]:
        for opt, pay in zip(other["options"], prices):
            opt["payout_multiplier"] = pay
        for _ in range(2):
            d["over_under_lines"].reverse()
            assert [r["id"] for r in underdog.parse(d) if available(r)] == [expected]


@pytest.mark.parametrize("pay", ["bad", True, "NaN", "-1", "inf", 0, None])
def test_one_bad_option_does_not_drop_another_market(pay):
    d = feed()
    d["over_under_lines"] += feed("kills", "other", 24.5, pay, "1.07")["over_under_lines"]
    assert [r["id"] for r in underdog.parse(d) if available(r)] == ["base"]


def test_same_id_cannot_reuse_a_cached_grade_when_it_turns_into_an_alternate(monkeypatch):
    d = feed()
    d["over_under_lines"][0]["line_type"] = "alternate"
    r, = underdog.parse(d)
    assert not available(r)
    monkeypatch.setattr(server, "BOARD", {r["id"]:dict(side="More", grade="B", graded_line=14.5)})
    monkeypatch.setattr(underdog, "board", lambda: dict(at=time.time(), rows=[r], error=None))
    assert not server.board_payload("underdog")["rows"]


def test_provider_replacement_does_not_reuse_old_quote(monkeypatch):
    d = feed()
    r, = underdog.parse(d)
    monkeypatch.setattr(underdog, "board", lambda: dict(at=time.time(), rows=[], error=None))
    assert server.current_feed_row(r) is None
    bad = deepcopy(d)
    bad["over_under_lines"][0]["status"] = "suspended"
    assert underdog.parse(bad) == []
