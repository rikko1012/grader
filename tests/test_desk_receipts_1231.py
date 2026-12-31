"""Scope, withdrawal, evidence and source clocks in the member Desk."""
import contextlib
import copy
import json
import pathlib
import shutil
import subprocess
import types
from concurrent.futures import ThreadPoolExecutor

import pytest
import workspace_desk_prices as wire
from workspace_desk import settings


T = 1834182000
EVENT = 'nba:espn:101'
PID = 'nba:player:espn:4000'
BOOK = 'fanduel'
BASE = dict(pid=PID, pkey="pkey", st="points", scope="full_game",
            start=T + 7200, lock_utc=T + 6000, started=False, e=EVENT)
RECEIPT = [PID, "points", "full_game", 20.5, 2.4, 1.62, "main"]
JS = pathlib.Path(__file__).resolve().parents[1]


def payload(rows=None, index=None, t=T):
    if rows is None:
        rows = [RECEIPT]
    groups = {(BOOK, EVENT): (t, rows)}
    return json.loads(wire.compact("nba", index or {("underdog", "a"): BASE}, groups, T))


def test_receipts_no_raw_fanout():
    r = payload()
    assert r['sport'] == 'nba' and r['v'] == 1
    b, = r['groups']
    assert b['event'] == EVENT and b['book'] == BOOK and b['seen'] == T*1000
    assert b['rows'] == [[PID, "pkey", "points", "full_game", 20.5, 2.4, 1.62, "main", (T+7200)*1000, (T+6000)*1000]]
    assert not payload(t=T-2400)['groups']
    assert payload([], t=T-1200)['groups'][0]['rows'] == []


@pytest.mark.parametrize("change", [
    {"pid": "else"}, {"pkey": ""}, {"started": True}, {"start": "foo"},
    {"lock_utc": T}, {"scope": "q1"}, {"st": "rebounds"}, {"e": EVENT+"x"},
])
def test_other_offer_cannot_validate_a_price(change):
    r = payload(index={("prizepicks", "a"): {**BASE, **change}})
    assert not r['groups'][0]['rows']


def test_ambiguous_or_malformed_suppressed():
    for delta in ({"pkey": "other"}, {"started": True}, {"start": T + 7000}):
        index = {(BOOK, 'id'): BASE, ('underdog', '2'): {**BASE, **delta}}
        assert payload(index=index)['groups'][0]['rows'] == []
    assert payload([RECEIPT, RECEIPT[:-2]+[None,"main"]])['groups'][0]['rows'] == []
    assert payload([RECEIPT, ["invalid"]])['groups'][0]['rows'] == []
    assert payload([RECEIPT],t=T+30)['groups'][0]['rows'] == []
    assert payload([RECEIPT, RECEIPT])['groups'][0]['rows'] == payload()['groups'][0]['rows']


def test_cache_coalesces_and_a_withdrawal_wins_immediately(monkeypatch):
    group = {(BOOK, EVENT): (T, [RECEIPT])}
    snap = {"gen": 1, "at": T, "index": {(BOOK, '1'): BASE}}
    monkeypatch.setattr(wire.sports, "_SNAP", {"nba": snap})
    monkeypatch.setattr(wire, "_LAST", {})
    monkeypatch.setattr(wire, "time", types.SimpleNamespace(time=lambda: T))
    monkeypatch.setattr(wire.live, "_enabled", lambda: True)
    monkeypatch.setattr(wire.live, "cached", lambda *a: group)
    monkeypatch.setattr(wire.live, "active", lambda *a: group)
    monkeypatch.setattr(wire.background_turn, "allocation", lambda *a,**kw: contextlib.nullcontext(True))
    count, original = [], wire.compact
    def pack(*a):
        count.append(1)
        return original(*a)
    monkeypatch.setattr(wire, "compact", pack)
    with ThreadPoolExecutor(max_workers=12) as pool:
        results=list(pool.map(lambda _: wire._read(None, "nba"), range(150)))
    assert len(count)==1
    assert all(r is results[0] for r in results)
    group[(BOOK, EVENT)] = T, []
    assert json.loads(wire._read(None, 'nba'))['groups'][0]['rows'] == []
    assert len(count)==2
    monkeypatch.setattr(wire.sports, "_SNAP", {"nba": {**snap,"gen":2}})
    monkeypatch.setattr(wire.background_turn,"allocation", lambda *a,**kw: contextlib.nullcontext(False))
    assert wire._read(None,"nba") is None
    assert len(count)==2


def row(book=BOOK, seen=T-601):
    return {"sport":"nba","key":"k","state":{"kind":"ok"},
            "event":{"id":EVENT,"status":"scheduled","start_utc":T+7200,"lock_utc":T+5000},
            "player":{"name":"Guard Test","id":PID,"key":"pkey","team":"A","opponent":"B"},
            "market":{"stat":"points","stat_label":"Points","period":"full_game","line_type":"standard"},
            "offer":{"platform":book,"offer_id":"a","revision":"x","line":20.5,"seen_at":seen,
                     "over":{"offered":True,"price":2.18},"under":{"offered":True,"price":1.74}},
            "scout":{"projection":22.0,"side":"over","p_over":0.6,"p_under":0.4,"p_push":0,"units":1.0}}


@pytest.mark.skipif(not shutil.which("node"),reason="Node not installed")
def test_client_replaces_exact_terms_without_inheriting_the_grade():
    script = r"""
    const D=require('./web/v3/desk-data'),M=require('./web/v3/market-calc');
    const assert=require('node:assert/strict');
    const {cfg,a,b,batch}=JSON.parse(require('fs').readFileSync(0,'utf8'));
    const run=(records,receipts=batch,now=cfg.now)=>D.build({records},{...cfg,receipts,now}).groups;
    for(const other of [{id:'other'},{team:'B',opponent:'A'},{opponent:'C'}]){
      const ambiguous={...b,player:{...b.player,...other}};
      assert.equal(run([a,ambiguous]).length,0);
      assert.equal(run([ambiguous,a]).length,0);
    }
    const west=(x,team)=>({...x,player:{...x.player,team}});
    assert.equal(run([west(a,'SAS'),west(b,'SA')]).length,1);
    const g=run([a,b])[0];
    const q=g.quotes.find(x=>x.book==='fanduel');
    assert.equal(q.mean,undefined);
    assert.equal(q.over,2.4); assert.equal(q.under,1.62);
    assert.ok(q.extra&&q.held);
    assert.equal(M.pairs(g,cfg).length,1);
    assert.equal(M.pairs(run([a,b],{pending:true})[0],cfg).length,0);
    const group=batch.groups[0], change=x=>({...batch,groups:[{...group,...x}]});
    assert.equal(run([a],change({rows:[]})).length,0);
    const newRow={...a,offer:{...a.offer,seen_at:cfg.now/1000+1}};
    assert.equal(run([newRow],change({rows:[]}),cfg.now+2000).length,1);
    const same={...a,offer:{...a.offer,seen_at:cfg.now/1000}};
    assert.equal(run([same]).length,0); // equal time conflict
    const later=change({rows:[group.rows[0].map((x,i)=>i===0?'X':x)]});
    assert.equal(run([a],later).length,0);
    const locked=change({rows:[group.rows[0].map((x,i)=>i===9?cfg.now:x)]});
    assert.equal(run([a],locked).length,0);
    for(const flag of ['closed','withdrawn','suspended','stale']){
      assert.equal(run([{...a,offer:{...a.offer,[flag]:true}}],null).length,0);
    }
    const other={...a,market:{...a.market,period:'q1'}};
    assert.equal(run([a,other],change({rows:[]}))[0].period,'q1');
    assert.equal(run([a],null,cfg.now+cfg.maxAgeMs).length,0);
    for(const key of ['start_utc','lock_utc']){
      assert.equal(run([{...a,event:{...a.event,[key]:cfg.now}}],null).length,0);
    }
    for(const patch of [{status:'cancelled'},{status:'started'},{status:'live'},{status:undefined},{started:true},{cancelled:true},{lock_utc:cfg.now},{lock_utc:'bad'}]){
      assert.equal(run([{...a,event:{...a.event,...patch}}]).length,0);
    }
    const early={...a,event:{...a.event,lock_utc:cfg.now+1400}};
    assert.equal(run([early])[0].quotes[0].until,cfg.now+1400);
    assert.equal(run([early],batch,cfg.now+1400).length,0);
    assert.equal(run([{...a,offer:{...a.offer,lock_utc:cfg.now}}]).length,0);
    const d={...a,scout:{...a.scout,donor_until:cfg.now+1000}};
    for(const items of [[d,a],[a,d]]){
      const s=run(items,null)[0].quotes[0];
      assert.equal(s.modelUntil,cfg.now+1000);
      assert.equal(run(items,null,cfg.now+1000)[0].quotes[0].mean,undefined);
    }
    """
    b=row('betrivers',T-20)
    b['offer']['over']['price']=1.70
    b['offer']['under']['price']=2.20
    doc={'cfg':dict(settings('nba'),now=T*1000),'a':row(),'b':b,'batch':payload()}
    subprocess.run(["node","-e",script],input=json.dumps(doc),text=True,cwd=JS,check=True)
