"""January 2, 01:42:41 UTC. One page asked a dozen times for the same first answer; each try went behind readers who asked later."""
import threading
import time

import pytest

import background_turn as bt
from tests.test_web_headroom_1226 import limits  # noqa: F401


@pytest.fixture
def line(limits, monkeypatch):
    monkeypatch.setattr(bt, "COLD_WAIT_S", .15)
    monkeypatch.setattr(bt, "_HEAVY", threading.Semaphore(0))
    monkeypatch.setattr(bt, "_PLACES", {})
    yield bt
    assert not bt._CAPACITY and not bt._ARRIVED and not bt._WAITING and not bt._BOARD_WAITING


def ask(kind, seat, wait=None):
    with bt.allocation(10, kind=kind, seat=seat) as ok:
        return ok


def order_after(bt, monkeypatch, readers):
    """Every reader waits; then one slot is handed round. Who got it, in order."""
    monkeypatch.setattr(bt, "COLD_WAIT_S", 10.)
    got, threads = [], []

    def read(kind, seat):
        with bt.allocation(10, kind=kind, seat=seat) as ok:
            assert ok
            got.append(seat)
    for n, (kind, seat) in enumerate(readers, 1):
        threads.append(threading.Thread(target=read, args=(kind, seat)))
        threads[-1].start()
        until = time.monotonic() + 5
        while bt._WAITING < n and time.monotonic() < until:
            time.sleep(.005)
    with bt._COUNTER_LOCK:
        bt._HEAVY.release()
        bt._wake_first()
    for t in threads:
        t.join(10)
    return got


@pytest.mark.parametrize("on", ["1", "0"])
def test_a_retry_goes_before_readers_who_asked_later_but_never_before_a_board(line, monkeypatch, on):
    monkeypatch.setenv("SCOUT_KEEP_PLACE_0102", on)
    assert ask("edge", "first") is False
    got = order_after(line, monkeypatch, [("prices", "later"), ("edge", "later too"), ("edge", "first"), ("boards", "board")])
    assert got == (["board", "first", "later", "later too"] if on == "1" else ["board", "later", "later too", "first"])
    assert not line._PLACES                                   # an answer that was built gives its place back


def test_a_place_keeps_its_first_time_and_ends_without_another_try(line, monkeypatch):
    assert ask("edge", "x") is False
    began = line._PLACES["x"][0]
    assert ask("edge", "x") is False and line._PLACES["x"][0] == began
    line._PLACES["x"] = (began - 60, time.monotonic() - line.PLACE_S)
    with line._COUNTER_LOCK:
        now = time.monotonic()
        assert line._place("x", now) == now


def test_warmers_and_answers_without_a_name_keep_no_place_and_the_list_is_bounded(line, monkeypatch):
    assert ask("edge", None) is False
    with line.allocation(10, kind="edge", optional=True, seat="warm") as ok:
        assert not ok
    assert not line._PLACES
    monkeypatch.setattr(line, "MAX_PLACES", 2)
    for seat in "abc":
        assert ask("edge", seat) is False
    assert sorted(line._PLACES) == ["a", "b"]


def test_the_site_names_each_build(monkeypatch):
    import server
    seen = {}

    class Turn:
        def __init__(self, *a, **kw):
            seen.update(kw)

        def __enter__(self):
            return True

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(server.background_turn, "allocation", Turn)
    key = ("ws_market_edge", "nhl")
    assert server._build_shared(key, lambda: (200, b"{}")) == (200, b"{}") and seen["seat"] == key
