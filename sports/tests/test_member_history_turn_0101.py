"""January 1, 06:07:28 UTC. A history reader started 102 ms before a member rebuild."""
import json

import pytest

from sports import scheduler as sched
from sports.tests import sched_sim as sim
from sports.tests.test_member_boot_1213 import CADENCE, ENV


MEMBER = "new-sports-member"
TURN = "SPORTS_MEMBER_HISTORY_TURN_0101"
T = sim.T0  # successful member exit at 06:07:28.082
READERS = {"tennis-history": 66.069, "tennis-learning": 3.680, "soccer-learning": 7.637,
           "new-sports-history": 77.750, "new-sports-import": 108.603}


@pytest.fixture
def turnover(tmp_path, monkeypatch):
    monkeypatch.setattr(sched, "_service_draining", lambda: False)
    monkeypatch.setattr(sched, "cpu_s", lambda pid: None)
    monkeypatch.delenv(TURN, raising=False)
    env = sim.prod_env(dict(ENV, SPORTS_MEMBER_WINDOW_1213="1"))
    clock = [T]
    with sim._Patched(sched, env, 101, CADENCE):
        path = tmp_path / "new_sports" / "nhl" / "member-status.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"schema": "ns-member-status-1", "sport": "nhl",
            "stage": "member_snapshot", "status": "written", "rows": 816, "checked_at": T - 3}))
        sch = sched.Scheduler(jobs=sched.default_jobs(), budget=1200, now=lambda: clock[0],
                              tick_s=.25, runs_path=tmp_path / "runs.json")
        for name, st in sched.JOBS.items():
            st["enabled"] = name == MEMBER or name in READERS
        for name, age, left in (("ingest-nba", 112.510, 44.171), ("settle-post", 68.736, 120.),
                                ("results-ledger", 105.858, 350.), ("books", 143.09, 31.376)):
            sch.running[name] = (sim.FakeChild(clock, left), T - age)
            sched.JOBS[name].update(last_start=T - age, recent_ran_s=[age + left])
        for name, wait in READERS.items():
            sched.JOBS[name].update(next_start=T + .8 - wait, queued_since=T + .8 - wait, recent_ran_s=[35.])
        sched.JOBS[MEMBER]["last_start"] = T - 68.736
        sch._finish(MEMBER, 0, 68.736)
        sched.JOBS[MEMBER]["next_start"] = T + .902
        assert sch._member_until and sch.reserved() == 968
        assert sch.specs[MEMBER]["cap_mb"] == 180 and sch.specs["tennis-history"]["cap_mb"] == 216
        clock[0] += .8
        yield sch, clock


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("all_due", [False, True])
@pytest.mark.parametrize("estimate", [35., 90.])
def test_one_turn_then_history_starts_when_the_reservation_clears(turnover, monkeypatch, enabled, all_due, estimate):
    sch, clock = turnover
    if not enabled:
        monkeypatch.setenv(TURN, "0")
    for name in READERS:
        sched.JOBS[name].update(enabled=all_due or name == "tennis-history", recent_ran_s=[estimate])
    starts = {}

    def spawn(spec):
        name = next(n for n, s in sch.specs.items() if s is spec)
        starts[name] = round(clock[0] - T, 3)
        return sim.FakeChild(clock, 88. if name == MEMBER else 53.974)

    monkeypatch.setattr(sched, "spawn", spawn)
    for t in (.8, 1.05, 1.3, 31.376, 44.264):
        clock[0] = T + t
        sch.tick()
        assert sch.reserved() <= 1200
    # At T the prior NHL read was already 49.896 s old. The full 90 s
    # member timeout must still fit inside the original 180 s lifetime.
    assert starts[MEMBER] == (1.05 if enabled else 44.264)
    assert (49.896 + starts[MEMBER] + sch.specs[MEMBER]["timeout_s"] < 180) == enabled
    assert min(starts[n] for n in starts if n != MEMBER) == (44.264 if enabled else .8)


def test_existing_long_fill_and_serial_group_guards_still_apply(turnover):
    sch, clock = turnover
    sch.specs["books"]["serial_group"] = "expansion:tennis"
    assert sch._fit_gate("tennis-history") == "serial_group"
    del sch.specs["books"]["serial_group"]
    clock[0] = T + 2  # new turn has expired
    sched.JOBS["tennis-history"]["recent_ran_s"] = [90.]
    sched.JOBS["ingest-nba"]["recent_ran_s"] = [210.]
    assert sch._fit_gate("tennis-history") == "budget"


def test_turn_is_per_wait_and_cannot_repeat(turnover):
    sch, clock = turnover
    for name in READERS:
        assert sch._fit_gate(name) == sch._fit_gate(name) == "budget"
    assert sch._fit_gate(MEMBER) is None
    clock[0] = T + 2
    assert sch._fits("tennis-history")
    clock[0] = T + 70
    sched.JOBS[MEMBER]["last_start"] = T + 1
    sch._finish(MEMBER, 0, 69.)
    assert sch._fits("tennis-history")
    sched.JOBS["tennis-history"]["next_start"] = T + 65
    assert not sch._fits("tennis-history")


@pytest.mark.parametrize("case", ["urgent", "failed", "empty", "cadence", "later", "room", "unfunded",
                                  "delivery", "other"])
def test_existing_priorities_and_ordinary_fills(turnover, case):
    sch, clock = turnover
    st = sched.JOBS[MEMBER]
    name = "tennis-history"
    if case == "urgent":
        sch.starve_s = 60
    elif case == "failed":
        sch._finish(MEMBER, 1, 69.)
    elif case == "empty":
        sch._member_until = 0
    elif case == "cadence":
        st["last_exit"]["ran_s"] = 59.
    elif case == "later":
        st["next_start"] = T + 6
    elif case == "room":
        sch.specs[name]["cap_mb"] = 120
    elif case == "unfunded":
        sch.specs[MEMBER]["cap_mb"] = 250
        assert sch._fit_gate(MEMBER) == "budget"
    elif case == "delivery":
        name = "new-sports-import"
        sched.JOBS[name]["delivery"] = {"at": T, "pending": 1, "oldest_at": T - 30, "unread": False}
    elif case == "other":
        name = "soccer-history"
        sched.JOBS[name].update(next_start=T - 60, recent_ran_s=[35.])
    assert sch._fits(name)
