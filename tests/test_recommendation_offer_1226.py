"""Price decisions must survive raw adapters, later rechecks and daily selection."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

import every_track
import grade_every
import offer_sizing
import potd
import workspace_api as api
import workspace_listings as listings
import workspace_newsports as new
from tests.test_offer_sizing_1226 import pick, NOW


AT = datetime.fromtimestamp(NOW, timezone.utc)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for var in ("SCOUT_PRICE_GUARD", "SCOUT_GRADE_EVERY", "SCOUT_GEN_BOARD_LETTERS", "SCOUT_GEN_ALL_SPORTS"):
        monkeypatch.setenv(var, "1")
    monkeypatch.setattr(grade_every, "_OUT", {})
    monkeypatch.setattr(listings, "LIVE", {})


def line(p=.64, sport="nba", **kw):
    row = dict(pick(p=p, read_rev="forecast", **kw), sport=sport, slip_ok=True)
    row["offer"]["revision"] = "rev"
    return row


def day(row):
    return potd.ct_day(potd._ts(row["event"]["start_utc"]))


def checked(row):
    return {"ok": True, "problems": [], "current": {}, "_x": {"rec": json.dumps(row).encode()}}


@pytest.mark.parametrize("p,good", [(.56, False), (.64, True)])
def test_selection_alone_isolated_from_display_and_manual_check(monkeypatch, p, good):
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    row = line(p, units_model=.5)
    original = deepcopy(row)
    assert grade_every.view(row, now=NOW)["scout"]["units"] == .5
    assert offer_sizing.apply(row) is row
    assert (offer_sizing.for_selection(row)["scout"]["units"] > 0) is good
    assert (potd.exclusion("nba", row, AT, day(row)) is None) is good
    monkeypatch.setattr(api, "_check_sport", lambda *a, **kw: checked(row))
    leg = potd.leg_of(row)
    assert api._check_one(None, leg, None, None, AT, None, automated=False) == checked(row)
    assert api._check_one(None, leg, None, None, AT, None, automated=True)["ok"] is good
    assert row == original
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "off")
    assert offer_sizing.for_selection(row) is row
    assert potd.exclusion("nba", row, AT, day(row)) is None


def test_automatic_route_cannot_grant_budget_to_an_unpriced_baseline(monkeypatch):
    monkeypatch.delenv("SCOUT_PRICE_GUARD")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "1")
    row = line(.68, units=.5, units_model=0, ga="ga-1", ap="payout")
    assert offer_sizing.for_selection(row)["scout"]["units"] == 0
    assert offer_sizing.apply(row)["scout"]["units"] == .5
    assert not api._recommendation_scout("nba", row, "over", AT)
    assert row["scout"]["units"] == .5


def test_daily_walk_excludes_a_positive_old_display_below_the_real_price(monkeypatch):
    miss, hit = line(.56, units_model=.5), line(.64, units_model=.5)
    hit["offer"]["offer_id"] = "hit"
    items = [(("prizepicks", r["offer"]["offer_id"]), r) for r in (miss, hit)]
    original = deepcopy(items)
    assert potd.exclusion("nba", miss, AT, day(miss)) == "stake"
    assert potd.ranked("nba", items, AT, day(miss)) == [items[1]]
    assert items == original
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    assert len(potd.ranked("nba", items, AT, day(miss))) == 2


@pytest.mark.parametrize("change", ["price", "side", "push", "withdrawal", "missing", "revision", "expired", "research"])
def test_daily_filter_rechecks_the_record_that_passed_the_sports_adapter(monkeypatch, change):
    ranked = line(.64)
    current = deepcopy(ranked)
    assert potd.exclusion("nba", ranked, AT, day(ranked)) is None
    if change == "price":
        current = line(.56)
    elif change == "side":
        current["scout"].update(side="under", p_under=.64, p_over=.36)
    elif change == "push":
        current["scout"]["p_push"] = 1
    elif change in ("withdrawal", "revision"):
        key = ("prizepicks", "o1")
        listings.LIVE["nba"] = {"at": listings.time.time(), "omit": {key} if change == "withdrawal" else set(),
                                "payouts": {} if change == "withdrawal" else {key: (.9, 1.1)}}
    elif change == "expired":
        current["offer"]["expires_at"] = AT.isoformat()
    elif change == "research":
        current["scout"].update(units=0, units_model=0, validation={"kind": "research"})
    result = checked(current)
    if change == "missing":
        result["_x"] = {}
    monkeypatch.setattr(api, "_own_check", lambda *a, **kw: result)
    assert potd.verify(None, "nba", ranked, AT)[0] == "no"


def test_daily_pick_cannot_freeze_above_the_model_cap(monkeypatch):
    raw = line(.65, units=.75, units_model=.25)
    before = deepcopy(raw)
    monkeypatch.setattr(api, "_own_check", lambda *a, **kw: checked(raw))
    monkeypatch.setattr(api, "_line_for", lambda *a: None)
    monkeypatch.setattr(potd, "settle_ref", lambda *a: {"forecast_id": "forecast"})
    monkeypatch.setattr(potd, "_NO", {})
    got = potd.choose(None, "nba", day(raw), AT, {}, [(("prizepicks", "o1"), raw)])
    assert got["units"] == .25 and got["p"] == .65
    assert raw == before


@pytest.mark.parametrize("p,ok", [(.56, False), (.65, True)])
def test_new_league_own_letter_fallback_obeys_the_board_price(monkeypatch, p, ok):
    r = line(p, sport="nhl", units_model=.5)
    leg = potd.leg_of(r)
    x = {"rec": r, "row": {"offer": {"variant": "standard"}, "forecast": {"id": "forecast"}}}
    snap = {"at": NOW, "index": {(leg["book"], leg["row_id"]): x}, "feeds": {leg["book"]: {"state": "ok"}}}
    monkeypatch.setattr(new, "snapshot", lambda *a: snap)
    monkeypatch.setattr(new, "_validate", lambda *a: {"ok": True})
    monkeypatch.setattr(every_track, "_warm", lambda *a: None)
    res = every_track.picked(None, leg, AT)
    if ok:
        assert res is None
    else:
        assert not res["ok"] and res["problems"][0]["code"] == "not_gradable"
    generated = api._check_one(None, leg, None, {}, AT, {"nhl": True}, automated=True, generated=True)
    assert generated["ok"] is ok
    # No restriction is added to an otherwise permitted manual record.
    assert api._check_one(None, leg, None, {}, AT, {"nhl": True})["ok"]


@pytest.mark.parametrize("sport", ["nba", "nfl", "soccer", "tennis", "lol", "dota", "cfb"])
def test_adapter_fallback_and_late_sizing_with_board_letters_off(monkeypatch, sport):
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", "0")
    monkeypatch.setattr(every_track, "picked", lambda *a: None)
    r = line(.56, sport=sport)
    reply = checked(r)
    monkeypatch.setattr(api, "_own_check", lambda *a, **kw: reply)
    call = lambda: api._check_one(None, potd.leg_of(r), None, {}, AT, None, automated=True, generated=True)
    assert not call()["ok"]
    reply.update(checked(line(.65, sport=sport)))
    assert call()["ok"]
    reply.update(ok=False, problems=[{"code": "moved"}])
    assert call() is reply


def test_zero_unit_native_research_can_pass_generated_check_only(monkeypatch):
    r = line(.65, units=0, units_model=0, validation={"kind": "research"})
    monkeypatch.setenv("SCOUT_GEN_BOARD_LETTERS", "0")
    monkeypatch.setattr(api, "_own_check", lambda *a, **kw: checked(r))
    res = api._check_one(None, potd.leg_of(r), None, {}, AT, None, automated=True, generated=True)
    assert res["ok"] and res["_recommendation_units"] == 0
    assert "_recommendation_units" not in api.public_check({"legs": {"a": res}})["legs"]["a"]
    assert potd.exclusion("nba", r, AT, day(r)) == "stake"


def test_stale_member_offer_needs_its_own_new_observation(monkeypatch):
    from datetime import timedelta
    import workspace_sports
    r = line()
    r["offer"]["seen_at"] = (AT - timedelta(seconds=workspace_sports.STALE_S)).isoformat()
    assert potd.exclusion("nba", r, AT, day(r)) == "stake"
    monkeypatch.setattr(listings, "confirmed", lambda *a: NOW - 8)
    assert potd.exclusion("nba", r, AT, day(r)) is None
    r["offer"]["seen_at"] = (AT + timedelta(seconds=1)).isoformat()
    assert potd.exclusion("nba", r, AT, day(r)) == "stake"
