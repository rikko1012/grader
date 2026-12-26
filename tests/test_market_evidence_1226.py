"""Equal aggregate evidence can mask individual losses on a future slate."""
from copy import deepcopy
import json

import pytest

import member_coverage as audit
import site_watch
from tests.test_member_watch_1226 import NOW, sample, summary


def board(n=20):
    return [sample(rid="private-row-" + str(i)) for i in range(n)]


def drop(row, metric):
    if metric == "history":
        row.pop("history", None)
    elif metric == "projections":
        row["scout"].pop("projection", None)
    elif metric == "decisions":
        row["scout"].pop("grade", None)
    elif metric == "letters":
        row["scout"].pop("grade", None)
        row["scout"]["model_version"] = "intentional-lean"


def assess(rows, mem, dt=0):
    return audit.assess("nba", summary(*rows, at=NOW+dt), mem, NOW+dt, 3600)


@pytest.mark.parametrize("metric", ["history", "projections", "decisions", "letters"])
@pytest.mark.parametrize("improved", [False, True])
def test_one_defect_visible_even_with_equal_or_increased_totals_and_reordering(metric, improved):
    old, new, mem = board(), board(), {}
    drop(old[0], metric)
    if improved:
        drop(old[1], metric)
    drop(new[-1], metric)
    assess(old, mem)
    for dt in (60, 660):
        mem = json.loads(json.dumps(mem))
        level, note, _ = assess(list(reversed(new)), mem, dt)
        assert level == "look" and f"lost {metric} 1" in note.lower()
        assert "private-" not in note + json.dumps(mem)
    assert assess(board(), mem, 700)[0] == "good"


@pytest.mark.parametrize("metric", ["history", "projections", "decisions"])
def test_disjoint_coverage_after_six_losses_uses_existing_incident_confirmation(metric):
    previous, current = board(), board()
    for r in previous[:6]:
        drop(r, metric)
    for r in current[-6:]:
        drop(r, metric)
    st = site_watch.fresh_state()
    def observe(rows, dt):
        doc = summary(*rows, at=NOW+dt)
        captured = site_watch._coverage({"coverage": {"nba": doc}}, st["mem"], 3000, NOW+dt)
        item = captured["coverage_nba"]
        return item, site_watch.update(st, {"coverage_nba": item}, NOW+dt)
    assert not observe(previous, 0)[1]
    first, events = observe(current, 60)
    assert first.level == "wrong" and not events
    st = json.loads(json.dumps(st))
    assert observe(current, 360)[1] == [("wrong", "coverage_nba")]
    assert not observe(current, 660)[1]
    assert "private-" not in json.dumps(st)


def test_lean_replaces_letter_without_triggering_a_missing_decision_incident():
    mem, rows = {}, board()
    assess(rows, mem)
    for row in rows:
        drop(row, "letters")
    for dt in (60, 660):
        level, note, _ = assess(rows, mem, dt)
        assert level == "look" and "lost letters 20" in note.lower() and "lost decisions" not in note.lower()


def test_rotating_one_offer_still_shows_moving_history_without_paging():
    old, new, mem = board(96), board(96), {}
    for row in old[:28]:
        drop(row, "history")
    for row in new[50:78]:
        drop(row, "history")
    new[-1] = sample(rid="private-replacement")
    assess(old, mem)
    for dt in (60, 660):
        level, note, _ = assess(new, mem, dt)
        assert level == "look" and "changed offers" in note.lower()
    assert assess(board(96), mem, 740)[0] == "good"


def test_price_revision_and_reordering_alone_do_not_report_losses():
    old, mem = board(), {}
    drop(old[0], "projections")
    assess(old, mem)
    newer = list(reversed(deepcopy(old)))
    for row in newer:
        row["offer"]["revision"] += 1
    level, note, _ = assess(newer, mem, 5)
    assert level == "look" and "lost " not in note.lower() and "changed offers" not in note.lower()


def test_departed_letter_replaced_by_valid_lean_is_not_a_regression():
    mem, rows = {}, board()
    assess(rows, mem)
    rows[0] = sample(rid="replacement")
    drop(rows[0], "letters")
    for dt in (30, 360):
        assert assess(rows, mem, dt)[0] == "good"


def test_masks_are_bounded_and_use_no_new_individual_identifiers():
    rows = board(7000)
    mem = {}
    assert assess(rows, mem)[0] == "good"
    report = summary(*rows)
    market = next(iter(report["markets"].values()))
    flags = market["flags"]
    assert len(flags) <= 8 and sum(len(part) - 8 for part in flags.values()) == len(rows)
    saved = json.dumps(mem)
    assert "private-" not in saved and len(saved) < 8500
    assert "private-" not in json.dumps(report)


def test_future_market_withdrawal_survives_a_second_look_restart_and_clears_on_return():
    mem, rows = {}, board()
    rows[0]["market"]["stat"] = "rebounds"
    assess(rows, mem)
    for dt in (30, 660, 1200):
        mem = json.loads(json.dumps(mem))
        level, note, _ = assess(rows[1:], mem, dt)
        assert level == "look" and "rebounds" in note
    assert assess(rows, mem, 1300)[0] == "good"
    assert "rebounds" not in assess(rows, mem, 1400)[1]


def test_a_missing_market_expires_at_its_own_last_start():
    mem, rows = {}, board()
    rows[0]["market"]["stat"] = "rebounds"
    rows[0]["event"]["start_utc"] = NOW + 600
    assess(rows, mem)
    assert "rebounds" in assess(rows[1:], mem, 30)[1]
    assert "rebounds" not in assess(rows[1:], mem, 600)[1]


def test_long_running_withdrawals_have_a_fixed_limit(monkeypatch):
    monkeypatch.setattr(audit, "MAX_GROUPS", 4)
    mem, rows = {}, board(2)
    for i in range(40):
        rows[0]["market"]["stat"] = f"market{i}"
        assess(rows, mem, i * 10)
    assert 1 <= len(mem["withdrawn"]) <= 4
    assert len(mem["samples"]) <= 4
