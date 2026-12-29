"""A short completed deferral survives a boot before its original due time."""
import copy
import json
from types import SimpleNamespace

import pytest

from sports import kalshi_cycle, kalshi_window, scheduler as s

K, MODEL = "ingest-kalshi", "model-forward"
# 05:48:46 worker receipt and 06:36:20 restart. The exit and jittered due are synthetic.
CHECKED, DONE, BOOT, DUE = 1798350526.8921258, 1798350527.1, 1798353380.2, 1798354000.6
OK = 1798337407.4


@pytest.fixture
def pending(monkeypatch, tmp_path):
    for flag in ("SPORTS_API", "SPORTS_SCHED_TABLE", "SPORTS_SCHED_CATCHUP_1222"):
        monkeypatch.setenv(flag, "1")
    monkeypatch.delenv("SPORTS_SCHED_KALSHI_TURN", raising=False)
    monkeypatch.setattr(s, "JOBS", {})
    monkeypatch.setattr(s, "STATS", copy.deepcopy(s.STATS))
    monkeypatch.setattr(s, "_model_code", lambda: "fixed")
    clock = SimpleNamespace(t=BOOT, hold=False, cycle=dict(checked_at=CHECKED, state="deferred", next_retry=0.))
    monkeypatch.setattr(kalshi_cycle, "last_cycle", lambda: clock.cycle)
    monkeypatch.setattr(kalshi_window, "waiting", lambda *a: clock.hold)
    spec = dict(argv=["never"], every_s=3600, timeout_s=900, flag="SPORTS_API",
                cap_mb=432, cls=s.HEAVY, prio=3, first_s=14, locks=("canonical",))
    jobs = {K: spec, MODEL: dict(spec, cls=s.EXCLUSIVE)}
    rec = {"ok": OK, "due": DUE, "deferred_at": DONE}
    table = tmp_path / s.TABLE_FILE
    runs = tmp_path / "runs.json"

    def boot(reset=False, recent=(11.9,12.7,13.5), **changes):
        if reset:
            table.write_text(json.dumps({"v":1, "at":BOOT-30, "jobs":{K:dict(rec, **changes)}}))
            runs.write_text(json.dumps({K:recent}))
        return s.Scheduler(jobs=jobs, budget=1200, now=lambda:clock.t, snap_root=tmp_path, runs_path=runs)
    return clock, boot, table


def test_original_age_and_normal_boot_survive_multiple_restarts(pending, monkeypatch):
    clock, boot, table = pending
    sch = boot(True)
    for t in (BOOT+420, DUE-20, DUE+30):
        before = s.JOBS[K]
        assert before["last_ok_at"] == OK and not before["last_exit"] and not before["starts"]
        assert before["next_start"] == clock.t+14
        clock.t = t
        assert K in sch.due()  # startup is neither accelerated nor postponed
        assert sch._urgency(K,t) is None
        assert not sch._kalshi_before(MODEL,set(sch.due()),t)
        sch._save_table(t,force=True)
        sch._save_carry(t,force=True)
        row = json.loads(table.read_text())["jobs"][K]
        assert (row["due"],row["deferred_at"]) == (DUE,DONE)
        clock.t += 1
        sch = boot()
    starts = []
    monkeypatch.setattr(sch, "start", starts.append)
    clock.t=DUE+119.99
    assert not sch._kalshi_before(MODEL,set(sch.due()),clock.t)
    clock.t=DUE+120
    clock.hold=True
    assert K not in sch.due() and not sch._kalshi_before(MODEL,set(sch.due()),clock.t)
    clock.hold=False
    assert sch._kalshi_before(MODEL,set(sch.due()),clock.t)
    assert not sch._kalshi_before(MODEL,set(sch.due()),clock.t)
    assert starts==[K]
    clock.t=DUE+299.99
    assert sch._urgency(K,clock.t) is None
    clock.t=DUE+300
    assert sch._urgency(K,clock.t)=="starved"
    clock.t=DONE+7200
    assert not sch._deferred_kalshi(s.JOBS[K],clock.t) and sch._starve_after(K)>300
    sch._save_table(clock.t,force=True)
    assert not json.loads(table.read_text())["jobs"][K]["deferred_at"]


@pytest.mark.parametrize("fail", [False,True])
def test_earlier_normal_start_or_spawn_failure_consumes_receipt(pending,monkeypatch,fail):
    clock, boot, _ = pending
    sch=boot(True)
    assert s.JOBS[K].get("deferred_carry_at")==DONE
    def spawn(spec):
        if fail:
            raise OSError("busy")
        return SimpleNamespace(pid=19)
    monkeypatch.setattr(s,"spawn",spawn)
    clock.t += 50
    sch.start(K)
    assert not s.JOBS[K].get("deferred_carry_at")
    sch._save_table(clock.t,force=True)
    clock.t = DUE+300
    later=boot()
    assert not later._deferred_kalshi(s.JOBS[K],clock.t) and later._starve_after(K)>300


@pytest.mark.parametrize("change,recent,cycle", [
    ({"started":BOOT-100},[10]*3,{}),({"cuts":1},[10]*3,{}),({"ok":DONE+1},[10]*3,{}),
    ({"deferred_at":True},[10]*3,{}),({"due":DONE+7201},[10]*3,{}),({"ok":"?"},[10]*3,{}),
    ({},[10,10,61],{}),({},[10],{}),({},[10]*3,{"next_retry":False}),({},[10]*3,{"next_retry":DONE+360}),
    ({},[10]*3,{"checked_at":DONE+1}),({},[10]*3,{"state":"failed"}),({},[10]*3,{"checked_at":DONE-22})])
def test_no_early_inheritance_without_complete_proof(pending,change,recent,cycle):
    clock,boot,_ = pending
    clock.cycle.update(cycle)
    sch=boot(True,recent,**change)
    assert not s.JOBS[K].get("deferred_carry_at")
    assert sch._starve_after(K)>300


@pytest.mark.parametrize("case", ["receipt_replaced","ok","retry","bad_datum","optout","marker","spawn"])
def test_second_boot_rechecks_the_same_pending_job(pending,monkeypatch,case):
    clock, boot, table = pending
    sch = boot(True)
    clock.t = DUE-150
    sch._save_table(clock.t,force=True)
    data=json.loads(table.read_text())
    assert data["jobs"][K]["deferred_at"] == DONE
    if case=="receipt_replaced":
        clock.cycle["checked_at"] = clock.t
    elif case=="ok":
        clock.cycle["state"]="complete"
    elif case=="retry":
        clock.cycle["next_retry"]=DUE
    elif case=="bad_datum":
        clock.cycle={}
    elif case=="optout":
        monkeypatch.setenv("SPORTS_SCHED_CATCHUP_1222","0")
    elif case=="marker":
        data["jobs"][K]["due"]-=120
        table.write_text(json.dumps(data))
    elif case=="spawn":
        clock.t+=1
        again=boot()
        def fail(spec):
            raise OSError("no child")
        monkeypatch.setattr(s, "spawn", fail)
        clock.t+=20
        again.start(K)
        again._save_table(clock.t,force=True)
    clock.t=DUE+330
    checked=boot()
    assert not s.JOBS[K].get("deferred_carry_at")
    assert checked._starve_after(K)>300
    clock.t+=150
    assert not checked._kalshi_before(MODEL,set(checked.due()),clock.t)


def test_single_boot_turn_uses_original_due_and_respects_optout(pending,monkeypatch):
    clock, boot, table = pending
    sch = boot(True)
    starts=[]
    monkeypatch.setattr(sch,"start",starts.append)
    for offset in (-1, 0, 119.99):
        clock.t=DUE+offset
        assert K in sch.due()
        assert sch._urgency(K,clock.t) is None
        assert not sch._kalshi_before(MODEL,set(sch.due()),clock.t)
    clock.t=DUE+120
    monkeypatch.setenv("SPORTS_SCHED_KALSHI_TURN","0")
    assert not sch._kalshi_before(MODEL,set(sch.due()),clock.t)
    monkeypatch.delenv("SPORTS_SCHED_KALSHI_TURN")
    assert sch._kalshi_before(MODEL,set(sch.due()),clock.t) and starts==[K]
    clock.t=DUE+299.99
    assert sch._urgency(K,clock.t) is None
    clock.t=DUE+300
    assert sch._urgency(K,clock.t)=="starved"
    assert s.JOBS[K]["next_start"]==BOOT+14 and s.JOBS[K]["last_ok_at"]==OK
