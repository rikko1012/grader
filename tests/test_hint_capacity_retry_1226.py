"""Briefly re-check a first tab when real shared builders finish. No network or background jobs."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import background_turn as bt
import board_handoff as handoff
import membudget
import server
import workspace_api as api
import workspace_listings as listings
import workspace_newsports as adapter
from tests.test_discovery_capacity_1226 import pool  # noqa: F401


KEY = ("ws_newsports", "nhl")
BUSY = (503, {"error": "temporarily_busy"}, {"Retry-After": "5"})
OPEN = (200, {"sport": "nhl", "books": ["prizepicks"]}, None)
UNAVAILABLE = (503, {"error": "board_unavailable"}, None)
WARMING = (202, {"sport": "nhl", "warming": True}, {"Retry-After": "5"})


def read():
    handler = SimpleNamespace(send=lambda status, doc, headers=None: (status, doc, headers))
    return api.get_sport_lines(handler, server, {"sport": "nhl"}, None, False, None)


@pytest.fixture
def tab(pool, monkeypatch):
    monkeypatch.setattr(api, "_sport_q", lambda *a: "nhl")
    monkeypatch.setattr(adapter, "_SNAP", {})
    monkeypatch.setattr(adapter, "enabled", lambda: {"nhl"})
    monkeypatch.setattr(handoff, "queued_primary", lambda *a: False)
    monkeypatch.setattr(listings, "view", lambda *a: pytest.fail("unexpected second lookup"))
    monkeypatch.setattr(bt, "_OPTIONAL", threading.BoundedSemaphore(2))
    monkeypatch.setattr(bt, "HINT_WAIT_S", .2, raising=False)
    calls = []

    def build(srv, sport):
        calls.append((sport, bt.discovering(), bt.COUNTS["running"]))
        row = {"state": {"kind": "fresh"}, "event": {"start_utc": "2099-01-01T00:00:00Z"}}
        adapter._SNAP[sport] = {"body": b"answer", "built_at": time.time(),
                                "index": {("prizepicks", "one"): {"rec": row}}}
        return 200, b"answer"

    monkeypatch.setattr(adapter, "_build", build)
    return calls, pool


@contextmanager
def leaders(n=2):
    started = threading.Barrier(n + 1)
    stop = [threading.Event() for _ in range(n)]

    def run(i):
        with bt.allocation(210, kind="boards") as admitted:
            assert admitted
            started.wait(2)
            assert stop[i].wait(4)

    with ThreadPoolExecutor(max_workers=n) as workers:
        jobs = [workers.submit(run, i) for i in range(n)]
        try:
            started.wait(2)

            def finish(i):
                stop[i].set()
                jobs[i].result(2)
            yield finish
        finally:
            for signal in stop:
                signal.set()
            for job in jobs:
                job.result(2)


def on_decline(monkeypatch, action):
    original = server._lead
    misses = []

    def lead(key, *args, **kwargs):
        result = original(key, *args, **kwargs)
        if key == KEY and result is server._ADMISSION_BUSY and kwargs.get("optional"):
            misses.append(key)
            if len(misses) == 1:
                assert key not in server._INFLIGHT
                assert not bt._WAITING and not bt._BOARD_WAITING
                action()
        return result

    monkeypatch.setattr(server, "_lead", lead)
    return misses


def test_real_capacity_returned_reuses_one_optional_turn(tab, monkeypatch):
    calls, _ = tab
    with leaders() as finish:
        misses = on_decline(monkeypatch, lambda: finish(0))
        assert read() == OPEN
        assert read() == OPEN
        assert misses == [KEY] and calls == [("nhl", True, 2)]
        assert ("!fail", KEY) not in server._RESULTS
        assert not bt._WAITING and bt.COUNTS["high"] <= 3


def test_completed_member_read_while_declined_is_authoritative(tab, monkeypatch):
    calls, _ = tab
    with leaders(), ThreadPoolExecutor(max_workers=1) as workers:
        def tap():
            assert workers.submit(adapter.snapshot, server, "nhl").result(1)["body"] == b"answer"
        on_decline(monkeypatch, tap)
        assert read() == OPEN
        assert calls == [("nhl", False, 3)]


def test_stalled_or_partly_relieved_pressure_is_a_real_busy(tab, monkeypatch):
    calls, _ = tab
    with leaders(3) as finish:
        misses = on_decline(monkeypatch, lambda: finish(0))
        assert read() == BUSY and read() == BUSY
        assert misses == [KEY] and not calls
        assert adapter.snapshot(server, "nhl")["body"] == b"answer"
        assert calls == [("nhl", False, 3)]


def test_reservation_rechecked_if_pressure_turns_into_memory_refusal(tab, monkeypatch):
    calls, mem = tab
    with leaders() as finish:
        def pressure():
            mem["container_anon_mb"] = 4200
            finish(0)
        misses = on_decline(monkeypatch, pressure)
        assert read() == BUSY
        assert not calls and misses == [KEY, KEY]
        assert bt.report()["by_class"]["optional"]["boards"]["deferred_memory"] == 1
    assert not membudget._OPTIONAL_RESERVED


def test_real_upstream_error_is_not_a_warmup_or_another_attempt(tab, monkeypatch):
    calls, _ = tab
    monkeypatch.setattr(adapter, "_build", lambda *a: calls.append(1) or (503, b"upstream"))
    with leaders() as finish:
        on_decline(monkeypatch, lambda: finish(0))
        assert read() == UNAVAILABLE and read() == UNAVAILABLE
        assert calls == [1]


@pytest.mark.parametrize("reason", ["memory", "cooldown", "wrong_key", "snapshot", "waiting"])
def test_no_retry_outside_one_cold_primary_after_capacity_only(tab, monkeypatch, reason):
    calls, mem = tab
    if reason == "memory":
        mem["container_anon_mb"] = 4200
        assert read() == BUSY
    else:
        with leaders() as finish:
            def change():
                if reason == "cooldown":
                    server._RESULTS["!fail", KEY] = (time.time(), server._REFRESH_SKIPPED, None, time.time()+2)
                if reason == "wrong_key":
                    monkeypatch.setattr(handoff, "primary_key", lambda *a: ("ws_newsports", "cod"))
                if reason == "snapshot":
                    adapter._SNAP["nhl"] = {"body": b"old", "built_at": 0, "index": {}}
                if reason == "waiting":
                    monkeypatch.setattr(bt, "_WAITING", 1)
                finish(0)

            on_decline(monkeypatch, change)
            try:
                assert read() == BUSY
            finally:
                if reason == "waiting":
                    monkeypatch.setattr(bt, "_WAITING", 0)
    assert not calls


def during_wait(monkeypatch):
    parked = threading.Event()
    room = getattr(bt, "_HINT_ROOM", None)
    if room:
        wait = room.wait

        def observe(timeout=None):
            parked.set()
            return wait(timeout)
        monkeypatch.setattr(room, "wait", observe)
    return parked


def test_actual_two_leaders_a_second_hint_and_a_foreground_tap(tab, monkeypatch):
    calls, _ = tab
    parked = during_wait(monkeypatch)
    with leaders() as finish, ThreadPoolExecutor(max_workers=1) as worker:
        first = worker.submit(read)
        assert parked.wait(.5)
        assert not server._INFLIGHT and not bt._WAITING and not bt._BOARD_WAITING
        assert read() == BUSY  # a second tab never owns a second deferred attempt
        assert server.shared(("ws_newsports", "cfb"), lambda: (200, b"tap")) == (200, b"tap")
        finish(0)
        assert first.result(1) == OPEN
        assert calls == [("nhl", True, 2)]
        assert bt.COUNTS["high"] == 3


def test_same_sport_tap_during_wait_owns_a_real_leader(tab, monkeypatch):
    calls, _ = tab
    parked, running, release = during_wait(monkeypatch), threading.Event(), threading.Event()
    original = adapter._build

    def build(*args):
        running.set()
        assert release.wait(2)
        return original(*args)
    monkeypatch.setattr(adapter, "_build", build)
    with leaders(), ThreadPoolExecutor(max_workers=2) as worker:
        first = worker.submit(read)
        assert parked.wait(.5)
        tap = worker.submit(adapter.snapshot, server, "nhl")
        try:
            assert running.wait(.5)
            assert first.result(1) == WARMING
            assert KEY in server._INFLIGHT
        finally:
            release.set()
        assert tap.result(1)["body"] == b"answer"
        assert calls == [("nhl", False, 3)]
        assert read() == OPEN


def test_primary_that_started_after_hint_check_is_not_a_long_shared_wait(tab, monkeypatch):
    calls, _ = tab
    seen = []
    token = threading.Event()
    def unexpected_wait(timeout):
        seen.append(timeout)
        raise TimeoutError("the actual foreground work is still running")
    monkeypatch.setattr(token, "wait", unexpected_wait)
    original = adapter.snapshot

    def late(srv, sport):
        server._INFLIGHT[KEY] = token
        return original(srv, sport)
    monkeypatch.setattr(adapter, "snapshot", late)
    try:
        assert read() == WARMING
        assert not seen and not calls
    finally:
        server._INFLIGHT.pop(KEY, None)


def test_foreground_failure_is_not_replaced_by_the_expired_optional_miss(tab, monkeypatch):
    calls, _ = tab
    with leaders(), ThreadPoolExecutor(max_workers=1) as workers:
        def failed():
            assert workers.submit(server.shared, KEY, lambda: (503, b"provider")).result(1)[0] == 503
        on_decline(monkeypatch, failed)
        assert read() == UNAVAILABLE
        assert not calls
