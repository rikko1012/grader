"""An optional admission miss must not poison the first actual cold request."""
import threading
import time

import pytest

import server
import background_turn as bt
import membudget


@pytest.fixture
def page(monkeypatch):
    for name in ("_INFLIGHT", "_RESULTS"):
        monkeypatch.setattr(server, name, {})
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    monkeypatch.setenv("SCOUT_ONE_HEAVY", "1")
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "1")
    monkeypatch.setenv("SCOUT_ANON_ADMISSION", "1")
    mem = {"container_limit_mb": 4295, "container_mb": 4200, "container_anon_mb": 4075}
    monkeypatch.setattr(membudget, "process_memory", lambda: mem)
    monkeypatch.setattr(bt, "COLD_WAIT_S", .01)
    key = ("ws_market_edge", "nba")
    now = time.time()
    server._RESULTS[key] = (now - 30, 200, b"old", now + 3)
    return key, mem


def expire(key):
    now = time.time()
    server._RESULTS[key] = (now - 100, 200, b"old", now - 1)


def test_declined_background_refresh_retains_throttle_but_does_not_deny_cold_request(page):
    key, mem = page
    called = []

    def build():
        called.append(True)
        return 200, b"current"

    assert server.shared(key, build, ttl=20, stale=60) == (200, b"old")
    until = time.monotonic() + 2
    while key in server._INFLIGHT and time.monotonic() < until:
        time.sleep(.005)
    assert not called and key not in server._INFLIGHT
    mem["container_anon_mb"] = 1600
    for _ in range(20):
        assert server.shared(key, build, ttl=20, stale=60) == (200, b"old")
    assert not called
    expire(key)
    assert server.shared(key, build, ttl=20, stale=60) == (200, b"current")
    assert len(called) == 1 and ("!fail", key) not in server._RESULTS


def test_cold_waiter_retries_when_optional_admission_was_refused(page, monkeypatch):
    key, mem = page
    ev = server._INFLIGHT[key] = threading.Event()
    expire(key)

    def join(timeout):
        server._lead(key, lambda: pytest.fail("optional started"), 20, ev, 60, optional=True)
        mem["container_anon_mb"] = 1600
        return True

    monkeypatch.setattr(ev, "wait", join)
    assert server.shared(key, lambda: (200, b"fresh"), ttl=20, stale=60) == (200, b"fresh")
    assert not server._INFLIGHT


@pytest.mark.parametrize("direct", [True, False])
def test_real_failure_and_cold_admission_failure_still_coalesce(page, direct):
    key, mem = page
    expire(key)
    if not direct:
        mem["container_anon_mb"] = 1600
    ev = server._INFLIGHT[key] = threading.Event()
    failure = (503, b'{"error":"temporarily_busy"}')
    assert server._lead(key, lambda: pytest.fail("must be refused") if direct else failure, 20, ev, 60,
                        optional=not direct) == failure
    mem["container_anon_mb"] = 1600
    assert server.shared(key, lambda: pytest.fail("failure must throttle"), ttl=20, stale=60) == failure
    assert ev.failed == failure
