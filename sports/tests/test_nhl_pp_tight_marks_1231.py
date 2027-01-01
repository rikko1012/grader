"""A committed box refresh on a large worker board with limited history bytes."""
import pytest

from sports.new_sports import nhl_pp_keep as keep, price_options, store
from sports.tests.test_nhl_pp_marks_1231 import observe
from sports.tests.test_nhl_pp_spare_1231 import run
from sports.tests.test_nhl_pp_turns_1230 import NOW, board, clock, db  # noqa: F401


@pytest.fixture(autouse=True)
def _three_second_turn(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_LONG_0101", "0")      # these counts are what fits in the turn of before

SWITCH = "SPORTS_NHL_PP_TIGHT_MARKS_1231"


def seed(board, skaters):
    # 305 skaters yield 1,074 full-game and 451 period offers, the size of
    # the first cold pass. Only the box stamp moves, with no changed games.
    start = len(board.boxes)
    for i in range(start, skaters):
        board.offers.extend(board.skater(i))
    box = board.db / "history.db"
    store.append(box, board.boxes[start:])
    store.append(board.db / "splits" / "history.db", board.facts[start:])
    stats = {1: ("assists", "Assists"), 2: ("points", "Points"), 3: ("shots_on_goal", "Shots On Goal")}
    for i, row in enumerate(board.offers):
        player, slot = divmod(i, 5)
        if slot in (1, 2) or slot == 3 and player >= 146:
            stat, label = stats[slot]
            row.update(stat=stat, label=label, scope="full_game")
    board.price = 0
    assert len(board.work(0)) == len(board.offers)
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}
    store.coverage(box, "2025020412", NOW.isoformat(), 40)
    return box, saved


def replay(board, monkeypatch, source, *, lag=0., per_player=False, **options):
    box, saved = source
    for p, raw in saved.items():
        p.write_bytes(raw)
    calls = []

    def delay(con, sql, args):
        assert con.in_transaction
        calls.append(len(args))
        board.clock[0] += lag * (len(args) if per_player else 1)

    with monkeypatch.context() as m:
        observe(m, box, delay)
        rows, counts, wall = run(board, m, **options)
    return rows, price_options._encode(board.doc["research_prices"]), counts, wall, calls


@pytest.mark.parametrize("skaters", [305, 295])
def test_group_exact_marks_after_prices_consume_some_history_room(board, monkeypatch, skaters):
    source = seed(board, skaters)
    monkeypatch.setenv(SWITCH, "0")
    expected, payload, _, _, _ = replay(board, monkeypatch, source)
    slow = dict(lag=.00845, delay=.63)
    _, _, old, _, calls = replay(board, monkeypatch, source, **slow)
    assert max(calls) == 1 and old["nhl_pp_facts_waiting"] > 400
    assert old["nhl_pp_sent_logs"] < len(expected)
    monkeypatch.setenv(SWITCH, "1")
    actual, data, counts, wall, calls = replay(board, monkeypatch, source, **slow)
    assert calls[0] == 8 and max(calls) == keep.MARK_GROUP and sum(calls) == skaters
    assert data == payload and actual == expected
    assert counts["nhl_pp_sent_logs"] == counts["nhl_pp_fact_hits"] == 5 * skaters
    assert counts["nhl_pp_1p_sent_logs"] == skaters + 146
    assert not counts["nhl_pp_facts_waiting"] and not board.read and wall < 1.5
    assert not counts.get("nhl_pp_spare_rows") and not counts.get("nhl_pp_finish_ms")


def test_only_the_guarded_worker_gets_grouped_box_marks(board, monkeypatch):
    source = seed(board, 305)
    monkeypatch.setenv(SWITCH, "1")
    for options in ({"until": None}, {"seconds": 6.}, {"limited": True}):
        _, _, counts, _, calls = replay(board, monkeypatch, source, **options)
        assert max(calls) == 1 and counts["nhl_pp_sent_logs"] == 1525
    # The worker signal still applies when the optional spare clock is over.
    assert max(replay(board, monkeypatch, source, until=0.)[-1]) == keep.MARK_GROUP


def test_rollback_preserves_existing_roomy_worker_grouping(board, monkeypatch):
    source = seed(board, 130)
    monkeypatch.setenv(SWITCH, "0")
    assert max(replay(board, monkeypatch, source)[-1]) == keep.MARK_GROUP
