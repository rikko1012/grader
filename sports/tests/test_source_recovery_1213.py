"""Live feed shapes, abbreviated to public fields. Regression tests for December 13."""
import json
from datetime import date,datetime,timezone,timedelta
from types import SimpleNamespace

import pytest
import requests

from sports.new_sports import (archive, cod_recovery, collect, esports_discover, identity, member, member_research,
                               priority, store, vlr_priority)


NOW=datetime(2026,12,13,2,tzinfo=timezone.utc)
ISO=NOW.isoformat()


def matches():
    at="2026-12-13T08:00:00+00:00"
    teams=[{"id":"17167","aliases":["Xipto Esports","XIP"]},{"id":"623","aliases":["Sharper Esports","SP"]}]
    e={"sport":"valorant","source":"vlr","id":"valorant:vlr:798090","observed_at":ISO,"start":at,
       "teams":teams,"status":"scheduled"}
    players=[dict(sport="valorant",event_id=e["id"],team_id=t["id"],observed_at=ISO,id="valorant:vlr:"+str(i+j),
                  name="PTC" if i+j==10 else str(i+j)) for i,t in zip((0,10),teams) for j in range(5)]
    offer={"sport":"valorant","platform":"underdog","event_id":"valorant:underdog:295093",
           "player_id":"valorant:underdog:p","team":"SPE","opponent":"XE","team_name":"Sharper Esports",
           "opponent_name":"Xipto Esports","teams":["SPE","XE"],"start":at,"player":"PTC"}
    return e,players,offer


def test_both_full_names_and_one_player_no_fuzzy_match():
    e,p,o=matches()
    def check(row,events=None):
        return identity.resolve(row,events or [e],p,now=ISO)["resolved"]
    assert check(o)
    assert not check(dict(o,opponent_name="Xipto Esports Academy"))
    assert not check(dict(o,player="PTC2"))
    assert not check(dict(o,teams=["SPE","OTHER"]))
    assert not check(dict(o,team_name="Sharper Academy"))
    assert not check(o,[e,dict(e,id="valorant:vlr:7",teams=[{"id":"9","aliases":["XE"]},e["teams"][1]])])
    assert not check(dict(o,opponent_name=""))


def test_other_clock_is_research_only_and_must_be_unique():
    e,p,o=matches()
    late=dict(o,start="2026-12-13T09:30:00Z")
    assert not identity.resolve(late,[e],p,now=ISO)["resolved"]
    proof=member_research._vlr_research(late,[e],p,ISO)
    assert proof["player_id"]=="valorant:vlr:10" and "resolved" not in proof
    assert not member_research._vlr_research(late,[e],p[:-1],ISO)
    assert not member_research._vlr_research(late,[e,dict(e,id="valorant:vlr:999")],p,ISO)
    assert not member_research._vlr_research(late,[e],p,e["start"])
    assert not member_research._vlr_research(dict(late,start="2026-12-13T10:00:01Z"),[e],p,ISO)


def test_related_only_visible_results_with_local_paths_and_own_budget(tmp_path,monkeypatch):
    html='<div class="match-histories">'+''.join(
        f'<a class="match-histories-item" href="{u}"></a>' for u in
        ['/123/match','/123/match','/789/other-match','/798090/current','https://other.org/1/z','//elsewhere','/45/a/../x']
    )+'</div><a href="/321/discussion">Post</a>'
    items=vlr_priority.related(html,'798090')
    assert items==['/123/match','/789/other-match']
    directory=tmp_path/'valorant'
    u=directory/'upcoming'
    e,p,_=matches()
    archive.save(u/'index.json',{'observed_at':ISO,'ids':['798090']})
    archive.save(u/'798090.json',{'event':e,'players':p,'related':items})
    assert len(vlr_priority.missing(directory,1,now=NOW))==1
    store.coverage(directory/'history.db','123',ISO,20)
    assert vlr_priority.missing(directory,2,now=NOW)==[('https://www.vlr.gg/789/other-match',{'id':'789'})]
    assert not vlr_priority.missing(directory,2,now=NOW+timedelta(hours=7))
    calls=[]
    monkeypatch.setattr(vlr_priority,'missing',lambda *a:[('https://www.vlr.gg/789/other-match',{'id':'789'})])
    monkeypatch.setattr(collect,'targets',lambda *a,**k:[('example',{'id':'1'})])
    def receive(sport,day,root,lim,*a,**kw):
        calls.append((lim,kw['cursor_name']))
        return {'cycle_complete':False,'new_rows':2,'errors':[],'fetched':1}
    monkeypatch.setattr(collect,'collect',receive)
    r=archive.batch('valorant',NOW.date(),tmp_path,4,client=object())
    assert calls==[(1,'vlr-related'),(3,'archive-1')]
    assert r['new_rows']==4


def _cod(mid=1):
    return dict(id=mid,team_1_id=1,team_2_id=2,status='complete',team_1_score=3,team_2_score=1,
                datetime="2026-12-11T01:00:00+00:00")


def _row(i,m,mid=1):
    return {'player_id':f'cod:breakingpoint:{i}','sport':'cod','source':'breakingpoint',
            'event_id':f'cod:breakingpoint:{mid}','team':1+i//4,'opponent':2-i//4,
            'start':_cod()['datetime'],'observed_at':"2026-12-11T03:00:00Z",
            'known_at':"2026-12-11T03:00:00Z",'scope':'map'+str(m),'stats':{'kills':10},
            'context':{'map_position':m,'completed':True,'title_id':15}}


def _http(code):
    return requests.HTTPError(response=SimpleNamespace(status_code=code))


def test_missing_correction_page_does_not_block_real_new_game(tmp_path,monkeypatch):
    path=tmp_path/'cod'/'history.db'
    rows=[_row(i,m) for i in range(8) for m in range(1,5)]
    store.append(path,rows[:-1])
    assert not cod_recovery.already_complete(path,_cod())
    store.append(path,rows[-1:])
    assert cod_recovery.already_complete(path,_cod())
    assert not cod_recovery.already_complete(path,dict(_cod(),team_2_score=2))
    assert not cod_recovery.already_complete(path,dict(_cod(),team_2_id=9))
    def fetch(url):
        if url!='good':raise _http(404)
        return 'game'
    monkeypatch.setattr(collect.history,'cod_match',lambda *a:[_row(0,1,2)])
    r=collect.collect('cod',NOW.date(),tmp_path,3,SimpleNamespace(get=fetch),
                      target_list=[('gone',_cod()),('good',_cod(2)),('unknown',_cod(3)),('next',_cod(4))])
    assert r['fetched']==1 and r['new_rows']==1 and not r['cycle_complete']
    assert [d['event'] for d in r['deferred_corrections']]==['1']
    assert [d['event'] for d in r['errors']]==['3']
    assert json.loads((path.parent/'cursors'/'recent.json').read_text())['offset']==3
    assert len(store.history(path,'cod','cod:breakingpoint:0'))==5


@pytest.mark.parametrize('code',[403,429,500])
def test_source_limits_propagate_without_skipping(tmp_path,code):
    def get(url):raise _http(code)
    with pytest.raises(requests.HTTPError):
        collect.collect('cod',NOW.date(),tmp_path,1,SimpleNamespace(get=get),target_list=[('x',_cod())])
    assert not (tmp_path/'cod'/'cursors'/'recent.json').exists()


def test_empty_status_agrees_with_ops_without_extending_a_single_quote(tmp_path,monkeypatch):
    monkeypatch.setenv('SCOUT_NEW_SPORTS_EMPTY_BACKOFF','1')
    root=tmp_path/'cod'
    b=dict(sport='cod',built_at=ISO,offers=[],received=0)
    s=dict(platform='prizepicks',sport='cod',status='captured',checked_at=NOW.timestamp(),offers=0,received=0)
    def state(age):
        archive.save(root/'offers.json',b)
        archive.save(root/'quote-status.json',s)
        feeds={}
        assert not member.read_offers(tmp_path,'cod',NOW+timedelta(seconds=age),{},feeds)
        return feeds['prizepicks']['state']
    assert state(950)=='ok' and state(1201)=='stale'
    s['status']='failed'
    assert state(950)=='stale'
    s['status']='captured';b['offers']=[{'offer_id':'x'}]
    assert state(305)=='stale'


def test_hockey_budget_includes_goalie_report(tmp_path,monkeypatch):
    calls=[]
    class Client:
        def __init__(self,budget):calls.append(budget)
        def get(self,url):return '{"games":[]}'
    monkeypatch.setattr(collect,'Client',Client)
    monkeypatch.setattr(priority.discover,'load',lambda *a:([{'teams':[{'id':'2','aliases':['NYR']}],
        'context':{'season':'20262027'}}],[]))
    priority.batch('nhl',date(2026,12,12),tmp_path,4)
    assert calls==[6]
