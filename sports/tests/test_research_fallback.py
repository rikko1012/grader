"""Offline admission, publication and exclusion in the existing Sports child processes."""
import json
import time

import pytest

from sports import prebuilt, research_publish as pub, scheduler, service
from sports.new_sports import handoff


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(pub.config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(service, "apply_default_flags", lambda: None)
    monkeypatch.setenv("SPORTS_API", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_NEW_SPORTS_IMPORT", "0")
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_SNAPSHOT", "0")
    monkeypatch.delenv("_SCOUT_RESEARCH_WINDOW", raising=False)
    monkeypatch.setattr(pub, "_rss_mb", lambda: 60)


def child(monkeypatch, timeout=120, cap=160):
    spec = dict(scheduler.default_jobs()["prebuilt"],timeout_s=timeout, cap_mb=cap)
    env = scheduler._child_env(spec)
    if "_SCOUT_RESEARCH_WINDOW" in env:
        monkeypatch.setenv("_SCOUT_RESEARCH_WINDOW", env["_SCOUT_RESEARCH_WINDOW"])
    return env


def test_only_prebuilt_gets_a_window_without_adding_a_job(monkeypatch):
    jobs = scheduler.default_jobs()
    assert "new-sports-import" not in jobs
    assert "_SCOUT_RESEARCH_WINDOW" in child(monkeypatch)
    for name, spec in jobs.items():
        if name != "prebuilt":
            assert "_SCOUT_RESEARCH_WINDOW" not in scheduler._child_env(spec)
    for var, off in (("SCOUT_NEW_SPORTS_IMPORT","1"), ("SCOUT_RESEARCH_1220","0"), ("SPORTS_API","0")):
        with monkeypatch.context() as m:
            m.setenv(var, off)
            assert "_SCOUT_RESEARCH_WINDOW" not in scheduler._child_env(jobs["prebuilt"])
    monkeypatch.setenv("SCOUT_RESEARCH_1220","0")
    assert jobs == scheduler.default_jobs()


def test_tail_respects_override_and_short_windows(monkeypatch):
    calls = []
    monkeypatch.setattr(pub,"run",lambda **kw: calls.append(kw) or {})
    assert pub.after_snapshots() is None
    child(monkeypatch,timeout=18,cap=120)
    assert pub.after_snapshots()["state"] == "skipped_time"
    child(monkeypatch,timeout=120,cap=85)
    assert pub.after_snapshots()["state"] == "skipped_memory"
    child(monkeypatch,timeout=120,cap=160)
    monkeypatch.setattr(pub,"_rss_mb",lambda:None)
    assert pub.after_snapshots()["state"] == "skipped_memory"
    assert not calls
    monkeypatch.setattr(pub,"_rss_mb",lambda:100)
    pub.after_snapshots()
    assert len(calls)==1 and 4<=calls[0]["seconds"]<=9
    assert calls[0]["rss_limit_mb"]<=136 and calls[0]["visible_only"] is True


@pytest.mark.parametrize("marker",["invalid","1|two","inf|200","-5|nan"])
def test_malformed_or_non_finite_window_is_inactive(monkeypatch,marker):
    monkeypatch.setenv("_SCOUT_RESEARCH_WINDOW",marker)
    monkeypatch.setattr(pub,"run",lambda **kw: pytest.fail("invalid admission marker"))
    assert pub.after_snapshots() is None


def test_live_clock_and_memory_override_are_inherited(monkeypatch):
    monkeypatch.setenv("SPORTS_JOB_PREBUILT_TIMEOUT_S","45")
    monkeypatch.setenv("SPORTS_JOB_PREBUILT_CAP_MB","117")
    start = time.monotonic()
    marker = scheduler._child_env(scheduler.default_jobs()["prebuilt"])["_SCOUT_RESEARCH_WINDOW"]
    deadline,cap = map(float,marker.split("|"))
    assert start+45<=deadline<=time.monotonic()+45 and cap==117
    monkeypatch.setenv("_SCOUT_RESEARCH_WINDOW",marker)
    # Simulate a slow primary task. It consumes the only available slot.
    monkeypatch.setattr(pub.time,"monotonic",lambda:deadline-16)
    assert pub.after_snapshots()["state"]=="skipped_time"


@pytest.mark.parametrize("flag,value",[
    ("SCOUT_NEW_SPORTS_IMPORT","1"), ("SCOUT_RESEARCH_1220","0"), ("SPORTS_API","0"),
])
def test_tail_rechecks_flags_in_child(monkeypatch,flag,value):
    child(monkeypatch)
    monkeypatch.setenv(flag,value)
    monkeypatch.setattr(pub,"run",lambda **kw:pytest.fail("disabled tail ran"))
    assert pub.after_snapshots() is None
    assert not pub.folder().exists()


def test_successful_full_scheduled_build_only_and_unmodified_exit(monkeypatch,capsys):
    calls=[]
    result={"a":{"ok":True}}
    monkeypatch.setattr(prebuilt, "build", lambda names: result)
    def fail():
        calls.append(True)
        raise RuntimeError("private details")
    monkeypatch.setattr(pub,"after_snapshots",fail)
    def invoke(args, status):
        with pytest.raises(SystemExit) as done:
            service.main(args)
        assert done.value.code==status
        out = capsys.readouterr()
        assert json.loads(out.out)==result and "private details" not in out.err
    invoke(["snapshots"],0)
    child(monkeypatch)
    invoke(["snapshots","one"],0)
    result["a"]["ok"]=False
    invoke(["snapshots"],1)
    assert calls==[]
    result["a"]["ok"]=True
    invoke(["snapshots"],0)
    assert calls==[True]


def test_importer_owns_publication_when_member_snapshots_off(monkeypatch,capsys):
    monkeypatch.setenv("SCOUT_NEW_SPORTS_IMPORT","1")
    assert "_SCOUT_RESEARCH_WINDOW" not in child(monkeypatch)
    seen=[]
    monkeypatch.setattr(pub,"run",lambda **kw:seen.append(kw) or {"nba":"published"})
    monkeypatch.setattr(handoff,"drain",lambda *args:{"errors":0,"applied":0})
    handoff.main()
    assert json.loads(capsys.readouterr().out)["research"]["attempts"]=={"nba":"published"}
    assert len(seen)==1 and seen[0]["visible_only"] is True
    monkeypatch.setattr(handoff,"drain",lambda *args:{"errors":0,"applied":1})
    handoff.main()
    assert json.loads(capsys.readouterr().out)["research"]["state"]=="skipped_import"
    assert len(seen)==1


def test_other_process_lease_and_thread_guard_never_wait(monkeypatch):
    child(monkeypatch)
    pub.folder().mkdir()
    calls = []
    monkeypatch.setattr(pub,"_publish", lambda *a, **kw: calls.append(True) or {"nba":"published"})
    with (pub.folder()/".publisher.lock").open("a+b") as held:
        assert pub._claim(held)
        start = time.monotonic()
        assert pub.run(8)=={}
        assert pub.after_snapshots()["attempts"]=={}
        assert time.monotonic()-start<1
    with pub._WRITER:
        assert pub.run(8)=={}
    assert not calls and pub.run(8)=={"nba":"published"} and len(calls)==1


def test_only_visible_sports_publish_and_no_duplicate_refresh(monkeypatch):
    from sports import research_catalog
    from offer_contracts.research import Catalog
    child(monkeypatch)
    monkeypatch.setattr(pub,"SPORTS",("nfl","wnba","soccer"))
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_WNBA","0")
    monkeypatch.setenv("SCOUT_SOCCER_ENABLED","0")
    seen=[]
    def build(sp,at,deadline,zones,guard):
        guard()
        seen.append(sp)
        assert time.monotonic()<deadline<=time.monotonic()+9
        catalog = Catalog(sp,at,"Fixture")
        catalog.add("p","Athlete","A","B","WR","g",at-3600,{"rec":1})
        return catalog.finish()
    monkeypatch.setattr(research_catalog,"build",build)
    first=pub.after_snapshots()
    assert first["attempts"]=={"nfl":"published"} and list(first["published_at"])==["nfl"]
    original=(pub.folder()/"nfl.json").read_bytes()
    assert pub.after_snapshots()["attempts"]=={} and seen==["nfl"]
    assert (pub.folder()/"nfl.json").read_bytes()==original
