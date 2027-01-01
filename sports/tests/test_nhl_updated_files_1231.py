"""Independent skater proofs when one or both history files receive new commits."""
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

SWITCH = "SPORTS_NHL_PP_FILE_MARKS_1231"


@pytest.fixture
def slate(board, monkeypatch, clock):
    paths = [board.db / "history.db", board.db / "splits" / "history.db"]
    start = len(board.boxes)
    for i in range(start, 128):
        board.offers.extend(board.skater(i))
    store.append(paths[0], board.boxes[start:])
    store.append(paths[1], board.facts[start:])
    board.price = 0
    assert len(board.work(0)) == board.doc["counts"]["nhl_pp_facts_kept"] == 640
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}

    def trial(*, enabled=True, lag=0., fault=None, worker=True, cold=.17, per_player=False, until=12.):
        for path, raw in saved.items():
            path.write_bytes(raw)
        calls = [[], []]

        def check(index):
            def one(con, sql, args):
                assert con.in_transaction
                calls[index].append(tuple(args))
                clock[0] += lag * (len(args) if per_player else 1)
                if len(args) > 1 and fault == index:
                    raise sqlite3.OperationalError("fixture interrupted")
                if len(args) > 1 and fault == "late":
                    clock[0] = 1.5
            return one

        with monkeypatch.context() as m:
            m.setenv(SWITCH, str(int(enabled)))
            for i, path in enumerate(paths):
                observe(m, path, check(i))
            result, counts, wall = run(board, m, delay=cold, until=until if worker else None)
            return result, counts, wall, calls

    return paths, trial


@pytest.mark.parametrize("both", (False, True))
def test_fresh_commits_reprove_the_same_skater_pages(slate, both, board):
    paths, trial = slate
    reference, _, _, original = trial()
    assert not any(original)
    for path in paths[:1 + both]:
        store.coverage(path, "2025020412", NOW.isoformat(), 40)
    lag = .035 / (1 + both)
    _, short, _, _ = trial(enabled=False, lag=lag)
    assert short["nhl_pp_sent_logs"] < 640 and short["nhl_pp_facts_carried"]
    current, counts, wall, calls = trial(lag=lag)
    assert current == reference and not board.read and wall < 1.5
    assert counts["nhl_pp_fact_hits"] == counts["nhl_pp_facts_kept"] == 640
    assert counts["nhl_pp_facts_waiting"] == counts["nhl_pp_facts_carried"] == 0
    individual = trial(worker=False)[3]
    for i in range(1 + both):
        assert [len(g) for g in calls[i]] == [8] + [16] * 7 + [8]
        assert sorted(p for g in calls[i] for p in g) == sorted(g[0] for g in individual[i])
        assert all(len(g) == 1 for g in individual[i])
    if not both:
        assert not calls[1]
    _, pages, _, _ = trial(lag=lag, per_player=True)
    assert pages["nhl_pp_fact_hits"] >= short["nhl_pp_fact_hits"]
    assert pages["nhl_pp_sent_logs"] >= short["nhl_pp_sent_logs"]


@pytest.mark.parametrize("which", (0, 1))
def test_interrupted_or_missing_index_proofs_revert_to_the_same_individual_checks(slate, which):
    paths, trial = slate
    for path in paths:
        store.coverage(path, "2025020412", NOW.isoformat(), 40)
    expected, _, _, singles = trial(enabled=False)
    actual, _, _, groups = trial(fault=which)
    assert actual == expected
    assert len(groups[which][0]) == 8 and groups[which][1:] == singles[which]
    _, counts, _, late = trial(fault="late", cold=3.)
    assert sum(len(group) > 1 for side in late for group in side) == 1
    assert counts["nhl_pp_fact_hits"] == 0
    with closing(sqlite3.connect(paths[which])) as con, con:
        con.execute("DELETE FROM observations WHERE player='nhl:nhl:4021'")
    expected, reference, _, _ = trial(enabled=False, cold=0)
    actual, current, _, _ = trial(cold=0)
    assert actual == expected
    assert current["nhl_pp_fact_hits"] == reference["nhl_pp_fact_hits"] < 640
    assert current["nhl_pp_1p_fact_hits"] == reference["nhl_pp_1p_fact_hits"] < 512


@pytest.mark.parametrize("both", (False, True))
def test_slow_first_group_preserves_individual_deadline_coverage(slate, both):
    paths, trial = slate
    for path in paths[:1 + both]:
        store.coverage(path, "2025020412", NOW.isoformat(), 40)
    options = dict(lag=.094 / (1 + both), cold=3., per_player=True)
    baseline, old, _, _ = trial(enabled=False, **options)
    current, counts, _, calls = trial(**options)
    assert len(calls[0][0]) == 8
    assert counts["nhl_pp_fact_hits"] == old["nhl_pp_fact_hits"] == 80
    assert current == baseline


@pytest.mark.parametrize("both", (False, True))
def test_no_spare_time_can_only_change_how_required_reads_are_grouped(slate, both):
    paths, trial = slate
    expected, _, _, _ = trial()
    for path in paths[:1 + both]:
        store.coverage(path, "2025020412", NOW.isoformat(), 40)
    options = dict(lag=.035 / (1 + both), until=-.5)
    _, old, _, _ = trial(enabled=False, **options)
    result, counts, wall, calls = trial(**options)
    assert old["nhl_pp_sent_logs"] < 640 and old["nhl_pp_facts_waiting"]
    assert result == expected and counts["nhl_pp_fact_hits"] == 640
    assert wall < 1.5 and not counts.get("nhl_pp_spare_rows")
    assert not any(key.startswith("_nhl_") for key in counts)
    assert [len(c) for c in calls[0]] == [8] + [16] * 7 + [8]
