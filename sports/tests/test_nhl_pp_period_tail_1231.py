"""A warm worker with 432 first periods, abbreviated by real source deadlines."""
import pytest

from sports.new_sports import nhl_pp_columns as columns
from sports.tests.test_nhl_pp_middle_1230 import (
    AT, board, clock, db, keep, nhl_period, price_options as po, wire,  # noqa: F401
)

TAIL = "SPORTS_NHL_PP_PERIOD_TAIL_1231"
SEAL = "SPORTS_NHL_PP_PERIOD_SEAL_1231"
ARGS = dict(roomy=True, cut=747 + 321.5, cost=.0085)


@pytest.mark.parametrize("left", [199, 123, 109, 108])
def test_only_complete_pinned_remainders_close_the_middle_gap(board, clock, monkeypatch, left):
    replay, offers, _ = board
    del offers[948 + 432:]
    args = dict(ARGS, cut=747 + 432 - left - 52.5)
    with monkeypatch.context() as mp:
        mp.setenv(TAIL, "0")
        before, old, previous = replay(**args)
    complete = replay(pressure=False, **args)[0]
    actual, counts, turns = replay(**args)
    assert old["nhl_pp_1p_fact_hits"] == 432 - left
    assert actual == complete and previous == turns and counts["nhl_pp_column_logs"] == left
    assert counts["nhl_pp_1p_sent_logs"] == 432 and clock[0] < 3.55
    assert all(not a[2] or a == b for a, b in zip(before["other"], actual["other"], strict=True))
    if left > 108:
        # Lose just one ready key. All prior gates (including >=400 ready)
        # still pass, but there is no longer a complete pinned remainder.
        original, missing_keys = columns.batch, []

        def missing(inputs, refs, rows, *args, **kw):
            reader = inputs[0]
            row = next(r for r in reversed(rows) if r.get("price_ladder_only")
                       and not r.get("_nhl_attempted") and not r.get("research_log")
                       and r["_ladder_key"] in reader.ready)
            reader.ready.pop(row["_ladder_key"])
            missing_keys.append(len(reader.ready))
            return original(inputs, refs, rows, *args, **kw)

        monkeypatch.setattr(columns, "batch", missing)
        assert replay(**args)[0] == before and len(missing_keys) == 1 and missing_keys[0] >= 400


@pytest.mark.parametrize("offset,delay", [(321.5, .004), (321.5, .008), (321.5, .700), (166.5, .004)])
def test_optional_period_frames_require_preseal_admission_and_bounded_finish(board, clock, monkeypatch, offset, delay):
    replay, offers, _ = board
    del offers[948 + 432:]
    args = dict(ARGS, cut=747 + offset)
    complete = replay(pressure=False, **args)[0]
    with monkeypatch.context() as mp:
        mp.setenv("SPORTS_NHL_PP_COLUMNS_1230", "0")
        before, old, previous = replay(**args)
    original, calls = columns._current, []
    def slow(*args):
        calls.append(clock[0])
        clock[0] += delay
        return original(*args)
    monkeypatch.setattr(columns, "_current", slow)
    actual, counts, turns = replay(**args)
    assert calls and calls[0] < 3.55 - .015 and previous == turns
    assert max(calls) < min(calls[0] + .600 - .015, 4.25 - .075)
    assert all((a == b or (not a[2] and b == c))
               for a, b, c in zip(before["other"], actual["other"], complete["other"], strict=True))
    if delay == .700:
        # A single in-flight lookup can stall. Do not start another one or
        # accept anything after a suspension across the publication cutoff.
        assert len(calls) == 1 and before == actual and not counts.get("nhl_pp_column_logs")
    else:
        assert clock[0] <= min(calls[0] + .600, 4.25)
        assert counts["nhl_pp_column_logs"] == (58 if offset == 321.5 else 146)
        assert counts["nhl_pp_1p_sent_logs"] == old["nhl_pp_1p_sent_logs"] + counts["nhl_pp_column_logs"]


def test_productive_tail_no_reread_or_changed_prices(board, clock, monkeypatch):
    replay, offers, _ = board
    del offers[948 + 432:]
    complete = replay(pressure=False, **ARGS)[0]
    with monkeypatch.context() as mp:
        mp.setenv(TAIL, "0")
        before, old, prior = replay(**ARGS)
    fresh, counts, issued = replay(**ARGS)
    assert old["nhl_pp_1p_time_deferred"] == 57 and issued == prior
    # One precheck crossed the cutoff without touching either source.
    # The ordinary loop counted it; only 374 actual lookups happened.
    assert old["nhl_pp_1p_fact_hits"] == 374
    assert counts["nhl_pp_column_logs"] == 58 and counts["nhl_pp_1p_attempted"] == 432
    assert counts["nhl_pp_1p_time_deferred"] == 0
    assert counts["nhl_pp_1p_sent_logs"] == old["nhl_pp_1p_sent_logs"] + 58 == 432
    assert fresh == complete
    assert 3.45 <= clock[0] < 3.55 and old["nhl_pp_finish_ms"] == counts["nhl_pp_finish_ms"]
    for a, b, control in zip(before["other"], fresh["other"], complete["other"], strict=True):
        if a == b:
            continue
        assert not a[2] and b == control
        o = wire.unpack("nhl", fresh["seen"], b[0])
        stamp, at, lock, log = b[2]
        assert o["scope"] == "first_period" and o["offer_id"] not in issued
        assert at == AT.isoformat() and lock is None and nhl_period.checked(o, log, at)
        assert "point" not in log and not wire.extra("nhl", fresh["seen"], b,
            wire.ts(fresh["seen"]) + wire.LIFE, wire.proof_life(fresh))


def test_cutoff_lock_and_unproductive_reads_still_decline(board, clock, monkeypatch):
    replay, offers, _ = board
    del offers[948 + 432:]
    for stale in ("deadline", "seal", "pin", "lock"):
        with monkeypatch.context() as mp:
            mp.setenv(TAIL, "0")
            before = replay(stale=stale, **ARGS)[0]
        assert replay(stale=stale, **ARGS)[0] == before
    # No spare verified frames must retain the old answer.
    old = keep.Kept.detach

    def used(self, *a, **kw):
        self.late_left = 1
        return old(self, *a, **kw)

    monkeypatch.setattr(keep.Kept, "detach", used)
    assert not replay(**ARGS)[1].get("nhl_pp_column_logs")


@pytest.mark.parametrize("offset", [166.5, 321.5])
def test_single_encoding_keeps_original_time_and_bytes(board, clock, monkeypatch, offset):
    replay, offers, _ = board
    del offers[948 + 432:]
    args = dict(ARGS, cut=747 + offset)
    old_size, old_sized = po._size, wire.sized_digest
    baseline, stats, issued = replay(**args)

    def cost(arg):
        # Delay between successful periods and the column step if each game
        # is serialized twice. The first pass must never be retried.
        if 3.45 <= clock[0] < 3.55 and isinstance(arg, list) and len(arg) == 4 and (
                isinstance(arg[3], dict) and arg[3].get("scope") == "first_period"):
            clock[0] += .003
        return old_size(arg)

    monkeypatch.setattr(po, "_size", cost)
    with monkeypatch.context() as mp:
        mp.setenv(SEAL, "0")
        before, slow, prior = replay(**args)
    after, fast, current = replay(**args)
    assert prior == issued == current
    assert "nhl_pp_1p_seal_during" not in slow and "nhl_pp_1p_seal_before" not in slow
    assert after == baseline and fast["nhl_pp_sent_logs"] == stats["nhl_pp_sent_logs"]
    assert fast["nhl_pp_finish_ms"] == stats["nhl_pp_finish_ms"]
    assert slow["nhl_pp_sent_logs"] < fast["nhl_pp_sent_logs"]
    assert all(a[:2] == b[:2] and (not a[2] or a == b)
               for a, b in zip(before["other"], after["other"], strict=True))

    def expired(arg):
        result = old_sized(arg)
        if isinstance(arg, list) and len(arg) == 6 and isinstance(arg[5], dict) and arg[5].get("scope") == "first_period":
            clock[0] = 3.55
        return result

    monkeypatch.setattr(wire, "sized_digest", expired)
    assert replay(**args)[1]["nhl_pp_1p_seal_during"] == 1
