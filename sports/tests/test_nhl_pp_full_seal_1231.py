"""The 13:53:22 worker had 1,115 full-game rows and 510 periods."""
import pytest

from offer_contracts import new_sports_prices as wire
from sports.new_sports import member_research as mr, nhl_pp_keep as keep, price_options as po, store
from sports.tests.test_nhl_pp_spare_1231 import run
from sports.tests.test_nhl_pp_turns_1230 import NOW, board, clock, db  # noqa: F401

SWITCH = "SPORTS_NHL_PP_FULL_SEAL_1231"


@pytest.fixture
def replay(board, clock, monkeypatch):
    start = len(board.boxes)
    for i in range(start, 325):
        board.offers.extend(board.skater(i))
    store.append(board.db / "history.db", board.boxes[start:])
    store.append(board.db / "splits" / "history.db", board.facts[start:])
    stats = {1: ("assists", "Assists"), 2: ("points", "Points"), 3: ("shots_on_goal", "Shots On Goal")}
    for i, row in enumerate(board.offers):
        player, slot = divmod(i, 5)
        if slot in (1, 2) or slot == 3 and player >= 185:
            stat, label = stats[slot]
            row.update(stat=stat, label=label, scope="full_game")
    board.price = 0
    assert len(board.work(0, [o for i, o in enumerate(board.offers) if i >= 70 or i % 5 != 2])) == 1611
    saved = {p: p.read_bytes() for p in board.db.glob(".nhl-pp-*.bin")}
    original, lookup, measure = mr._attach, keep.Kept.lookup, po._size
    stamp, sized = wire.digest, wire.sized_digest

    def trial(on=True, fault=None):
        for path, raw in saved.items():
            path.write_bytes(raw)
        late = []

        def delayed(directory, sport, rows, at, room, seconds, history, *args):
            clock[0] += 1.9515
            n = original(directory, sport, rows, at, room, seconds - 1.9515, history, *args)
            if fault == "expired":
                clock[0] = 3.55
            if fault == "lock":
                late[0]["source_lock"] = wire.iso(NOW.timestamp()+60)
            return n

        def pause(reader, row, proof, detail, warm):
            if reader.hits == 977:
                clock[0] = reader.late_stop
            result = lookup(reader, row, proof, detail, warm)
            if reader.hits == 668:
                clock[0] = 3.
            if row.get("_nhl_full_finish"):
                late.append(row)
            return result

        def encode(data):
            if isinstance(data, list) and 3.4 < clock[0] < 3.55:
                if len(data) == 4 and isinstance(data[3], dict) and data[3].get("scope") == "full_game":
                    if fault == "second":
                        clock[0] = 3.55
                    elif fault == "pressure":
                        clock[0] += .0002
                elif len(data) == 3 and data[0] == "nhl" and fault == "pressure":
                    clock[0] += .00004
            return measure(data)

        def charge(f):
            def measured(value):
                result = f(value)
                if (3.4 < clock[0] < 3.55 and isinstance(value, list) and len(value) == 6
                        and isinstance(value[-1], dict) and value[-1].get("scope") == "full_game"):
                    if fault == "during":
                        clock[0] = 3.55
                    elif fault == "pressure":
                        clock[0] += .0002
                return result
            return measured

        with monkeypatch.context() as m:
            m.setenv(SWITCH, "1" if on else "0")
            m.setattr(mr, "_attach", delayed)
            m.setattr(keep.Kept, "lookup", pause)
            m.setattr(po, "_size", encode)
            m.setattr(wire, "digest", charge(stamp))
            m.setattr(wire, "sized_digest", charge(sized))
            _, counts, wall = run(board, m, until=0., delay=0., rate=.164)
        return board.doc["research_prices"][wire.PP], counts, wall, late

    return trial


def test_late_prefix_keeps_the_same_games_and_may_finish_the_untouched_columns(replay):
    # The saved counts identify a gap. The pause location is simulated.
    old, before, _, slow = replay(False, "second")
    assert len(slow) == 309 and before["nhl_pp_full_seal_during"] == 1
    assert before["nhl_pp_sent_logs"] == 668 and before["nhl_pp_1p_sent_logs"] == 0
    assert before["nhl_pp_facts_carried"] == 634 and before["nhl_pp_time_deferred"] == 648
    normal = replay(False)[0]
    for fault in ("second", "pressure"):
        current, after, wall, _ = replay(True, fault)
        assert current == normal and wall <= 4.25
        assert after["nhl_pp_column_logs"] == 634 and after["nhl_pp_sent_logs"] == 1611
        assert after["nhl_pp_1p_sent_logs"] == 510
        assert after["nhl_pp_fact_hits"] == before["nhl_pp_fact_hits"] == 977
        assert after["nhl_pp_finish_ms"] == before["nhl_pp_finish_ms"] == 449
        assert after["nhl_pp_box_reads"] == after["nhl_pp_detail_reads"] == 0
        assert all(a[:2] == b[:2] and (a == b or not a[2]) for a, b in zip(old["other"], current["other"], strict=True))
    assert 668 < replay(False, "pressure")[1]["nhl_pp_sent_logs"] < 977


def test_late_or_interrupted_seals_still_expire(replay):
    for fault, flag in (("expired", "before"), ("during", "during")):
        old = replay(False, fault)[0]
        current, counts, _, _ = replay(True, fault)
        assert current == old and counts["nhl_pp_sent_logs"] == 668
        assert counts["nhl_pp_full_seal_" + flag] == 1
    locked, _, _, late = replay(True, "lock")
    pos = wire.OFFER.index("offer_id")
    assert next(r for r in locked["other"] if r[0][pos] == late[0]["offer"]["offer_id"])[2][2:] == [wire.iso(NOW.timestamp()+60), None]


@pytest.mark.parametrize("n", [1, 12, 20])
def test_same_wire_stamp_and_exact_price_budget(n):
    at = NOW.isoformat()
    compact = ["A å β", ["a", "b"], '"', 13.5, 3]
    log = {"stat": "goals", "verified_splits": True,
           "games": [[str(i), at, 3, i / 2] for i in range(n)]}
    expected = [wire.digest(["nhl", at, compact, at, None, log]), at, None, log]
    extra, charge = po._full_receipt("nhl", at, compact, at, log)
    assert extra == expected and charge == po._size(expected) - po._size(None)
