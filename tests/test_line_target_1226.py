"""Targets are saved alert filters. Baseline, revisions and consent still belong to the existing worker."""
from datetime import datetime

import pytest
import workspace_alerts as a
from tests.test_workspace_alerts import row, setup


NOW = datetime.fromisoformat('2026-12-26T12:00:00+00:00').timestamp()


def fixture(side='over'):
    r=row(sport='soccer')
    r['event'].update(competition='esp.1')
    r['market'].update(stat='shots', stat_label='Shots', period='full', line_type='standard')
    r['offer'].update(over={'offered': True}, under={'offered': True}, line=3.5)
    r['scout'].update(side=side)
    f=dict(sport='soccer', book='underdog', stat='soccer|shots', game='soccer|e', side=side,
           lineTarget=dict(v=1, player='p', period='full', limit=3.5))
    return r,f


def expect(r,f,expected):
    for rec in (r,a.slim_row(r)):
        assert a.match(rec,f,[],[rec],NOW) is expected


@pytest.mark.parametrize('side', ['over','under'])
def test_target_exact_and_directional(side):
    r,f=fixture(side)
    expect(r,f,True)
    r['offer'].update(line=2.5, revision='new', offer_id='new-line')
    expect(r,f,side=='over')
    r['offer']['line']=4.5
    expect(r,f,side=='under')


@pytest.mark.parametrize('fields', [
    ('event','status','cancelled'), ('event','status','live'), ('event','locked',True), ('event','started',True),
    ('event','id','e2'), ('player','key','another'), ('market','stat','goals'),
    ('market','period','first_half'), ('market','promo',True), ('market','line_type','goblin'),
    ('market','line_type','alternate'), ('state','kind','stale'), ('scout','hold','invalid'),
    ('scout','chance_withheld',True), ('scout','ga',True), ('scout','no_stake','grade_only'),
    ('scout','no_stake','missing_history'), ('scout','no_stake','model_zero'),
    ('scout','side','under'), ('scout','offer_fact',{'actionable':False}),
    ('offer','line',True), ('offer','line',None), ('offer','platform','prizepicks'),
    ('offer','over',{}), ('offer','over',{'offered':False}), ('event','lock_utc','2026-12-26T12:00:00Z'),
])
def test_target_refuses_mismatched_or_unavailable(fields):
    r,f=fixture()
    k,n,v=fields
    r[k][n]=v
    expect(r,f,False)


def test_malformed_targets_cannot_become_generic_alerts():
    r,f=fixture()
    for bad in (None,{},True,{'v':2},'3.5',dict(f['lineTarget'],limit='3.5'),dict(f['lineTarget'],limit=True)):
        expect(r,dict(f,lineTarget=bad),False)
    for k in ('sport','stat','game','book','side'):
        expect(r,dict(f,**{k:'all'}),False)
    for k in ('research_only','inventory_only','comparison_only','extra','view_only'):
        expect(dict(r,**{k:True}),f,False)


def test_saved_league_filters_and_expired_prices():
    r,_=fixture()
    f={'sport':'soccer','league':'soccer|esp.1'}
    expect(r,f,True)
    expect(r,dict(f,league='soccer|eng.1'),False)
    r['offer'].update(expires_at='2026-12-26T12:00:01Z',seen_at='2026-12-26T11:58:00Z')
    expect(r,f,True)
    r['offer']['expires_at']='2026-12-26T12:00:00Z'
    expect(r,f,False)
    r['offer'].pop('expires_at')
    r['offer']['platform']='dabble'
    expect(r,f,True)
    r['offer']['seen_at']='2026-12-26T11:45:00Z'
    expect(r,f,False)


def test_target_baseline_then_new_quote_existing_delivery_only(tmp_path,monkeypatch):
    r,f=fixture()
    state,sent,send=setup(tmp_path,monkeypatch)
    a.subscription(tmp_path,'member',True,'user_test',['soccer'],now=1000)
    state['prefs']['researchHub']['alerts']=[dict(name='Shots',filters=f)]
    def tick(n):
        a.tick(tmp_path,lambda member:state,[r],lambda user:True,send,now=n)
    tick(1000)
    r['offer'].update(revision='2',line=4.5)
    tick(1900)
    assert not sent
    r['offer'].update(revision='3',line=2.5)
    tick(2800)
    tick(3700)
    assert len(sent)==1 and '2.5 Shots' in str(sent)


def test_live_sports_refresh_and_superseded_quotes():
    import shutil
    import subprocess
    from pathlib import Path

    node=shutil.which('node')
    if not node:
        pytest.skip('node not installed')
    root=Path(__file__).resolve().parents[1]
    src=(root/'web'/'upgrade-hub.js').read_text(encoding='utf8')
    checks=src[src.index('  function checkAlerts() {'):src.index('  /* line alerts: ')]
    code="""
const assert=require('node:assert/strict');
const H={alerts:[{id:'a',name:'All',filters:{}}],notices:[],seen:new Map()};
const R={boards:{nba:{at:1},cs2:{at:1}}}, C={gaBlocked:r=>r.blocked};
let sport='nba';
const visibleSports=()=>[sport],firstOf=()=>false,key=r=>r.id,paintAlerts=()=>{};
const alertMatches=()=>true, alertCurrent=r=>!r.expired, num=x=>Number.isFinite(x);
const line=(n,rev)=>({sport,id:sport+'|'+n,player:{name:'Player'},market:{stat_label:'Shots'},
  offer:{revision:rev,line:n,moved_from:n+1,platform_label:'App'}});
"""+checks+"""
H.records=[line(2,'a')];checkAlerts();assert.equal(H.notices.length,0);
H.records=[line(2,'b')];checkAlerts();assert.equal(H.notices.length,1);
assert.match(H.notices[0].text,/Down from 3/);
checkAlerts();assert.equal(H.notices.length,1);
H.records=[line(2,'c')];checkAlerts();assert.equal(H.notices.length,1);
assert.equal(H.notices[0].rev,'nba|2|c');
H.records[0].expired=true;checkAlerts();assert.equal(H.notices.length,0);
sport='cs2';H.records=[line(2,'d')];checkAlerts();assert.equal(H.notices.length,0);
H.records=Array.from({length:5000},(_,i)=>line(i,'fresh'));
checkAlerts();assert.equal(H.notices.length,30);assert.equal(H.notices[0].id,'cs2|4999');
H.records.forEach(r=>r.blocked=true);checkAlerts();assert.equal(H.notices.length,0);
"""
    subprocess.run([node,'-e',code],check=True,cwd=root)
