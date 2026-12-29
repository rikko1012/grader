"""The single page worker has a sport between removing it from the queue and releasing the result."""
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import board_first as first


@pytest.fixture
def cut(monkeypatch):
    monkeypatch.setenv("SCOUT_PREVIEW_JOIN_1229", "1")
    state = SimpleNamespace(now=100., calls=[], turns=0, scans=0)
    for name in ("_WORKER", "_KEPT", "_SEEN", "_PENDING", "_FAILED", "_FETCHING", "_CUTTING"):
        if hasattr(first, name):
            monkeypatch.setattr(first, name, [object()] if name == "_WORKER" else {})
    monkeypatch.setattr(first, "STATS", {**first.STATS, "last_ms": {}, "why": {}})
    monkeypatch.setattr(first, "time", SimpleNamespace(time=lambda: state.now, monotonic=lambda: state.now, perf_counter=lambda: state.now))

    def thread(*, target, args, **kw):
        return SimpleNamespace(start=lambda: target(*args))

    monkeypatch.setattr(first, "threading", SimpleNamespace(Thread=thread))
    state.ask = lambda *sports: first.ask(None, sports, lambda srv, s: state.calls.append(s))

    @contextmanager
    def turn(seconds):
        state.turns += 1
        if hasattr(state, "inside"):
            state.inside()
        yield True

    def scan(*a, **kw):
        state.scans += 1
        if hasattr(state, "scan"):
            state.scan()
        raise first.NoPack("test scan")

    monkeypatch.setattr(first.background_turn, "turn", turn)
    monkeypatch.setattr(first, "make", scan)
    state.add = lambda end: first._PENDING.update(nhl=(None, b"{}", {"at": 99.}, (), set(), end))
    return state


def test_no_second_preview_read_while_queued_waiting_or_scanning(cut):
    cut.add(150.)
    cut.ask("nhl")
    cut.inside = lambda: cut.ask("nhl", "cbb")
    cut.scan = lambda: cut.ask("nhl")
    first._work()
    assert cut.calls == ["cbb"] and cut.scans == 1
    assert cut.ask("nhl") and cut.calls == ["cbb", "nhl"]


@pytest.mark.parametrize("end,turns", [(99., 0), (100., 0), (101., 1)])
def test_expired_queued_preview_skips_dead_work_and_can_be_requested_again(cut, end, turns):
    cut.add(end)
    cut.inside = lambda: setattr(cut, "now", 101.)
    first._work()
    assert cut.turns == turns and cut.scans == 0
    assert first.STATS["why"]["nhl"] == "its board has ended"
    assert cut.ask("nhl") and cut.calls == ["nhl"]


@pytest.mark.parametrize("limit", [1., 12.])
def test_active_marker_is_bounded_by_both_clocks_even_in_a_stalled_worker(cut, limit):
    cut.add(cut.now + limit)

    def inside():
        cut.now += min(first.FAIL_S, limit) - .01
        cut.ask("nhl")
        cut.now = 100 + min(first.FAIL_S, limit)
        cut.ask("nhl")

    cut.inside = inside
    first._work()
    assert cut.calls == ["nhl"]
    assert first._FAILED["nhl"] == cut.now + first.FAIL_S
    assert not cut.ask("nhl")


def test_exception_clears_only_the_copy_marker(cut):
    cut.add(150.)

    def broken():
        raise RuntimeError("test failed copy")

    cut.inside = broken
    first._work()
    assert first.STATS["why"]["nhl"].startswith("RuntimeError")
    assert cut.ask("nhl")


def test_original_behavior_with_switch_off(cut, monkeypatch):
    monkeypatch.setenv("SCOUT_PREVIEW_JOIN_1229", "0")
    cut.add(110.)
    cut.inside = lambda: cut.ask("nhl")
    first._work()
    assert cut.calls == ["nhl"] and cut.scans == 1


@pytest.mark.parametrize("reset", [False, True])
def test_newer_note_still_publishes_and_reset_does_not_reinstall_older_bytes(cut, monkeypatch, reset):
    compressed = []
    srv = SimpleNamespace(compress_br=lambda raw, mime: compressed.append(raw) or ("hash", raw))
    monkeypatch.setattr(first, "_life", lambda srv: 80)
    monkeypatch.setattr(first, "_extras", lambda *args: ({}, 150.))
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "1")

    def make(srv, sport, body, snap, until, now):
        if body == b"old":
            if reset:
                first.reset()
            assert first.note(srv, "nhl", b"new", {"at": 99., "gen": 2}, ((), set()), 140.)
        elif reset:
            assert "nhl" not in first._KEPT
        return b'{"records":[],"first":', {"name": body.decode()}, [], until, len(body)

    monkeypatch.setattr(first, "make", make)
    assert first.note(srv, "nhl", b"old", {"at": 99., "gen": 1}, ((), set()), 130.)
    first._work()
    assert first._KEPT["nhl"]["block"] == {"name": "new"}
    assert first._KEPT["nhl"]["until"] == 140.
    assert not first._PENDING and not first._CUTTING and first.STATS["errors"] == 0


def test_replaced_marker_with_equal_deadlines_survives_earlier_completion(cut):
    cut.add(120.)
    newer = tuple([120., 100. + first.FAIL_S])
    cut.inside = lambda: first._CUTTING.update(nhl=newer)
    first._work()
    assert first._CUTTING["nhl"] is newer and not cut.ask("nhl")
