"""A short queued context job can use an open games slot after a restart."""
import pytest

from sports import scheduler as sc
from sports.tests.test_sched_sweep_1212 import isolated_scheduler_stats, mini  # noqa: F401

CTX = "player-context"
READERS = ("ingest-nba", "ingest-nfl")
RUNS = {CTX: 81.7, "ingest-nba": 153.4, "ingest-nfl": 170.9, "settle": 266.6, "settle-post": 157.3,
        "model-forward": 173.1, "ui-snapshots-nba": 104.5, "results-public": 334.5}


def reboot(m):
    m.sch._save_runs()
    m.sch._save_table(m.clock[0], force=True)
    m.clock[0] += 30
    m.boot()
    for name, job in sc.JOBS.items():
        if name != CTX:
            job["next_start"] = m.clock[0] + 600


def first_reads(m):
    m.clock[0] += 360
    for name, age, interval in zip(READERS, (197, 25), (180, 300)):
        end = m.clock[0] - age
        sc.JOBS[name].update(last_start=end-RUNS[name], last_ok_at=end, last_exit=dict(code=0, at=end),
                             every_s=interval, next_start=end-RUNS[name]+interval)


@pytest.fixture()
def opening(mini):
    m = mini(sc, set(RUNS), RUNS, flags={"SPORTS_SCHED_CATCHUP_1222": "1", "SPORTS_SCHED_TABLE": "1"})
    due = m.clock[0] - 2380
    sc.JOBS[CTX].update(last_ok_at=due-1766.9, next_start=due, recent_ran_s=[79.3, 64.6, 81.7])
    reboot(m)
    assert m.sch._carry[CTX] == due
    first_reads(m)
    return m


def test_carried_turn_ages_after_both_readers_and_ends_on_first_start(opening):
    m = opening
    job = sc.JOBS[CTX]
    saved = (job["next_start"], job["last_ok_at"])
    m.sch.catchup_1222 = False
    assert m.sch.due()[0] == READERS[0]
    m.sch.catchup_1222 = True
    assert m.sch.due()[0] == CTX
    assert (job["next_start"], job["last_ok_at"]) == saved
    m.sch.tick()
    assert set(m.sch.running) == {CTX}
    assert m.sch._fit_gate(READERS[0]) == "lock"
    assert CTX not in m.sch._carry and m.sch._starve_after(CTX) == 3600
    m.clock[0] += 82
    m.sch.tick()
    assert job["starts"] == 1 and job["last_ok_at"] == m.clock[0]
    assert job["next_start"] > m.clock[0] + 1500
    assert READERS[0] in m.sch.running


def test_second_restart_keeps_wait_and_needs_both_fresh_collectors_again(opening):
    m = opening
    anchor = m.sch._carry[CTX]
    reboot(m)
    assert m.sch._carry[CTX] == anchor
    m.clock[0] += 21
    assert m.sch._starve_after(CTX) == 3600
    first_reads(m)
    assert m.sch._starve_after(CTX) == 1800
    assert m.sch.due()[0] == CTX


@pytest.mark.parametrize("case", [
    "disabled", "no_carry", "new_job", "failed", "cut", "unknown", "long", "no_success",
    "recent_success", "wrong_anchor", "too_soon", "custom", "boot", "missing_read", "reader_late",
    "urgent_settle", "settle_carry", "settle_inherited", "memory", "games", "exclusive", "slots",
])
def test_no_priority_before_the_wait_or_while_other_work_needs_the_slot(opening, case):
    m = opening
    t, sch = m.clock[0], m.sch
    job = sc.JOBS[CTX]
    if case == "disabled":
        sch.catchup_1222 = False
    elif case == "no_carry":
        sch._carry.pop(CTX)
    elif case == "new_job":
        job["starts"] = 1
    elif case == "failed":
        job["failures_in_a_row"] = 1
    elif case == "cut":
        sch._table[CTX]["cuts"] = 1
    elif case == "unknown":
        job["recent_ran_s"].pop()
    elif case == "long":
        job["recent_ran_s"][0] = 91
    elif case == "no_success":
        job["last_ok_at"] = None
    elif case == "recent_success":
        sch._carry[CTX], job["last_ok_at"] = t - 1801, t - 3599
    elif case == "wrong_anchor":
        job["last_ok_at"] = sch._carry[CTX] - 2500
    elif case == "too_soon":
        sch._carry[CTX], job["last_ok_at"] = t - 1799, t - 3601
    elif case == "custom":
        job["every_s"] = 7200
    elif case == "boot":
        sc.JOBS[READERS[0]]["last_ok_at"] = sch.boot_t - 1
    elif case == "missing_read":
        sc.JOBS[READERS[1]]["last_ok_at"] = None
    elif case == "reader_late":
        sc.JOBS[READERS[0]]["every_s"] = sch.every(READERS[0])
        sc.JOBS[READERS[0]]["next_start"] = t - sch.every(READERS[0])
    elif case == "urgent_settle":
        sc.JOBS["settle"]["next_start"] = t - 901
    elif case == "settle_carry":
        sc.JOBS["settle"].update(next_start=t-1, last_ok_at=t-3000, recent_ran_s=[266.6])
        sch._carry["settle"] = t - 1600
    elif case == "settle_inherited":
        sc.JOBS["settle"]["next_start"] = t - 1
        sc.JOBS["settle-post"]["next_start"] = t - 3601
        assert "settle" in sch.due() and "settle" in sch._due_urgent
    elif case == "memory":
        sch.budget = sch.specs[CTX]["cap_mb"] - 1
    elif case == "games":
        sch.start(READERS[1])
    elif case == "exclusive":
        sch.start("model-forward")
    elif case == "slots":
        sch.start("results-public")
        sch.start("settle-post")
    assert sch._starve_after(CTX) == 3600
    assert CTX not in sch.due() or CTX not in sch._due_urgent


def test_open_turn_can_share_the_budget_with_public_results(opening):
    m = opening
    m.sch.start("results-public")
    m.sch.tick()
    assert set(m.sch.running) == {"results-public", CTX}
    assert m.sch.reserved() <= m.sch.budget
    m.clock[0] += 82
    m.sch.tick()
    assert "results-public" in m.sch.running
    assert sc.JOBS[CTX]["last_ok_at"] == m.clock[0]


def test_board_tier_and_settlement_handoff_remain_ahead(opening):
    m, t = opening, opening.clock[0]
    board = "ui-snapshots-nba"
    sc.JOBS[board].update(next_start=t-1, last_ok_at=t-1000, last_start=t-1100,
                          last_exit=dict(code=0, at=t-1000))
    assert m.sch._build_owed(board, t)
    assert m.sch.due()[0] == board
    sc.JOBS["settle"]["next_start"] = t - 3700
    assert m.sch._handoff_target(m.sch.due(), t) == "settle"


def test_existing_overdue_priority_and_disabled_starvation_are_preserved(opening):
    m, t = opening, opening.clock[0]
    sc.JOBS[READERS[0]]["next_start"] = t - 500
    m.sch._carry[CTX] = t - 3700
    assert m.sch._urgency(CTX, t) == "starved"
    m.sch.starve_s = 0
    assert m.sch._urgency(CTX, t) is None
