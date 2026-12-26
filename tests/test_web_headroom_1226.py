"""No traffic or saved history needed. Reproduce simultaneous misses and the timed out card refresh."""
import gc
import threading
import time
import weakref
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import background_turn as bt
import card_books
import membudget
import server
import spent


@pytest.fixture(autouse=True)
def limits(monkeypatch):
    monkeypatch.setattr(server, "_RESULTS", {})
    monkeypatch.setattr(server, "_RES_BYTES", [0., 0.])
    monkeypatch.setattr(server, "_INFLIGHT", {})
    monkeypatch.setattr(bt, "COLD_WAIT_S", .6)
    monkeypatch.setattr(bt, "RECHECK_S", .01)
    monkeypatch.delenv("SCOUT_ONE_HEAVY", raising=False)
    monkeypatch.delenv("SCOUT_WEB_HEADROOM", raising=False)
    monkeypatch.delenv("SCOUT_ANON_ADMISSION", raising=False)
    memory = {"container_limit_mb": 4295, "container_mb": 4290, "container_anon_mb": 1650,
              "container_detail_mb": {"inactive_file": 2560, "shmem": 8}}
    monkeypatch.setattr(membudget, "process_memory", lambda: memory)
    return memory


def test_all_sports_cold_burst_has_a_ceiling_without_losing_answers(limits):
    barrier = threading.Barrier(21)
    lock = threading.Lock()
    active, peak, made = 0, 0, []

    def build(i):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
            made.append(i)
        time.sleep(.018)
        with lock:
            active -= 1
        return 200, str(i).encode()

    def ask(i):
        barrier.wait(timeout=10)
        return server.shared(("ws_market_edge", "nba", i % 7), lambda: build(i % 7), ttl=60)
    with ThreadPoolExecutor(max_workers=21) as pool:
        assert list(pool.map(ask, range(21))) == [(200, str(i % 7).encode()) for i in range(21)]
    assert sorted(made) == list(range(7))
    assert 1 < peak <= bt.MAX_LEADERS
    assert not server._INFLIGHT and not membudget._OPTIONAL_RESERVED


def test_guarded_refresh_keeps_valid_bytes_then_retries_normally(limits, monkeypatch):
    key = ("ws_sports", "nba", "age")
    monkeypatch.setattr(server, "FAIL_KEEP", .01)
    assert server.shared(key, lambda: (200, b"real"), ttl=20, stale=60) == (200, b"real")
    old = server._RESULTS[key]
    server._RESULTS[key] = (old[0] - 25, *old[1:])
    limits["container_anon_mb"] = 3900
    built = []

    def read():
        built.append(1)
        return 200, b"new"
    assert server.shared(key, read, ttl=20, stale=60) == (200, b"real")
    stop = time.monotonic() + 4
    while key in server._INFLIGHT and time.monotonic() < stop:
        time.sleep(.01)
    assert key not in server._INFLIGHT and not built
    assert server._RESULTS[key][2:4] == old[2:4]  # no fake extension of the last good copy
    assert server.shared(("health",), lambda: (200, b"alive")) == (200, b"alive")
    limits["container_anon_mb"] = 2000
    time.sleep(.03)
    assert server.shared(key, read, ttl=20, stale=60)[0] == 200
    while key in server._INFLIGHT and time.monotonic() < stop:
        time.sleep(.01)
    assert built == [1] and server.shared(key, read, ttl=20, stale=60) == (200, b"new")


def test_never_treats_a_deferred_build_as_an_empty_feed(limits, monkeypatch):
    limits["container_anon_mb"] = 3980
    monkeypatch.setattr(bt, "COLD_WAIT_S", .01)
    key = ("ws_books", "nba", "demo")
    assert server.shared(key, lambda: pytest.fail("must not start"))[0] == 503
    assert key not in server._RESULTS and key not in server._INFLIGHT
    assert not membudget._OPTIONAL_RESERVED
    monkeypatch.setenv("SCOUT_WEB_HEADROOM", "0")
    assert server.shared(("ws_newsports", "nhl"), lambda: (200, b"test")) == (200, b"test")


def test_nested_price_snapshot_gets_one_reservation_and_releases_on_error():
    def nested():
        assert membudget._OPTIONAL_RESERVED == 440
        raise OSError("provider offline")
    with pytest.raises(OSError):
        server.shared(("ws_card_books", "nfl"), lambda: server.shared(("ws_sports", "nfl"), nested))
    assert not server._INFLIGHT and not membudget._OPTIONAL_RESERVED and not bt.COUNTS["running"]


def test_card_preparation_does_not_wait_behind_an_existing_refresh(monkeypatch):
    monkeypatch.setattr(card_books, "_MAKING", set())
    monkeypatch.setattr(card_books, "_IDX", {})
    monkeypatch.setenv("SCOUT_BOOKS_ON_CARDS", "1")
    monkeypatch.setenv("SCOUT_CARD_LINES_READY", "1")
    busy = threading.Event()
    server._INFLIGHT[("ws_card_books", "nfl")] = busy
    monkeypatch.setattr(card_books.wb, "records", lambda *a: pytest.fail("second copy"))
    assert card_books.prepare(server, "nfl")
    stop = time.monotonic() + 1.5
    while card_books._MAKING and time.monotonic() < stop:
        time.sleep(.01)
    assert not card_books._MAKING
    assert not busy.is_set() and not membudget._OPTIONAL_RESERVED


def test_retirement_timer_cannot_pin_an_entire_replaced_snapshot(monkeypatch):
    class Payload(list):
        pass
    monkeypatch.setattr(spent, "_SEEN", {})
    monkeypatch.delenv("SCOUT_SPENT", raising=False)
    store = {"nba": (Payload([b"rows"]),)}
    ref = weakref.ref(store["nba"][0])
    monkeypatch.setattr(spent, "_refused", lambda *_: [("test", store, "nba", store["nba"])])
    assert spent.sweep(SimpleNamespace(), now=1000) == 0
    store["nba"] = (Payload(),)
    gc.collect()
    assert ref() is None


def test_deferred_warmer_cannot_resurrect_an_expired_result_for_a_waiter(monkeypatch):
    key = ("ws_card_books", "nba")
    # A direct read arrives while a warmer owns a key that expired long ago.
    old = time.time() - 600
    server._RESULTS[key] = (old, 200, b"expired", old + 30)
    began, finish, waiting = threading.Event(), threading.Event(), threading.Event()

    def denied():
        began.set()
        assert finish.wait(4)
        return 503, b"busy"

    with ThreadPoolExecutor(max_workers=2) as pool:
        warm = pool.submit(server.shared_refresh, key, denied, 30, 30)
        assert began.wait(3)
        event = server._INFLIGHT[key]
        original_wait = event.wait
        def witness(timeout):
            waiting.set()
            return original_wait(timeout)
        monkeypatch.setattr(event, "wait", witness)
        direct = pool.submit(server.shared, key, lambda: (200, b"fresh"), 30, 3, 60)
        assert waiting.wait(2)
        finish.set()
        assert not warm.result(timeout=3)
        assert direct.result(timeout=3) == (200, b"fresh")
    assert not server._INFLIGHT


def test_large_child_of_small_parent_requires_extra_headroom(limits):
    limits["container_anon_mb"] = 3450
    with bt.allocation(210) as first:
        assert first and membudget._OPTIONAL_RESERVED == 210
        with bt.allocation(440) as second:
            assert not second and membudget._OPTIONAL_RESERVED == 210
    assert not membudget._OPTIONAL_RESERVED
