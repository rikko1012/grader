"""A two-way exchange price is evidence only while its exact terms are current."""
import json

import pytest

from tests.test_exchange_one_way_1228 import NOW, body, g, on, read, single
from tests.test_grade_price_sources_1226 import timestamp


def pair(sport="nfl", app="polymarket", age=299):
    rec = single(1, app, .27, age=age)
    rec.update(sport=sport, research_only=True, slip_ok=False)
    rec["offer"].update(seen_at=timestamp(NOW-age), revision_kind="exact")
    rec["offer"]["under"].update(offered=True, ask=.78)
    rec["scout"].update(no_stake="model_zero", units_model=0., units=0.)
    return rec


def card(r):
    return json.dumps({"record":r, "books":[dict(platform=r["offer"]["platform"], row_id="o1",
                     grade=None, side=None, p_side=None)]}, separators=(",", ":")).encode()


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("app", ["kalshi", "polymarket", "oddsapi:polymarket"])
@pytest.mark.parametrize("clock", ["age", "expires", "lock"])
def test_earliest_deadline_in_board_member_and_card(monkeypatch, sport, app, clock):
    r = pair(sport, app, 299 if clock == "age" else 102)
    if clock == "expires":
        r["offer"]["expires_at"] = timestamp(NOW+1)
    if clock == "lock":
        r["event"]["lock_utc"] = timestamp(NOW+1)
    raw, doc = body(r, sport=sport), card(r)
    warm = g.board_body(sport, raw)
    before = read(warm)["o1"]["scout"]
    assert before["ap"] == "books" and before["units"] == 0
    assert g.failed_until(sport, warm) == before["exchange_until"] == NOW+1
    assert g.shown_row(sport, app, "o1") == (before["grade"], before["p_side"], before["side"])
    monkeypatch.setattr(g.time, "time", lambda: NOW+1)
    assert g.shown_row(sport, app, "o1") is g.shown_side(sport, app, "o1") is None
    shown = g.member_row(sport, r)
    detail = json.loads(g.card_body(sport, app, "o1", doc))
    assert detail["books"][0]["p_side"] != before["p_side"]
    after = read(g.board_body(sport, raw))["o1"]
    g.reset()
    cold = read(g.board_body(sport, raw))["o1"]
    for result in (after, shown, detail["record"]):
        sc = result["scout"]
        assert sc.get("ap") != "books" and sc.get("p_over") == cold["scout"].get("p_over")
        assert not sc.get("exchange_until") and not sc["units"] and not result.get("slip_ok")


def test_only_price_derived_research_inherits_the_pair_deadline(monkeypatch):
    r = pair()
    other = single(2, "prizepicks", 1)
    other.update(sport="nfl", view_only=True, research_only=True, slip_ok=False)
    other["offer"]["under"]["offered"] = True
    other["scout"].update(no_stake="model_zero", units=0., units_model=0.)
    raw = body(r, other, sport="nfl")
    shown = read(g.board_body("nfl", raw))["o2"]["scout"]
    assert shown["ap"] == "books" and shown["exchange_until"] == NOW+1
    monkeypatch.setattr(g.time, "time", lambda: NOW+1)
    assert g.member_row("nfl", other)["scout"].get("ap") == "form"
    assert read(g.board_body("nfl", raw))["o2"]["scout"].get("ap") == "form"


@pytest.mark.parametrize("side", ["under", "over"])
def test_earlier_card_with_a_withdrawn_price_does_not_reuse_the_pair(side):
    r = pair()
    first = read(g.board_body("nfl", body(r, sport="nfl")))["o1"]["scout"]
    assert first["ap"] == "books"
    r["offer"].update(revision="moved")
    r["offer"][side] = dict(offered=False, ask=None)
    current = g.member_row("nfl", r)["scout"]
    assert current.get("ap") != "books" and current["side"] != side
    detail = json.loads(g.card_body("nfl", "polymarket", "o1", card(r)))
    assert detail["record"]["scout"] == current
    assert detail["books"][0]["p_side"] != first["p_side"]


def test_expired_pair_retains_its_native_forecast_and_no_stake(monkeypatch):
    r = pair()
    r["scout"].update(forecast_at=timestamp(NOW-1200), model_version="sm-1", read_rev="digest",
                      projection=.81, side="over", p_side=.64, p_over=.64, p_under=.36, grade="C", hold=None)
    raw = body(r, sport="nfl")
    initial = read(g.board_body("nfl", raw))["o1"]["scout"]
    assert "exchange_until" not in initial
    monkeypatch.setattr(g.time, "time", lambda: NOW+1)
    for shown in [g.member_row("nfl", r), read(g.board_body("nfl", raw))["o1"]]:
        s = shown["scout"]
        assert (s["p_side"], s["forecast_at"], s["projection"]) == (.64, timestamp(NOW-1200), .81)
        assert s["units"] == 0 and not shown["slip_ok"]


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_carried_answer_cannot_be_its_own_price_or_erase_a_saved_projection(sport, monkeypatch):
    r = pair(sport)
    r["scout"].update(forecast_at=timestamp(NOW-1200), model_version="sm-1", projection=.85,
                      p_over=.45, p_under=.55, read_rev="same")
    prior = read(g.board_body(sport, body(r, sport=sport)))["o1"]
    assert prior["scout"]["ap"] == "model+books" and prior["scout"]["exchange_projection"] == .85
    monkeypatch.setattr(g.time, "time", lambda: NOW+1)
    carried = json.loads(g.card_body(sport, "polymarket", "o1", card(prior)))
    for out in (g.member_row(sport, prior), carried["record"], g.for_slips(sport, [prior])[0],
                read(g.board_body(sport, body(prior, sport=sport)))["o1"]):
        sc = out["scout"]
        assert sc["grade"] is sc["side"] is sc["p_side"] is None
        assert sc["units"] == sc["units_model"] == 0 and not out["slip_ok"]
        assert sc["projection"] == .85 and sc["forecast_at"] == timestamp(NOW-1200)
        assert sc["no_stake"] == "model_zero" and not sc.get("exchange_until")


def test_comparison_only_copy_cannot_hold_a_paired_grade_past_expiry(monkeypatch):
    r = pair(app="novig")
    r.update(comparison_only=True, exchange_only=True)
    base = body(sport="nfl")
    raw = base[:-1] + b',"novig_rows":' + json.dumps([r]).encode() + b'}'
    first = g.tail_body("nfl", base, raw)
    assert json.loads(first)["novig_rows"][0]["scout"]["ap"] == "books"
    assert g.failed_until("nfl", first) == NOW+1
    monkeypatch.setattr(g.time, "time", lambda: NOW+1)
    after = g.tail_body("nfl", base, first)
    expired = json.loads(after)["novig_rows"][0]["scout"]
    assert expired["grade"] is None and expired["units"] == 0


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("units_all", ["0", "1"])
@pytest.mark.parametrize("compact", [False, True])
def test_display_exchange_comparison_has_no_budget_even_without_history(monkeypatch, sport, units_all, compact):
    from tests.test_comparison_prices_1221 import T, board, n, seed, sq
    monkeypatch.setenv("SCOUT_BOOK_NOVIG", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setattr(n, "STARTED", True)
    monkeypatch.setattr(n, "SLOTS", {sport: {}})
    monkeypatch.setattr(sq, "CACHE", {})
    monkeypatch.setattr(sq, "_other", lambda *a: [])
    monkeypatch.setenv("SCOUT_UNITS_ALL", units_all)
    monkeypatch.setenv("SCOUT_PRICE_GUARD", "0")
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", "0")
    monkeypatch.setattr(g.time, "time", lambda: T)
    event, market, source = seed(sport)
    raw, snap = board(source)
    n.SLOTS[sport]["data"] = n.parse(sport, [event], [market], T-1, T)
    rec = json.loads(sq.attach(sport, snap, raw, lambda: T))["novig_rows"][0]
    assert rec["exchange_only"] and rec["comparison_only"] and rec["slip_ok"] is False
    if compact:
        rec.pop("history")
    # Exercise the earlier provider deadline as well as the hard five minutes.
    end = T+1 if compact else T+299
    rec["offer"]["expires_at"] = timestamp(end)
    attached = raw[:-1] + b',"novig_rows":' + json.dumps([rec]).encode() + b'}'
    live = g.tail_body(sport, raw, attached)
    shown = json.loads(live)["novig_rows"][0]
    s = shown["scout"]
    assert s["grade"] and s["ap"] == "books" and s["exchange_until"] == end
    assert s["units"] == 0 and s["no_stake"] == ("exchange_only" if compact else "missing_history")
    assert shown["slip_ok"] is False and g.failed_until(sport, live) == end
    g._OUT.pop((sport, "+"))
    assert g.tail_body(sport, raw, live) == live
    monkeypatch.setattr(g.time, "time", lambda: end)
    for original in (attached, live):
        expired = json.loads(g.tail_body(sport, raw, original))["novig_rows"][0]
        sc = expired["scout"]
        assert sc["grade"] is None and not sc["units"] and expired["slip_ok"] is False
        assert sc["no_stake"] in ("missing_history", "price_old")


@pytest.mark.parametrize("units_all", ["0", "1"])
def test_explicit_view_only_exchange_cannot_receive_an_independent_stake(monkeypatch, units_all):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units_all)
    rec = pair()
    rec.update(view_only=True)
    rec["scout"].update(side="over", p_over=.68, p_under=.32, p_side=.68, grade="A", hold=None)
    rec["scout"].pop("no_stake")
    raw = body(rec, sport="nfl")
    for at in (NOW, NOW+1):
        monkeypatch.setattr(g.time, "time", lambda: at)
        for shown in (read(g.board_body("nfl", raw))["o1"], g.member_row("nfl", rec),
                      g.for_slips("nfl", [rec])[0], json.loads(g.card_body("nfl", "polymarket", "o1", card(rec)))["record"]):
            s = shown["scout"]
            assert s["side"] == "over" and s["grade"] == "A" and s["p_side"] == .68
            assert s["units"] == 0 and not s.get("stake_basis") and shown["slip_ok"] is False
            assert s["no_stake"] == ("exchange_only" if at == NOW else "price_old")
        stored = g.receipt("nfl", {"scout_side": "over", "grade": "A", "units": 0, "on_side": True}, rec)
        assert stored["units"] == 0 and stored["grade"] == "A"
