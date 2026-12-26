"""Controlled handoffs between repeated optional starts and an existing cold request."""
import threading
from types import SimpleNamespace

import pytest

import background_turn as bt
import membudget


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "1")
    monkeypatch.setenv("SCOUT_ONE_HEAVY", "1")
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "1")
    monkeypatch.setattr(bt, "_HEAVY", threading.BoundedSemaphore(3))
    monkeypatch.setattr(bt, "COUNTS", dict.fromkeys(bt.COUNTS, 0))
    monkeypatch.setattr(bt, "_BY_KIND", {"cold": {}, "optional": {}})
    mem = {"container_limit_mb": 4295, "container_mb": 4200, "container_anon_mb": 1750}
    monkeypatch.setattr(membudget, "process_memory", lambda: mem)
    fake = SimpleNamespace(now=100., memory=mem, sleeps=[])
    fake.monotonic = lambda: fake.now
    monkeypatch.setattr(bt, "time", fake)
    return fake


@pytest.mark.parametrize("freed,other_can_start", [(1, False), (2, True)])
def test_only_last_available_slot_is_left_for_waiting_reader(clock, freed, other_can_start):
    for _ in range(3):
        assert bt._HEAVY.acquire(False)
    other = []

    def tick(seconds):
        clock.sleeps.append(seconds)
        clock.now += seconds
        for _ in range(freed):
            bt._HEAVY.release()
        with bt.allocation(350, optional=True, kind="grade") as started:
            other.append(started)
        if other[-1]:
            # This start occupies a slot through the next poll.
            assert bt._HEAVY.acquire(False)

    clock.sleep = tick
    with bt.allocation(440, kind="edge") as started:
        assert started, f"overtaken {len(other)} times"
    assert other == [other_can_start] and clock.sleeps == [bt.RECHECK_S]
    assert bt.report()["waiting_capacity"] == 0
    with bt.allocation(350, optional=True) as resumed:
        assert resumed
    assert not membudget._OPTIONAL_RESERVED


def test_urgent_wait_is_never_permission_to_start_without_memory(clock):
    for _ in range(3):
        assert bt._HEAVY.acquire(False)

    def tick(seconds):
        if not clock.sleeps:
            clock.memory["container_anon_mb"] = 4100
            bt._HEAVY.release()
        clock.sleeps.append(seconds)
        clock.now += seconds

    clock.sleep = tick
    with bt.allocation(440, kind="edge") as started:
        assert not started
    assert clock.now == pytest.approx(100. + bt.COLD_WAIT_S)
    assert bt.report()["waiting_capacity"] == 0
    assert bt.report()["by_class"]["cold"]["edge"]["deferred_memory"] == 1


def test_interrupted_wait_cannot_strand_the_last_slot(clock):
    for _ in range(3):
        assert bt._HEAVY.acquire(False)
    clock.sleep = lambda seconds: (_ for _ in ()).throw(InterruptedError())
    with pytest.raises(InterruptedError):
        with bt.allocation(440):
            pytest.fail("must wait")
    assert bt.report()["waiting_capacity"] == 0
    bt._HEAVY.release()
    with bt.allocation(350, optional=True) as resumed:
        assert resumed


@pytest.mark.parametrize("kind", ["cards", "edge"])
def test_new_pricing_reads_do_not_steal_the_last_slot_from_a_waiting_card(clock, monkeypatch, kind):
    for _ in range(3):
        assert bt._HEAVY.acquire(False)
    def tick(seconds):
        clock.now += seconds
        clock.sleeps.append(seconds)
        bt._HEAVY.release()
        with monkeypatch.context() as p:
            p.setattr(bt, "COLD_WAIT_S", 0)
            with bt.allocation(210, kind="prices") as newcomer:
                assert not newcomer
            # A sport the member opened still gets board priority.
            with bt.allocation(440, kind="boards") as primary:
                assert primary
    clock.sleep = tick
    with bt.allocation(440, kind=kind) as ok:
        assert ok
    assert len(clock.sleeps) == 1
    assert not bt.report()["waiting_capacity"]


@pytest.mark.parametrize("kind", ["cards", "edge"])
@pytest.mark.parametrize("progress,release,success", [(True, 3.3, True), (False, 3.3, False), (True, 6., False)])
def test_only_a_moving_capacity_queue_can_finish_in_the_short_grace(clock, kind, progress, release, success):
    for _ in range(3):
        assert bt._HEAVY.acquire(False)
    def tick(seconds):
        clock.now += seconds
        if progress and not clock.sleeps:
            bt._HEAVY.release()
            with bt.allocation(440, kind="boards") as urgent:
                assert urgent
            assert bt._HEAVY.acquire(False)
        if clock.now >= 100 + release:
            bt._HEAVY.release()
        clock.sleeps.append(seconds)
    clock.sleep = tick
    with bt.allocation(440, kind=kind) as ok:
        assert ok is success
    assert clock.now <= 104.501
    assert not bt.report()["waiting_capacity"] and not membudget._OPTIONAL_RESERVED
    assert bt.report()["by_class"]["cold"][kind].get("capacity_grace", 0) == int(progress)


def test_a_real_memory_refusal_ends_price_grace_immediately(clock):
    for _ in range(3):
        assert bt._HEAVY.acquire(False)
    def tick(seconds):
        clock.now += seconds
        if not clock.sleeps:
            bt._HEAVY.release()
            with bt.allocation(440, kind="boards") as primary:
                assert primary
            assert bt._HEAVY.acquire(False)
        elif clock.now > 103.01:
            clock.memory["container_anon_mb"] = 4100
            bt._HEAVY.release()
        clock.sleeps.append(seconds)
    clock.sleep = tick
    with bt.allocation(440, kind="cards") as ok:
        assert not ok
    assert 103.01 < clock.now < 103.2
    assert bt.report()["by_class"]["cold"]["cards"]["deferred_memory"] == 1
    assert not bt.report()["waiting_capacity"] and not membudget._OPTIONAL_RESERVED
