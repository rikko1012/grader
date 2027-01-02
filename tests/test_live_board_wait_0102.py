"""A CS2 or LoL feed read cannot own a member request for its entire duration."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import background_turn
import board_handoff
import board_nowait
import boot_boards
import league_ready as lr


@pytest.fixture(params=lr.LIVE)
def live(request, monkeypatch):
    sport = request.param
    for key in ("_READY", "_ASKED", "_RUNS", "_FAILED", "_LATER", "WAITED"):
        monkeypatch.setattr(lr, key, {})
    monkeypatch.setattr(lr, "_USED", [0.])
    monkeypatch.setattr(lr, "_DUE", set())
    monkeypatch.setattr(lr, "_WAKE", threading.Event())
    monkeypatch.setattr(lr, "_LOCKS", {sport: threading.Lock()})
    monkeypatch.setattr(lr, "STATS", lr.STATS.copy())
    monkeypatch.setattr(board_handoff, "STATS", board_handoff.STATS.copy())
    monkeypatch.setenv("SCOUT_LIVE_WAIT_0102", "1")
    monkeypatch.setenv("SCOUT_LEAGUES_READY_WARM", "1")
    monkeypatch.setattr(lr, "_sources", lambda s, t: ((), set(), ()))
    snap = {"at": time.time(), "body": b"fresh", "hold_rev": 0}
    monkeypatch.setattr(lr, "_slot", lambda s: snap)
    def forbid(*args, **kwargs):
        raise AssertionError("live feeds cannot use another process's answer")
    monkeypatch.setattr(board_handoff, "first", forbid)
    monkeypatch.setattr(boot_boards, "first_league", forbid)
    def publish():
        now = time.time()
        snap.update(at=now)
        e = lr._READY[sport] = dict(at=now, snap_at=now, hard=now+99, until=now+99,
                                    same=(), have=set(), prices=(), hold_rev=snap["hold_rev"])
        return e
    return sport, snap, publish


@pytest.mark.parametrize("expired", [False, True])
def test_slow_live_build_has_one_owner_and_a_bounded_reader(live, expired, monkeypatch):
    sport, snap, publish = live
    if expired:
        publish()["snap_at"] -= lr.LIVE_S + 1
    calls, entered, finish = [], threading.Event(), threading.Event()
    def make(*_):
        calls.append(threading.current_thread())
        entered.set()
        assert finish.wait(3)
        return publish()
    monkeypatch.setattr(lr, "_make", make)
    def ask():
        with board_nowait.within(.065):
            return lr.answer(None, sport, None)
    with ThreadPoolExecutor(6) as pool:
        try:
            jobs = [pool.submit(ask) for _ in range(6)]
            assert entered.wait(1)
            run = lr._RUNS.get(sport)
            assert run is not None
            for job in jobs:
                with pytest.raises(board_handoff.NotYet):
                    job.result(timeout=1)
            assert not run.is_set() and len(calls) == 1
        finally:
            finish.set()
            if sport in lr._RUNS:
                assert lr._RUNS[sport].wait(1)
    assert ask() is lr._READY[sport]
    assert len(calls) == 1


def test_current_live_copy_stays_fast_and_new_hold_is_not_returned(live, monkeypatch):
    sport, snap, publish = live
    current = publish()
    calls = []
    def changed(*_):
        calls.append(1)
        copy = publish()
        snap["hold_rev"] += 1
        return copy
    monkeypatch.setattr(lr, "_make", changed)
    assert lr.answer(None, sport, None) is current
    assert not calls and not lr._RUNS
    snap["hold_rev"] += 1
    with pytest.raises(board_handoff.NotYet):
        lr.answer(None, sport, None)
    assert calls == [1]


def test_live_cold_fast_completion_and_error_backoff(live, monkeypatch):
    sport, snap, publish = live
    calls = []
    def make(*_):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("unavailable feed")
        return publish()
    monkeypatch.setattr(lr, "_make", make)
    for _ in range(3):
        with pytest.raises(board_handoff.NotYet):
            lr.answer(None, sport, None)
    assert len(calls) == 1 and not lr._RUNS
    lr._FAILED[sport] -= lr.FAIL_S + 1
    assert lr.answer(None, sport, None) is lr._READY[sport]
    assert len(calls) == 2


@pytest.mark.parametrize("discovery", [False, True])
def test_disabled_or_discovery_does_not_spawn_a_member_job(live, discovery, monkeypatch):
    sport, snap, publish = live
    monkeypatch.setattr(background_turn, "discovering", lambda: discovery)
    if not discovery:
        monkeypatch.setenv("SCOUT_LIVE_WAIT_0102", "0")
    monkeypatch.setattr(boot_boards, "first_league", lambda *_: None)
    reader = threading.current_thread()
    def make(*_):
        assert threading.current_thread() is reader
        return publish()
    monkeypatch.setattr(lr, "_make", make)
    assert lr.answer(None, sport, None) is lr._READY[sport]
    assert not lr._RUNS
