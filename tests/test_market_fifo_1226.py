"""A fresh authorized sheet already in memory should survive a few large board reads."""
import json
import threading
import time

import pytest

import background_turn as bt
import membudget
import server
import workspace_live_prices as live
import workspace_markets as wm


KEY = ("ws_market_sheet", 1)
CAL = ("ws_slip_cal",)


@pytest.fixture
def cache(monkeypatch):
    for setting in ("SCOUT_WEB_HEADROOM", "SCOUT_ANON_ADMISSION", "SCOUT_ONE_HEAVY", "SCOUT_EDGE_OPEN"):
        monkeypatch.setenv(setting, "1")
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(server, "_INFLIGHT", {})
    monkeypatch.setattr(server, "_SWEPT", [0])
    monkeypatch.setattr(server, "_RES_BYTES", [0, 0])
    monkeypatch.setattr(server, "RESULTS_MAX", 2)
    monkeypatch.setattr(server, "RESULTS_MAX_BYTES", 200_000)
    monkeypatch.setattr(bt, "_BY_KIND", {"cold": {}, "optional": {}})
    monkeypatch.setattr(bt, "COLD_WAIT_S", .005)
    monkeypatch.setattr(wm, "_CUT", {})
    monkeypatch.setattr(wm, "_CUT_LOADING", None)
    monkeypatch.setattr(wm, "_published", lambda: (1,))
    monkeypatch.setattr(wm, "_log", lambda *_: None)
    monkeypatch.setattr(live, "suffix", lambda *_: ())
    monkeypatch.setattr(membudget, "process_memory", lambda: {"container_limit_mb": 4295, "container_anon_mb": 1650})
    return server._RESULTS


def put(key, body=b"x", code=200):
    with server._RG:
        server._store_result(key, code, body, wm.TTL, 600)
        assert sum(map(server._result_size, server._RESULTS.values())) == server._RES_BYTES[0]
        assert server._RES_BYTES[0] <= server.RESULTS_MAX_BYTES or len(server._RESULTS) == 1
        assert len(server._RESULTS) <= server.RESULTS_MAX


@pytest.mark.parametrize("pressure", ["bytes", "count"])
def test_ready_sheet_exact_scope_remains_available_at_capacity(cache, monkeypatch, pressure):
    builds = []
    if pressure == "bytes":
        monkeypatch.setattr(server, "RESULTS_MAX", 50)

    def build(_srv):
        builds.append(1)
        return {"sports": {"nba": {"ev": [], "excluded": {"secret": 1}}, "nfl": {"ev": []}},
                "method": {"ev": "private"}}

    monkeypatch.setattr(wm, "build", build)
    code, raw = wm.shared(server, True)
    assert code == 200
    cut = wm.member_bytes(raw, {"nba": True})
    assert set(json.loads(cut)["sports"]) == {"nba"} and b"private" not in cut and b"secret" not in cut
    entry = cache[KEY]
    assert entry[2] is wm._CUT["current"][0]
    for i in range(6):
        put(("board", i), b"X" * 110_000 if pressure == "bytes" else b"Y")
    monkeypatch.setattr(bt, "_HEAVY", threading.Semaphore(0))
    assert wm.shared(server, True) == (200, raw)
    assert cache[KEY] is entry and wm.member_bytes(raw, {"nba": True}) is cut
    with pytest.raises(wm.CutBusy):
        wm.member_bytes(raw, {"nba": True}, owner=True)
    with pytest.raises(wm.CutBusy):
        wm.member_bytes(raw, {"nfl": True})
    monkeypatch.setattr(wm, "_published", lambda: (2,))
    assert wm.shared(server, True)[0] == 503
    assert builds == [1]


@pytest.mark.parametrize("why", ["expired", "grace", "future", "equal", "empty", "large", "namespace",
                                  "absent", "failure", "replacement", "oversize"])
def test_never_protect_uncut_other_or_stale(cache, monkeypatch, why):
    monkeypatch.setattr(server, "RESULTS_MAX", 1 if why == "oversize" else 2)
    key = ("test_ns",) + KEY if why == "namespace" else KEY
    raw = b"R" * (17_000 if why == "large" else 100)
    put(key, raw, 404 if why == "failure" else 200)
    now, code, body, end, cost = cache[key]
    if why == "expired":
        end = time.time() - 1
    if why == "grace":
        now -= wm.TTL + 1
    if why == "future":
        now += 60
    cache[key] = now, code, body, end, cost
    if why != "absent":
        src = bytes(bytearray(raw)) if why == "equal" else raw
        wm._CUT["current"] = src, ("nba",), {} if why == "empty" else {(("nba",), False): b"cut"}
    if why == "oversize":
        put(("board", 1), b"Y" * 201_000)
    else:
        put(("board", 0))
        put(("ws_market_sheet", 2) if why == "replacement" else ("board", 1))
    assert key not in cache


@pytest.mark.parametrize("first", [KEY, CAL])
@pytest.mark.parametrize("slots", [2, 3])
def test_calibration_keeps_priority_in_either_order(cache, monkeypatch, first, slots):
    monkeypatch.setattr(server, "RESULTS_MAX", slots)
    raw = b"raw"
    wm._CUT["current"] = raw, ("nba",), {(("nba",), False): b"cut"}
    for key in (first, CAL if first == KEY else KEY):
        put(key, raw if key == KEY else {"version": 1})
    for i in range(6):
        put(("board", i))
    assert CAL in cache and ("board", 5) in cache
    assert (KEY in cache) is (slots == 3)
