"""A waiting Market Tools page can keep one FIFO position during a real handoff."""
import pytest

import background_turn as bt
import membudget
import server
import workspace_markets as wm
from tests.test_market_first_cut_1226 import reader  # noqa: F401
from tests.test_waiting_cold_1226 import clock  # noqa: F401


@pytest.fixture
def queue(clock, reader, monkeypatch):  # noqa: F811
    monkeypatch.setattr(bt, "COLD_WAIT_S", 3.0)
    monkeypatch.setattr(bt, "RECHECK_S", .25)
    monkeypatch.setattr(bt, "_COLD_FAILURES", {})
    assert all(bt._HEAVY.acquire(False) for _ in range(3))
    bt.COUNTS.update(admitted=3, running=3, high=3)
    clock.progress = 2.
    clock.release = 3.25

    def tick(delay):
        assert bt.report()["waiting_capacity"] == 1
        assert not membudget._OPTIONAL_RESERVED
        assert not bt._COUNTER_LOCK.locked()
        clock.sleeps.append(delay)
        clock.now += delay
        if clock.now == 100 + clock.progress:
            # An older queued reader received the first completed leader's slot.
            bt.COUNTS["admitted"] += 1
        if clock.now == 100 + clock.release:
            bt.COUNTS["running"] -= 1
            bt._HEAVY.release()

    clock.sleep = tick
    yield clock
    assert not bt.report()["waiting_capacity"] and not bt._CAPACITY
    assert not getattr(bt.LOCAL, "sheet_view", False)
    assert not membudget._OPTIONAL_RESERVED
    assert bt.COUNTS["high"] <= 3 and not server._INFLIGHT


def sheet_counts():
    return bt.report()["by_class"]["cold"]["sheet"]


def test_foreground_sheet_keeps_its_place_once_and_does_not_need_a_retry(queue, reader):
    code, body = reader.read()
    assert code == 200 and set(body["sports"]) == {"nba"} and not body["method"]
    assert queue.now == 103.25
    assert sheet_counts()["capacity_grace"] == 1
    assert reader.builds == 1 and reader.cuts == [650]
    assert reader.read() == (code, body) and reader.builds == 1 and reader.cuts == [650]
    assert not sheet_counts().get("leader_503")


@pytest.mark.parametrize(("progress", "total"), [(2., 4.5), (20., 3.)])
def test_wait_is_bounded_even_if_capacity_never_returns(queue, reader, progress, total):
    queue.progress = progress
    queue.release = 20.
    assert reader.read() == (503, {"error": "busy"})
    assert queue.now == 100 + total
    counts = sheet_counts()
    assert counts["deferred_capacity"] == counts["leader_503"] == 1
    assert counts.get("capacity_grace", 0) == int(total > 3.)
    assert reader.builds == 0 and not reader.cuts


@pytest.mark.parametrize("view", [False, True])
def test_raw_or_background_request_gets_no_extra_time(queue, reader, view):
    status, _ = wm.shared(server, view=view)
    assert status == 503 and queue.now == 103. and not reader.builds
    assert not sheet_counts().get("capacity_grace")


def test_released_permit_still_checks_current_memory_and_rejects_pressure(queue, reader):
    reader.anon = 4160
    assert reader.read() == (503, {"error": "busy"})
    assert queue.now == 103.25
    counts = sheet_counts()
    assert counts["capacity_grace"] == counts["deferred_memory"] == 1
    assert not reader.builds and not reader.cuts


def test_memory_at_first_admission_cannot_start_or_extend_the_wait(queue, reader):
    queue.release = .5
    reader.anon = 4160
    original = queue.sleep

    def tick(delay):
        if queue.now < 100.5:
            return original(delay)
        queue.now += delay

    queue.sleep = tick
    assert reader.read() == (503, {"error": "busy"})
    assert queue.now == 103. and not reader.builds
    assert sheet_counts()["deferred_memory"] == 1 and not sheet_counts().get("capacity_grace")


def test_optional_work_has_no_wait_even_inside_the_page_request(queue, reader):
    with wm.preparing(lambda: (reader.allowed, reader.owner)):
        with bt.allocation(650, kind="sheet", optional=True) as ok:
            assert not ok
    assert queue.now == 100. and not queue.sleeps
