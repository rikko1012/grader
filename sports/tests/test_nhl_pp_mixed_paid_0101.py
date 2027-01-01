"""The 1,611 warm receipts include both full games and first periods."""
import pytest

from sports.new_sports import nhl_pp_columns as columns
from sports.tests.test_nhl_pp_full_seal_1231 import (
    NOW, board, clock, db, replay, wire,  # noqa: F401
)


def test_mixed_columns_charge_verification_without_promoting_a_single_full_frame(replay, board, clock, monkeypatch):
    reference, normal, _, prefix = replay(False)
    assert normal["nhl_pp_sent_logs"] == 1611 and normal["nhl_pp_1p_sent_logs"] == 510
    baseline_lookups = tuple(board.read)
    issued = [r["offer"]["offer_id"] for r in prefix]
    assert len(issued) == 309
    current = columns._current
    oid = wire.OFFER.index("offer_id")

    def trial(cost, fault, expected, *, pause=0., stale=False, legacy=False):
        calls, full, rejected = [], [], set()
        first_player = []

        def charged(row, *args, **kwargs):
            offer = row["offer"]
            calls.append((offer["offer_id"], clock[0]))
            if offer["scope"] == "full_game":
                full.append(len(calls))
            if not first_player:
                first_player.append(offer["player_id"])
                clock[0] += pause
            clock[0] += cost
            result = current(row, *args, **kwargs)
            if stale and offer["player_id"] == first_player[0]:
                rejected.add(offer["offer_id"])
                return None
            return result

        with monkeypatch.context() as mp:
            if legacy:
                mp.setenv("SPORTS_NHL_PP_COLUMN_WINDOW_0101", "0")
            mp.setattr(columns, "_current", charged)
            actual, counts, wall, late = replay(True, fault)
        case = cost, fault, pause, stale, legacy
        assert calls and (full[:1] == [480] if len(calls) >= 480 else not full), case
        start = calls[0][1]
        assert start == pytest.approx(3.52416 if fault == "pressure" else 3.45, abs=.0001)
        assert start <= wall <= min(4.25, start + .600001), case
        assert [r["offer"]["offer_id"] for r in late] == issued
        assert counts["nhl_pp_fact_hits"] == 977 and counts["nhl_pp_finish_ms"] == 449
        assert counts["nhl_pp_box_reads"] == counts["nhl_pp_detail_reads"] == 0
        assert tuple(board.read) == baseline_lookups
        assert counts["nhl_pp_sent_logs"] == expected, case
        assert counts.get("nhl_pp_column_logs", 0) == expected - 977, case
        assert wall > 3.55 and all(t < start + .585 for _, t in calls)
        assert len(rejected) == (2 if stale else 0) and len(set(k for k, _ in calls)) == len(calls)
        if expected == 1611:
            assert actual == reference and counts["nhl_pp_1p_sent_logs"] == 510
        assert actual["seen"] == reference["seen"] == wire.iso(NOW.timestamp() - 1)
        sent = set()
        for got, wanted in zip(actual["other"], reference["other"], strict=True):
            assert got[:2] == wanted[:2]  # exact offer and all its prices
            if got[2] is not None:
                assert got == wanted
                _, checked, lock, log = got[2]
                assert wire.ts(checked) == NOW.timestamp() and lock is None and log["games"]
                sent.add(got[0][oid])
        assert len(sent) == expected and set(issued) <= sent, case
        assert sent.isdisjoint(rejected)
        return sent, [key for key, _ in calls if key not in rejected], actual

    # Keep the 14 cold offers unfilled. Only real prefilled rows may return.
    base, _, _ = trial(.0002, None, 977, pause=.590)
    for cost, fault, expected, pause, stale in (
            (.0002, None, 1611, 0., False), (.001, None, 1562, 0., False),
            (.0002, "pressure", 1611, 0., False), (.001, "pressure", 1562, 0., False),
            (.004, "pressure", 1123, 0., False), (.0002, "pressure", 1611, .300, False),
            (.0002, "pressure", 1609, 0., True), (.001, "pressure", 1560, 0., True)):
        sent, calls, actual = trial(cost, fault, expected, pause=pause, stale=stale)
        assert base <= sent and sent - base == set(calls[:expected - 977])
        if fault and cost in (.001, .004):
            # All starts coincide, so the oldest-first rollback must return
            # the identical set of envelopes, even when the first frame fails.
            _, _, old = trial(cost, fault, expected, pause=pause, stale=stale, legacy=True)
            assert old == actual
