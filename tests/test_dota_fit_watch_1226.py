"""Owner-only Dota fit checks. A recent forecast pass cannot date the model."""
import json
import sys
from types import SimpleNamespace

import pytest

import site_watch as watch

NOW = 1_798_283_465
H = 3600


def observe(*, state=None, age=H, line_count=30, old_source=False, up_s=4*H, last=None):
    stamp = watch._iso(NOW-60)
    current = dict(finished_at=stamp,ok_at=stamp,listed={
        "prizepicks":dict(offers=line_count,read_at=stamp),
        "underdog":dict(offers=0,read_at=stamp)})
    current.update(last or {})
    return dict(up_s=up_s,checks=dict(at=stamp,checks={
                 "dota_history":dict(age_s=90 if not old_source else 10000,warn_s=300),
                 "dota_capture_prizepicks":dict(age_s=12,warn_s=300)}),
                dota_fit=dict(fit=state or {}, last=current,
                              bundle={} if age is None else dict(fit_at=watch._iso(NOW-age))))


def seen(facts):
    return watch.judge(facts,watch.fresh_state(),NOW)["dota_model"]


def failed(**kw):
    return dict(dict(state="failed",failures=14,reason="interrupted",failed_at=NOW-1800),**kw)


def test_recent_pass_and_capture_cannot_hide_a_failed_fit_or_its_backoff():
    facts=observe(state=failed(),age=None,last={"fit_backoff":{"failures":14,"wait_s":6*H}})
    row=seen(facts)
    assert row.level=="look" and "14" in row.note and "interrupted" in row.note
    assert "5 h 30 min" in row.note
    assert seen(dict(facts,up_s=50)).level=="look"
    row=seen(observe(state=failed(),old_source=True))
    assert row.level=="look" and "14" in row.note and "match data" in row.note


@pytest.mark.parametrize("age",[None, 12*H+1, -1200])
def test_active_model_requires_a_recent_saved_fit_even_with_fresh_passes(age):
    row=seen(observe(age=age))
    assert row.level=="look" and "training" in row.note.lower()


@pytest.mark.parametrize("case",["disabled","idle","zero","normal","initial","deferred",
                                 "refresh","recent","restored","fresh_clock","idle_old"])
def test_no_false_alarms_on_idle_first_pass_or_healthy_retry(case):
    facts=observe()
    if case=="disabled":
        facts.pop("dota_fit")
    if case=="idle":
        facts=observe(age=72*H,line_count=0,last=dict(idle=True))
    if case=="idle_old":
        facts=observe(age=72*H,line_count=0,last=dict(idle=True),state=failed())
    if case=="zero":
        facts=observe(age=None,line_count=0)
    if case=="normal":
        facts=observe(age=None,state=dict(state="running",started_at=NOW-1200))
    if case=="initial":
        facts=observe(age=None,up_s=120)
    if case=="deferred":
        facts=observe(age=6*H+20*60,state=failed(reason="memory_admission",failures=0))
    if case=="refresh":
        facts=observe(age=6*H+29*60)
    if case=="recent":
        facts=observe(age=H,state=dict(state="ok",ok_at=NOW-H))
    if case=="restored":
        facts=observe(age=120,state=dict(state="ok",ok_at=NOW-120),
                      last=dict(fit_backoff=dict(failures=14,wait_s=6*H)))
    if case=="fresh_clock":
        facts=observe(age=None,state=dict(state="ok",ok_at=NOW-120))
    assert seen(facts).level=="good"


def test_stalled_retry_and_incomplete_status_are_visible():
    row=seen(observe(state=dict(state="running",started_at=NOW-H)))
    assert row.level=="look" and watch.age_text(H) in row.note
    assert seen(observe(age=36*H,state=failed(reason="memory_admission",failures=0))).level=="look"
    assert seen(observe(age=None,last=dict(fit_backoff=dict(failures=2,wait_s=H)))).level=="look"
    # A failed read and an actively listed board cannot prove that training is idle.
    bad=observe(age=36*H,line_count=0)
    bad["dota_fit"]["last"]["listed"]["prizepicks"]["read_at"]=None
    assert seen(bad).level=="look"
    bad["dota_fit"]["last"]["idle"]=True
    bad["dota_fit"]["last"]["listed"]["prizepicks"]["read_at"]=watch._iso(NOW-2*H)
    bad["dota_fit"]["last"]["listed"]["underdog"]["read_at"]=None
    assert seen(bad).level=="look"
    active=observe(age=36*H,line_count=0,last=dict(idle=True))
    active["coverage"]={"dota":dict(state="read",at=NOW-10,counts=dict(listed=50))}
    assert seen(active).level=="look"


def test_failure_text_stays_private_and_cannot_cause_a_restart(monkeypatch):
    private="PRIVATE-DETAILS"
    facts=observe(state=failed(reason=private))
    row=seen(facts)
    assert row.level=="look" and "14" in row.note and private not in row.note
    state=watch.fresh_state()
    for i in range(5):
        assert not watch.update(state,{"dota_model":row},NOW+i*300,repairs=True)
    assert not state["open"] and not state["told"]
    monkeypatch.setitem(watch._MEM,"state",state)
    watch._publish()
    view=watch.public(now=NOW+1500)
    assert "dota_model" not in str(view) and "training" not in str(view) and private not in str(view)
    assert "dota_model" not in watch.WORKERS


def test_bounded_read_only_files_and_direct_marker_precedence(tmp_path,monkeypatch):
    worker=SimpleNamespace(enabled=lambda:True, cap=SimpleNamespace(journal_dir=lambda:tmp_path))
    monkeypatch.setitem(sys.modules,"dota_forecast_worker",worker)
    cache=tmp_path/"cache"
    watch._dota_fit_report()
    assert not cache.exists()
    cache.mkdir()
    (tmp_path/"status.json").write_text(json.dumps(dict(last_pass=observe()["dota_fit"]["last"],fit_state=failed())))
    (cache/"fit_state.json").write_text(json.dumps(dict(state="ok",ok_at=NOW-60)))
    (cache/"bundle_current.json").write_text(json.dumps(dict(file="untrusted.json",fit_at=watch._iso(NOW-60))))
    assert seen(dict(observe(),dota_fit=watch._dota_fit_report())).level=="good"
    (cache/"fit_state.json").write_text("x"*9000)
    # The new saved bundle postdates the stale failure in the status file.
    assert seen(dict(observe(),dota_fit=watch._dota_fit_report())).level=="good"
    (cache/"bundle_current.json").write_text(json.dumps(dict(fit_at=watch._iso(NOW-H))))
    assert seen(dict(observe(),dota_fit=watch._dota_fit_report())).level=="look"
    (cache/"fit_state.json").write_text(json.dumps({"unknown":"schema"}))
    assert seen(dict(observe(),dota_fit=watch._dota_fit_report())).level=="look"
    (tmp_path/"status.json").write_text("x"*100000)
    (cache/"bundle_current.json").write_text("{")
    assert seen(dict(observe(),dota_fit=watch._dota_fit_report())).level=="look"
    monkeypatch.setattr(worker,"enabled",lambda:False)
    assert not watch._dota_fit_report()


def test_actual_gather_picks_up_failure_and_recovery_without_reading_older_messages(tmp_path,monkeypatch):
    worker=SimpleNamespace(enabled=lambda:True,cap=SimpleNamespace(journal_dir=lambda:tmp_path))
    monkeypatch.setitem(sys.modules,"dota_forecast_worker",worker)
    monkeypatch.setitem(sys.modules,"book_providers",SimpleNamespace(health=lambda t:[]))
    monkeypatch.setitem(sys.modules,"cs2_line_watch",SimpleNamespace(report=lambda *args:{}))
    monkeypatch.delenv("SPORTS_API_BASE",raising=False)
    monkeypatch.setattr(watch,"_read_checks_doc",lambda *args:observe()["checks"])
    for name in ("_board_totals","_site_jobs","_walkovers","_map_status","_failing",
                 "_audit","_memory","_routes","_people","_counts"):
        monkeypatch.setattr(watch,name,lambda *args:{})
    cache=tmp_path/"cache"
    cache.mkdir()
    last=observe(last={"fit_backoff":dict(failures=14,wait_s=21600)})["dota_fit"]["last"]
    (tmp_path/"status.json").write_text(json.dumps(dict(last_pass=last,fit_state=failed())))
    server=SimpleNamespace(STATS={"since":NOW-3*H})
    assert seen(watch.gather(server,NOW)).level=="look"
    (cache/"fit_state.json").write_text(json.dumps(dict(state="ok",ok_at=NOW-3)))
    assert seen(watch.gather(server,NOW)).level=="good"
