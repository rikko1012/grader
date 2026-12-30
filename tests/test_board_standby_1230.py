"""A parked background pass should not make a real foreground board busy."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import background_turn as bt
import board_handoff as handoff
import league_ready as lr
import membudget as mb
import server
from tests.test_web_headroom_1226 import limits  # noqa: F401


@pytest.fixture
def worker(limits, monkeypatch):
    # Room for either operation, not two. Never reduce the real allocation.
    limits["container_anon_mb"] = 3150
    monkeypatch.setattr(bt, "COLD_WAIT_S", 0)
    monkeypatch.setattr(lr, "_READY", {})
    monkeypatch.setattr(lr, "_LATER", {})
    monkeypatch.setattr(lr, "_DUE", {"nhl"})
    monkeypatch.setattr(lr, "_ASKED", {"nhl": time.time()})
    monkeypatch.setattr(lr, "_open", lambda s: s == "nhl")
    monkeypatch.setattr(lr, "STATS", dict(lr.STATS))
    monkeypatch.setattr(lr.wr, "ONE", threading.Lock())
    monkeypatch.setattr(lr, "WAIT_NEW_S", .4)
    monkeypatch.setattr(server, "_SWEPT", [0])
    made = []
    def build(srv, sport, make):
        made.append((sport, mb._OPTIONAL_RESERVED))
        return True
    monkeypatch.setattr(lr, "_make", build)
    yield made
    assert mb._OPTIONAL_RESERVED == 0
    assert not lr.wr.behind()


def demand():
    return server.shared(("ws_newsports", "cfb"), lambda: (200, b"current"))


@pytest.mark.parametrize("lock", ["assembly", "sport"])
def test_parked_warmer_does_not_block_demand(worker, monkeypatch, lock):
    parked, release = threading.Event(), threading.Event()
    class Occupied:
        def __enter__(self):
            parked.set()
            assert release.wait(3)
        def __exit__(self, *_):
            pass
    if lock == "assembly":
        monkeypatch.setattr(lr.wr, "ONE", Occupied())
    else:
        monkeypatch.setitem(lr._LOCKS, "nhl", Occupied())
    def snapshot(*_):
        assert mb._OPTIONAL_RESERVED == 350
        return {"at": time.time()}
    with ThreadPoolExecutor(max_workers=1) as pool:
        run = pool.submit(lr.warm_once, server, None, snapshot)
        try:
            assert parked.wait(2)
            assert demand() == (200, b"current")
        finally:
            release.set()
        assert run.result(2) == ["nhl"]
    assert worker == [("nhl", 350)]


def test_stale_snapshot_joins_real_event_without_a_second_reservation(worker, monkeypatch):
    waiting, completed = threading.Event(), threading.Event()
    key = handoff.primary_key("nhl")
    class Flight(threading.Event):
        def wait(self, timeout=None):
            waiting.set()
            return super().wait(timeout)
    flight = server._INFLIGHT[key] = Flight()
    calls = []
    def snapshot(*_):
        calls.append(mb._OPTIONAL_RESERVED)
        return {"at": time.time() - (0 if completed.is_set() else 35)}
    with ThreadPoolExecutor(max_workers=1) as pool:
        run = pool.submit(lr.warm_once, server, None, snapshot)
        try:
            assert waiting.wait(.8)
            assert demand() == (200, b"current")
            assert not worker
        finally:
            completed.set()
            server._INFLIGHT.pop(key)
            flight.set()
        assert run.result(2) == ["nhl"]
    assert calls == [350, 350]
    assert worker == [("nhl", 350)]


def test_skipped_refresh_yields_without_repolling_or_restamping(worker, monkeypatch):
    key = handoff.primary_key("nhl")
    with server._RG:
        server._store_result(("!fail", key), server._REFRESH_SKIPPED, None, 2, 2)
    ends = server._RESULTS[("!fail", key)][3]
    calls = []
    def snapshot(*_):
        calls.append("read")
        return {"at": time.time() - 30}
    assert lr.warm_once(server, None, snapshot) == []
    assert calls == ["read"] and not worker
    assert lr._DUE == {"nhl"} and lr._LATER["nhl"] == ends
    assert not lr._READY
    assert lr.warm_once(server, None, snapshot) == []
    assert calls == ["read"]
    # A real reader may use a free turn before the optional retry.
    assert server.shared(key, lambda: (200, b"new")) == (200, b"new")
    assert lr.warm_once(server, None, lambda *_: {"at": time.time()}, now=ends) == ["nhl"]
    assert worker == [("nhl", 350)] and not lr._DUE


@pytest.mark.parametrize("kind", ["expired", "different", "real error"])
def test_other_cooldowns_do_not_pause_a_ready_board(worker, kind):
    key = handoff.primary_key("nhl" if kind != "different" else "cfb")
    fail = server._REFRESH_SKIPPED if kind != "real error" else (503, b"")
    with server._RG:
        server._store_result(("!fail", key), fail, None, 2, -1 if kind == "expired" else 2)
    calls = iter([time.time() - 30, time.time()])
    assert lr.warm_once(server, None, lambda *_: {"at": next(calls)}) == ["nhl"]
    assert worker == [("nhl", 350)] and not lr._DUE and not lr._LATER


def test_room_taken_during_a_wait_keeps_the_refresh_due(worker, limits, monkeypatch):
    class Occupied:
        def __enter__(self):
            assert mb._OPTIONAL_RESERVED == 0
            limits["container_anon_mb"] = 3900
        def __exit__(self, *_):
            pass
    monkeypatch.setattr(lr.wr, "ONE", Occupied())
    assert lr.warm_once(server, None, lambda *_: {"at": time.time()}) == []
    assert lr._DUE == {"nhl"} and not lr._LATER and not worker


def test_primary_refresh_and_waiters_share_one_compute(worker, monkeypatch):
    key = handoff.primary_key("nhl")
    now = time.time()
    calls = []
    snap = {"at": now - 30}
    with server._RG:
        server._store_result(key, 200, b"old", 20, 80)
        server._RESULTS[key] = (snap["at"], *server._RESULTS[key][1:])
    started = threading.Event()
    def build():
        calls.append("build")
        snap["at"] = time.time()
        return 200, b"current"
    # Hold the real shared worker until the triggering snapshot returns.
    original = server._lead_quietly
    def paused(*args, **kwargs):
        assert started.wait(2)
        return original(*args, **kwargs)
    monkeypatch.setattr(server, "_lead_quietly", paused)
    def snapshot(*_):
        server.shared(key, build, ttl=20)
        return snap.copy()
    renewal = lr._renewal
    def observed(*args):
        state = renewal(*args)
        assert mb._OPTIONAL_RESERVED == 0
        started.set()
        return state
    monkeypatch.setattr(lr, "_renewal", observed)
    assert lr.warm_once(server, None, snapshot) == ["nhl"]
    assert calls == ["build"] and worker == [("nhl", 350)]
    assert server._RESULTS[key][2] == b"current" and key not in server._INFLIGHT
