"""An exact team display should not need another large turn inside its own TTL."""
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

import background_turn as bt
import server
import team_odds as team
import workspace_game_books as winner
import workspace_markets as markets
from tests.test_web_headroom_1226 import limits  # noqa: F401


@pytest.fixture
def cache(limits, monkeypatch):
    monkeypatch.setattr(server, "_SWEPT", [0])
    monkeypatch.setattr(server, "RESULTS_MAX_BYTES", 1_000_000)
    monkeypatch.setattr(server, "RESULTS_MAX", 10)
    monkeypatch.setattr(bt, "COLD_WAIT_S", 0)
    monkeypatch.setattr(team, "_EVENTS", {})
    return server._RESULTS


def put(key, body=b"x", status=200):
    with server._RG:
        server._store_result(key, status, body, team.TTL, team.TTL + 90)
        assert sum(map(server._result_size, server._RESULTS.values())) == server._RES_BYTES[0]
        assert server._RES_BYTES[0] <= server.RESULTS_MAX_BYTES or len(server._RESULTS) == 1
        assert len(server._RESULTS) <= server.RESULTS_MAX


@pytest.mark.parametrize("pressure", ["bytes", "count"])
def test_several_displays_survive_board_churn_without_new_builds(cache, monkeypatch, pressure):
    now = datetime.now(timezone.utc)
    start = (now + timedelta(hours=2)).isoformat()
    seen = (now - timedelta(seconds=51)).isoformat()
    teams = ["Elm", "Pine"]
    calls = []

    def prices(_srv, sport):
        calls.append(sport)
        game = {"id": "espn:43", "teams": teams, "start": start, "seen_at": seen,
                "quotes": [{"source": "DraftKings", "prices": [-110, 130]}]}
        return 200, json.dumps({"league": sport, "games": [game]}).encode()

    monkeypatch.setattr(winner, "moneylines", prices)
    entries = {}
    for sport in ("nba", "nfl"):
        event = {"id": sport + ":espn:43", "teams": teams, "start_utc": start, "status": "scheduled"}
        snap = {"index": {0: {"rec": {"event": event}}}}
        status, raw = team.shared(server, sport, lambda: snap, team.index_record)
        assert status == 200 and json.loads(raw)["events"][event["id"]]["prices"] == [-110, 130]
        entries[sport] = cache[("ws_team_odds", sport)]
    monkeypatch.setattr(bt, "_HEAVY", threading.Semaphore(0))
    for i in range(12):
        put(("board", i), b"x" * (550_000 if pressure == "bytes" else 1))
    for sport, hit in entries.items():
        assert team.shared(server, sport, lambda: pytest.fail("new snapshot"), team.index_record) == (200, hit[2])
        assert cache[("ws_team_odds", sport)] is hit
    assert calls == ["nba", "nfl"]


KEY = ("ws_team_odds", "nhl")
RAW = b'{"sport":"nhl","events":{"e":{"prices":[0.45,0.55]}}}'


@pytest.mark.parametrize("case", ["future", "expired", "grace", "large", "failed", "empty", "unknown", "namespace",
                                  "extra", "incoming", "replacement"])
def test_never_favor_an_unrelated_or_old_copy(cache, monkeypatch, case):
    monkeypatch.setattr(server, "RESULTS_MAX", 2)
    key = {"unknown": ("ws_team_odds", "other"), "namespace": ("test_ns",) + KEY,
           "extra": KEY + ("other",)}.get(case, KEY)
    body = b'{"sport":"nhl","events":{}}' if case == "empty" else RAW
    put(key, body + (b"x" * 1500 if case == "large" else b""), 404 if case == "failed" else 200)
    at, code, raw, end, cost = cache[key]
    if case == "future":
        at += 20
    elif case == "expired":
        end = time.time() - 1
    elif case == "grace":
        at -= team.TTL + 1
    cache[key] = at, code, raw, end, cost
    put("small")
    if case == "replacement":
        put(key, b"new")
        assert cache[key][2] == b"new"
    else:
        put("next", b"x" * (server.RESULTS_MAX_BYTES - 1 if case == "incoming" else 1))
        assert key not in cache and "small" in cache


@pytest.mark.parametrize("slots", [2, 3, 4])
@pytest.mark.parametrize("reverse", [True, False])
def test_out_of_room_preserves_calibration_and_sheet_first(cache, monkeypatch, slots, reverse):
    monkeypatch.setattr(server, "RESULTS_MAX", slots)
    cal, sheet = ("ws_slip_cal",), ("ws_market_sheet", 1)
    raw = b"sheet"
    monkeypatch.setattr(markets, "_CUT", {"current": (raw, ("nba",), {"some": b"cut"})})
    rows = [(KEY, RAW), (cal, {"version": 1}), (sheet, raw)]
    for k, v in reversed(rows) if reverse else rows:
        put(k, v)
    put("board")
    assert "board" in cache and cal in cache
    assert (sheet in cache) is (slots > 2)
    assert (KEY in cache) is (slots > 3)


@pytest.mark.parametrize("switch,left", [("1", True), ("0", False)])
@pytest.mark.parametrize("name", ["ws_team_odds", "ws_market_edge"])
def test_the_last_good_small_answer_stays_while_it_may_stand_in_for_a_refusal(cache, monkeypatch, name, switch, left):
    """Live Jan 1, 2027: the store was full and members got "busy" where the last good answer was still valid."""
    import server
    import team_odds
    import workspace_market_edge  # noqa: F401 - its TTL is read from the loaded module
    monkeypatch.setenv("SCOUT_TAB_KEEP_0101", switch)
    monkeypatch.setenv("SCOUT_TAB_LAST_GOOD_0101", "1")
    monkeypatch.setattr(server, "RESULTS_MAX_BYTES", 100_000_000)
    now = [1_800_000_000.0]
    monkeypatch.setattr(server.time, "time", lambda: now[0])
    key, body = (name, "nfl"), b'{"sport":"nfl","events":{"1":{}},"rows":{"a":1},"props":{"b":2}}'
    with server._RG:
        server._store_result(key, 200, body, 30, 120, hard=(now[0] + 240, None))
        now[0] += team_odds.TTL + 15                       # no longer current, its prices still stand
        for i in range(8):
            server._store_result(("ws_books", "board", i), 200, b"x" * 20_000_000, 30, 120)
    assert (key in server._RESULTS) is left
    with server._RG:
        now[0] += 300                                       # past its own end: nothing favours it any more
        server._store_result(("ws_books", "board", "later"), 200, b"x" * 20_000_000, 30, 120)
    assert key not in server._RESULTS
