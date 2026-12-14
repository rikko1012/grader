"""Failed lookups cannot consume every refresh or hide partial dates."""
from datetime import datetime, timedelta, timezone
import json
import re

import pytest

from sports import expansion_history as h, expansion_retries as retries, net
from sports.tests.test_expansion_killswitch_1118 import _slate, _getter


def test_two_roster_failures_give_next_teams_their_turn_and_retry(tmp_path):
    catalog = _slate(tmp_path,[1,2,3,4],[])
    calls = []
    state = {}
    def wrong(url,params):
        calls.append(url)
        return {"team":{"id":"258"}, "athletes":[{"id":"fake","displayName":"XX"}]}
    def run(gen):
        return h.collect_soccer_teams(catalog,gen,lambda *args:True,tmp_path,'base',slate=state)
    assert run(wrong)==["ValueError","ValueError"]
    assert len(calls)==2
    assert [v['subject'] for v in state['source_errors']]==["1","2"]
    assert all(v.get("reason")=="wrong_roster_team"for v in state["source_errors"])
    calls.clear()
    assert run(_getter(calls))==[]
    assert [u.split("/teams/")[-1].split("/")[0] for u in calls]==["3","3","4","4"]
    calls.clear()
    h.first_rosters(catalog,_getter(calls),tmp_path)
    assert calls==[]
    path=tmp_path/"team-history-state.json"
    state_file=json.loads(path.read_text())
    for value in state_file.values():
        assert "fake" not in str(value)
        if "failed_at" in value:
            value["failed_at"]=(datetime.now(timezone.utc)-timedelta(minutes=11)).isoformat()
    h.atomic_json(path,state_file)
    assert run(_getter(calls))==[]
    assert [u.split("/teams/")[-1].split("/")[0] for u in calls]==["1","1","2","2"]
    assert all("failed_at" not in x and x["checked_at"] for x in json.loads(path.read_text()).values())


def test_failed_schedule_keeps_confirmed_roster(tmp_path):
    catalog=_slate(tmp_path,[1,2],[])
    calls=[]
    slate={}
    def get(url,params):
        calls.append(url)
        tid=re.search(r"/teams/(\d+)/",url)[1]
        if url.endswith('/schedule'):
            raise net.HttpError(404,url,"must never log this")
        return {'team':{'id':tid},'athletes':[{'id':tid,'displayName':'Test'}]}
    assert h.collect_soccer_teams(catalog,get,lambda *args:True,tmp_path,'base',slate=slate)==["HttpError","HttpError"]
    assert len(calls)==4
    entry=slate["source_errors"][0]
    assert entry==dict(stage="schedule",competition="bra.1",type="HttpError",subject="1",http=404,deferred=False)
    assert "must never" not in str(slate["source_errors"])
    calls.clear()
    assert h.collect_soccer_teams(catalog,get,lambda *args:True,tmp_path,'base',slate=slate)==[]
    assert calls==[]
    saved=json.loads((tmp_path/'team-history-state.json').read_text())
    assert all(v['players'] and 'schedule_checked_at'not in v for v in saved.values())


def test_first_attempt_survives_other_pass_but_budget_does_not_mark_attempt(tmp_path):
    catalog=_slate(tmp_path,[1,2],[])
    calls=[]
    def wrong(url,params):
        calls.append(url)
        raise ValueError("roster team mismatch")
    with pytest.raises(StopIteration):
        h.first_rosters(catalog,_getter(calls,cap=0),tmp_path)
    assert json.loads((tmp_path/'team-history-state.json').read_text())=={}
    assert h.first_rosters(catalog,wrong,tmp_path)==["ValueError","ValueError"]
    assert len(calls)==2
    h.collect_soccer_teams(catalog,wrong,lambda *a:None,tmp_path,'new')
    assert h.first_rosters(catalog,wrong,tmp_path)==[]
    assert len(calls)==2


def test_global_throttle_does_not_penalize_identity_or_expose_transport_values():
    now=datetime.now(timezone.utc)
    state={}
    for i in range(19):
        exc=net.HttpError(429,"https://host.invalid/a?token=hidden","sensitive",not_before=now.timestamp()+60,held=True)
        saved={}
        retries.note(state,"scoreboard","https://host.invalid","untrusted",exc)
        retries.failed(saved,now,exc)
        assert saved=={}
    assert len(state["source_errors"])==12
    assert all(x["deferred"] and x["http"]==429 for x in state['source_errors'])
    assert "hidden" not in str(state) and "sensitive" not in str(state) and "host.invalid" not in str(state)


def test_wait_has_ceiling_and_no_permanent_failure():
    v={}
    now=datetime.now(timezone.utc)
    for minutes in [10,20,40,60,60]:
        retries.failed(v,now,ValueError("issue"))
        assert retries.waiting(v,now+timedelta(minutes=minutes,seconds=-1))
        now+=timedelta(minutes=minutes)
        assert not retries.waiting(v,now)
    assert not retries.keep({'team':v},now+timedelta(days=2))
    assert not retries.waiting({'failed_at':None,'failures':'bad'},now)


@pytest.mark.parametrize("sport", ["soccer","tennis"])
def test_failed_first_scoreboard_survives_later_dates_in_owner_report(tmp_path, monkeypatch, sport):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("sports.expansion_collect.PHASES", {"soccer": (), "tennis": ()})
    monkeypatch.setattr("sports.expansion_collect.graded_inline", lambda *a, **k: [])
    monkeypatch.setattr("sports.expansion_research.publish", lambda *a, **k: {})
    monkeypatch.setattr("sports.expansion_challenger.collect",lambda *a,**k:[])
    monkeypatch.setattr("sports.soccer_lineups.collect",lambda *a, **k:{},raising=False)
    calls=[]
    def get(sport, url, params, **kwargs):
        calls.append(params)
        if len(calls)==1:
            raise net.HttpError(502,url,"server response body")
        return {"events":[]}
    monkeypatch.setattr("sports.expansion_sources.get_json",get)
    out=h.collect(sport, max_requests=12)
    assert out["phases"]=={"live":"partial","backfill":"ok"}
    assert len(calls)>1
    report=h.history_run_status(tmp_path/sport)
    assert report["source_errors"]==[dict(stage="scoreboard",competition="all"if sport=="soccer"else"atp",
        type="HttpError",subject=calls[0]["dates"],http=502,deferred=False)]
    assert "server response" not in str(report)
