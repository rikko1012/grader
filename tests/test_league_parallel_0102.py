"""The clock must still send peers when one cold snapshot never returns."""
import threading
import time

import pytest

import league_ready as lr


@pytest.fixture
def pool(monkeypatch):
    p = lr._WarmPool()
    monkeypatch.setattr(lr, "_POOL", p)
    monkeypatch.setattr(lr, "_WAKE", threading.Event())
    monkeypatch.setattr(lr, "STATS", dict(lr.STATS))
    monkeypatch.setattr(lr, "_LATER", {})
    monkeypatch.setattr(lr, "_READY", {})
    monkeypatch.setattr(lr, "_DUE", set())
    monkeypatch.setattr(lr, "_ASKED", dict.fromkeys(("nhl", "soccer", "cbb", "cfb"), time.time()))
    monkeypatch.setattr(lr, "_USED", [0.])
    monkeypatch.setattr(lr, "_open", lambda s: s in lr._ASKED)
    monkeypatch.setattr(lr, "warm_on", lambda: True)
    monkeypatch.setattr(lr.membudget, "optional_room", lambda: True)
    return p


def idle(pool, expected=0):
    stop = time.monotonic() + 3
    while len(pool.status()) != expected and time.monotonic() < stop:
        time.sleep(.005)
    assert len(pool.status()) == expected


def test_two_readers_bounded_one_optional_and_no_duplicate(monkeypatch, pool):
    release = threading.Event()
    slow = threading.Event()
    read = {}
    def blocked(srv, sport, make, snapshot, *, scheduled, peers):
        read.setdefault(sport, []).append((scheduled, peers, lr.background_turn.discovering()))
        if sport == "cfb":
            slow.set()
            release.wait(4)
        return True
    monkeypatch.setattr(lr, "refresh", blocked)
    def tick():
        return lr.warm_once(None, None, None, parallel=True)
    try:
        assert tick() == ["cfb", "soccer"]
        assert slow.wait(2)
        idle(pool, 1)
        assert tick() == ["cbb"]
        idle(pool, 1)
        assert tick() == ["nhl"]
        idle(pool, 1)
        assert tick() == []
        assert read["cfb"] == [(True, True, False)]
        for name in ("soccer", "cbb", "nhl"):
            assert read[name] == [(True, True, True)]
        assert lr._WAKE.is_set()
    finally:
        release.set()
        idle(pool)


def test_member_capacity_is_preserved_and_recovered(monkeypatch, pool):
    monkeypatch.setattr(lr.membudget, "optional_room", lambda: False)
    assert pool.submit(None, None, None, ["nhl", "soccer"]) == []
    assert not pool.status() and not pool.seen
    monkeypatch.setattr(lr.membudget, "optional_room", lambda: True)
    monkeypatch.setattr(lr, "refresh", lambda *a, **k: lr._YIELD_LEAGUE)
    assert pool.submit(None, None, None, ["nhl", "soccer"]) == ["nhl", "soccer"]
    idle(pool)
    assert not lr._LATER and pool.retry["nhl"] > time.monotonic()
    assert pool.submit(None, None, None, ["nhl", "soccer"]) == []


def test_last_stop_and_no_abandoned_slots(monkeypatch, pool):
    def denied(self):
        raise RuntimeError()
    monkeypatch.setattr(threading.Thread, "start", denied)
    assert pool.submit(None, None, None, ["soccer", "nhl"]) == []
    assert not pool.status() and set(pool.retry) == {"soccer", "nhl"}


def test_league_failure_does_not_starve_peers(monkeypatch, pool):
    def error(srv, s, *a, **k):
        if s == "nhl":
            raise RuntimeError()
        return False
    monkeypatch.setattr(lr, "refresh", error)
    assert pool.submit(None, None, None, ["nhl", "cfb"]) == ["nhl", "cfb"]
    idle(pool)
    assert lr._LATER["cfb"] > time.time()
    assert pool.submit(None, None, None, ["nhl", "cfb", "soccer"]) == ["soccer"]
    idle(pool)
    pool.retry.clear()
    assert pool.submit(None, None, None, ["cfb", "nhl", "soccer", "cbb"]) == ["cbb", "cfb"]
    idle(pool)


@pytest.mark.parametrize("flag", ["0", "1"])
def test_ticker_switch(monkeypatch, pool, flag):
    monkeypatch.setenv("SCOUT_PARALLEL_LEAGUES_0102", flag)
    monkeypatch.setattr(lr, "warm_once", lambda *a, **k: calls.append(k.get("parallel", False)))
    calls = []
    def run_once(pause):
        if calls:
            raise StopIteration()
    monkeypatch.setattr(lr._WAKE, "wait", run_once)
    with pytest.raises(StopIteration):
        lr.warm_forever(None, None, None)
    assert calls == [flag == "1"]
