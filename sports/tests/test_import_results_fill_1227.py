"""An idle receiver may use a measured gap without taking a board or model turn."""
import pytest

from sports import scheduler as m
from sports.tests import sched_sim as sim
from sports.tests.test_member_boot_1213 import ENV, CADENCE

IMPORT = "new-sports-import"
MEMBER = "new-sports-member"
FORWARD = "model-forward"
RESULTS = "results-public"


@pytest.fixture
def overlap(tmp_path, monkeypatch):
    # 01:25:20 UTC, from the worker start times in the 01:26:05 capture.
    clock = [sim.T0]
    monkeypatch.setattr(m, "_service_draining", lambda: False)
    monkeypatch.setattr(m, "cpu_s", lambda pid: None)
    env = sim.prod_env(dict(ENV, SPORTS_IMPORT_RESULTS_FILL_1227="1",
                            SPORTS_HISTORY_DELIVERY_TURN_1226="1"))
    with sim._Patched(m, env, 1227, CADENCE):
        s = m.Scheduler(now=lambda:clock[0], tick_s=.25, runs_path=tmp_path/"scheduler_runs.json")
        for n, job in m.JOBS.items():
            job["enabled"] = n in (FORWARD, IMPORT, MEMBER, RESULTS, "books", "ingest-nba")
            if job.get("next_start") is not None:
                job["next_start"] = sim.T0 + 9999
        def running(name, age, left, runs):
            s.running[name] = (sim.FakeChild(clock, left), sim.T0 - age)
            m.JOBS[name].update(pid=s.running[name][0].pid, last_start=sim.T0 - age, recent_ran_s=runs)
        running(RESULTS,134.2,286,[495.2,263.8,420.2])
        running("ingest-nba",.1,150,[133.1,111.8,88.4])
        running("books",89.8,152,[21.2,13.1,14.1])
        running(MEMBER,.1,59,[63.4,55.4,60.0])
        m.JOBS[FORWARD].update(next_start=sim.T0-392, queued_since=sim.T0-391)
        m.JOBS[IMPORT].update(next_start=sim.T0-106, queued_since=sim.T0-105.7,
                              last_start=sim.T0-171, last_ok_at=sim.T0-169,
                              last_exit=dict(code=0, ran_s=1.9, at=sim.T0-169, peak_rss_mb=28.1),
                              recent_ran_s=[.5,1.9])
        m.spawn = lambda spec:sim.FakeChild(clock, 29.6)
        assert s.reserved() == 968 and s.budget == 1200
        yield s,clock


@pytest.mark.parametrize("ledger", [False, True])
def test_measured_gap_runs_a_real_due_job_and_keeps_model_and_member(overlap, ledger):
    s, clock = overlap
    if ledger:
        s.running["results-ledger"] = s.running.pop(RESULTS)
        m.JOBS[RESULTS]["enabled"] = False
        m.JOBS["results-ledger"].update(recent_ran_s=[255.7,343.9,270.6])
        m.JOBS[FORWARD].update(next_start=sim.T0-675,queued_since=sim.T0-674)
        m.JOBS[IMPORT].update(recent_ran_s=[26.5,25.0,25.2])
        m.JOBS[IMPORT]["last_exit"].update(peak_rss_mb=31.2, ran_s=25.2)
    assert m.JOBS[IMPORT]["last_ok_at"] == sim.T0-169
    s.tick()
    assert IMPORT in s.running and MEMBER in s.running and FORWARD not in s.running
    assert m.JOBS[IMPORT]["last_ok_at"] == sim.T0-169
    assert s.reserved() == (1058 if ledger else 1148)
    clock[0] += 30
    s.tick()
    assert m.JOBS[IMPORT]["last_ok_at"] == clock[0] and m.JOBS[IMPORT]["starts"] == 1
    assert m.JOBS[IMPORT]["next_start"] > clock[0]
    assert MEMBER in s.running and s.reserved() <= s.budget


@pytest.mark.parametrize("case", [
    "off", "not_due", "recent", "failed", "long", "unknown", "late_member", "no_member",
    "no_result", "late_result", "unknown_result", "budget", "pending", "unread", "stopping",
    "local_writer", "long_timeout", "daily", "heavier", "no_peak", "no_member_data", "backoff"])
def test_no_unmeasured_or_unfunded_fill(overlap, monkeypatch, case):
    s,clock = overlap
    job=m.JOBS[IMPORT]
    if case == "off":
        monkeypatch.setenv("SPORTS_IMPORT_RESULTS_FILL_1227", "0")
    elif case == "not_due":
        job["next_start"] = sim.T0 + 5
    elif case == "recent":
        job["last_ok_at"] = sim.T0 - 119
    elif case == "failed":
        job.update(failures_in_a_row=1, last_exit={"code":1})
    elif case == "long":
        job["recent_ran_s"].append(52)
    elif case == "unknown":
        job["recent_ran_s"] = []
    elif case == "late_member":
        s.running[MEMBER]=(s.running[MEMBER][0],sim.T0-49)
    elif case == "no_member":
        s.running["new-sports-shadow"]=s.running.pop(MEMBER)
        s.specs["new-sports-shadow"]["cap_mb"]=180
    elif case == "no_result":
        s.running["sheets"]=s.running.pop(RESULTS)
    elif case == "late_result":
        s.running[RESULTS]=(s.running[RESULTS][0],sim.T0-195)
    elif case == "unknown_result":
        m.JOBS[RESULTS]["recent_ran_s"]=[]
    elif case == "budget":
        s.running["picks-ingest"]=(sim.FakeChild(clock,1),sim.T0)
    elif case in ("pending","unread"):
        job["delivery"]=dict(at=sim.T0, unread=case=="unread", pending=int(case=="pending"),
                             oldest_at=sim.T0 if case=="pending" else None)
    elif case == "stopping":
        s.stop_ev.set()
    elif case == "local_writer":
        s.running["new-sports-history"]=s.running.pop("ingest-nba")
    elif case == "long_timeout":
        s.specs[IMPORT]["timeout_s"] = 120
    elif case == "daily":
        s.running["grades-daily"]=s.running.pop(RESULTS)
    elif case == "heavier":
        job["last_exit"]["peak_rss_mb"] = 58.7
    elif case == "no_peak":
        job["last_exit"]["peak_rss_mb"] = None
    elif case == "no_member_data":
        m.JOBS[MEMBER]["recent_ran_s"] = []
    elif case == "backoff":
        job["last_exit"]["code"] = "timeout"
    s.tick()
    assert IMPORT not in s.running
    assert s.reserved() <= s.budget
