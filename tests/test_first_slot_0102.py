"""A queued first board can take a released slot while its reader is still waiting."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import background_turn as bt
import board_handoff as bh
import league_ready as lr
import membudget
import server
from tests.test_web_headroom_1226 import limits  # noqa: F401


@pytest.fixture
def blocked(limits, monkeypatch):
    monkeypatch.setenv("SCOUT_FIRST_BOARD_ROOM_0102", "1")
    monkeypatch.setattr(bt, "COLD_WAIT_S", .055)
    monkeypatch.setattr(bh, "FIRST_WAIT_S", .8)
    monkeypatch.setattr(bt, "_HEAVY", threading.BoundedSemaphore(3))
    monkeypatch.setattr(bt, "_PLACES", {})
    monkeypatch.setattr(lr, "_RUNS", {})
    monkeypatch.setattr(lr, "_READY", {})
    monkeypatch.setattr(lr, "_FAILED", {})
    monkeypatch.setattr(lr, "LIVE", ())
    monkeypatch.setattr(bh, "on", lambda: True)
    monkeypatch.setattr(bh, "first", lambda *_: None)
    import boot_boards
    monkeypatch.setattr(boot_boards, "first_league", lambda *_: None)
    for _ in range(3):
        assert bt._HEAVY.acquire(False)
    yield limits
    assert not bt._WAITING and not bt._BOARD_WAITING
    assert not lr._RUNS
    assert not membudget._OPTIONAL_RESERVED


@pytest.mark.parametrize("mode", ["regular", "different", "off", "first"])
def test_wait_only_for_the_exact_primary_in_a_first_board_worker(blocked, monkeypatch, mode):
    if mode == "off":
        monkeypatch.setenv("SCOUT_FIRST_BOARD_ROOM_0102", "0")
    started, result = threading.Event(), []
    def read(srv, sport, make):
        key = bh.primary_key("nhl" if mode == "different" else sport)
        started.set()
        result.append(server.shared(key, lambda: (200, b"current"), ttl=20))
        return None
    monkeypatch.setattr(lr, "_make", read)
    with ThreadPoolExecutor(max_workers=1) as pool:
        if mode == "regular":
            f = pool.submit(read, server, "cbb", None)
        else:
            f = pool.submit(lr._first, server, "cbb", None, time.time())
        assert started.wait(1)
        time.sleep(.16)
        # Still waiting without using ANY additional slot or reserving memory.
        assert not bt._HEAVY.acquire(False) and not membudget._OPTIONAL_RESERVED
        bt._HEAVY.release()
        f.result(1.2)
    assert result == ([(200, b"current")] if mode == "first" else [server._ADMISSION_BUSY])


def test_board_capacity_grace_does_not_wait_out_memory_pressure(blocked, monkeypatch):
    blocked["container_anon_mb"] = 4220
    bt._HEAVY.release()
    p = bh.primary_key("cbb")
    observed = []
    def make(srv, sport, ignored):
        start = time.monotonic()
        value = srv.shared(p, lambda: pytest.fail("no headroom"), ttl=20)
        observed.append((value,time.monotonic()-start))
    monkeypatch.setattr(lr, "_make", make)
    lr._first(server, "cbb", None, time.time())
    assert observed[0][0] == server._ADMISSION_BUSY and observed[0][1] < .35
