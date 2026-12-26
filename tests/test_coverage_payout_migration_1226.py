"""An unchanged payout estimate must not look like an outage after a restart."""
from copy import deepcopy
import json

import pytest

import member_coverage as audit
import site_watch
from tests.test_market_evidence_1226 import assess, board, drop
from tests.test_member_watch_1226 import NOW, summary


def payout(rows, n):
    for row in rows[:n]:
        row["scout"]["ap"] = "payout"
    return rows


def legacy(rows, mem=None, dt=0):
    # The old monitor counted the number regardless of where it came from.
    previous = deepcopy(rows)
    for row in previous:
        row["scout"].pop("ap", None)
    mem = {} if mem is None else mem
    assess(previous, mem, dt)
    mem.pop("projection_basis", None)
    return json.loads(json.dumps(mem))


@pytest.mark.parametrize("count", [1, 9, 20])
def test_only_a_definition_changed(count):
    rows = payout(board(), count)
    mem = legacy(rows)
    for dt in (60, 360):
        level, note, _ = assess(list(reversed(rows)), mem, dt)
        assert level == "look" and "Payout-based" in note
        assert "Lost " not in note and "Markets losing" not in note and "Check projections" not in note
        assert next(iter(mem["samples"].values()))["projections"] == 20-count
        saved = json.dumps(mem)
        assert "private-" not in saved and "payout_flags" not in saved
        mem = json.loads(saved)


@pytest.mark.parametrize("signal", ["history", "decisions", "projections", "letters"])
@pytest.mark.parametrize("previous_gap", [False, True])
def test_keep_confirmed_losses_on_the_other_rows_and_other_bits(signal, previous_gap):
    rows = payout(board(), 9)
    mem = legacy(rows)
    for row in (rows[-6:] if signal == "projections" else rows[:6]):
        drop(row, signal)
    if previous_gap:
        mem = legacy(rows, mem, 10)
    for dt in (60, 360):
        level, note, _ = assess(rows, mem, dt)
        assert level == ("look" if signal == "letters" else "wrong")
        assert f"Lost {signal} 6 on unchanged offers" in note
        if signal != "projections":
            assert "Lost projections" not in note
        mem = json.loads(json.dumps(mem))


def test_gains_do_not_offset_a_single_real_loss_during_migration():
    rows = payout(board(), 9)
    old = deepcopy(rows)
    for row in old[:8] + old[-3:]:
        drop(row, "projections")
    mem = legacy(old)
    drop(rows[10], "projections")
    level, note, _ = assess(rows, mem, 60)
    assert level == "look" and "Lost projections 1 on unchanged offers" in note
    assert "Markets losing" not in note


def test_a_blank_payout_cannot_hide_disappearance_of_both_numeric_signals():
    rows = payout(board(), 20)
    mem = legacy(rows)
    for row in rows:
        drop(row, "projections")
        row["scout"].pop("p_side")
    level, text, _ = assess(rows, mem, 60)
    assert level == "wrong" and "Lost projections 20" in text
    assert "Markets losing projections 1, estimates 1" in text


def test_conversion_does_not_mask_disappearing_saved_forecasts():
    rows = payout(board(), 20)
    old = deepcopy(rows)
    old[0]["scout"]["forecast_at"] = NOW-100
    mem = legacy(old)
    level, note, _ = assess(rows, mem, 60)
    assert level == "wrong" and "Markets losing saved forecasts 1" in note
    assert "Lost projections" not in note


def test_migrate_only_on_first_verified_nonempty_sample_and_preserve_subsequent_losses():
    rows = payout(board(), 9)
    mem = legacy(rows)
    for dt, doc in [(30, {}), (60, summary(at=NOW+60))]:
        audit.assess("nba", doc, mem, NOW+dt, 3600)
        assert "projection_basis" not in mem and mem["samples"]
    assert assess(rows, mem, 120)[0] == "look"
    # Reload the saved owner monitor, then lose six real forecasts to a payout.
    st = site_watch.fresh_state()
    st["mem"]["member_boards"] = {"nba": mem}
    restored = site_watch._loaded(json.loads(json.dumps(st)), NOW+180)
    mem = restored["mem"]["member_boards"]["nba"]
    payout(rows, 15)
    for dt in (240, 540):
        level, note, _ = assess(rows, mem, dt)
        assert level == "wrong" and "Lost projections 6" in note
        mem = json.loads(json.dumps(mem))


def test_moving_market_cannot_replay_fictitious_payout_loss_as_review():
    rows = payout(board(96), 50)
    mem = legacy(rows)
    rows[-1]["offer"]["offer_id"] = "replacement"
    for dt in (60, 360):
        level, note, _ = assess(rows, mem, dt)
        assert level == "look" and "Check projections" not in note and "Lost projections" not in note
        mem = json.loads(json.dumps(mem))
