"""Cold worker replay with 450 proven and 1,160 unchecked NHL markets."""
import pytest
from sports.new_sports import nhl_pp_keep as keep, price_options, store
from sports.tests.test_nhl_pp_keep_1227 import sql
from sports.tests.test_nhl_pp_marks_1231 import observe
from sports.tests.test_nhl_pp_spare_1231 import run
from sports.tests.test_nhl_pp_turns_1230 import NOW, board, clock, db  # noqa: F401


@pytest.fixture(autouse=True)
def _three_second_turn(monkeypatch):
    monkeypatch.setenv("SPORTS_NHL_PP_LONG_0101", "0")      # these counts are what fits in the turn of before

SWITCH = "SPORTS_NHL_PP_COLD_DUE_1231"


def sample(board):
    old = len(board.boxes)
    for i in range(old, 322):
        board.offers.extend(board.skater(i))
    box = board.db / "history.db"
    store.append(box, board.boxes[old:])
    store.append(board.db / "splits" / "history.db", board.facts[old:])
    stats = {1: ("assists", "Assists"), 2: ("points", "Points"), 3: ("shots_on_goal", "Shots On Goal")}
    for i, row in enumerate(board.offers):
        player, slot = divmod(i, 5)
        if slot in (1, 2) or slot == 3 and (55 <= player < 90 or player >= 213):
            stat, label = stats[slot]
            row.update(stat=stat, label=label, scope="full_game")
    board.price = 0
    assert len(board.work(0)) == 1610
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}
    for i in (322, 323):
        board.offers.extend(board.skater(i))  # ten additional offers without stored games
    store.coverage(box, "2025020412", NOW.isoformat(), 40)
    return box, saved


def replay(board, monkeypatch, source, *, enabled=True, lag=.003, delay=.225, prefix=90, **kwargs):
    box, saved = source
    for p, raw in saved.items():
        p.write_bytes(raw)
    early, due, detached = [], [], []
    detach = keep.Kept.detach
    clock = board.clock

    def finish(reader, **options):
        detached.append(clock[0])
        return detach(reader, **options)

    def charge(con, sql, args):
        assert con.in_transaction
        if clock[0] < 1.5:
            early.extend(args)
            clock[0] += 1.500001 / prefix * len(args)
        elif not detached:
            due.extend(args)
            clock[0] += lag

    with monkeypatch.context() as m:
        m.setenv(SWITCH, str(int(enabled)))
        m.setenv("SPORTS_NHL_PP_DUE_ORDER_1231", "0")
        m.setattr(keep.Kept, "detach", finish)
        observe(m, box, charge)
        rows, counts, _ = run(board, m, delay=delay, **kwargs)
    return rows, price_options._encode(board.doc["research_prices"]), counts, detached[0], due


def test_large_committed_tail_on_original_ordinary_clock(board, monkeypatch):
    source = sample(board)
    expected, payload, _, _, _ = replay(board, monkeypatch, source, delay=0, prefix=322)
    _, _, baseline, _, _ = replay(board, monkeypatch, source, enabled=False)
    actual, data, counts, end, marks = replay(board, monkeypatch, source)
    assert baseline["nhl_pp_candidates"] == 1620 and baseline["nhl_pp_1p_candidates"] == 508
    assert baseline["nhl_pp_fact_hits"] == 450 and baseline["nhl_pp_facts_waiting"] == 1160
    assert baseline["nhl_pp_sent_logs"] == 469 and baseline["nhl_pp_1p_sent_logs"] == 145
    assert counts["nhl_pp_fact_hits"] == 1607  # first skater's three full-game markets use one payload
    assert counts["nhl_pp_sent_logs"] == 1610
    assert actual == expected and data == payload
    assert len(marks) == len(set(marks)) == 232
    assert not counts.get("nhl_pp_finish_ms") and not counts.get("nhl_pp_spare_rows") and end < 3.


def test_fast_pages_and_slow_index_keep_ordinary_priority(board, monkeypatch):
    source = sample(board)
    for options, seeks in ((dict(delay=.002, lag=.005), 0), (dict(delay=.2499, lag=.005), 1),
                           (dict(until=None), 0), (dict(seconds=6.), 0), (dict(prefix=79), 0)):
        before = replay(board, monkeypatch, source, enabled=False, **options)
        after = replay(board, monkeypatch, source, **options)
        assert after[:2] == before[:2] and len(after[-1]) == seeks


def test_no_cached_value_after_box_removal_or_split_change(board, monkeypatch):
    box, saved = source = sample(board)
    sql(box, ("DELETE FROM observations WHERE player=?", ("nhl:nhl:4304",)))
    actual, _, counts, _, due = replay(board, monkeypatch, source, lag=.001)
    assert "nhl:nhl:4304" in due and "nhl:nhl:4304" in board.read
    assert all("research_log" not in actual[o["offer_id"]] for o in board.offers[304*5:305*5])
    assert counts["nhl_pp_sent_logs"] == 1605
    store.coverage(board.db / "splits" / "history.db", "2025020412", NOW.isoformat(), 40)
    assert not replay(board, monkeypatch, (box, saved))[-1]
