"""Reproduce the prolonged Dec 26 transfer wait with no real worker processes."""
import json
import os

import pytest
from sports import scheduler as m
from sports.tests import sched_sim as sim
from sports.tests.test_sched_sweep_1212 import LIVE_1212B_ENV

IMPORT = "new-sports-import"
DAILY = "grades-daily"
SHADOW = "new-sports-shadow"


@pytest.fixture
def queue(monkeypatch, tmp_path):
    clock = [sim.T0]
    env = sim.prod_env(dict(LIVE_1212B_ENV, SPORTS_SCHED_DAILY_FILL="1",
                        SPORTS_HISTORY_DELIVERY_TURN_1226="1", SCOUT_NEW_SPORTS_IMPORT="1"))
    monkeypatch.setattr(m, "_service_draining", lambda:False)
    with sim._Patched(m, env, 1226, {}):
        specs = m.default_jobs()
        s = m.Scheduler(jobs=specs, now=lambda:clock[0], tick_s=1)
        s.runs_path = tmp_path / "scheduler_runs.json"
        folder = tmp_path / "new_sports_handoff" / "pending"
        folder.mkdir(parents=True)
        m.spawn = lambda spec:sim.FakeChild(clock, min(65, spec["timeout_s"]-1))
        for k, v in m.JOBS.items():
            if v["next_start"] is not None:
                v["next_start"] = sim.T0 + 9999
        def put(name="a"*64+".json", age=40):
            f = folder / name
            f.write_text("do-not-read-this")
            os.utime(f, (clock[0]-age,clock[0]-age))
            return f
        yield s, clock, put


def test_pending_seen_before_last_drain_changes(queue):
    s, clock, put = queue
    put("old.tmp")
    assert not s._history_delivery(clock[0])
    p = put()
    clock[0] += 11
    assert s._history_delivery(clock[0])
    stats = m.JOBS[IMPORT]["delivery"]
    assert stats["oldest_at"]==clock[0]-51 and stats["pending"]==1
    assert "aaaa" not in json.dumps(stats)
    p.unlink()
    clock[0] += 11
    assert not s._history_delivery(clock[0])


def test_abnormal_stamp_is_not_a_priority(queue):
    s,clock,put = queue
    put(age=240)
    put(name="b"*64+".json",age=-800)
    assert not s._history_delivery(clock[0])
    assert m.state()["jobs"][IMPORT]["delivery"]["unread"] is True


def test_held_and_disabled_delivery_stay_quiet(queue,monkeypatch):
    s, clock, put = queue
    put(age=2)
    assert not s._history_delivery(clock[0])
    clock[0] += 20
    m.JOBS[IMPORT]["failures_in_a_row"] = 2
    assert not s._history_delivery(clock[0])
    m.JOBS[IMPORT]["failures_in_a_row"] = 0
    monkeypatch.setenv("SPORTS_HISTORY_DELIVERY_TURN_1226","0")
    assert not s._history_delivery(clock[0])
    monkeypatch.setenv("SPORTS_HISTORY_DELIVERY_TURN_1226","1")
    assert s._history_delivery(clock[0])
    m.JOBS[IMPORT].update(enabled=False)
    assert not s._history_delivery(clock[0])


def test_unread_explicit_and_scheduler_not_stopped(queue,monkeypatch):
    s,clock,_ = queue
    def fail(*_a):
        raise OSError("never put me in status")
    monkeypatch.setattr(m.os, "scandir", fail)
    assert not s._history_delivery(clock[0])
    assert m.JOBS[IMPORT]["delivery"] == {"at":clock[0],"oldest_at":None,"pending":0,"unread":True}


def run_tick(q, *, deliver=True, active=(), blocked=False, stop=False):
    s,clock,put = q
    now = clock[0]
    if deliver:
        put(age=255)
    for n in active:
        s.running[n] = (sim.FakeChild(clock, 300), now-3)
        m.JOBS[n]["pid"] = s.running[n][0].pid
    s.running[DAILY] = (sim.FakeChild(clock, 1600), now-490)
    m.JOBS[DAILY].update(recent_ran_s=[4,15,9])
    m.JOBS[IMPORT].update(next_start=now-585,queued_since=now-585,recent_ran_s=[25,25,31])
    m.JOBS[SHADOW].update(next_start=now-700,queued_since=now-700,recent_ran_s=[109,76,92])
    if blocked:
        m.JOBS["model-forward"].update(next_start=now-730,queued_since=now-730)
    if stop:
        s.stop_ev.set()
    s.tick()
    assert s.reserved() <= s.budget
    return s


def test_late_delivery_uses_spare_budget_during_model_write(queue):
    s = run_tick(queue,blocked=True,active=("books",))
    assert IMPORT in s.running and SHADOW not in s.running
    assert DAILY in s.running and "model-forward" not in s.running
    assert s.budget==1200 and s.specs[IMPORT]["cap_mb"]==180


def test_no_packets_gives_no_new_priority(queue):
    s = run_tick(queue,deliver=False,blocked=True,active=("books",))
    assert IMPORT not in s.running


@pytest.mark.parametrize("kwargs", [
    {"stop":True}, {"active":("new-sports-history",)}, {"active":("books",SHADOW)}])
def test_shutdown_shared_writers_and_capacity_are_binding(queue,kwargs):
    assert IMPORT not in run_tick(queue,**kwargs).running


def test_bounded_turn_never_gets_an_early_second_start(queue):
    s,clock,put=queue
    put()
    s.tick()
    assert IMPORT not in s.running
    m.JOBS[IMPORT]["next_start"] = clock[0]
    s.tick()
    assert IMPORT in s.running
    for _ in range(8):
        clock[0] += 1
        s.tick()
    assert m.JOBS[IMPORT]["starts"] == 1
