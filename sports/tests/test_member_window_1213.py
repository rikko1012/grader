"""Guard the 180s member lifetime without loosening locks or memory limits."""
import json
from types import SimpleNamespace
import pytest
from sports import scheduler as sched
from sports.tests import sched_sim as sim
from sports.tests.test_member_boot_1213 import ENV, CADENCE, DURATIONS

MEMBER="new-sports-member"


@pytest.fixture
def active(tmp_path,monkeypatch):
    for k,v in sim.prod_env(ENV).items():
        monkeypatch.setenv(k,str(v))
    monkeypatch.setenv("SPORTS_MEMBER_WINDOW_1213","1")
    monkeypatch.setattr(sched,"JOBS",{})
    monkeypatch.setattr(sched,"STATS",dict(sched.STATS))
    path=tmp_path/"new_sports"/"nhl"/"member-status.json"
    path.parent.mkdir(parents=True)
    def live(rows=491, code=0, **override):
        clock=[sim.T0]
        path.write_text(json.dumps(dict({"schema":"ns-member-status-1","sport":"nhl",
            "stage":"member_snapshot","status":"written","rows":rows,"checked_at":clock[0]-2},**override)))
        jobs=sched.default_jobs()
        for n in jobs:
            jobs[n]["flag"]="SPORTS_INGEST"
        jobs["ui-snapshots-nfl"]["cap_mb"]=540
        jobs["settle"]["cap_mb"]=600
        jobs["ui-snapshots-nfl"]["locks"]=("nfl-ui",)
        jobs["settle"]["locks"]=("canonical",)
        monkeypatch.setenv("SPORTS_INGEST","1")
        sch=sched.Scheduler(jobs=jobs,budget=1200,now=lambda:clock[0],tick_s=3,
                            runs_path=tmp_path/"runs.json")
        sch.max_heavy=2
        sched.JOBS[MEMBER]["last_start"]=clock[0]-24
        sch._finish(MEMBER,code,24)
        sch.running["settle"]=(SimpleNamespace(),clock[0]-60)
        sched.JOBS["settle"]["recent_ran_s"]=[405,416,797]
        sched.JOBS["ui-snapshots-nfl"]["recent_ran_s"]=[292,276,185]
        return sch,clock
    return live


def test_replay_observed_reservations_without_expiring_member_data(active,monkeypatch):
    sch,t=active()
    assert sch.reserved()==600 and sch.budget==1200
    assert sch._fit_gate("ui-snapshots-nfl")=="budget"
    assert sch._fit_gate(MEMBER) is None
    assert sch.specs[MEMBER]["cap_mb"]==180 and MEMBER not in sch.lane
    # Short fills can still use idle time. A normal pair with room is unchanged.
    sched.JOBS['ui-snapshots-nfl']['recent_ran_s']=[26,36]
    assert sch._fit_gate("ui-snapshots-nfl") is None
    t[0]+=110
    assert sch._fit_gate("ui-snapshots-nfl")=="budget"
    sch.specs['ui-snapshots-nfl']['cap_mb']=400
    assert sch._fit_gate("ui-snapshots-nfl") is None
    sch.specs['ui-snapshots-nfl']['locks']=("canonical",)
    assert sch._fit_gate("ui-snapshots-nfl")=="lock"


def test_empty_failed_or_invalid_status_and_rollback_keep_admission(active,monkeypatch):
    for options in (dict(rows=0),dict(rows=True),dict(code=1),dict(checked_at=sim.T0-901),
                    dict(sport="cod"),dict(stage="other"),dict(checked_at=sim.T0+2)):
        sch,t=active(**options)
        assert sch._fit_gate("ui-snapshots-nfl") is None
    monkeypatch.setenv("SPORTS_MEMBER_WINDOW_1213","0")
    sch,_=active()
    assert sch._fit_gate("ui-snapshots-nfl") is None


def test_wait_preserves_cadence_and_lock_even_on_restart(active):
    sch,t=active()
    st=sched.JOBS[MEMBER]
    ns=st["next_start"]
    assert MEMBER not in sch.due()
    t[0]=ns+26
    assert sch._urgent(MEMBER,t[0])
    assert st["next_start"]==ns
    assert sch._starve_after("history") == sch._starve_after("settle-post") == 900
    sch.starve_s = 120
    assert sch._starve_after("history") == 120
    sch.starve_s = 0
    assert sch._starve_after("history") == 0
    sch.starve_s = 3600
    t[0]+=1000
    assert sch._starve_after("history") == sch._starve_after("settle-post") == 3600
    assert sch._fit_gate("ui-snapshots-nfl") is None


def test_multi_hour_replay_does_not_spend_extra_memory_or_stop_settlement(monkeypatch):
    published = False
    class Active(sched.Scheduler):
        def _track_member_window(self, rc):
            self._member_until = self.now() + 180 if published and not rc else 0.

    def observed(jobs):
        for n in ("ui-snapshots-nfl", "ui-snapshots-nba", "settle"):
            jobs[n]["cap_mb"] = 600 if n == "settle" else 540
        return jobs

    monkeypatch.setattr(sched, "Scheduler", Active)
    results = []
    for published in (False, True):
        result = sim.simulate(sched, hours=3, seed=2150, warm=True, tick_s=3, run_s=DURATIONS,
                              jobs_hook=observed, cadence=CADENCE, env=ENV)
        assert result["reserved_ok"] and result["heavy_ok"]
        for n in ("history", "ui-snapshots-nfl", "settle", "settle-post", "new-sports-shadow", "model-forward"):
            assert result["starts"].get(n)
        results.append(result["max_gap"][MEMBER])
    assert results[1] < 180 < results[0]
