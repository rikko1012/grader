"""Synthetic refreshes for an ephemeral, member-local feed of price changes."""
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")
SETUP = """
const {create} = require('./web/v3/desk-watch.js');
const assert = require('node:assert/strict');
const now = 1800000000000, until = now + 12000, seen = now - 500;
const q = (book='a',rest={}) => ({id:'offer-'+book, book, label:'App '+book, kind:'book',
  over:1.91, under:1.94, pOver:0.53, pUnder:0.47, seen, until, revision:'1', variant:'standard', ...rest});
const g = (id='P',quotes=[q()],rest={}) => ({id,sport:'nba',event:'x',start:now+60000,
    name:'Example Player',stat:'rebounds',label:'Rebounds',period:'game',line:5.5,quotes,...rest});
const ref = create();
const tick = (quote, offset=0) => ref.update([g('P',[quote])],now+offset);
const same=(r, before=true)=>assert.deepEqual(r,{changes:[],added:0,reprice:0,removed:0,model:0,seenBefore:before});
"""


def check(source):
    proc = subprocess.run([NODE, "-e", SETUP + source], cwd=ROOT, capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, proc.stderr


def test_real_price_changes_and_distinct_records():
    check("""
const a=q(), b=q('b'), c=q('c'), d=q('d',{kind:'pickem',over:true,under:true});
same(ref.update([g('P',[a,b,c])],now),false);
const r=ref.update([g('P',[d, q('a',{revision:'2',over:1.84,seen:now}),
                             q('b',{pOver:0.55,pUnder:0.45,seen:now})])],now+1);
assert.deepEqual([r.added,r.reprice,r.model,r.removed,r.changes.length],[1,1,1,1,4]);
assert.deepEqual(r.changes.find(c=>c.book==='a'), {
  book:'a', group:'P', name:'Example Player', stat:'Rebounds', label:'App a', line:5.5,
  kind:'reprice', quoteKind:'book', at:now+1,
  old:{over:1.91,under:1.94,pOver:0.53,pUnder:0.47,multiplierOver:null,multiplierUnder:null},
  current:{over:1.84,under:1.94,pOver:0.53,pUnder:0.47,multiplierOver:null,multiplierUnder:null}
});
assert.equal(r.changes.find(c=>c.book==='c').current,null);
assert.equal(r.changes.find(c=>c.book==='d').old,null);
assert.equal(r.changes.find(c=>c.book==='b').kind,'model');
""")


def test_models_require_later_observation_and_more_than_a_tenth_of_a_point():
    check("""
for(const change of [{seen,pOver:0.7}, {seen:now,pOver:0.531,pUnder:0.469},
  {seen:now,pOver:0.530001}, {seen:now,pOver:null}, {seen:now,pOver:NaN},
  {seen:now,revision:'new'}, {seen:now,until:until+1}, {seen:now,pOver:0.7,modelUntil:now+1}]) {
  ref.clear(); tick(q()); same(tick(q('a',change),1));
}
ref.clear();
tick(q('a',{modelUntil:now+3}));
same(tick(q('a',{seen:now+2,pOver:0.71,pUnder:0.29}),3));
const r=tick(q('a',{seen:now+3,pOver:0.69,pUnder:0.31}),4);
assert.equal(r.model,1); assert.equal(r.changes[0].old.pOver,0.71);
ref.clear();
tick(q('a',{modelUntil:now+3}));
const price=tick(q('a',{seen:now+2,revision:'fresh',over:1.95}),3);
assert.equal(price.reprice,1);
assert.equal(price.changes[0].old.pOver,null);
assert.equal(price.changes[0].current.pOver,0.53);
""")


def test_expiry_and_replay_are_silent():
    check("""
for(const change of [{seen:now,until:now+1,revision:'2',over:1.81},
  {seen:now,over:1.85},{seen:now+99,revision:'2',over:1.82},{seen:seen-1,revision:'2',over:1.82},
  {seen:now,variant:'alternate',revision:'2',over:1.82},
  {seen:now,sport:'nfl',revision:'2',over:1.82},{seen:now,line:9.5,revision:'2',over:1.82}]) {
  ref.clear(); tick(q()); same(tick(q('a',change),1));
}
ref.clear(); tick(q()); same(tick(q('a',{until:now+3}),1));
same(ref.update([g('P',[])],now+3));
ref.clear(); tick(q()); same(tick(q('a',{seen:until,until:until+1000,revision:2,over:1.8}),12000));
ref.clear();
ref.update([g('P',[q()],{start:now+1}),g('Z')],now);
same(ref.update([g('Z')],now+1));
ref.clear(); tick(q()); same(tick(q('a',{seen:seen-10,revision:-1,over:1.71}),1));
same(tick(q('a',{seen:now,revision:2}),2));
same(tick(q('a',{seen:now,revision:3,over:1.66}),-5),false);
same(tick(q(),3));
""")


def test_isolation_clear_sport_change_and_incomplete_snapshots():
    check("""
const other=create();
const dirty = [{sport:'nba'}, {...g(),sport:'cfb'}];
for(const malformed of [[],null,dirty,[g(),g('N',[q()],{sport:'nfl'})],[g('P',null)],[g('P',[null])]]) {
  ref.clear(); tick(q());
  same(ref.update(malformed,now),false);
  same(tick(q('b')),false);
}
ref.clear(); same(tick(q()),false);
same(other.update([g('P',[q('c')])],now),false);
same(ref.update([g('P',[q('d')],{sport:'cfb'})],now),false);
same(tick(q()),false);
ref.clear(); same(tick(q('b')),false);
same(other.update([g('P',[q('c')])],now));
""")


def test_duplicates_are_ambiguous_and_cannot_look_like_arrivals():
    check("""
tick(q());
same(ref.update([g('P',[q(),q('a',{over:1.7})])],now));
same(tick(q()));
same(ref.update([g('P',[q('b')]),g('P',[q('a')])],now));
same(tick(q()));
const next=ref.update([g('P2',[q()],{line:6.5})],now+2);
assert.equal(next.added,1); assert.equal(next.removed,1); assert.equal(next.reprice,0);
assert.equal(next.changes.find(c=>c.kind==='removed').line,5.5);
assert.equal(next.changes.find(c=>c.kind==='added').line,6.5);
""")


def test_no_reference_to_members_or_returned_state_and_bounded_volume():
    check("""
const orig=q(), board=g('P',[orig]);
orig.row={private:'secret'}; orig.circular=board;
ref.update([board],now); orig.over=1.4; board.quotes=[]; board.name='new';
const r=tick(q('a',{seen:now,revision:2,over:1.86}),1);
assert.equal(r.reprice,1); assert.equal(r.changes[0].old.over,1.91);
assert(!JSON.stringify(r).includes('secret'));
r.changes[0].current.over=2.75;
const next=tick(q('a',{seen:now+1,revision:3,over:1.8}),2);
assert.equal(next.changes[0].old.over,1.86);
ref.clear();
const groups=Array.from({length:5000},(_,i)=>g('p'+i,[q(),q('b'),q('c')]));
same(ref.update(groups,now),false);
for(const item of groups) for(const offer of item.quotes) Object.assign(offer,{over:1.86,seen:now,revision:'2'});
const all=ref.update(groups,now+1);
assert.equal(all.changes.length,120); assert.equal(all.reprice,15000);
same(ref.update(groups,now+2));
""")


def test_browser_export_exchange_and_pickem_sides():
    check("""
const ctx = {window:{}};
require('node:vm').runInNewContext(require('node:fs').readFileSync('./web/v3/desk-watch.js','utf8'),ctx);
const watch=ctx.window.PGDeskWatch.create();
const a=q('ex',{kind:'exchange',over:0.54,under:null}),b=q('app',{kind:'pickem',over:true,under:false});
watch.update([g('P',[a,b])],now);
const r=watch.update([g('P',[{...a,over:0.51,revision:2,seen:now},{...b,under:true,revision:2,seen:now}])],now+1);
assert.equal(r.reprice,2); assert.equal(r.changes[1].old.under,false);
assert.equal(r.changes[0].current.over,0.51);
assert.equal(r.changes[0].quoteKind,'exchange');
watch.clear();
const standard={...b,under:true,multiplierOver:1,multiplierUnder:1};
watch.update([g('P',[standard])],now);
const moved=watch.update([g('P',[{...standard,revision:2,seen:now,multiplierOver:0.95}])],now+1);
assert.equal(moved.reprice,1);
assert.equal(moved.changes[0].quoteKind,'pickem');
assert.equal(moved.changes[0].old.multiplierOver,1);
assert.equal(moved.changes[0].current.multiplierOver,0.95);
""")


def test_end_to_end_from_entitled_feed():
    check("""
const desk = require('./web/v3/desk-data.js');
function build(revision, seen_at, price) {
  const offered = {offered:true,price:1.91};
  const row = {
    sport:'nba',player:{name:'Example Player',key:'p'},market:{stat:'points',period:'game'},
    offer:{platform:'fanduel',offer_id:'offer',line:11.5,over:{...offered,price},under:offered,seen_at,revision},
    state:{kind:'ok'},event:{status:'scheduled',start_utc:until,id:'game'},
    scout:{p_over:0.42,p_under:0.58,p_push:0,units:1,side:'under'}
  };
  return desk.build({records:[row]},{now,sport:'nba',maxAgeMs:60000}).groups;
}
const original=build('1',seen,1.89), active=build('2',now,1.94);
same(ref.update(original,now),false);
const out=ref.update(active,now+1);
assert.equal(out.reprice,1);
assert.equal(out.changes[0].group,active[0].id);
assert.equal(out.changes[0].current.pUnder,0.58);
assert.equal(out.changes[0].old.over,1.89);
""")


def test_failed_source_never_reopens_or_reports_a_phantom_move():
    check("""
const desk = require('./web/v3/desk-data.js');
function build(feeds, rows, clock=now,receipts) {
  return desk.build({records:rows.map(([platform,player,line,price,revision],i)=>({
    sport:'nba',player:{key:player,name:player,id:'p'+player},
    event:{id:'x',status:'scheduled',start_utc:now+90000},market:{period:'full_game',stat:'points'},
    offer:{platform,line,seen_at:clock-100,revision,offer_id:player,over:{offered:true,price},under:{offered:true,price:1.92}},
    state:{kind:'ok'}})),feeds},{now:clock,maxAgeMs:60000,sport:'nba',receipts});
}
const active={prizepicks:{state:'ok'}}, unavailable={prizepicks:{state:'failed'}};
const pp=['prizepicks','Alpha',12.5], other=['fanduel','Alpha',12.5,1.91,1],solo=['prizepicks','Beta',13.5];
const refresh=(a,t=now)=>ref.update(a.groups,t,a.paused,a.sport);
for (const bad of [{state:'failed'},{state:'stale'},{state:'ok',stale:true},{state:'loading'},{state:'empty'},{state:'unknown'},{}]) {
  assert.equal(build({prizepicks:bad},[pp,solo]).count,0);
  assert.equal(build({'nba:prizepicks':bad},[pp,solo]).count,0);
}
same(refresh(build(active,[pp,other,solo])),false);
const held=build(unavailable,[pp,['fanduel','Alpha',12.5,2.01,2]],now+1);
assert.equal(held.count,1);
const change=refresh(held,now+1);
assert.equal(change.changes.length,1); assert.equal(change.reprice,1);
assert.equal(change.changes[0].book,'fanduel');
same(refresh(build(unavailable,[['fanduel','Alpha',12.5,2.01,2]],now+2),now+2));
same(refresh(build(active,[pp,['fanduel','Alpha',12.5,2.01,2],solo],now+3),now+3));
const all={...unavailable,fanduel:{state:'stale'}};
same(refresh(build(all,[],now+4),now+4));
const confirmed=refresh(build(active,[pp,['fanduel','Alpha',12.5,2.01,2]],now+5),now+5);
assert.equal(confirmed.changes.length,1);assert.equal(confirmed.removed,1);
assert.equal(confirmed.changes[0].name,'Beta');
const receipts={v:1,sport:'nba',groups:[{event:'x',book:'fanduel',label:'FD',seen:now,
  rows:[['pAlpha','Alpha','points','full_game',12.5,2.1,1.8,'main',now+90000,now+30000]]}]};
assert.equal(build({fanduel:{state:'failed'}},[pp,other],now,receipts).count,1);
""")
