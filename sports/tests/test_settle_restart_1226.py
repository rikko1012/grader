"""A real table restart with a member-facing settlement behind the archive."""
import copy

import pytest

from sports import scheduler as s
from sports.tests.test_sched_sweep_1212 import mini  # noqa: F401

JOB = "settle"
ARCHIVE = "archive"
NBA = "ingest-nba"
NFL = "ingest-nfl"


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(s, "STATS", copy.deepcopy(s.STATS))


def restart(mini):
    m = mini(s, {JOB, ARCHIVE, NBA, NFL, "settle-post", "new-sports-quotes", "new-sports-underdog",
                 "books", "tennis-quotes", "soccer-quotes", "ingest-kalshi", "ui-snapshots-nba"},
             {JOB: 243, ARCHIVE: 585, NBA: 8, NFL: 9}, budget=1200,
             flags={"SPORTS_SCHED_LAUNCH_1210": "1", "SPORTS_SCHED_TABLE": "1"})
    t = m.clock[0]
    s.JOBS[JOB].update(next_start=t-1462, queued_since=t-1462, last_ok_at=t-2433,
                       recent_ran_s=[4.6, 242.9, 1.8])
    s.JOBS[ARCHIVE].update(next_start=t-2170, queued_since=t-2170, last_ok_at=t-21200,
                           recent_ran_s=[556.2, 535.2, 585.6])
    m.sch._save_table(t, force=True)
    m.sch._save_runs()
    m.boot()
    assert m.sch._carry[JOB] == t-1462 and s.JOBS[JOB]["last_ok_at"] == t-2433
    assert s.JOBS[JOB]["next_start"] >= t
    assert JOB not in m.sch.due()
    for n, row in s.JOBS.items():
        if n not in (JOB, ARCHIVE):
            row.update(next_start=t+999)
    m.clock[0] += 30
    return m


def observed(m):
    for n in (NBA, NFL):
        s.JOBS[n].update(last_start=m.sch.boot_t+1, last_ok_at=m.sch.boot_t+9)


def test_real_reboot_keeps_boot_stagger_first_collectors_success_and_cap(mini):
    m = restart(mini)
    due = s.JOBS[JOB]["next_start"]
    success = s.JOBS[JOB]["last_ok_at"]
    assert m.sch.due()[:2] == [ARCHIVE, JOB]
    for n in (NBA, NFL):
        assert m.sch._settle_carry_age(m.clock[0]) is None
        m.sch.start(n)
        assert m.sch._fit_gate(JOB) == "lock"
        m.clock[0] += 10
        child, start = m.sch.running.pop(n)
        assert child.poll() == 0
        m.sch._finish(n, 0, m.clock[0]-start)
    assert m.sch.due()[:3] == ["ui-snapshots-nba", JOB, ARCHIVE]
    m.sch.start("ui-snapshots-nba")
    assert m.sch._fit_gate(JOB) == "budget"
    m.clock[0] += 30
    child, start = m.sch.running.pop("ui-snapshots-nba")
    assert child.poll() == 0
    m.sch._finish("ui-snapshots-nba", 0, m.clock[0]-start)
    assert m.sch.due()[:2] == [JOB, ARCHIVE]
    assert m.sch._handoff_target(m.sch.due(), m.clock[0]) is None
    assert s.JOBS[JOB]["next_start"] == due and s.JOBS[JOB]["last_ok_at"] == success
    m.sch.tick()
    assert JOB in m.sch.running and ARCHIVE not in m.sch.running
    assert m.sch.reserved() == m.J[JOB]["cap_mb"] <= m.sch.budget
    assert JOB not in m.sch._carry
    child, start = m.sch.running.pop(JOB)
    m.clock[0] += 243
    m.sch._finish(JOB, 1, 243)
    assert JOB not in m.sch.due() and m.sch._settle_carry_age(m.clock[0]) is None
    assert s.JOBS[JOB]["last_ok_at"] == success


@pytest.mark.parametrize("case", [
    "no-carry", "no-success", "old-success-replaced", "not-yet-urgent", "unmeasured",
    "slow", "failed", "interrupted", "already-started", "clock-error", "launch-off", "starve-off",
])
def test_urgency_never_invented(mini, case):
    m = restart(mini)
    observed(m)
    t = m.sch.boot_t
    job = s.JOBS[JOB]
    if case == "no-carry":
        m.sch._carry.clear()
    elif case == "no-success":
        job["last_ok_at"] = None
    elif case == "old-success-replaced":
        job["last_ok_at"] = t-100
    elif case == "not-yet-urgent":
        m.sch._carry[JOB] = t-899
    elif case == "unmeasured":
        job["recent_ran_s"] = []
    elif case == "slow":
        job["recent_ran_s"] = [300]
    elif case == "failed":
        job["failures_in_a_row"] = 1
    elif case == "interrupted":
        m.sch._table[JOB]["cuts"] = 1
    elif case == "already-started":
        job["last_start"] = t+1
    elif case == "clock-error":
        m.sch._carry[JOB] = t+10
    elif case == "launch-off":
        m.sch.launch = False
    elif case == "starve-off":
        m.sch.starve_s = 0
    assert m.sch._settle_carry_age(m.clock[0]) is None
    m.sch.due()
    assert JOB not in m.sch._due_urgent


def test_budget_lock_and_shutdown_still_win(mini):
    m = restart(mini)
    observed(m)
    m.sch.budget = m.J[JOB]["cap_mb"] - 1
    m.sch.tick()
    assert m.first(JOB) is None and m.sch._fit_gate(JOB) == "budget"
    m.sch.budget = 1200
    m.sch.stop_ev.set()
    m.sch.tick()
    assert m.first(JOB) is None


@pytest.mark.parametrize("name", [
    NBA, NFL, "books", "new-sports-quotes", "new-sports-underdog",
    "soccer-quotes", "tennis-quotes", "ingest-kalshi", "ui-snapshots-nba",
])
def test_settlement_never_takes_a_quote_or_owed_board_turn(mini, name):
    m = restart(mini)
    observed(m)
    t = m.clock[0]
    s.JOBS[name].update(enabled=True, next_start=t-80)
    m.J[name]["prio"] = 1
    # A member board due a recently collected read keeps its launch tier.
    if name == "ui-snapshots-nba":
        s.JOBS[name].update(last_start=t-1000, last_exit={"code": 0, "at": t-690})
        assert m.sch._build_owed(name, t)
    normal = m.sch._carry.pop(JOB)
    before = m.sch.due()
    m.sch._carry[JOB] = normal
    after = m.sch.due()
    assert before.index(name) < before.index(JOB)
    assert after.index(name) < after.index(JOB)
    assert [k for k in before if k != JOB] == [k for k in after if k != JOB]
