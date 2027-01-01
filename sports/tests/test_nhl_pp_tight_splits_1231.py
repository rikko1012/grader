"""A 1,704-market worker pass can fit 570 periods but cannot reserve 2 KiB per offer."""
from contextlib import closing
import json
import sqlite3

import pytest

from sports.new_sports import nhl_pp_facts, nhl_pp_keep as keep, store
from sports.tests.test_nhl_pp_marks_1231 import observe
from sports.tests.test_nhl_pp_spare_1231 import run
from sports.tests.test_nhl_pp_tight_marks_1231 import replay
from sports.tests.test_nhl_pp_turns_1230 import NOW, board, clock, db  # noqa: F401


@pytest.fixture(autouse=True)
def _three_second_turn(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_LONG_0101", "0")      # these counts are what fits in the turn of before

SWITCH = "SPORTS_NHL_PP_TIGHT_SPLITS_1231"


@pytest.fixture
def slate(board, request):
    target = getattr(request, "param", 1704)
    start = len(board.boxes)
    for i in range(start, (target + 5) // 5):
        board.offers.extend(board.skater(i))
    split = board.db / "splits" / "history.db"
    store.append(board.db / "history.db", board.boxes[start:])
    store.append(split, board.facts[start:])
    stats = {1: ("assists", "Assists"), 2: ("points", "Points"), 3: ("shots_on_goal", "Shots On Goal")}
    for i, row in enumerate(board.offers):
        player, slot = divmod(i, 5)
        if slot in (1, 2) or slot == 3 and player < 111:
            stat, label = stats[slot]
            row.update(stat=stat, label=label, scope="full_game")
    del board.offers[4]
    del board.offers[target:]
    board.price = 0
    assert len(board.work(0)) == target
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}
    store.coverage(split, "2025020412", NOW.isoformat(), 40)
    return split, saved


@pytest.mark.parametrize("slate", [1708, 1709], indirect=True)
def test_split_guard_stops_at_the_wire_boundary(board, monkeypatch, slate):
    direct = len(board.offers) == 1709
    _, _, counts, _, calls = replay(board, monkeypatch, slate)
    assert max(calls) == (1 if direct else keep.MARK_GROUP)
    assert counts["nhl_pp_sent_logs"] == len(board.offers)


def test_delayed_worker_split_marks_match_timely_single_reads(board, monkeypatch, slate):
    monkeypatch.setenv(SWITCH, "0")
    ref, data, _, _, direct = replay(board, monkeypatch, slate)
    delay = dict(lag=.00685, delay=.63)
    _, _, old, _, slow = replay(board, monkeypatch, slate, **delay)
    assert max(slow) == 1 and old["nhl_pp_facts_waiting"] and old["nhl_pp_1p_sent_logs"] < 570
    monkeypatch.delenv(SWITCH)
    current, raw, metrics, elapsed, groups = replay(board, monkeypatch, slate, **delay)
    assert sum(groups) == len(direct) and max(groups) == keep.MARK_GROUP
    assert raw == data and current == ref
    assert metrics["nhl_pp_sent_logs"] == metrics["nhl_pp_fact_hits"] == 1704
    assert metrics["nhl_pp_1p_sent_logs"] == 570 and not metrics["nhl_pp_facts_waiting"]
    assert not board.read and elapsed < 1.5


def test_guarded_worker_only_and_no_reuse_after_missing_split(board, monkeypatch, slate):
    split, _ = slate
    for options in ({"until": None}, {"seconds": 6.}, {"limited": True}):
        assert max(replay(board, monkeypatch, slate, **options)[-1]) == 1
    with closing(sqlite3.connect(split)) as con, con:
        con.execute("DELETE FROM observations WHERE player='nhl:nhl:4165'")
    monkeypatch.setenv(SWITCH, "0")
    expected, payload, _, _, _ = replay(board, monkeypatch, slate, delay=0)
    monkeypatch.delenv(SWITCH)
    current, result, metrics, _, groups = replay(board, monkeypatch, slate, delay=0)
    assert max(groups) == keep.MARK_GROUP
    assert current == expected and result == payload
    assert metrics["nhl_pp_1p_sent_logs"] == 568 and metrics["nhl_pp_fact_hits"] == 1702


def test_split_cost_per_skater_keeps_the_scalar_prefix(board, monkeypatch, slate):
    options = dict(lag=.094, delay=3., per_player=True)
    monkeypatch.setenv(SWITCH, "0")
    expected, data, old, _, direct = replay(board, monkeypatch, slate, **options)
    monkeypatch.delenv(SWITCH)
    current, raw, counts, _, calls = replay(board, monkeypatch, slate, **options)
    assert calls[0] <= keep.MARK_GROUP // 2 and max(calls[1:]) == 1 and sum(calls) == len(direct)
    assert counts["nhl_pp_facts_waiting"] == old["nhl_pp_facts_waiting"] > 0
    assert current == expected and raw == data


def test_prior_pending_prefix_and_disabled_bulk_controls_stay_scalar(board, monkeypatch, slate):
    for flag in ("SPORTS_NHL_PP_TIGHT_MARKS_1231", "SPORTS_NHL_PP_SPLIT_MARKS_1231"):
        with monkeypatch.context() as m:
            m.setenv(flag, "0")
            assert max(replay(board, m, slate)[-1]) == 1
    split, saved = slate
    path = board.db / nhl_pp_facts.NAME
    header, frames = saved[path][32:].split(b"\n", 1)
    version, checked, seen, stamps = json.loads(header)
    assert len(stamps) == 2
    pending = nhl_pp_facts._raw([version, checked, seen, [*stamps, 12, *stamps]])
    nhl_pp_facts._publish(path, pending + b"\n" + frames)
    assert max(replay(board, monkeypatch, (split, {path: path.read_bytes()}))[-1]) == 1


@pytest.mark.parametrize("failure", ["interrupted", "cutoff"])
def test_no_confirmation_after_a_failed_or_late_probe(board, monkeypatch, slate, failure):
    how = []

    def probe(con, sql, args):
        how.append(len(args))
        if len(args) > 1:
            if failure == "interrupted":
                raise sqlite3.OperationalError("fixture interruption")
            board.clock[0] = 1.5

    split, _ = slate
    observe(monkeypatch, split, probe)
    _, stats, _ = run(board, monkeypatch, delay=3.)
    assert how[0] <= keep.MARK_GROUP // 2 and how[0] > 1
    if failure == "interrupted":
        assert how[1:] == [1] * 340
        assert stats["nhl_pp_fact_hits"] == 1704
    else:
        # A later ordinary miss can look up one fresh skater before the
        # worker ends. The expired group itself must never produce a hit.
        assert sum(amount > 1 for amount in how) == 1 and stats["nhl_pp_1p_fact_hits"] == 0
        assert stats["nhl_pp_facts_waiting"] == 570
