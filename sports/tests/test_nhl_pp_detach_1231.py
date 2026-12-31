"""Real PP price passes, SQLite proofs and cache, with simulated per-seek disk latency."""
from contextlib import closing
import sqlite3

import pytest

from sports.new_sports import nhl_pp_keep as keep, store
from sports.tests.test_nhl_pp_spare_1231 import run
from sports.tests.test_nhl_pp_turns_1230 import board, clock, db  # noqa: F401

FLAG = "SPORTS_NHL_PP_DETACH_1231"


@pytest.fixture
def replay(board, monkeypatch):
    # The measured count pattern, using fixture skaters, not customer data.
    # 276 warm offers (48 periods), then 351 full-game offers for 89 new skaters.
    start = len(board.boxes)
    for i in range(start, 158):
        board.offers.extend(board.skater(i))
    store.append(board.db / "history.db", board.boxes[start:])
    store.append(board.db / "splits" / "history.db", board.facts[start:])
    markets = (("goals", "Goals"), ("assists", "Assists"), ("points", "Points"), ("shots_on_goal", "Shots on Goal"))
    offers = []
    for i in range(158):
        if i < 12:
            offers.extend(board.offers[5*i+1:5*i+5])
        else:
            for j, (stat, label) in enumerate(markets[:{69: 2, 157: 1}.get(i, 4)]):
                offers.append(dict(board.offers[5*i], stat=stat, label=label, offer_id=str(50000 + 10*i + j)))
    board.offers = offers
    board.price = 0
    assert len(board.work(0, offers[:276])) == 276
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}
    one = keep.Source._one

    def trial(enabled=True, step=.0082, rate=.265, fail=None, **opts):
        for path, raw in saved.items():
            path.write_bytes(raw)
        seeks = []

        def slow(source, sql, *args):
            if "MAX(rowid)" in sql and "revision_latest" in sql:
                assert source.con.in_transaction
                seeks.append((board.clock[0], args[0]))
                board.clock[0] += step
                if len(seeks) == fail:
                    raise sqlite3.OperationalError("fixture mark failed")
            return one(source, sql, *args)

        with monkeypatch.context() as m:
            m.setenv(FLAG, str(int(enabled)))
            m.setattr(keep.Source, "_one", slow)
            rows, counts, wall = run(board, m, delay=.03, rate=rate, **opts)
        assert counts["nhl_pp_box_reads"] == 89 and counts["nhl_pp_fact_hits"] == 276
        assert counts["nhl_pp_sent_logs"] == len(rows) == 627 and counts["nhl_pp_1p_sent_logs"] == 48
        return rows, counts["nhl_pp_facts_kept"], wall, seeks

    return trial


def test_costly_index_checks_preserve_all_229_otherwise_cold_histories(board, replay):
    original, kept, wall, old = replay(False)
    assert len(old) == 31 and kept == 398 and wall == pytest.approx(2.9242)
    board.price = 3.0   # the next cold read would use the entire ordinary PP pass
    before = board.work(90)
    assert board.doc["counts"]["nhl_pp_fact_hits"] == 398 and len(before) == 399
    current, kept, wall, seeks = replay()
    assert current == original and kept == len(current) == 627
    assert wall == pytest.approx(3.3998) and len(seeks) == 89 and old == seeks[:31]
    board.price = 3.0
    assert len(board.work(90)) == board.doc["counts"]["nhl_pp_fact_hits"] == 627
    assert not board.read
    assert all(board.shown[k]["research_log"]["games"] == row["research_log"]["games"]
               for k, row in current.items())


@pytest.mark.parametrize("opts", [{"until": None}, {"on": False}, {"until": 3.}, {"rate": 1.}])
def test_no_extension_without_worker_room_or_cpu(replay, opts):
    _, kept, wall, seeks = replay(**opts)
    assert wall == pytest.approx(2.9242) and kept == 398 and len(seeks) == 31


@pytest.mark.parametrize("opts,limit", [
    ({"until": 3.07}, 3.07), ({"seconds": 6.12}, 3.12), ({"rate": .9}, 2.75 / .9),
    ({"step": .0122}, 2.67 + .75),
])
def test_shared_local_and_cpu_clocks_stop_before_the_next_seek_and_reject_the_late_mark(replay, opts, limit):
    _, kept, wall, seeks = replay(**opts)
    assert seeks[-1][0] < limit <= wall < limit + opts.get("step", .0082)
    # The first cold skater has two offers, the others four. The final
    # in-flight seek finishes late, so even its correct mark is discarded.
    assert kept == 276 + 2 + 4 * (len(seeks) - 2)


def test_failed_index_check_and_real_replacement_cannot_certify_a_skater(board, replay):
    _, kept, _, seeks = replay(fail=40)
    assert kept == 623 and len(seeks) == 89
    failed, deleted = seeks[39][1], seeks[47][1]
    path = board.db / "history.db"
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("DELETE FROM observations WHERE player=?", (deleted,))
    board.price = 0
    board.work(90)
    assert board.doc["counts"]["nhl_pp_fact_hits"] == 619
    assert set(board.read) == {failed, deleted}
