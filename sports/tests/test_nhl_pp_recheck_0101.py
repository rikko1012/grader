"""Replay the paid Dec 30 column stalls against the pre-change wire."""
from copy import deepcopy

import pytest

from sports.new_sports import nhl_pp_columns as columns
from sports.tests.test_nhl_pp_middle_1230 import (
    AT, attach, board, clock, db, keep, mr, price_options as po, wire,  # noqa: F401
)

SWITCH = "SPORTS_NHL_PP_COLUMN_WINDOW_0101"


def test_first_check_stall_preserves_all_607_periods_on_the_larger_board(board, clock, monkeypatch):
    replay, _, _ = board
    complete, normal, _ = replay(pressure=False)
    assert normal["nhl_pp_sent_logs"] == 1555
    check = columns._current
    for legacy, pause in ((True, .090), (False, .090), (True, .140), (False, .140)):
        starts = []

        def stalled(*args):
            starts.append(clock[0])
            clock[0] += .001 + (pause if len(starts) == 1 else 0.)
            return check(*args)

        with monkeypatch.context() as mp:
            mp.setenv(SWITCH, "0" if legacy else "1")
            mp.setattr(columns, "_current", stalled)
            actual, counts, _ = replay(cut=960.5, cost=.002)
        assert len(starts) == counts["nhl_pp_column_logs"] == 370
        assert starts[0] < 3.535 < starts[1] and starts[1] - starts[0] == pytest.approx(pause + .001)
        if pause == .140:
            assert starts[1] > 3.55
        assert starts[-1] < starts[0] + .585 and clock[0] <= min(starts[0] + .600, 4.25)
        assert counts["nhl_pp_1p_sent_logs"] == 607 and counts["nhl_pp_sent_logs"] == 1555
        assert po._encode(actual) == po._encode(complete)


def test_column_stalls_preserve_the_exact_legacy_wire_and_only_extend_an_eligible_tail(
        board, db, clock, monkeypatch):
    replay, offers, _ = board
    del offers[948 + 432:]
    selected = offers[:747] + offers[948:]
    saved = {p: p.read_bytes() for p in db.glob(".nhl-pp-*.bin")}
    complete, good, _ = replay(roomy=True, pressure=False)
    assert good["nhl_pp_sent_logs"] == 1179 and good["nhl_pp_1p_sent_logs"] == 432
    assert [r[0][wire.OFFER.index("offer_id")] for r in complete["other"]] == [o["offer_id"] for o in selected]
    begin, lookup = mr._attach, keep.Kept.lookup
    batch, resolve, verify = columns.batch, columns.identity.resolve, columns._current
    receipt = po._full_receipt

    def trial(legacy, left, ms, pause, missed_finish, entry):
        clock[0] = 0.
        for p, data in saved.items():
            p.write_bytes(data)
        # A missed finish suspends the final ordinary read. Otherwise 113
        # lookups at 4 ms each run after the ordinary three seconds.
        cut = 747 + 432 - left + .5 - (0 if missed_finish else 113)
        cost = ms / 1000
        active = False
        checkpoints, admissions, calls = [], [], []

        def delayed(directory, sport, rows, at, room, seconds, history, *args):
            clock[0] += 1.55
            return begin(directory, sport, rows, at, room, seconds - 1.55, history, *args)

        def ordinary(*args):
            before = clock[0]
            clock[0] += 1.45 / cut if before < 3 else .004
            if missed_finish and before < 2.999 <= clock[0]:
                clock[0] += .460
            return lookup(*args)

        def identify(*args, **kw):
            if active:
                admissions.append(clock[0])
                clock[0] += cost / 2
            return resolve(*args, **kw)

        def checked(*args):
            calls.append(clock[0])
            clock[0] += cost / 4
            if len(calls) == 1:
                clock[0] += pause / 1000
            return verify(*args)

        def compact(*args):
            if active:
                clock[0] += cost / 4
            return receipt(*args)

        def timed(inputs, refs, rows, seen, at, stop, now, size, **kw):
            nonlocal active
            assert not checkpoints and stop == pytest.approx(4.25)
            assert kw["seal_until"] == (None if legacy else 3.55)
            assert kw["period_receipt"] is (None if legacy else compact)
            if missed_finish:
                assert not inputs[0].periods_only and inputs[0].late_left is None
            if entry is not None:
                # Time spent sealing the verified prefix before batch entry.
                assert now() < entry < 3.55
                clock[0] = entry
            start = now()
            assert 3.45 <= start < 3.55

            def measured(value):
                if value is not None:
                    clock[0] += cost / 4
                return size(value)

            active = True
            try:
                out = batch(inputs, refs, rows, seen, at, stop, now, measured, **kw)
            finally:
                active = False
            checkpoints.append((start, now(), len(out)))
            return out

        with monkeypatch.context() as mp:
            if legacy:
                mp.setenv(SWITCH, "0")
            else:
                mp.delenv(SWITCH, raising=False)
            mp.setattr(mr, "_attach", delayed)
            mp.setattr(keep.Kept, "lookup", ordinary)
            mp.setattr(columns.identity, "resolve", identify)
            mp.setattr(columns, "_current", checked)
            mp.setattr(po, "_full_receipt", compact)
            mp.setattr(columns, "batch", timed)
            doc = attach(db, selected, now=AT, seconds=9)
        counts = doc["counts"]
        (start, end, added), = checkpoints
        assert end <= min(start + .600001, 4.25) and clock[0] <= 4.25
        cutoff = min(start + .600 - .015, 4.25 - .075)
        assert all(t < cutoff for t in admissions)
        # Legacy ran the admitted check after resolving identity. The new
        # guard stops between those two operations if the clock expired.
        assert all(t < cutoff for t in calls) if not legacy else len(calls) == len(admissions)
        assert counts["nhl_pp_box_reads"] == counts["nhl_pp_detail_reads"] == 0
        assert counts.get("nhl_pp_column_logs", 0) == added
        assert counts["nhl_pp_1p_sent_logs"] == 432 - left + added
        assert counts["nhl_pp_sent_logs"] == 1179 - left + added
        return po._encode(doc["research_prices"][wire.PP]), added

    # On this equal-start fixture the live worker (0ccb993ce) returned the
    # complete wire except for one contiguous range of period receipts. Build
    # that full byte oracle from the unrestricted reader, including prices.
    for left, ms, pause, missed_finish, entry, old_added in (
            (212, 1, 90, False, None, 212), (212, 4, 300, False, None, 71),
            (212, 1, 460, False, None, 124), (212, 1, 0, False, 3.548, 212),
            (432, 4, 0, True, None, 146), (304, 4, 0, True, None, 146),
            (232, 4, 0, True, None, 146), (232, 1, 0, True, None, 232),
            (150, 1, 0, False, None, 0)):
        args = left, ms, pause, missed_finish, entry
        old = deepcopy(complete)
        for row in old["other"][747 + old_added:747 + left]:
            assert row[2][3]["scope"] == "first_period"
            row[2] = None
        rollback, before = trial(True, *args)
        current, after = trial(False, *args)
        assert before == old_added and rollback == po._encode(old), args
        if left == 150:
            assert after == 150 and current == po._encode(complete)
        else:
            assert after == before and current == rollback, args
