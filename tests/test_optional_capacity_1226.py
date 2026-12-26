"""Optional work can never fill every slot before a member starts a read."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import background_turn as bt
import membudget


@pytest.fixture
def limits(monkeypatch):
    for key in ("SCOUT_WEB_HEADROOM", "SCOUT_ONE_HEAVY", "SCOUT_ANON_ADMISSION"):
        monkeypatch.setenv(key, "1")
    monkeypatch.setattr(bt, "_HEAVY", threading.BoundedSemaphore(bt.MAX_LEADERS))
    monkeypatch.setattr(bt, "_BY_KIND", {"cold": {}, "optional": {}})
    monkeypatch.setattr(bt, "COUNTS", dict.fromkeys(bt.COUNTS, 0))
    monkeypatch.setattr(bt, "COLD_WAIT_S", 0)
    mem = {"container_limit_mb": 4295, "container_anon_mb": 1300, "container_mb": 4200}
    monkeypatch.setattr(membudget, "process_memory", lambda: mem.copy())
    return mem


@pytest.mark.parametrize("foreground", ["prices", "edge", "boards"])
def test_background_burst_before_first_interactive_request(limits, foreground):
    end = threading.Event()
    started = [threading.Event(), threading.Event()]

    def hold(i):
        with bt.allocation(440, optional=True, kind="cards") as ok:
            assert ok
            started[i].set()
            assert end.wait(5)

    with ThreadPoolExecutor(max_workers=3) as pool:
        work = [pool.submit(hold, i) for i in range(2)]
        try:
            for signal in started:
                assert signal.wait(4)
            with bt.allocation(440, optional=True, kind="prices") as optional:
                assert not optional
            with bt.allocation(440, kind=foreground) as member:
                assert member
                assert not bt._HEAVY.acquire(blocking=False)
            assert bt.report()["by_class"]["optional"]["prices"]["deferred_capacity"] == 1
            assert bt.report()["high"] == 3
        finally:
            end.set()
        for future in work:
            future.result()
    assert bt.report()["running"] == 0
    assert not membudget._OPTIONAL_RESERVED


def test_reserve_returns_after_nested_work_memory_refusal_and_crash(limits):
    for _ in range(4):
        limits["container_anon_mb"] = 4100
        with bt.allocation(440, optional=True, kind="cards") as denied:
            assert not denied
        limits["container_anon_mb"] = 1300
        with pytest.raises(ValueError):
            with bt.allocation(440, optional=True, kind="cards") as ok:
                assert ok
                with bt.allocation(440, optional=True, kind="prices") as nested:
                    assert nested
                    assert bt.report()["running"] == 1
                    raise ValueError
    assert bt.report()["running"] == 0
    assert not membudget._OPTIONAL_RESERVED


def test_a_real_member_can_use_all_three_turns_with_available_memory(limits):
    start = threading.Barrier(bt.MAX_LEADERS, timeout=4)
    def member():
        with bt.allocation(440, kind="boards") as ok:
            assert ok
            start.wait()
    with ThreadPoolExecutor(max_workers=bt.MAX_LEADERS) as pool:
        jobs = [pool.submit(member) for _ in range(bt.MAX_LEADERS)]
        for job in jobs:
            job.result()
    assert bt.report()["high"] == bt.MAX_LEADERS
