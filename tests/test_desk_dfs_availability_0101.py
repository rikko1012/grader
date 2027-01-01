"""Feed flags and clocks through the actual salary pool, solver and handoff gate."""
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")

# No network or browser. The normalized import response and clock are local.
# The worker runs the production optimizer synchronously on the posted pool.
SETUP = r"""
const assert=require('node:assert/strict');
globalThis.window=globalThis;
globalThis.document={hidden:false,querySelector:()=>null};
const root='./web/v3/', D=require(root+'desk-data.js'),Rules=require(root+'dfs-rules.js');
let clock=1800000000000, start=clock+3600000;
const iso=t=>new Date(t).toISOString(),cfg={sport:'nba',now:clock,maxAgeMs:120000};
const games=['ATL@BOS','CHA@DEN'].map(id=>({id,home:id.split('@')[1],away:id.split('@')[0],start:iso(start)}));
const players='PG PG SG SG SF SF PF PF C'.split(' ').map((role,i)=>{
  const g=games[i%2],flip=i%4<2;
  return {id:'123-'+(i+10),positions:[role],name:'Player '+String.fromCharCode(65+i),team:flip?g.home:g.away,
    opponent:flip?g.away:g.home,game:g.id,salary:5200,average:12};
});
const slate={id:'123',sport:'nba',site:'fanduel',format:'classic',start:iso(start),games};
const rows=players.flatMap(({id,name,positions:[role],team,opponent,game},i)=>
  ['points','rebounds','assists','threes','turnovers','steals','blocks'].map((stat,j)=>({
    sport:'nba',state:{kind:'ok'},player:{id:'nba:player:espn:'+(i+100),name,role,team,opponent},
    event:{id:game,id_kind:'canonical',label:game,teams:[team,opponent],status:'scheduled',start_utc:iso(start)},
    market:{period:'full_game',stat},
    offer:{platform:'prizepicks',offer_id:'o'+i+'-'+j,revision:'1',line:5.5,seen_at:iso(clock),over:{offered:true}},
    scout:{projection:[22,3,4,2,2,1,1][j]}})));
let hook, sent=[];
class Worker {
  terminate(){}
  postMessage(job){
    sent.push(job);
    this.onmessage({data:{seq:job.seq,...solveDfsPortfolio(job)}});
  }
}
Object.assign(globalThis,require(root+'dfs-solver.js'),{
  Worker,setTimeout:()=>{},PGDeskData:D,PGDfsScore:require(root+'dfs-score.js'),PGDfsRules:Rules,
  PGDeskUI:new Proxy({finite:Number.isFinite,e:String,num:String,button:(_,body)=>body},
    {get:(o,k)=>o[k]||(()=> '')}),PGDfsInstant:require(root+'dfs-instant.js'),
  PGDfsHandoff:c=>{hook=c;return {view:()=>'',act:()=>false,field:()=>false,reset(){}};},
  PGDfsCSV:{read:async()=>''},PGDfsImport:{read:()=>({csv:'stub',entries:false})},
  PGDfsFDEntries:{startTime:()=>start},GraderBoard:{deskRules:async()=>({slate,players})}
});
require(root+'dfs-set.js');
require(root+'desk-dfs.js');
const S={sport:'nba',panel:'dfs',cfg:{},settings:{}},first=players[0].id;
function install(records=rows){
  S.data=D.build({records},{...cfg,now:clock});
}
async function open(records=rows){
  sent=[];install(records);
  const dfs=PGDeskDFS({S,now:()=>clock,active:()=>true,draw(){},notify(){},next(){}});
  dfs.act('site','fanduel');
  await dfs.field('file','',{files:[{name:'s.csv',size:500}]});
  await Promise.resolve();
  assert(hook.player(first),'salary should load');
  return dfs;
}
function legal(){
  assert.equal(sent.length,1);
  assert(hook.current());
  assert(hook.items()[0].ids.includes(first));
}
function blocked(dfs){
  dfs.act('approve',first);
  dfs.act('solve');
  assert(!hook.current());
  assert.equal(sent.length,0);
}
"""


def check(source):
    proc = subprocess.run(
        [NODE, "-e", SETUP + "(async()=>{\n" + source + "\n})().catch(e=>{console.error(e);process.exitCode=1;});"],
        cwd=ROOT, capture_output=True, encoding="utf-8", timeout=20,
    )
    assert proc.returncode == 0, proc.stderr


def test_exact_roster_veto_and_offer_only_withdrawal():
    check("""
const dfs=await open();
legal();sent=[];
const extra=structuredClone(rows[0]);extra.market.stat='fantasy_score';
extra.offer={...extra.offer,closed:true,offer_id:'new'};
for(const change of [{out:true},{status:'OUT'},{withdrawn:true},{locked:true},{available:false},
                     {injury_status:'INACTIVE'},{lock_utc:'bad'},{lock_utc:iso(clock)}]){
  const record={...extra,player:{...extra.player,...change}};
  install([...rows,record]);
  assert.equal(D.profiles(S.data).find(a=>a.pid===rows[0].player.id).out,true);
  dfs.reconcile(false);
  assert.equal(hook.player(first).unavailable,true);
  assert.equal(hook.player(players[2].id).unavailable,false);
  blocked(dfs);
}
for(const change of [
  {event:{...extra.event,start_utc:iso(start+1)}},
  {event:{...extra.event,id:'other'}},
  {event:{...extra.event,id_kind:'provider'}},
  {player:{...extra.player,id:'nba:player:espn:555',out:true}},
  {comparison_only:true}
]){
  const more={...extra,player:{...extra.player,out:true},...change};
  const d=await open([...rows,more]);legal();d.release(true);
}
const clean=await open([...rows,extra]);legal();
clean.release(true);
""")


def test_unmatched_average_cannot_undo_withdrawal():
    check("""
const bare=rows.filter(r=>r.player.id!==rows[0].player.id);
const active=await open(bare);
assert.equal(sent.length,0);
active.act('approve',first);active.act('solve');legal();sent=[];
const gone=structuredClone(rows[0]);
gone.player.withdrawn=true;gone.offer.closed=true;
install([...bare,gone]);active.reconcile(false);blocked(active);
assert.equal(hook.player(players[2].id).unavailable,false);
for(const change of [
  {player:{...gone.player,name:gone.player.name+' Jr.'}},
  {player:{...gone.player,team:gone.player.opponent,opponent:gone.player.team}},
  {event:{...gone.event,start_utc:iso(start+1000)}}
]){
  const dfs=await open([...bare,{...gone,...change}]);
  dfs.act('approve',first);dfs.act('solve');legal();
}
""")


def test_sheet_game_and_player_status():
    check("""
for(const change of [{out:true},{status:'OUT'},{locked:true},{unavailable:true},{withdrawn:true},
                     {status:'DOUBTFUL'},{lock_utc:'bad'},{lock_utc:clock}]){
  const p=players[0];players[0]={...p,...change};
  const dfs=await open();
  blocked(dfs);players[0]=p;
}
for(const change of [{cancelled:true},{locked:true},{withdrawn:true},{lock_utc:iso(clock)},{postponed:true}]){
  const g=games[0];games[0]={...g,...change};
  const dfs=await open();
  blocked(dfs);assert.equal(hook.player(players[1].id).unavailable,false);games[0]=g;
}
for(const change of [{status:'live'},{cancelled:true},{locked:true},{started:true},{lock_utc:iso(clock)}]){
  const old=structuredClone(rows[0]);Object.assign(old.event,change);
  const dfs=await open([old,...rows.slice(1)]);
  blocked(dfs);assert.equal(hook.player(players[2].id).unavailable,true);
  assert.equal(hook.player(players[1].id).unavailable,false);
}
""")


def test_earliest_lock_invalidates_live_lineup_at_boundary():
    check("""
for(const x of [rows[0].player,players[0],games[0],rows[0].event,slate]){
  x.lock_utc=iso(clock+400);
  const d=await open();
  legal();
  assert.equal(d.expiry(),clock+400);
  clock+=399;
  assert(hook.current());
  clock++;
  assert(!hook.current(),'even before the expiration callback');
  sent=[];d.expire(clock);
  assert(!hook.items().length);
  blocked(d);d.release(true);delete x.lock_utc;
}
""")


def test_pickem_source_deadline_cannot_close_independent_current_projection():
    check("""
const extra=structuredClone(rows[0]);
extra.event.lock_utc=iso(clock);
extra.offer={...extra.offer,platform:'underdog',offer_id:'expired',expires_at:iso(clock)};
const d=await open([...rows,extra]);legal();
assert(!S.data.groups.some(g=>g.quotes.some(q=>q.book==='underdog')));
const bare=rows.filter(r=>r.player.id!==rows[0].player.id);
const missing=await open([...bare,extra]);
blocked(missing);
extra.event.locked=true;
const hard=await open([...rows,extra]);
blocked(hard);
""")


def test_fresh_board_clears_old_player_hold():
    check("""
const dfs=await open();legal();
const stale=rows.map((r,i)=>i===0?{...r,player:{...r.player,out:true}}:r);
sent=[];install(stale);dfs.reconcile(false);blocked(dfs);
install();dfs.reconcile(false);await Promise.resolve();legal();
dfs.release(true);
assert.equal(hook.player(first),undefined);
""")


def test_closed_clock_and_unavailable_labels_are_distinct():
    check("""
players[0].lock_utc=iso(clock);
let dfs=await open();
assert(dfs.view().includes('<small>Locked</small>'));
delete players[0].lock_utc;
players[0].withdrawn=true;
dfs=await open();
assert(dfs.view().includes('<small>Unavailable</small>'));
assert(!dfs.view().includes('<small>Out</small>'));
""")


def test_handoff_rechecks_player_and_shared_file_clocks_after_validation():
    check("""
const verify=globalThis.verifyDfsPortfolio;
function crossDeadline(){
  globalThis.verifyDfsPortfolio=(...args)=>{
    const ok=verify(...args);assert(ok);clock++;return ok;
  };
  assert.equal(hook.current(),false);
  globalThis.verifyDfsPortfolio=verify;
}
players[0].lock_utc=iso(clock+1);
const local=await open();legal();crossDeadline();local.release(true);
delete players[0].lock_utc;
sent=[];install();S.cfg.slates=true;
GraderBoard.deskGames=async()=>({slate,players,available:true,now:clock,until:clock+1,revision:'1'.repeat(32)});
const shared=PGDeskDFS({S,now:()=>clock,active:()=>true,draw(){},notify(){},next(){}});
shared.act('site','fanduel');
await Promise.resolve();await Promise.resolve();await Promise.resolve();
legal();crossDeadline();
""")
