"""The 16:10:24 slate crossed the 1,708-offer allowance by six prices.
Reproduce a real mixed clock stop with a 190/569 first-period prefix.
"""
import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member_research as mr, nhl_pp_keep as keep, store
from sports.tests.test_nhl_pp_spare_1231 import run
from sports.tests.test_nhl_pp_turns_1230 import NOW, board, clock, db  # noqa: F401

SWITCH = "SPORTS_NHL_PP_MIXED_COLUMNS_1231"


@pytest.fixture
def replay(board, clock, monkeypatch):
    start = len(board.boxes)
    for i in range(start, 343):
        board.offers.extend(board.skater(i))
    board.offers.pop()
    store.append(board.db / "history.db", board.boxes[start:])
    store.append(board.db / "splits" / "history.db", board.facts[start:])
    stats = {1: ("assists", "Assists"), 2: ("points", "Points"), 3: ("shots_on_goal", "Shots On Goal")}
    for i, row in enumerate(board.offers):
        player, slot = divmod(i, 5)
        if slot in (1, 2) or slot == 3 and player >= 227:
            stat, label = stats[slot]
            row.update(stat=stat, label=label, scope="full_game")
    board.price = 0
    assert len(board.offers) == 1714 and len(board.offers)*2048 > wire.MAX_WIRE
    assert sum(r["scope"] == "first_period" for r in board.offers) == 569
    assert len(board.work(0, [o for i, o in enumerate(board.offers) if i >= 60 or i % 5 != 2])) == 1702
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}
    original, lookup = mr._attach, keep.Kept.lookup

    def trial(fault=None):
        for path, raw in saved.items():
            path.write_bytes(raw)
        calls = []

        def delayed(directory, sport, rows, at, room, seconds, history, *args):
            clock[0] += 1.3015
            result = original(directory, sport, rows, at, room, seconds - 1.3015, history, *args)
            if fault == "lock":
                rows[-1]["source_lock"] = wire.iso(NOW.timestamp()+60)
            return result

        def stop(reader, row, proof, detail, warm):
            result = lookup(reader, row, proof, detail, warm)
            if reader.first == 190 and not calls:
                assert not reader.periods_only and reader.late_left == 400
                calls.append(reader.hits)
                clock[0] = 3.55 if fault == "expired" else reader.late_stop
                if fault == "pin":
                    reader.pinned = reader.pinned[0], lambda: False
                if fault in ("last", "spent"):
                    reader.late_left = int(fault == "last")
            return result

        with monkeypatch.context() as m:
            m.setenv(SWITCH, "0" if fault == "off" else "1")
            if fault != "fast":
                m.setattr(mr, "_attach", delayed)
                m.setattr(keep.Kept, "lookup", stop)
            if fault == "revision":
                period = next(o for o in reversed(board.offers) if o["scope"] == "first_period")
                m.setitem(period, "revision", "b" * 64)
            _, counts, wall = run(board, m, until=0., delay=0.)
        if fault != "fast":
            assert calls
        return board.doc["research_prices"][wire.PP], counts, wall

    return trial


def test_large_mixed_periods_use_only_unspent_turns(replay):
    fast = replay("fast")[0]
    old, before, elapsed = replay("off")
    current, after, wall = replay()
    assert before["nhl_pp_1p_sent_logs"] == 190
    assert before["nhl_pp_time_deferred"] == 391 and before["nhl_pp_sent_logs"] == 1323
    assert after["nhl_pp_1p_sent_logs"] == 569 and after["nhl_pp_sent_logs"] == 1702
    assert after["nhl_pp_column_logs"] == 379 and after["nhl_pp_time_deferred"] == 12
    assert wall == elapsed and after["nhl_pp_finish_ms"] == before["nhl_pp_finish_ms"] == 51
    assert all(before[k] == after[k] == 0 for k in ("nhl_pp_box_reads", "nhl_pp_detail_reads"))
    for a, b, good in zip(old["other"], current["other"], fast["other"], strict=True):
        if a == b:
            continue
        assert a[:2] == b[:2] and not a[2] and b == good
        assert b[2][3]["scope"] == "first_period" and not b[2][2] and "point" not in b[2][3]
        assert not wire.extra("nhl", current["seen"], b, wire.ts(current["seen"]) + wire.LIFE,
                              wire.proof_life(current))


def test_mixed_turns_cutoff_and_sources(replay):
    for fault in ("expired", "lock", "pin", "spent"):
        _, counts, _ = replay(fault)
        assert not counts.get("nhl_pp_column_logs") and counts["nhl_pp_1p_sent_logs"] == 190
    revised, counts, _ = replay("revision")
    revised_line, = (e for e in revised["other"] if e[0][wire.OFFER.index("revision")] == "b" * 64)
    assert not revised_line[2] and counts["nhl_pp_column_logs"] == 378
    _, counts, _ = replay("last")
    assert 1 <= counts["nhl_pp_column_logs"] <= 2
