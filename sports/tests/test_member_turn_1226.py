"""Reproduce the 26 Dec 09:32 UTC sheets / member turnover with simulated children."""
import json

import pytest

from sports import scheduler as sched
from sports.tests import sched_sim as sim
from sports.tests.test_member_boot_1213 import CADENCE, ENV

MEMBER = "new-sports-member"
CAPS = {"ingest-nba": 320, "results-public": 360, "books": 108, "sheets": 360, MEMBER: 180}


@pytest.fixture
def crossover(tmp_path, monkeypatch):
    monkeypatch.setattr(sched, "_service_draining", lambda: False)
    monkeypatch.setattr(sched, "cpu_s", lambda pid: None)
    clock = [sim.T0]
    env = sim.prod_env(dict(ENV, SPORTS_MEMBER_WINDOW_1213="1", SPORTS_MEMBER_TURN_1226="1"))
    with sim._Patched(sched, env, 1226, CADENCE):
        path = tmp_path / "new_sports" / "cfb" / "member-status.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"schema": "ns-member-status-1", "sport": "cfb",
            "stage": "member_snapshot", "status": "written", "rows": 3052, "checked_at": sim.T0 - 1}))
        jobs = sched.default_jobs()
        for name, mb in CAPS.items():
            jobs[name]["cap_mb"] = mb
        sch = sched.Scheduler(jobs=jobs, budget=1200, now=lambda: clock[0], tick_s=.25,
                              runs_path=tmp_path / "runs.json")
        for name, st in sched.JOBS.items():
            st["enabled"] = name in CAPS
        for name, age, left in (("ingest-nba", 13., 105.), ("results-public", 13., 251.),
                                ("books", 42., 82.)):
            sch.running[name] = (sim.FakeChild(clock, left), sim.T0 - age)
            sched.JOBS[name].update(last_start=sim.T0 - age, recent_ran_s=[age + left])
        sched.JOBS["sheets"].update(recent_ran_s=[21.4, 25.2], next_start=sim.T0 - 630.2,
                                    queued_since=sim.T0 - 630.)
        sched.JOBS[MEMBER]["last_start"] = sim.T0 - 65.7
        sch._finish(MEMBER, 0, 65.7)
        assert sch._member_until and sch.reserved() == 788
        yield sch, clock


@pytest.mark.parametrize("enabled", [False, True])
def test_actual_turnover_and_following_starts(crossover, monkeypatch, enabled):
    sch, clock = crossover
    monkeypatch.setenv("SPORTS_MEMBER_TURN_1226", str(int(enabled)))
    starts = {}

    def spawn(spec):
        name = next(n for n, s in sch.specs.items() if s is spec)
        starts.setdefault(name, []).append(clock[0] - sim.T0)
        return sim.FakeChild(clock, {"sheets": 136.8, MEMBER: 72.7, "books": 124.}[name])

    monkeypatch.setattr(sched, "spawn", spawn)
    while clock[0] < sim.T0 + 109:
        sch.tick()
        assert sch.reserved() <= 1200
        clock[0] += .25
    if enabled:
        assert 1 <= starts[MEMBER][0] <= 1.25
        assert starts[MEMBER][1] == 105.
        assert starts["sheets"] == [starts[MEMBER][0] + 72.75]
        assert starts[MEMBER][0] + 65.7 + 72.7 < 180
    else:
        assert starts["sheets"] == [0.]
        assert starts[MEMBER] == [105.]
        assert starts[MEMBER][0] + 65.7 + 72.7 > 180


def test_turn_expires_and_cannot_repeat_on_same_wait(crossover):
    sch, clock = crossover
    assert sch._fit_gate("sheets") == "budget"
    assert sch._fit_gate("sheets") == "budget"
    assert sch._fit_gate(MEMBER) is None
    clock[0] += 2
    assert sch._fit_gate("sheets") is None
    clock[0] += 71.
    sched.JOBS[MEMBER]["last_start"] = clock[0] - 72.
    sch._finish(MEMBER, 0, 72.)
    assert sch._fit_gate("sheets") is None


@pytest.mark.parametrize("reason", ["urgent", "cadence", "late", "failed", "empty", "room",
                                   "missing_time", "invalid_duration"])
def test_unaffected_fills(crossover, reason):
    sch, clock = crossover
    st = sched.JOBS[MEMBER]
    if reason == "urgent":
        sch.starve_s = 600
    elif reason == "cadence":
        st["last_exit"]["ran_s"] = 59.
    elif reason == "late":
        st["next_start"] = clock[0] + 5
    elif reason == "failed":
        sch._finish(MEMBER, 1, 65.7)
    elif reason == "empty":
        sch._member_until = 0.
    elif reason == "room":
        sch.specs["sheets"]["cap_mb"] = 310
    elif reason == "missing_time":
        st["last_exit"].pop("at")
    elif reason == "invalid_duration":
        st["last_exit"]["ran_s"] = None
    assert sch._fit_gate("sheets") is None
