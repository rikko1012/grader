"""A cold auto-slip request can use the slot reserved for members under load."""
from contextlib import nullcontext
import json
import threading
import time
from types import SimpleNamespace

import pytest

import background_turn as turns
import membudget
import server
import workspace_auto as auto
import workspace_sports as sports
from tests.test_auto_withdrawal_1226 import KEY, NBA, example, ready, slips  # noqa: F401


@pytest.fixture
def cycle(ready, monkeypatch):
    """One deterministic turn of the worker, including the real part and document caches."""
    ready.scans = []

    def build(srv, allowed, pace, changed):
        ready.scans.append("background" if pace else "member")
        return example(ready.now + 60)

    monkeypatch.setattr(auto, "ev_part", build)
    monkeypatch.setattr(auto, "_busy", lambda _: False)
    monkeypatch.setattr(auto, "time", SimpleNamespace(time=time.time, thread_time=time.thread_time, sleep=lambda _: None))
    monkeypatch.setitem(auto._THREAD, "srv", server)

    def run(srv=server):
        active = iter([True, False])
        with monkeypatch.context() as patch:
            patch.setattr(auto, "enabled", lambda: next(active))
            auto._loop()

    return run


def test_background_miss_cannot_block_the_foreground_slot(ready, cycle, monkeypatch):
    # Two optional builds are running. Only a foreground slot remains.
    monkeypatch.setattr(turns, "pressure_on", lambda: True)
    monkeypatch.setattr(turns, "_HEAVY", threading.BoundedSemaphore(1))
    monkeypatch.setattr(turns, "_OPTIONAL", threading.BoundedSemaphore(0))
    monkeypatch.setattr(turns, "_BY_KIND", {"cold": {}, "optional": {}})
    monkeypatch.setattr(turns, "COUNTS", dict.fromkeys(turns.COUNTS, 0))
    monkeypatch.setattr(membudget, "optional_turn", lambda _: nullcontext(True))
    # Member registers demand, then the worker immediately gets the CPU.
    monkeypatch.setattr(auto, "start", cycle)
    responses = []
    for sec in range(7):
        if sec in (0, 3, 6):
            responses.append(auto.serve(server, NBA))
        else:
            cycle()
        ready.now += 1
    assert [st for st, _ in responses] == [200, 200, 200]
    assert all(slips(json.loads(body)) for _, body in responses)
    assert ready.scans == ["member"]
    assert not turns.report()["by_class"]["optional"]
    assert not any(k[0] == "!fail" for k in server._RESULTS)


def test_real_denial_stays_busy_and_the_worker_recovers_a_missing_part(ready, cycle, monkeypatch):
    calls = []

    def pressure(mb, *, optional=False):
        calls.append(optional)
        return nullcontext(optional)

    monkeypatch.setattr(turns, "allocation", pressure)
    assert auto.serve(server, NBA) == (503, auto._BUSY)
    assert auto.serve(server, NBA) == (503, auto._BUSY)
    assert calls == [False] and not auto._PARTS and not auto._STORE
    start = ready.now
    ready.now = start + auto.MAX_DEFER_S - .01
    cycle()
    assert not ready.scans and not auto._PARTS
    ready.now = start + auto.MAX_DEFER_S
    cycle()
    status, body = auto.serve(server, NBA)
    assert status == 200 and slips(json.loads(body))
    assert calls == [False, True] and ready.scans == ["background"]


def test_a_member_retry_needs_only_the_normal_failure_backoff(ready, cycle, monkeypatch):
    calls = []

    def pressure(mb, *, optional=False):
        calls.append(optional)
        return nullcontext(len(calls) > 1)

    monkeypatch.setattr(turns, "allocation", pressure)
    monkeypatch.setattr(auto, "start", cycle)
    start = ready.now
    assert auto.serve(server, NBA) == (503, auto._BUSY)
    ready.now = start + server.FAIL_KEEP - .01
    assert auto.serve(server, NBA) == (503, auto._BUSY)
    assert calls == [False] and not ready.scans
    ready.now = start + server.FAIL_KEEP
    status, body = auto.serve(server, NBA)
    assert status == 200 and slips(json.loads(body))
    assert calls == [False, False] and ready.scans == ["member"]


def test_existing_part_still_refreshes_on_time_and_cannot_outlive_a_withdrawal(ready, cycle, monkeypatch):
    monkeypatch.setattr(turns, "allocation", lambda *a, **kw: nullcontext(True))
    assert auto.serve(server, NBA)[0] == 200
    old = auto._PARTS[KEY]
    ready.now = old["next"]
    assert auto.serve(server, NBA)[0] == 200
    cycle()
    assert ready.scans == ["member", "background"] and auto._PARTS[KEY] is not old
    sports._SNAP["nba"] = {"body": b"changed"}
    monkeypatch.setattr(turns, "allocation", lambda *a, **kw: nullcontext(False))
    assert auto.serve(server, NBA) == (503, auto._BUSY)
    assert ready.scans == ["member", "background"]
