"""A missed 90s publication shouldn't add a 120s sleep to a 180s board."""
import pytest

from sports import scheduler as sched
from sports.tests.test_member_window_1213 import MEMBER, active  # noqa: F401


def _finish(sch, clock, name=MEMBER, rc="timeout", delay=9.5):
    job = sched.JOBS[name]
    clock[0] += delay
    job["last_start"] = clock[0]
    clock[0] += 90.3
    sch._finish(name, rc, 90.3)
    return round(job["next_start"] - clock[0], 3)


def test_one_retry_after_slow_member_pass_keeps_all_gates(active, monkeypatch):
    monkeypatch.setenv("SPORTS_MEMBER_TIMEOUT_RETRY_1229", "1")
    sch, clock = active()
    job = sched.JOBS[MEMBER]
    previous = job["last_ok_at"]
    assert _finish(sch, clock) == 15
    assert job["last_ok_at"] == previous
    assert job["failures_in_a_row"] == 1
    assert job["last_exit"]["code"] == "timeout"
    assert not sch._member_until
    assert MEMBER not in sch.running and MEMBER not in sch.lane
    assert sch.specs[MEMBER]["timeout_s"] == 90
    assert sch.specs[MEMBER]["cap_mb"] == 180
    assert sch.reserved() == 600 and sch.budget == 1200
    sch.specs["settle"]["cap_mb"] = 1060
    assert sch._fit_gate(MEMBER) == "budget"
    sch.specs["settle"]["cap_mb"] = 600
    # Light jobs share the cross-class serialization gate, not heavy-pair locks.
    sch.specs["settle"]["serial_group"] = sch.specs[MEMBER]["serial_group"] = "busy"
    assert sch._fit_gate(MEMBER) == "serial_group"
    assert _finish(sch, clock, delay=15) == 120
    assert job["failures_in_a_row"] == 2
    assert job["last_ok_at"] == previous


@pytest.mark.parametrize("mode", ["off", "empty", "stale", "failed", "spawn", "memory", "exit"])
def test_unchanged_backoff_for_other_failures(active, monkeypatch, mode):
    monkeypatch.setenv("SPORTS_MEMBER_TIMEOUT_RETRY_1229", "0" if mode == "off" else "1")
    sch, clock = active(rows=0 if mode == "empty" else 491, code=1 if mode == "failed" else 0)
    rc = {"spawn": "spawn", "memory": "over_cap", "exit": 1}.get(mode, "timeout")
    assert _finish(sch, clock, rc=rc, delay=181 if mode == "stale" else 9.5) == 120
    assert not sch._member_until


def test_other_jobs_keep_their_retry_and_reservation(active):
    sch, clock = active()
    before = sch._member_until
    assert _finish(sch, clock, "new-sports-quotes") == 40  # unchanged 20s cadence doubled
    assert sch._member_until == before
