"""Public CS2 card regression: a full first-two-map scoreboard can re-prove a native pair record."""
import json
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import research_cs2 as R
import research_focus as F
import player_research_cs2 as C
from tests.test_player_research import _game

NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)
START = "2026-12-20T18:00:00Z"
GAME = dict(id=123, team="A Team", date=START[:10], player="Ace", player_id=32, won=2, lost=1,
            maps=[[1,"dust2",14,10,2,5,13,10],[2,"mirage",10,16,3,3,11,13],[3,"ancient",22,4,3,14,13,8]])
SCHEDULE = dict(original=START, start_lo=START, start_hi=START, source="HLTV schedule time of match 123",
                decision="grade", rule_verified=True, relisted=[])
PICK = dict(id=50, player="Ace", player_id=32, team="A Team", opponent="B Team",
            prop="hs", scope="12", match_slug="hltv-123", match_start=START, logged_at="2026-12-20T13:00:00Z",
            book="underdog", line_type="standard", actual=8, test=2, on_board=1, status="settled",
            result=json.dumps(dict(schedule=SCHEDULE)), actual_maps=json.dumps(["de_dust2","de_mirage"]),
            line=12.5, **{"lambda":11.9})


def prove(p=PICK, v=GAME):
    return F._verified(R, PICK, dict(series=[v]), [p], NOW)


def test_native_pair_joins_line_projection_and_historical_team_price(monkeypatch):
    assert prove()
    pp = dict(PICK, book="prizepicks", result=json.dumps(dict(schedule=dict(SCHEDULE, decision="unchanged", rule_verified=False))))
    assert prove(pp)
    assert prove(dict(PICK, line=8, status="push"))
    x = dict(PICK, prop="kills", actual=24)
    assert F._verified(R, x, dict(series=[GAME]), [x], NOW)
    monkeypatch.setattr(F, "_picks", lambda ids, **kwargs: [PICK, dict(PICK,**{"line":9,"lambda":9.1,"logged_at":"2026-12-20T10:00:00Z"})])
    monkeypatch.setattr(R, "opponent_rows", lambda _: dict(series=[GAME]))
    monkeypatch.setattr(R, "prices", lambda: {123:("B Team","A Team",.385)})
    a = F._peer_doc(SimpleNamespace(_cs2_tonight=lambda *args:None), None, PICK)
    b = F._public(a, "cs2", "similar", {})["data"]["rows"][0]
    assert (b["maps"],b["line"],b["projection"],b["value"],b["win_p"]) == (["Dust 2","Mirage"],12.5,11.9,8,.615)
    assert b["book"] == "underdog" and b["at"] == PICK["logged_at"]
    assert not {"id","player_id","actual_maps","schedule","match_slug"}.intersection(b)


@pytest.mark.parametrize("patch", [
    {"test":0, "on_board":0}, {"test":2, "on_board":2}, {"test":1}, {"match_slug":"hltv-124"},
    {"player_id":33},{"actual":9},{"opponent":"A Team"},{"prop":"kills"},{"scope":"123"},{"line_type":"demon"},
    {"status":"push"},{"logged_at":"2026-12-20T17:40:00Z"},{"logged_at":START},{"book":"prizepicks"},
    {"actual_maps":None}, {"actual_maps":"[]"}, {"actual_maps":json.dumps(["Mirage","Dust 2"])},
    {"actual_maps":json.dumps(["Mirage","Mirage"])}, {"actual_maps":json.dumps(["Dust 2","Ancient"])},
    {"result":json.dumps({"schedule":SCHEDULE,"forfeited_maps":[1]})},
    {"result":json.dumps({"schedule":SCHEDULE,"rule_pending":True})},
    {"result":json.dumps({"schedule":SCHEDULE,"identity":"date window"})},
    {"result":json.dumps({"schedule":SCHEDULE,"source":"hltv","per_map":[]})},
    {"result":"{}"},{"result":"{"},
])
def test_cannot_override_a_conflicting_or_private_record(patch):
    assert not prove({**PICK,**patch})


@pytest.mark.parametrize("change", [
    dict(original=None),dict(original="2026-01-01T00:00:00Z"),dict(start_hi=None),dict(start_lo=None),
    dict(decision="pending"),dict(decision="void"),dict(rule_verified=False),dict(source="HLTV schedule time of match 3")
])
def test_schedule_must_identify_an_on_time_graded_match(change):
    assert not prove(dict(PICK,result=json.dumps(dict(schedule=dict(SCHEDULE,**change)))))


def test_complete_ordered_maps_and_realistic_headshots():
    for idx, val in ((0,2),(1,"mirage"),(2,4),(6,12),(7,12)):
        bad = deepcopy(GAME)
        bad["maps"][0][idx] = val
        assert not prove(v=bad)
    bad = deepcopy(GAME)
    bad["maps"][0][5], bad["maps"][1][5] = 0,8
    assert not prove(v=bad)


def test_cache_uses_exact_match_both_teams_and_orientation(monkeypatch):
    games, _, _ = _game()
    for quote in (("Alpha","Else",.7), ("Else","Bravo",.7), ("Alpha","Other",.5), ("Bravo","Alpha",0)):
        monkeypatch.setattr(R.cache,"peek",lambda _: {123:quote})
        prices = {}
        C._kept_prices(games,prices)
        assert not prices
    monkeypatch.setattr(R.cache,"peek",lambda _: {123:("Bravo","Alpha",.39)})
    prices = {}
    C._kept_prices(games, prices)
    assert prices == {(123,7):61,(123,9):39}
    C._kept_prices(games, prices)
    assert prices == {(123,7):61,(123,9):39}


def test_moved_lines_and_limited_board_reader(monkeypatch):
    games, _, _ = _game()
    games[222] = dict(games[123], mid=222)
    srv = SimpleNamespace(picklog=SimpleNamespace(DB="test-only"))
    monkeypatch.setattr(C, "_cached", lambda k,t,read:read())
    monkeypatch.setattr(C, "_moneyline", lambda *a:{})
    calls = []
    def row(hour, line):
        return ("hltv-123","Alpha","Bravo","2026-12-11T12:00:00Z",
                f"2026-12-11T{hour}:00:00Z",.64,1,"Ace","kills","12","underdog","standard",line,16)
    rows = [row(11,15.5),row(10,16.5),row(13,19.5)]
    def lookup(db, ids):
        calls.append(ids)
        return rows if len(ids)==1 else []
    monkeypatch.setattr(C,"_market_rows",lookup)
    key=(123,1,"kills","12","underdog",16)
    assert C._markets(srv,games,[123])[1] == {key:15.5}
    assert calls == [(123,222),(123,)]
    rows.append(row(11,17.5))
    assert not C._markets(srv,games,[123])[1]
