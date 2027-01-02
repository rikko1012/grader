"""All-sports previews should progress while one sport awaits its publication."""
import contextvars
from threading import BoundedSemaphore, Event, Lock, Thread
from types import SimpleNamespace
from contextlib import nullcontext
import time

import pytest

import board_first as bf
import membudget


@pytest.fixture
def batch(monkeypatch):
    for key in ("_KEPT", "_PENDING", "_FETCHING", "_SEEN", "_FAILED", "_CUTTING"):
        monkeypatch.setattr(bf, key, {})
    monkeypatch.setattr(bf, "_EXTRA_READ", BoundedSemaphore(1))
    monkeypatch.setattr(bf, "_WORKER", [True])
    monkeypatch.setattr(bf, "STATS", {**bf.STATS, "last_ms": {}, "why": {}})
    monkeypatch.setattr(membudget, "optional_room", lambda: True)
    monkeypatch.setenv("SCOUT_PREVIEW_PARALLEL_0102", "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "1")
    monkeypatch.setattr(bf.background_turn, "pressure_on", lambda: True)
    monkeypatch.setattr(bf.background_turn, "turn", lambda *a: nullcontext(True))
    monkeypatch.setattr(bf, "_life", lambda srv: 80)
    yield
    deadline = time.monotonic() + 3
    while bf._FETCHING and time.monotonic() < deadline:
        time.sleep(.01)
    assert not bf._FETCHING
    assert bf._EXTRA_READ.acquire(timeout=2)
    bf._EXTRA_READ.release()


def finish():
    stop = time.monotonic() + 3
    while bf._FETCHING and time.monotonic() < stop:
        time.sleep(.005)
    assert not bf._FETCHING


def test_slow_tab_does_not_delay_later_sports_or_duplicate_them(batch):
    names = "nhl nba nfl cs2 cbb cfb soccer tennis lol dota valorant wnba cod mlb".split()
    seen, pushed = [], contextvars.ContextVar("request_test")
    token = pushed.set("logged-in")
    wait, held, others = Event(), Event(), Event()
    guard = Lock()
    def board(srv, sport):
        with guard:
            seen.append((sport, pushed.get(), bf.background_turn.discovering()))
            if len(seen) == len(names):
                others.set()
        if sport == "nhl":
            held.set()
            wait.wait(5)
    try:
        read = bf.discovery(board)
        assert bf.ask(None, names, read)
        assert held.wait(3) and others.wait(3)
        for _ in range(20):
            assert not bf.ask(None, names, read)
        assert wait.is_set() is False
        assert sorted(seen) == sorted((s, "logged-in", True) for s in names)
    finally:
        pushed.reset(token)
        wait.set()
        finish()
    assert set(bf._FAILED) == set(names)


@pytest.mark.parametrize("mode", ["single", "flag", "admitted", "pressure", "thread", "room_error"])
def test_one_reader_drains_every_sport_if_peer_is_unavailable(batch, monkeypatch, mode):
    calls, workers = [], []
    def start(*args, **kwargs):
        workers.append(kwargs["name"])
        if kwargs["name"] == "board-first-peer":
            raise RuntimeError("OS limits")
        return Thread(*args, **kwargs)
    monkeypatch.setattr(bf, "threading", SimpleNamespace(Thread=start))
    def board(srv, sport):
        calls.append(sport)
        if sport == "nba":
            raise ValueError("one bad feed")
    if mode == "flag":
        monkeypatch.setenv("SCOUT_PREVIEW_PARALLEL_0102", "0")
    if mode == "admitted":
        bf._EXTRA_READ.acquire()
    if mode == "pressure":
        monkeypatch.setattr(membudget, "optional_room", lambda: False)
    if mode == "room_error":
        monkeypatch.setattr(membudget, "optional_room", lambda: 1/0)
    try:
        assert bf.ask(None, ["nba", "nba", "soccer", "cs2"], board if mode == "single" else bf.discovery(board))
        finish()
        assert calls == ["nba", "soccer", "cs2"]
        assert ("board-first-peer" in workers) is (mode == "thread")
    finally:
        if mode == "admitted":
            bf._EXTRA_READ.release()


def test_old_batch_cannot_retire_newer_sport(batch):
    old, new = object(), object()
    bf._FETCHING.update(nba=old, nfl=old)
    def changed(srv, sport):
        assert sport == "nba"
        bf._FETCHING.update(nba=new, nfl=new)
    bf._fetch(None, ["nba", "nfl"], changed, old)
    assert bf._FETCHING == {"nba": new, "nfl": new} and not bf._FAILED
    bf._FETCHING.clear()


@pytest.mark.parametrize("mode", ["transient", "invalid", "replaced"])
def test_only_unexpected_failures_reopen_unchanged_body(batch, monkeypatch, mode):
    snap = {"at": time.time(), "gen": 1}
    def note(body):
        return bf.note(None, "nhl", body, snap, ((), set()))
    def make(sport, srv, body, *args, **kwargs):
        if body != b"test":
            return
        if mode == "invalid":
            raise bf.NoPack("ineligible")
        if mode == "replaced":
            assert note(b"other")
        raise RuntimeError("interrupted")
    monkeypatch.setattr(bf, "_one", make)
    assert note(b"test")
    bf._work()
    assert not bf._PENDING and not bf._CUTTING
    bf._WORKER[0] = True
    assert note(b"other" if mode == "replaced" else b"test") is (mode == "transient")
