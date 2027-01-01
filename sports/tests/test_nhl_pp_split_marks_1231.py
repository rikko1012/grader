"""A changed split-file stamp must reprove the same facts inside the original worker deadline."""
from contextlib import closing
import sqlite3

import pytest

from sports.new_sports import store
from sports.tests.test_nhl_pp_marks_1231 import observe
from sports.tests.test_nhl_pp_spare_1231 import run
from sports.tests.test_nhl_pp_turns_1230 import NOW, board, clock, db  # noqa: F401


@pytest.fixture(autouse=True)
def _three_second_turn(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_LONG_0101", "0")      # these counts are what fits in the turn of before

SWITCH = "SPORTS_NHL_PP_SPLIT_MARKS_1231"


@pytest.fixture
def committed(board, monkeypatch, clock):
    split = board.db / "splits" / "history.db"
    start = len(board.boxes)
    for i in range(start, 128):
        board.offers.extend(board.skater(i))
    store.append(board.db / "history.db", board.boxes[start:])
    store.append(split, board.facts[start:])
    board.price = 0
    assert len(board.work(0)) == board.doc["counts"]["nhl_pp_facts_kept"] == 640
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}

    def trial(*, enabled=True, lag=0., fault=None, worker=True, cold=.17, per_skater=False):
        for path, raw in saved.items():
            path.write_bytes(raw)
        calls = []

        def check(con, sql, args):
            assert con.in_transaction
            calls.append(tuple(args))
            clock[0] += lag * (len(args) if per_skater else 1)
            if len(args) > 1 and fault == "interrupt":
                raise sqlite3.OperationalError("fixture interrupted")
            if len(args) > 1 and fault == "late":
                clock[0] = 1.5

        with monkeypatch.context() as m:
            m.setenv(SWITCH, str(int(enabled)))
            observe(m, split, check)
            rows, counts, wall = run(board, m, delay=cold, until=12. if worker else None)
            return rows, counts, wall, calls

    return split, trial


def test_fully_warm_worker_compares_same_indexes_before_the_same_cutoff(board, committed):
    split, trial = committed
    reference, _, _, original = trial()
    assert not original
    store.coverage(split, "2025020412", NOW.isoformat(), 40)
    _, _, _, previous = trial(enabled=False)
    assert len(previous) == 128 and all(len(args) == 1 for args in previous)
    assert trial(worker=False)[3] == previous
    old, short, _, _ = trial(enabled=False, lag=.04286)
    assert short["nhl_pp_sent_logs"] < 640 and short["nhl_pp_facts_waiting"]
    current, counts, wall, calls = trial(lag=.04286)
    assert [len(args) for args in calls] == [16] * 8
    assert sorted(pid for args in calls for pid in args) == sorted(one[0] for one in previous)
    assert current == reference and not board.read and wall < 1.5
    assert counts["nhl_pp_fact_hits"] == counts["nhl_pp_facts_kept"] == 640
    assert counts["nhl_pp_facts_waiting"] == counts["nhl_pp_facts_carried"] == 0
    # Disk latency per skater may remove the speedup. Keep the same prefix.
    check, pages, _, _ = trial(lag=.04286, per_skater=True)
    assert check == old and pages["nhl_pp_fact_hits"] == short["nhl_pp_fact_hits"]


def test_expired_or_interrupted_group_never_certifies_its_results(committed):
    split, trial = committed
    store.coverage(split, "2025020412", NOW.isoformat(), 40)
    baseline, _, _, singles = trial(enabled=False)
    recovered, _, _, calls = trial(fault="interrupt")
    assert recovered == baseline and len(calls[0]) == 16 and calls[1:] == singles
    _, counts, _, late = trial(fault="late", cold=3.)
    assert sum(len(group) > 1 for group in late) == 1
    assert counts["nhl_pp_fact_hits"] == 128  # only the unchanged full-game store
    assert counts["nhl_pp_1p_fact_hits"] == 0


def test_missing_split_row_cannot_ride_an_unchanged_box_mark(committed):
    split, trial = committed
    with closing(sqlite3.connect(split)) as con, con:
        con.execute("DELETE FROM observations WHERE player='nhl:nhl:4021'")
    old, _, _, _ = trial(enabled=False, cold=0)
    current, counts, _, groups = trial(cold=0)
    assert current == old and counts["nhl_pp_fact_hits"] == 636
    assert counts["nhl_pp_1p_fact_hits"] == 508
    # Only the skater without a row is refused. The others keep their one shared
    # check each, instead of 112 more single checks after his group.
    assert [len(group) for group in groups] == [16] * 8 and "nhl:nhl:4021" in groups[1]
    assert len({pid for group in groups for pid in group}) == 128
