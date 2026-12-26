"""Simulate repeated completed deferrals in one second without spawning real threads."""
from contextlib import contextmanager
import threading
from types import SimpleNamespace

import pytest

import background_turn
import card_books
import grade_every


@pytest.fixture
def run(monkeypatch):
    state = SimpleNamespace(now=1_000.0, room=False, starts=[], made=[])
    clock = SimpleNamespace(time=lambda: state.now, monotonic=lambda: state.now)

    class Inline:
        def __init__(self, target, args=(), **kw):
            self.work = lambda: target(*args)

        def start(self):
            state.starts.append(state.now)
            self.work()

    @contextmanager
    def admit(*a, **kw):
        assert kw["optional"]
        yield state.room

    monkeypatch.setattr(background_turn, "allocation", admit)
    for mod in (card_books, grade_every):
        monkeypatch.setattr(mod, "time", clock)
        monkeypatch.setattr(mod, "threading", SimpleNamespace(Thread=Inline, Lock=threading.Lock))
    monkeypatch.setattr(card_books, "_MAKING", set())
    monkeypatch.setattr(card_books, "_IDX", {"nfl": ({"known": True}, state.now - 60)})
    monkeypatch.setattr(card_books, "_PRESSURE_UNTIL", 0.0, raising=False)
    monkeypatch.setattr(card_books, "on", lambda: True)
    monkeypatch.setattr(card_books, "ready_on", lambda: True)
    monkeypatch.setattr(card_books, "index", lambda srv, sport: state.made.append(sport))
    monkeypatch.setattr(grade_every, "enabled", lambda: True)
    monkeypatch.setattr(grade_every, "_wait", lambda: False)
    monkeypatch.setattr(grade_every, "_LOCKS", {})
    monkeypatch.setattr(grade_every, "_BUSY", set())
    monkeypatch.setattr(grade_every, "_OUT", {("nba", None): {
        "body": b"known", "src": b"prior", "at": state.now,
        "zero_unsupported": grade_every._zero_unsupported(),
        "price_guard": grade_every.offer_sizing.enabled()}})
    monkeypatch.setattr(grade_every, "_make", lambda key, body, cut, hold_rev=0: state.made.append(key) or b"current")
    return state


def test_no_new_grader_thread_for_each_reader_after_pressure_denial(run):
    for _ in range(50):
        assert grade_every.board_body("nba", b"fresh") == b"known"
    assert len(run.starts) == 1 and not run.made and not grade_every._BUSY
    run.room = True
    run.now += 2
    grade_every.board_body("nba", b"fresh")
    assert len(run.starts) == 2 and run.made == [("nba", None)]


def test_no_new_card_thread_for_each_reader_after_pressure_denial(run):
    for _ in range(50):
        assert card_books.ready(None, "nfl") == ({"known": True}, 940.0)
    assert len(run.starts) == 1 and not run.made and not card_books._MAKING
    run.room = True
    run.now += 2
    card_books.ready(None, "nfl")
    assert len(run.starts) == 2 and run.made == ["nfl"]


def test_pressure_cannot_extend_a_kept_copy_or_block_an_explicit_build(run):
    card_books.ready(None, "nfl")
    grade_every.board_body("nba", b"fresh")
    assert grade_every.board_body("nba", b"fresh", wait=True) == b"current"
    grade_every._OUT[("nba", None)]["at"] = run.now - grade_every.SERVE_OLD_S - 1
    assert grade_every.board_body("nba", b"fresh") == b"current"
    card_books._IDX["nfl"] = ({}, run.now - card_books.READY_S - 1)
    assert card_books.ready(None, "nfl") == (None, 0.0)
    assert run.made == [("nba", None), ("nba", None), "nfl"]
