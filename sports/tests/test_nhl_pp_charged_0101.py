"""Charge the column work itself on the 747 full-game / 432 first-period board."""
from sports.new_sports import nhl_pp_columns as columns
from sports.tests.test_nhl_pp_middle_1230 import (
    AT, board, clock, db, nhl_period, wire,  # noqa: F401
)


def _charged(replay, args, clock, monkeypatch, ms, pause_ms):
    batch, current = columns.batch, columns._current
    starts, ends, calls = [], [], []

    def timed(*a, **kw):
        starts.append(clock[0])
        result = batch(*a, **kw)
        ends.append(clock[0])
        return result

    def verify(row, *a, **kw):
        calls.append((row["offer"]["offer_id"], clock[0]))
        clock[0] += (ms + (pause_ms if len(calls) == 30 else 0)) / 1000
        return current(row, *a, **kw)

    with monkeypatch.context() as mp:
        mp.setattr(columns, "batch", timed)
        mp.setattr(columns, "_current", verify)
        actual, counts, turns = replay(**args)
    assert len(starts) == len(ends) == 1 and calls
    assert 3.45 <= starts[0] < 3.55 and ends[0] <= clock[0] <= 4.25
    # Charge even an in-flight callback whose result arrives too late.
    assert ends[0] - starts[0] <= .600001
    assert all(t < starts[0] + .600 for _, t in calls)
    assert not pause_ms or len(calls) >= 30
    return actual, counts, turns, [key for key, _ in calls]


def test_paid_columns_preserve_verified_periods_and_survive_mid_batch_pauses(board, clock, monkeypatch):
    replay, offers, _ = board
    del offers[948 + 432:]
    monkeypatch.setenv("SPORTS_NHL_PP_COLUMNS_1230", "1")
    monkeypatch.setenv("SPORTS_NHL_PP_PERIOD_TAIL_1231", "1")
    # replay restores the two stores' saved worker files on every invocation.
    complete, normal, _ = replay(roomy=True, pressure=False)
    assert normal["nhl_pp_1p_sent_logs"] == 432
    oid = wire.OFFER.index("offer_id")
    for left in (109, 150, 199, 212, 319):
        args = dict(roomy=True, cut=747 + 432 - left - 52.5, cost=.0085)
        with monkeypatch.context() as mp:
            mp.setenv("SPORTS_NHL_PP_COLUMNS_1230", "0")
            before, old, issued = replay(**args)
        assert old["nhl_pp_1p_fact_hits"] == old["nhl_pp_1p_sent_logs"] == 432 - left
        charges = [(ms, 0) for ms in (1, 2, 4, 8)]
        if left == 212:
            charges.extend((4, pause) for pause in (90, 140, 300))
        for ms, pause in charges:
            case = left, ms, pause
            actual, counts, turns, calls = _charged(replay, args, clock, monkeypatch, ms, pause)
            assert turns == issued and not set(calls).intersection(issued), case
            assert counts["nhl_pp_1p_fact_hits"] == old["nhl_pp_1p_fact_hits"], case
            assert counts["nhl_pp_box_reads"] == counts["nhl_pp_detail_reads"] == 0, case
            assert len(calls) == len(set(calls)), case
            recovered = set()
            for prior, row, wanted in zip(before["other"], actual["other"], complete["other"], strict=True):
                if prior == row:
                    continue
                assert prior[:2] == row[:2] and not prior[2] and row == wanted, case
                offer = wire.unpack("nhl", actual["seen"], row[0])
                _, at, lock, log = row[2]
                assert offer["scope"] == "first_period" and lock is None and at == AT.isoformat(), case
                assert "point" not in log and nhl_period.checked(offer, log, at), case
                recovered.add(row[0][oid])
            added = len(recovered)
            assert 0 < added <= left and added == counts["nhl_pp_column_logs"], case
            assert counts["nhl_pp_1p_sent_logs"] == 432 - left + added, case
            assert recovered == set(calls[:added]), case
            if left >= 200:
                # The existing 600 ms batch reserves 15 ms. Only work
                # finished strictly before that boundary can be credited.
                assert added >= min(left, (585 - pause - 1) // ms), case
            if pause:
                assert set(calls[:29]) <= recovered, case
            if (left, ms) in ((109, 4), (212, 1)):
                assert counts["nhl_pp_1p_sent_logs"] == 432 and actual == complete, case
