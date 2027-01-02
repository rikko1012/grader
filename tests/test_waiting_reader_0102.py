"""Jan 2, 2027: a reader of a board that is still being made left a ring behind (the error of the wait, kept in a variable of a function
the error itself holds). The collector's minute put the ring aside while he waited, and the board he had asked about stayed in memory
until the next full pass: up to a gigabyte on the live site, with boards refused for want of memory."""
import gc
import weakref
from types import SimpleNamespace

import pytest

import board_handoff as bh
import league_ready as lr


class Board(dict):
    """Stands for the kept answer with its document."""


@pytest.fixture
def no_collector():
    gc.collect()
    gc.disable()
    yield
    gc.enable()


@pytest.mark.parametrize("sport,cut", [("nba", True), ("nhl", True), ("soccer", True)])
@pytest.mark.parametrize("found", [False, True])
def test_a_reader_who_waited_leaves_nothing_behind(no_collector, monkeypatch, sport, cut, found):
    board, during = Board(src=1), []
    ref = weakref.ref(board)
    monkeypatch.setattr(lr, "_READY", {sport: board})
    monkeypatch.setattr(lr.league_cut, "on", lambda s: cut)

    def wait(srv, s, make):
        kept = lr._READY.get(s)
        assert kept is not None
        try:
            raise bh.NotYet()
        except bh.NotYet:
            raise bh.NotYet("board replaced") from None

    def instead(srv, s, make, before, pending, t0):
        during.append((pending.args, pending.__traceback__, pending.__context__))
        return {"other": 1} if found else None
    monkeypatch.setattr(lr, "_answer", wait)
    monkeypatch.setattr(lr, "_instead", instead)
    del board
    if found:
        assert lr.answer(None, sport, None) == {"other": 1}
    else:
        try:
            lr.answer(None, sport, None)
        except bh.NotYet as e:
            assert e.args == ("board replaced",)
        else:
            pytest.fail("the page is not told to ask again")
    assert during == [(("board replaced",), None, None)]          # nor does he hold the steps of the first try while he waits
    lr._READY.clear()
    assert ref() is None


def test_a_team_odds_question_leaves_nothing_behind(no_collector, monkeypatch):
    import team_odds
    import team_turn
    monkeypatch.setattr(team_turn, "on", lambda: True)
    monkeypatch.setattr(team_turn, "own_reader", lambda *a: True)
    jobs = []
    monkeypatch.setattr(team_turn, "Job", lambda *a: jobs.append(a[4]()) or "job")
    monkeypatch.setattr(team_odds, "_local_games", lambda srv, sport: ("local", sport))

    def shared(key, compute, **kw):
        assert compute.small_turn() == "job" and jobs == [("local", "nba")]
        made.append(weakref.ref(compute))
        return 200, b"{}"
    made = []
    assert team_odds.shared(SimpleNamespace(shared=shared), "nba", lambda: None, team_odds.index_record) == (200, b"{}")
    assert made[0]() is None


def test_a_card_whose_read_failed_keeps_no_error(no_collector, monkeypatch, capsys):
    import card_ready
    monkeypatch.setattr(card_ready, "_read_and_keep", lambda srv, key, read, renewal=False: read())
    board = Board()
    ref = weakref.ref(board)

    def read(held=board):
        raise ValueError("no")
    f = card_ready._fly(None, ("nba", "prizepicks", "x-1"), read)
    assert f.done.wait(10) and f.failed is True and f.got is None
    del read, board
    for _ in range(100):
        if ref() is None:
            break
        __import__("time").sleep(.02)
    assert ref() is None
