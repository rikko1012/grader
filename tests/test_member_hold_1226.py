"""An app's price and availability stay with that app after all board transforms."""
from copy import deepcopy
import json
import pytest

import grade_every as g
import member_coverage as coverage
from tests.test_grade_every_1223 import NOW, row, hist

SPORTS = "cs2 lol dota nba nfl tennis soccer cfb cbb valorant cod wnba mlb nhl".split()


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ONE_CHANCE", "1")
    monkeypatch.setenv("SCOUT_GRADE_EVERY_WAIT", "1")
    monkeypatch.setattr(g.time, "time", lambda: NOW)
    g.reset()
    # Malformed-input tests exercise the session counter. Each hold must still raise zero new errors.
    monkeypatch.setattr(g, "STATS", dict(g.STATS, errors=0))
    yield
    g.reset()


def packet(sport, *rows):
    return json.dumps({"sport": sport, "records": rows, "feeds": {}}, separators=(",", ":")).encode()


def offer(sport, reason):
    s = dict(p_side=.58, p_over=.58, p_under=.42, projection=12., units=0., side="over",
             grade="Lean", hold=None, model_version="fixture", forecast_at="2026-12-01T12:00:00Z")
    app = "underdog"
    if reason == "payout":
        s["offer_fact"] = {"actionable": True, "kind": "one_sided", "stake":"No stake: the price moved"}
    elif reason == "unavailable":
        s.update(p_side=.42, p_over=.42, p_under=.58, grade=None)
        s["offer_fact"] = {"actionable": False, "kind": "model_side_not_offered",
                          "model_p": .58, "model_side":"under", "text":"Only Over offered"}
    else:
        s.update(chance_withheld=True,p_side=None,p_over=None,p_under=None,grade=None)
    return row(sport=sport,app=app,under=None if reason != "withheld" else 1.0,scout=s,
               history=hist(16,4,12.),slip_ok=True,manual_track=True,parity={"sizes_pct": 8})


@pytest.mark.parametrize("sport", SPORTS)
@pytest.mark.parametrize("reason,letters", [("withheld", "1"), ("payout", "1"), ("unavailable", "1"), ("unavailable", "0")])
def test_explicit_holds_bind_everywhere(monkeypatch, sport, reason, letters):
    monkeypatch.setenv("SCOUT_ONE_SIDED_LETTER", letters)
    raw = offer(sport, reason)
    previous = deepcopy(raw)
    cold = g.member_row(sport, raw)
    sibling = row(2, sport=sport, app="prizepicks", scout=dict(p_over=.84, p_under=.16, p_side=.84,
                  side="over", grade="A", units=1., hold=None))
    data = packet(sport,sibling,raw)
    results = json.loads(g.board_body(sport, data,wait=True))["records"]
    assert results[0]["scout"]["units"] > 0
    board = results[1]
    card = json.loads(g.card_body(sport,"underdog","o1",json.dumps({
        "record":raw, "forecast":{"grade":"A","units":3},
        "books":[{"row_id":"o1","platform":"underdog","grade":"A","units":3}]
    }).encode()))
    assert card["forecast"]["units"] == card["books"][0]["units"] == 0
    for shown in (cold, board, card["record"],g.member_row(sport,raw),g.view(board)):
        s = shown["scout"]
        assert s["units"] == s["units_model"] == 0
        assert s["no_stake"] and not s.get("featured")
        assert "sizes_pct" not in (shown.get("parity") or {})
        assert shown.get("manual_track") is True
        if reason == "unavailable":
            # os-l1: a D at the most, and none beside the other app's published Over on this very line
            assert s["grade"] is None or letters == "1" and s["grade"] == "D" and shown not in (board, card["record"])
            assert s["offer_fact"]["actionable"] is False and not shown["slip_ok"]
        if reason == "payout":
            assert s["stake_reason"] == s["offer_fact"]["stake"]
        if reason == "withheld":
            assert s.get("source_hold") or s.get("chance_withheld")
    slip = g.for_slips(sport,[sibling,raw])[1]
    assert slip["slip_ok"] is False and slip["scout"]["units"] == 0
    p = dict(on_side=True, scout_side="over", units=2., units_model=1., grade="A")
    saved = g.receipt(sport,p,raw)
    assert saved["units"] == saved["units_model"] == 0 and p["units"] == 2.
    assert raw == previous
    assert not g.STATS["errors"]


@pytest.mark.parametrize("reason", ["payout","withheld","unavailable"])
def test_monitor_checks_source_if_member_copy_loses_original_fact(reason):
    source = offer("nba",reason)
    lost = deepcopy(source)
    lost["scout"] = dict(grade="D", units=.1, p_side=.4,side="over",projection=10)
    bad = coverage.measure("nba",packet("nba",source),packet("nba",lost))
    assert bad["counts"]["stake_conflict"] == 1
    assert bad["books"]["underdog"]["stake_conflict"] == 1
    if reason == "unavailable":
        assert bad["counts"]["unavailable_pick"] == 1
    check = coverage.measure("nba", packet("nba",source),packet("nba",g.view(source)))
    assert not check["counts"].get("stake_conflict") and not check["counts"].get("unavailable_pick")


@pytest.mark.parametrize("sport,kind,expected", [("nba","goblin",0), ("soccer","goblin",1),("soccer","demon",0)])
def test_named_soccer_product_regression(sport,kind,expected):
    b = packet(sport,row(sport=sport,app="prizepicks",lt=kind))
    assert coverage.measure(sport,b,b)["counts"].get("soccer_goblin",0)==expected
    assert {"stake_conflict","unavailable_pick","soccer_goblin"} <= set(coverage.HARD)
