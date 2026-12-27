"""An actual returned permit wakes the oldest eligible cold leader."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import background_turn as bt
import membudget
from tests.test_waiting_cold_1226 import clock  # noqa: F401


@pytest.fixture
def limits(monkeypatch):
    for name in ("SCOUT_WEB_HEADROOM", "SCOUT_ONE_HEAVY", "SCOUT_ANON_ADMISSION"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(bt, "_HEAVY", threading.BoundedSemaphore(3))
    monkeypatch.setattr(bt, "COUNTS", dict.fromkeys(bt.COUNTS, 0))
    monkeypatch.setattr(bt, "_BY_KIND", {"cold": {}, "optional": {}})
    # Make the obsolete polling delay much longer than our test's response window.
    monkeypatch.setattr(bt, "RECHECK_S", 1.5)
    monkeypatch.setattr(bt, "COLD_WAIT_S", 2.)
    mem = {"container_limit_mb": 4295, "container_mb": 4200, "container_anon_mb": 1380}
    monkeypatch.setattr(membudget, "process_memory", lambda: mem)
    yield mem
    assert not bt.report()["waiting_capacity"] and not bt._BOARD_WAITING
    assert not getattr(bt, "_CAPACITY", ()) and not bt.COUNTS["running"]
    assert not getattr(bt, "_HINT_WAITING", 0)
    assert not membudget._OPTIONAL_RESERVED
    assert bt.COUNTS["high"] <= 3
    assert all(bt._HEAVY.acquire(False) for _ in range(3)) and not bt._HEAVY.acquire(False)


def queued(count):
    deadline = time.monotonic() + 1
    while bt.report()["waiting_capacity"] != count:
        assert time.monotonic() < deadline
        time.sleep(.001)


@contextmanager
def held(pool, crash=False):
    # Two held permits represent other work. One genuine leader hands back the last one.
    assert bt._HEAVY.acquire(False) and bt._HEAVY.acquire(False)
    started, stop = threading.Event(), threading.Event()

    def build():
        with bt.allocation(350, kind="boards") as ok:
            assert ok
            started.set()
            assert stop.wait(4)
            if crash:
                raise ValueError("failed build")

    task = pool.submit(build)
    try:
        assert started.wait(2)
        yield stop
    finally:
        stop.set()
        if crash:
            with pytest.raises(ValueError):
                task.result(2)
        else:
            task.result(2)
        bt._HEAVY.release()
        bt._HEAVY.release()


def read(kind, seen, hold=None):
    with bt.allocation(440, kind=kind) as ok:
        if ok:
            assert bt.report()["running"] <= 3
            seen.append(kind)
            if hold:
                assert hold.wait(3)
        return ok


@pytest.mark.parametrize("crash", [False, True])
def test_first_return_wakes_one_and_each_success_passes_the_turn(limits, crash):
    order = []
    with ThreadPoolExecutor(max_workers=6) as pool, held(pool, crash) as finish:
        pending = []
        for i, kind in enumerate(("edge", "prices", "cards", "boards"), 1):
            pending.append(pool.submit(read, kind, order))
            queued(i)
        assert membudget._OPTIONAL_RESERVED == 350
        finish.set()
        assert pending[3].result(.65)
        assert all(job.result(.65) for job in pending)
        assert order == ["boards", "edge", "prices", "cards"]


def test_a_released_slot_still_needs_memory(limits, monkeypatch):
    seen = []
    monkeypatch.setattr(bt, "COLD_WAIT_S", .18)
    with ThreadPoolExecutor(max_workers=2) as pool, held(pool) as finish:
        future = pool.submit(read, "edge", seen)
        queued(1)
        limits["container_anon_mb"] = 4200
        finish.set()
        assert not future.result(.7)
        assert not seen
        row = bt.report()["by_class"]["cold"]["edge"]
        assert row["deferred_memory"] == 1 and not row.get("capacity_grace")


def test_simulated_clock_has_no_real_wait_or_reentry(clock, monkeypatch):
    for _ in range(3):
        assert bt._HEAVY.acquire(False)
    monkeypatch.setattr(bt, "COLD_WAIT_S", .25)
    # A clock in another time domain must advance even if there is a running leader.
    bt.COUNTS.update(admitted=1, running=1)

    def tick(delay):
        assert bt.report()["waiting_capacity"] == 1
        clock.sleeps.append(delay)
        clock.now += delay

    clock.sleep = tick
    assert not read("edge", [])
    assert clock.sleeps == pytest.approx([.1, .1, .05])
    assert not bt.report()["waiting_capacity"]


def test_multiple_waiters_are_protected_during_a_handoff(clock, monkeypatch):
    for _ in range(3):
        assert bt._HEAVY.acquire(False)
    order = []

    def tick(delay):
        clock.now += delay
        if bt.report()["waiting_capacity"] == 1:
            with pytest.raises(InterruptedError):
                read("prices", order)
        else:
            bt._HEAVY.release()
            bt._HEAVY.release()
            with monkeypatch.context() as patch:
                patch.setattr(bt, "COLD_WAIT_S", 0)
                with bt.allocation(210, optional=True, kind="prices") as optional:
                    assert not optional
            # The newer waiter paused the older one on this simulated thread.
            raise InterruptedError()

    clock.sleep = tick
    assert read("edge", order)
    assert order == ["edge"] and not bt._WAITING


@pytest.mark.parametrize("interrupt", [False, True])
def test_two_returns_before_parking_and_an_interrupted_head(limits, monkeypatch, interrupt):
    paused, resume, done = threading.Event(), threading.Event(), threading.Event()
    latches, seen = [], []

    class Gate:
        def __init__(self):
            self.lock = threading.Lock()
            self.locked = self.lock.locked
            self.release = self.lock.release
            latches.append(self)

        def acquire(self, *args, **kwargs):
            if "timeout" in kwargs and self is latches[0]:
                # A report, a second enqueue and two real returns must all be
                # possible before the first call enters the native wait.
                assert not bt._COUNTER_LOCK.locked()
                paused.set()
                assert resume.wait(3)
                if interrupt:
                    raise InterruptedError()
            return self.lock.acquire(*args, **kwargs)

    monkeypatch.setattr(bt, "threading", SimpleNamespace(Lock=Gate))
    assert bt._HEAVY.acquire(False)
    owners, returned = [], []
    with ThreadPoolExecutor(max_workers=4) as pool:
        try:
            for i in range(2):
                finished = threading.Event()
                returned.append(finished)
                owners.append(pool.submit(read, "boards", seen, finished))
                deadline = time.monotonic() + 1
                while len(seen) != i + 1:
                    assert time.monotonic() < deadline
                    time.sleep(.001)
            first = pool.submit(read, "edge", seen, done)
            assert paused.wait(1)
            second = pool.submit(read, "prices", seen, done)
            queued(2)
            for finish, job in zip(returned, owners):
                finish.set()
                assert job.result(1)
            assert membudget._OPTIONAL_RESERVED == 0
            assert not latches[0].locked() and latches[1].locked()
            with monkeypatch.context() as patch:
                patch.setattr(bt, "COLD_WAIT_S", 0)
                assert not read("cards", seen)
                with bt.allocation(210, optional=True, kind="boards") as ok:
                    assert not ok
            resume.set()
            if interrupt:
                with pytest.raises(InterruptedError):
                    first.result(.65)
            queued(0)
            deadline = time.monotonic() + .65
            while len(seen) != 4 - int(interrupt):
                assert time.monotonic() < deadline
                time.sleep(.001)
            assert sorted(seen[2:]) == (["prices"] if interrupt else ["edge", "prices"])
            assert membudget._OPTIONAL_RESERVED == (1 if interrupt else 2) * 440
            done.set()
            if not interrupt:
                assert first.result(1)
            assert second.result(1)
        finally:
            for finish in returned:
                finish.set()
            resume.set()
            done.set()
            bt._HEAVY.release()


def test_uncontended_admission_uses_no_wake_objects_or_notifications(limits, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("uncontended work should not create or notify a waiter")

    def memory():
        assert not bt._COUNTER_LOCK.locked()
        return limits

    monkeypatch.setattr(bt, "threading", SimpleNamespace(Lock=unexpected))
    monkeypatch.setattr(bt._HINT_ROOM, "notify_all", unexpected)
    monkeypatch.setattr(membudget, "process_memory", memory)
    for optional in (True, False):
        with bt.allocation(350, optional=optional) as ok:
            assert ok and bt.report()["running"] == 1
            with bt.allocation(440, kind="boards") as nested:
                assert nested and membudget._OPTIONAL_RESERVED == 440


def test_interrupted_hint_stops_listening_immediately(limits, monkeypatch):
    monkeypatch.setattr(bt, "hint_primary", lambda *a: True)
    monkeypatch.setitem(bt.COUNTS, "running", 2)
    monkeypatch.setattr(bt._HINT_ROOM, "wait", lambda *a: (_ for _ in ()).throw(InterruptedError()))
    try:
        with pytest.raises(InterruptedError):
            bt.hint_room(None, None)
        assert not bt._HINT_WAITING
    finally:
        bt.COUNTS["running"] = 0
