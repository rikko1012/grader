"""One late slow mark must not evict earlier proven first-period games."""
import pytest

from sports.new_sports import nhl_pp_keep as keep
from sports.tests.test_nhl_pp_marks_1231 import observe
from sports.tests.test_nhl_pp_spare_1231 import run
from sports.tests.test_nhl_pp_tight_marks_1231 import seed
from sports.tests.test_nhl_pp_turns_1230 import board, clock, db  # noqa: F401


@pytest.fixture(autouse=True)
def _three_second_turn(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_LONG_0101", "0")      # these counts are what fits in the turn of before


@pytest.mark.parametrize("nth,lag,cold", [
    (20, .080, .0105), (60, .080, .010), (60, .080, .0105),
    (60, .012, .0105), (100, .012, .010), (100, .080, .010),
])
def test_slow_mark_retains_previously_proven_period_games(board, clock, monkeypatch, nth, lag, cold):
    box, _ = seed(board, 305)
    expected = {k: r["research_log"]["games"] for k, r in board.shown.items()}
    assert len(expected) == 1525
    early, due, detached = [], [], []
    detach = keep.Kept.detach

    def finish(reader, **kwargs):
        detached.append(clock[0])
        return detach(reader, **kwargs)

    def delay(con, sql, args):
        assert con.in_transaction
        if clock[0] < 1.5:
            early.extend(args)
            clock[0] += 1.500001 / 170 * len(args)
        else:
            if not detached:
                assert len(args) == 1
                due.extend(args)
            clock[0] += lag if not detached and len(due) == nth else .002

    monkeypatch.setenv("SPORTS_NHL_PP_TIGHT_MARKS_1231", "1")
    monkeypatch.setenv("SPORTS_NHL_PP_DUE_ORDER_1231", "1")
    monkeypatch.setenv("SPORTS_NHL_PP_WORKER_DUE_1231", "1")
    monkeypatch.setattr(keep.Kept, "detach", finish)
    observe(monkeypatch, box, delay)
    rows, counts, _ = run(board, monkeypatch, delay=cold)
    assert len(early) == 170 and len(due) == nth
    proven = set(early + due[:nth])
    assert len(proven) == 170 + nth
    assert counts["nhl_pp_1p_sent_logs"] == 451
    assert counts["nhl_pp_sent_logs"] == 1525
    assert not proven.intersection(board.read)
    assert len(board.read) <= 305 - len(proven)
    assert {k: r["research_log"]["games"] for k, r in rows.items()} == expected
