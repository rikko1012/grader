"""Real desk refresh and salary controller, no network or browser."""
import pytest

from tests.test_desk_dfs_outage_0101 import PIN, NODE, check

pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")

BOARD = PIN + r"""
const source=require('node:fs').readFileSync(root+'desk.js','utf8');
const ctx={
  S,F:dfs,w:globalThis,d:document,performance,Date,Math,Map,setTimeout,clearTimeout,
  active:()=>true,inPlay:()=>false,now:()=>clock,syncClock:()=>clock,
  settings:{refresh:'60'},sequence:0,gameSeq:0,beforeDrawer:null,abort:null,
  draw(){},next(){},watch:{clear(){},update(){}},
  M:{wantsGames:()=>false,reconcile(){},release(){}},
  B:{desk:async()=>({recs:new Map(rows.map((r,i)=>[i,r]))}),
     deskRules:async()=>({...cfg,slates:true,now:clock}),
     deskGames:async()=>({groups:[],v:1,sport:'nba'})}
};
const section=(from,to)=>source.slice(source.indexOf(from),source.indexOf(to,source.indexOf(from)));
require('node:vm').runInNewContext(section('function install(board,','function readGames(')+
  section('async function refresh(','function click('),ctx);
S.cfg.receipts={groups:[{}]};
const healthy=ctx.B.desk;
async function failed(status){
  ctx.B.desk=async()=>{throw Object.assign(new Error('offline'),{status});};
  await ctx.refresh(true);await flush();
  assert(!hook.current());assert(!hook.player(first));assert(!hook.allowed());
  assert(!S.data&&!S.board&&!S.games&&!S.cfg&&!S.changes);
}
async function recover(reply=current()){
  ctx.B.desk=healthy;
  answers.push(reply);
  rows[0].scout.projection=41;
  for(const r of rows)r.offer.seen_at=iso(clock);
  await ctx.refresh(true);await flush();
}
function recovered(){
  assert(hook.current());assert.deepEqual(sent.at(-1).lock,[first]);
  assert(!sent.at(-1).players.some(p=>p.id===extra.id));
  assert.notEqual(sent.at(-1).players[0].points,sent[0].players[0].points);
}
"""


def test_board_failure_drops_prices_and_requires_new_salary_authority():
    check(BOARD + r"""
let late;
answers.push(new Promise(resolve=>late=resolve));
await update();
await failed(500);
late(current());await flush();
assert(!hook.player(first));assert(!hook.current());
clock+=90000;
await recover({pending:true,retryAfter:3});
assert(!hook.player(first));assert(!hook.current());
clock=dfs.expiry();
answers.push(current());dfs.expire(clock);await flush();
recovered();
""")


def test_failed_board_refresh_during_price_expiry_never_reuses_the_old_pool():
    check(BOARD + r"""
let reject;
ctx.B.desk=()=>new Promise((_,r)=>reject=r);
const flight=ctx.refresh(true);
clock+=1000;
ctx.install(S.board,{...cfg,slates:true,maxAgeMs:900},clock,false);
dfs.expire(clock);await flush();
assert(!hook.current());assert(!hook.allowed());
reject(new TypeError('dropped'));await flight;
await recover();
recovered();
""")


def test_replaced_publication_does_not_restore_the_old_constraints():
    check(BOARD + r"""
await failed(503);
await recover({...current(),revision:'c'.repeat(32)});
assert(!hook.current());assert(!hook.player(first));
""")


def test_old_salary_lease_and_withdrawn_publication_cannot_resume():
    check(BOARD + r"""
const stale=current();
await failed(500);
clock+=90000;
await recover(stale);
assert(!hook.current());assert(!hook.player(first));
clock=dfs.expiry();
answers.push({available:false});
dfs.expire(clock);await flush();
assert(!hook.current());assert(!hook.player(first));
const n=calls.length;
await recover();
assert.equal(calls.length,n);
assert(!hook.current());
""")


def test_still_absent_player_on_fresh_board_blocks_unconstrained_build():
    check(BOARD + r"""
await failed(502);
for(const row of rows)if(row.player.name===players[0].name)row.player.name='Absent';
await recover();
assert(!hook.current());
assert(!hook.allowed());
""")


def test_denials_and_navigation_clear_saved_selections():
    check(BOARD + r"""
for(const status of [401,403,409,0]){
  await failed(500);
  if(status)await failed(status);
  else dfs.release(false);
  await recover();
  assert(hook.current());assert.deepEqual(sent.at(-1).lock,[]);
  dfs.act('lock',first);dfs.act('solve');
  assert.deepEqual(sent.at(-1).lock,[first]);
}
""")
