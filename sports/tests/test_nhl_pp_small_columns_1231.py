"""Pinned first-period work after a genuine cutoff on a sub-400 period slate."""
from sports.new_sports import nhl_pp_columns as columns
from sports.tests.test_nhl_pp_middle_1230 import AT, board, clock, db, keep, wire  # noqa: F401


SWITCH = "SPORTS_NHL_PP_SMALL_COLUMNS_1231"
ARGS = dict(roomy=True, cut=747 + 139.5, cost=.0088)


def test_same_period_receipts_after_a_370_line_cutoff(board, monkeypatch, clock):
    replay, offers, _ = board
    del offers[948 + 370:]
    complete = replay(pressure=False, **ARGS)[0]
    with monkeypatch.context() as m:
        m.setenv(SWITCH, "0")
        before, old, issued = replay(**ARGS)
    assert old["nhl_pp_1p_attempted"] == 192 and old["nhl_pp_1p_sent_logs"] == 191
    assert old["nhl_pp_facts_carried"] == 179
    current, counts, turns = replay(**ARGS)
    assert issued == turns and len(turns) == 51 and 3.45 <= clock[0] <= 3.55
    assert counts["nhl_pp_column_logs"] == 179 and counts["nhl_pp_1p_sent_logs"] == 370
    assert complete == current and not counts["nhl_pp_time_deferred"]
    for old_row, row in zip(before["other"], current["other"], strict=True):
        if old_row[2]:
            assert row == old_row
            continue
        assert row[:2] == old_row[:2] and row[2][3]["scope"] == "first_period"
        assert row[2][1] == AT.isoformat() and "point" not in row[2][3]
        assert not wire.extra("nhl", current["seen"], row, wire.ts(current["seen"]) + wire.LIFE,
                              wire.proof_life(current))


def test_never_retry_a_completed_lookup_that_failed_its_own_seal(board, monkeypatch, clock):
    replay, offers, _ = board
    del offers[948 + 370:]
    original = keep.Kept._games

    def paused(reader, *args):
        result = original(reader, *args)
        if reader.periods_only and reader.first == 191:
            clock[0] = reader.late_stop
        return result

    monkeypatch.setattr(keep.Kept, "_games", paused)
    args = dict(ARGS, cost=.0085)
    with monkeypatch.context() as m:
        m.setenv(SWITCH, "0")
        before, old, issued = replay(**args)
    assert old["nhl_pp_1p_fact_hits"] == old["nhl_pp_1p_attempted"] == 192
    assert old["nhl_pp_1p_sent_logs"] == 191 and old["nhl_pp_1p_time_deferred"] == 178
    present, current, turns = replay(**args)
    assert turns == issued and current["nhl_pp_1p_sent_logs"] == 369
    assert current["nhl_pp_column_logs"] == 178
    omitted = [i for i, row in enumerate(present["other"]) if not row[2]]
    assert len(omitted) == 1 and not before["other"][omitted[0]][2]
    assert present["other"][omitted[0]][0][wire.OFFER.index("offer_id")] == issued[-1]


def test_no_columns_after_pin_loss_deadline_or_lock(board, monkeypatch, clock):
    replay, offers, _ = board
    del offers[948 + 370:]
    for stale in ("seal", "pin", "deadline"):
        with monkeypatch.context() as m:
            m.setenv(SWITCH, "0")
            old = replay(stale=stale, **ARGS)[0]
        assert replay(stale=stale, **ARGS)[0] == old
    _, counts, _ = replay(stale="lock", **ARGS)
    assert not counts.get("nhl_pp_column_logs")
    original = columns._current

    def expired(*args):
        clock[0] += 1
        return original(*args)

    monkeypatch.setattr(columns, "_current", expired)
    assert not replay(**ARGS)[1].get("nhl_pp_column_logs")


def test_existing_batch_threshold_for_shorter_tails_and_larger_slates(board, monkeypatch):
    replay, offers, _ = board
    # Exercise the small-slate rule in isolation. The separate large-slate
    # period tail has its own full-coverage and deadline regressions.
    monkeypatch.setenv("SPORTS_NHL_PP_PERIOD_TAIL_1231", "0")
    for size, offset in ((400, 169.5), (370, 199.5)):
        del offers[948 + size:]
        args = dict(ARGS, cut=747 + offset)
        with monkeypatch.context() as m:
            m.setenv(SWITCH, "0")
            before, _, _ = replay(**args)
        current, counts, _ = replay(**args)
        assert 0 < size - counts["nhl_pp_1p_sent_logs"] < 200
        assert not counts.get("nhl_pp_column_logs") and current == before
