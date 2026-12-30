"""A recent comparison already retained for the first board need not be rebuilt under load."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import background_turn as bt
import book_providers as bp
import server
import team_odds  # noqa: F401 - the cache recognizes loaded display modules
import workspace_market_edge as edge
import workspace_markets as markets
from tests.test_web_headroom_1226 import limits  # noqa: F401


@pytest.fixture
def cache(limits, monkeypatch):
    monkeypatch.setattr(server, "_SWEPT", [0])
    monkeypatch.setattr(server, "RESULTS_MAX_BYTES", 1_000_000)
    monkeypatch.setattr(server, "RESULTS_MAX", 10)
    monkeypatch.setattr(bt, "COLD_WAIT_S", 0)
    monkeypatch.setattr(bp, "_DABBLE_LAST", {})
    monkeypatch.setattr(bp, "_dabble_key", lambda sports: ())
    monkeypatch.setattr(edge.wb, "withdrawn", lambda pid: False)
    return server._RESULTS


def put(key, body=b"x", status=200):
    with server._RG:
        server._store_result(key, status, body, edge.TTL, edge.TTL + edge.STALE_S)
        assert server._RES_BYTES[0] == sum(map(server._result_size, server._RESULTS.values()))
        assert server._RES_BYTES[0] <= server.RESULTS_MAX_BYTES or len(server._RESULTS) == 1
        assert len(server._RESULTS) <= server.RESULTS_MAX


@pytest.mark.parametrize("pressure", ["bytes", "count"])
def test_board_churn_keeps_exact_nonempty_price_bodies_without_admission(cache, monkeypatch, pressure):
    made = []

    def build(srv, sport):
        made.append(sport)
        return 200, {"sport": sport, "as_of": "original", "rows": {}, "props": {"one": {"n": 2}}}

    monkeypatch.setattr(edge, "build", build)
    sports = ["nba", "nfl", "cs2", "nhl"]
    results = {s: edge.shared(server, s) for s in sports}
    entries = cache.copy()
    retained = bp._DABBLE_LAST.copy()
    monkeypatch.setattr(bt, "_HEAVY", threading.Semaphore(0))
    for i in range(13):
        put(("board", i), b"x" * (550_000 if pressure == "bytes" else 1))
    for s in sports:
        key = ("ws_market_edge", s)
        assert edge.shared(server, s) == results[s] and results[s][0] == 200
        assert cache[key] is entries[key] and bp._DABBLE_LAST[key] is retained[key]
    assert made == sports


KEY = ("ws_market_edge", "cs2")
RAW = b'{"sport":"cs2","as_of":"original","rows":{},"props":{"one":{"n":2}}}'


def test_price_retention_never_renews_the_30_second_clock(cache, monkeypatch):
    clock = [time.time()]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    monkeypatch.setattr(server, "RESULTS_MAX", 2)
    monkeypatch.setattr(bt, "_HEAVY", threading.Semaphore(0))
    bp._DABBLE_LAST[KEY] = (), 200, RAW, clock[0]
    put(KEY, RAW)
    entry = cache[KEY]
    put("board")
    clock[0] = entry[0] + edge.TTL - .01
    put("replacement")
    with ThreadPoolExecutor(max_workers=12) as readers:
        replies = list(readers.map(lambda _: edge.shared(server, "cs2"), range(700)))
    assert all(status == 200 and body is RAW for status, body in replies)
    assert cache[KEY] is entry
    clock[0] = entry[0] + edge.TTL
    put("next")
    assert KEY not in cache and bp._DABBLE_LAST[KEY][2] is RAW
    assert edge.shared(server, "cs2")[0] == 503


@pytest.mark.parametrize("why", ["equal", "absent", "future", "expired", "grace", "bundle_old", "bundle_future",
                                  "stamp", "failure", "empty", "namespace", "large", "room", "replacement"])
def test_old_unrelated_and_empty_copies_leave_in_fifo_order(cache, monkeypatch, why):
    monkeypatch.setattr(server, "RESULTS_MAX", 2)
    key = ("test_ns",) + KEY if why == "namespace" else KEY
    raw = b'{"sport":"cs2","rows":{},"props":{}}' if why == "empty" else RAW
    if why == "large":
        raw += b" " * 90_000
    put(key, raw, 404 if why == "failure" else 200)
    now, status, body, end, size = cache[key]
    if why != "absent":
        stamp = ("dabble", 1, None, (0,)) if why == "stamp" else ()
        built = now + {"bundle_old": -edge.TTL, "bundle_future": 5}.get(why, 0)
        bp._DABBLE_LAST[KEY] = stamp, 200, bytes(bytearray(raw)) if why == "equal" else raw, built
    if why == "future":
        now += 30
    if why == "expired":
        end = time.time() - 1
    if why == "grace":
        now -= edge.TTL
    cache[key] = now, status, body, end, size
    put("second")
    if why == "replacement":
        put(key, b"new")
        assert cache[key][2] == b"new"
    else:
        put("third", b"x" * (999_999 if why == "room" else 1))
        assert key not in cache and "second" in cache


@pytest.mark.parametrize("change", ["withdrawal", "expired", "epick"])
def test_protected_entry_cannot_answer_for_new_hard_stamp(cache, monkeypatch, change):
    stamp = [("dabble", 1, None, (0,))]
    monkeypatch.setattr(bp, "_dabble_key", lambda sports: stamp[0])
    monkeypatch.setattr(edge, "build", lambda srv, sport: (200, {"sport": sport, "rows": {}, "props": {"one": {}}}))
    assert edge.shared(server, "cs2")[0] == 200
    prev = KEY + stamp[0]
    put(1, b"x" * 600_000)
    put(2, b"x" * 600_000)
    assert prev in cache
    if change == "epick":
        monkeypatch.setattr(edge.wb, "withdrawn", lambda pid: True)
        monkeypatch.setattr(bp, "providers", lambda: {"epick": {"sports": ["cs2"]}})
    else:
        stamp[0] = ("dabble", 1, 2, (0,)) if change == "withdrawal" else ("dabble", 1, None, (1,))
    monkeypatch.setattr(bt, "_HEAVY", threading.Semaphore(0))
    assert edge.shared(server, "cs2")[0] == 503


@pytest.mark.parametrize("reverse", [True, False])
def test_calibration_sheet_and_team_display_have_priority(cache, monkeypatch, reverse):
    monkeypatch.setattr(server, "RESULTS_MAX", 4)
    cal, sheet, team = ("ws_slip_cal",), ("ws_market_sheet", 1), ("ws_team_odds", "nba")
    monkeypatch.setattr(markets, "_CUT", {"current": (b"sheet", ("nba",), {"cut": b"ready"})})
    bp._DABBLE_LAST[KEY] = (), 200, RAW, time.time()
    entries = [(team, b'{"sport":"nba","events":{"e":{}}}'), (cal, {}), (sheet, b"sheet"), (KEY, RAW)]
    for key, body in reversed(entries) if reverse else entries:
        put(key, body)
    put("incoming")
    assert set(cache) == {team, cal, sheet, "incoming"}


def test_edge_budget_is_shared_across_sports(cache, monkeypatch):
    monkeypatch.setattr(server, "RESULTS_MAX", 5)
    keys = []
    for sport in ("nba", "nfl", "cs2", "nhl"):
        key = ("ws_market_edge", sport)
        raw = RAW.replace(b"cs2", sport.encode()).replace(b"original", b"x" * 24_000)
        bp._DABBLE_LAST[key] = (), 200, raw, time.time()
        put(key, raw)
        keys.append(key)
    put("board")
    put("incoming")
    assert set(cache) == {*keys[1:], "board", "incoming"}
    put("next")
    assert set(cache) == {*keys[1:], "incoming", "next"}


def test_too_large_for_priority_does_not_displace_a_small_comparison(cache, monkeypatch):
    monkeypatch.setattr(server, "RESULTS_MAX", 2)
    large = ("ws_market_edge", "nba")
    for key, raw in ((KEY, RAW), (large, RAW.replace(b"cs2", b"nba") + b" " * 90_000)):
        bp._DABBLE_LAST[key] = (), 200, raw, time.time()
        put(key, raw)
    put("board")
    assert set(cache) == {KEY, "board"}
