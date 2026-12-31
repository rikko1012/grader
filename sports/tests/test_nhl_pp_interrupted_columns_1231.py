"""The Dec 31 first-period finish can expire before its first late lookup."""
import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member_research as mr, nhl_pp_keep as keep, price_options, store
from sports.tests.test_nhl_pp_spare_1231 import run
from sports.tests.test_nhl_pp_turns_1230 import NOW, board, clock, db  # noqa: F401

SWITCH = "SPORTS_NHL_PP_INTERRUPTED_COLUMNS_1231"


@pytest.fixture
def replay(board, clock, monkeypatch):
    start = len(board.boxes)
    for i in range(start, 310):
        board.offers.extend(board.skater(i))
    store.append(board.db / "history.db", board.boxes[start:])
    store.append(board.db / "splits" / "history.db", board.facts[start:])
    stats = {1: ("assists", "Assists"), 2: ("points", "Points"), 3: ("shots_on_goal", "Shots On Goal")}
    for i, row in enumerate(board.offers):
        player, slot = divmod(i, 5)
        if slot in (1, 2) or slot == 3 and player >= 167:
            stat, label = stats[slot]
            row.update(stat=stat, label=label, scope="full_game")
    # 1,073 full-game offers and 477 periods. Eleven full games have no saved history.
    board.price = 0
    assert len(board.work(0, [o for i, o in enumerate(board.offers) if i >= 55 or i % 5 != 2])) == 1539
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}
    original, lookup = mr._attach, keep.Kept.lookup

    def trial(fault=None):
        for path, raw in saved.items():
            path.write_bytes(raw)

        def delayed(directory, sport, rows, at, room, seconds, history, *args):
            clock[0] += 1.065
            result = original(directory, sport, rows, at, room, seconds - 1.065, history, *args)
            if fault == "lock":
                rows[-1]["source_lock"] = wire.iso(NOW.timestamp() + 60)
            return result

        def pause(reader, row, proof, detail, warm):
            if reader.periods_only and reader.first == 192:
                assert reader.late_left == 400
                clock[0] = reader.late_stop + (.101 if fault == "expired" else 0.)
                if fault == "pin":
                    reader.pinned = reader.pinned[0], lambda: False
            result = lookup(reader, row, proof, detail, warm)
            if not reader.periods_only and reader.first == 192:
                clock[0] = 3.
            return result

        with monkeypatch.context() as m:
            m.setenv(SWITCH, "0" if fault == "off" else "1")
            if fault != "fast":
                m.setattr(mr, "_attach", delayed)
                m.setattr(keep.Kept, "lookup", pause)
            if fault == "revision":
                m.setitem(board.offers[-1], "revision", "b" * 64)
            _, counts, wall = run(board, m, until=0., delay=0.)
        return board.doc["research_prices"][wire.PP], counts, wall

    return trial


def test_interrupted_first_turn_recovers_only_exact_untouched_periods(replay):
    fast = replay("fast")[0]
    old, before, elapsed = replay("off")
    current, after, wall = replay()
    assert before["nhl_pp_1p_attempted"] == 193 and before["nhl_pp_1p_sent_logs"] == 192
    assert before["nhl_pp_time_deferred"] == 296 and before["nhl_pp_sent_logs"] == 1254
    assert after["nhl_pp_1p_sent_logs"] == 477 and after["nhl_pp_sent_logs"] == 1539
    assert after["nhl_pp_column_logs"] == 285 and after["nhl_pp_time_deferred"] == 11
    assert wall == elapsed and after["nhl_pp_finish_ms"] == before["nhl_pp_finish_ms"]
    assert all(before[k] == after[k] == 0 for k in ("nhl_pp_box_reads", "nhl_pp_detail_reads"))
    for a, b, good in zip(old["other"], current["other"], fast["other"], strict=True):
        if a == b:
            continue
        assert a[:2] == b[:2] and not a[2] and b == good
        assert b[2][3]["scope"] == "first_period" and not b[2][2]
        assert not wire.extra("nhl", current["seen"], b, wire.ts(current["seen"]) + wire.LIFE,
                              wire.proof_life(current))


def test_seal_deadline_lock_pin_and_changed_offer_still_win(replay):
    for fault in ("expired", "lock", "pin"):
        _, counts, _ = replay(fault)
        assert not counts.get("nhl_pp_column_logs") and counts["nhl_pp_1p_sent_logs"] == 192
    revised, counts, _ = replay("revision")
    assert not revised["other"][-1][2] and counts["nhl_pp_column_logs"] == 284
