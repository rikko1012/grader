"""Bounded overlap during the Dec 26 daily writer. No child process or data fetch."""
import pytest

from sports import scheduler as sched
from sports.tests import sched_sim as sim

DAILY = "grades-daily"
NBA = "ui-snapshots-nba"
MEMBER = "new-sports-member"
MODEL = "model-forward"
FLAG = "SPORTS_DAILY_BOARD_TURN_1226"
CAPS = {DAILY: 540, NBA: 640, MEMBER: 180, MODEL: 850, "books": 108,
        "soccer-history": 216, "tennis-history": 216, "ingest-nba": 320}
T = sim.T0


@pytest.fixture
def writer(monkeypatch):
    env = sim.prod_env(dict(sim.NIGHT_1223_ENV, SPORTS_SCHED_DAILY_FILL="1",
                            SPORTS_DAILY_BOARD_TURN_1226="1"))
    with sim._Patched(sched, env, 1226, sim.NIGHT_1223_CADENCE):
        specs = sched.default_jobs()
        for name, cap in CAPS.items():
            specs[name]["cap_mb"] = cap
        sch = sched.Scheduler(jobs=specs, budget=1200, now=lambda: T, tick_s=.5)
        sch._member_until = T + 104
        for name, job in sched.JOBS.items():
            job["enabled"] = name in CAPS
            job["next_start"] = T - 700
        for n, rec in ((DAILY, [15, 4, 8]), (NBA, [46, 71, 52]), (MEMBER, [68, 69, 71]),
                       ("books", [59, 201, 160])):
            sched.JOBS[n]["recent_ran_s"] = rec
        sched.JOBS[MEMBER].update(last_start=T-147, last_ok_at=T-76, next_start=T-75)
        sched.JOBS["books"].update(last_ok_at=T-35, next_start=T-100)
        sch.running[DAILY] = (None, T - 800)
        yield sch


@pytest.mark.parametrize("reader", ["soccer-history", "tennis-history"])
def test_member_and_books_fit_during_model_drain(writer, reader):
    writer.running[reader] = (None, T - 80)
    due = (MODEL, MEMBER, "books")
    assert writer._daily_fills(due, T) == (MEMBER, "books")
    assert writer._fits(MEMBER)
    writer.running[MEMBER] = (None, T)
    assert writer._fits("books")
    writer.running["books"] = (None, T)
    assert writer.reserved() == 1044
    assert not writer._fits(MODEL)
    assert not writer._fits(NBA)


def test_member_exception_cannot_override_running_gates(writer):
    writer.running["soccer-history"] = (None, T - 70)
    writer.running["ingest-nba"] = (None, T - 15)
    assert MEMBER in writer._daily_fills((MODEL, MEMBER), T)
    assert writer._fit_gate(MEMBER) == "budget"
    writer.specs[MEMBER]["serial_group"] = writer.specs["soccer-history"]["serial_group"] = "same"
    assert writer._fit_gate(MEMBER) == "serial_group"


def test_member_fill_boundaries(writer, monkeypatch):
    due = (MODEL, MEMBER, "books")
    assert not writer._daily_fills(due, T)
    writer.running["soccer-history"] = (None, T - 40)
    assert not writer._daily_fills((MEMBER, "books"), T)
    for name, value in (("last_ok_at", T-49), ("next_start", T-19), ("failures_in_a_row", 1),
                        ("recent_ran_s", []), ("recent_ran_s", [90]), ("enabled", False)):
        with monkeypatch.context() as patch:
            patch.setitem(sched.JOBS[MEMBER], name, value)
            assert not writer._daily_fills(due, T)
    writer.running["tennis-history"] = (None, T - 10)
    assert writer._daily_fills(due, T) == (MEMBER,)
    writer._member_until = T
    assert not writer._daily_fills(due, T)


@pytest.fixture
def ending(writer):
    writer.running[MEMBER] = (None, T - 61)
    sched.JOBS[MEMBER].update(last_start=T-61)
    sched.JOBS["books"].update(next_start=T-3)
    return writer


def test_transient_books_hold_then_normal_start(ending):
    assert ending._fit_gate("books") == "budget"
    assert not ending._fits(NBA)
    sched.JOBS["books"]["next_start"] = T - 15
    assert ending._fits("books")
    sched.JOBS["books"]["next_start"] = T - 3
    ending.running.pop(MEMBER)
    sched.JOBS[MEMBER].update(last_ok_at=T, next_start=T+1)
    assert ending._fits("books") and ending._fits(NBA)
    ending.running[NBA] = (None, T)
    assert ending.reserved() == 1180 and not ending._fits("books")


def test_skip_unknown_stale_or_blocked_opportunity(ending, monkeypatch):
    for name, key, value in ((NBA, "next_start", T-599), (NBA, "enabled", False),
                             (NBA, "recent_ran_s", []), (NBA, "recent_ran_s", [91]),
                             (NBA, "failures_in_a_row", 1), ("books", "last_ok_at", T-90),
                             ("books", "failures_in_a_row", 1), (MEMBER, "recent_ran_s", [95]),
                             (DAILY, "recent_ran_s", [770])):
        with monkeypatch.context() as patch:
            patch.setitem(sched.JOBS[name], key, value)
            assert ending._fits("books")
    ending.running["soccer-history"] = (None, T - 25)
    assert ending._fits("books")
    ending.running.pop("soccer-history")
    for elapsed in (42, 74):
        ending.running[MEMBER] = (None, T - elapsed)
        assert ending._fits("books")


@pytest.mark.parametrize("gate", ["off", "daily_off", "young", "expiring", "timed_out"])
def test_both_changes_reversible_and_bounded(ending, gate, monkeypatch):
    if gate == "off":
        monkeypatch.setenv(FLAG, "0")
    elif gate == "daily_off":
        ending.daily_fill = False
    elif gate == "young":
        ending.running[DAILY] = (None, T - 149)
    elif gate == "expiring":
        ending.running[DAILY] = (None, T - 3480)
    else:
        ending._member_until = T
    assert ending._fits("books")
    ending.running.pop(MEMBER)
    ending.running["soccer-history"] = (None, T - 70)
    assert not ending._daily_fills((MODEL, MEMBER), T)
