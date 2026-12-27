"""Use the real team-price loader and board queue with a controlled client and server clock."""
import pytest

from tests.test_page_restart_1223 import ERR, NODE, ROOT, UP, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")
PLAYER = (ROOT / "web/v3/player.js").read_text(encoding="utf8")
RESEARCH = (ROOT / "web/v3/research.js").read_text(encoding="utf8")

ENGINE = """
let now=1800000000000, skew=32000, opened='nba', changes=0, paints=0, reply;
Date.now=()=>now;Math.random=()=>0;
const V={},num=Number.isFinite,MINUS='−',calls=[],timers=new Map(),events={};
const box={get dataset(){return {id:opened && opened+'|app|4'}},getClientRects:()=>opened?[1]:[]};
const document={hidden:false,getElementById:()=>box,addEventListener:(key,fn)=>events[key]=fn};
const window={ScoutV3:V,addEventListener:document.addEventListener,
  scoutTeamRead:s=>{calls.push([s,now]);return reply(s);}};
const setTimeout=(fn,ms)=>{const k={fn};timers.set(k,now+ms);return k;};
const clearTimeout=k=>timers.delete(k),setInterval=()=>{};
const schedule=()=>paints++,flush=()=>new Promise(r=>setImmediate(r));
async function step(ms){
  now+=ms;
  for(const [k,t] of Array.from(timers))if(now>=t&&timers.delete(k))k.fn();
  await flush();
}
const iso=ms=>new Date(now+skew+ms).toISOString();
const row={sport:'nba',player:{team:'A'},event:{id:'g',teams:['A','B'],start_utc:iso(600000)}};
const answer=(sport='nba',life=8000)=>({doc:{sport,events:{g:{teams:['B','A'],kind:'american',
  prices:[125,-115],seen_at:iso(-3000),expires_at:iso(life),source:'Book'}}},at:now,served:now+skew});
const busy=(ms=0)=>Promise.reject({status:503,doc:{error:'temporarily_busy'},retryAt:now+ms});
""" + cut(PLAYER, "  var TO = {}, TO_SPORTS", "  /* ---------------------------------------------------------------- the lead: match strip")

QUEUE = """
const W=window,H={sport:'nba',section:'board'},bar={isConnected:true},pool=[row];
const cache=new Map(),pending=new Set(),queue=[],again=new Map(),allowed=()=>['nba'];
const api=()=>assert.fail('duplicate team odds path'),refresh=()=>changes++;
let jobs=0,timeout=0;
""" + cut(RESEARCH, "   function request(path,ttl,force=false)", "   function fetchTeam()")


def test_one_per_sport_across_card_queue_server_wait_and_recovery(tmp_path):
    run(ENGINE + QUEUE + """
(async()=>{
  reply=()=>busy(12000);
  const path=oddsPath('nba');
  request(path,55000);toLoad('nba');toLoad('nba');await flush();
  assert.equal(calls.length,1);
  await step(11999);
  events.online();request(path,55000,true);await flush();assert.equal(calls.length,1);
  reply=s=>Promise.resolve(answer(s));await step(1);
  assert.equal(calls.length,2);
  assert.equal(teamOdds(row).a,'−115');
  assert.equal(cache.get(path).data.sport,'nba');
  const past=paints;
  await step(7999);assert.ok(teamOdds(row));
  await step(2);assert.equal(teamOdds(row),null);
  assert.ok(paints>past);assert.equal(calls.length,2);
})();
""", tmp_path)


def test_hidden_and_other_sports_do_not_consume_a_retry(tmp_path):
    run(ENGINE + QUEUE + """
(async()=>{
  reply=()=>busy(6000);
  request(oddsPath('nba'),55000);await flush();
  opened='nfl';H.sport='nfl';await step(6000);assert.equal(calls.length,1);
  opened='';H.sport='nba';document.hidden=true;
  events.visibilitychange();await flush();assert.equal(calls.length,1);
  reply=s=>Promise.resolve(answer(s));
  document.hidden=false;events.visibilitychange();events.online();await flush();
  assert.equal(calls.length,2);
  assert.equal(cache.get(oddsPath('nba')).data.sport,'nba');
})();
""", tmp_path)


BOARD = QUEUE + cut(RESEARCH, "   function fetchTeam()", "   let refreshPrice=")


@pytest.mark.parametrize("failure,wait", [
    ("busy(6000)", 6000), ("busy(47000)", 47000),
    ("Promise.reject({status:429,retryAt:now+9500})", 9500),
    ("Promise.reject({name:'AbortError'})", 4000),
])
def test_returning_to_visible_games_uses_the_team_retry_deadline(tmp_path, failure, wait):
    run(ENGINE + BOARD + """
(async()=>{
  const wait=""" + str(wait) + """, start=now;
  opened='';H.view='games';reply=()=>""" + failure + """;
  fetchTeam();await flush();
  H.sport='nfl';await step(wait-1);
  H.sport='nba';fetchTeam();fetchTeam();await flush();
  assert.equal(calls.length,1);
  H.sport='nfl';await step(1);assert.equal(calls.length,1);
  // Switching sports does not produce visibilitychange or online.
  reply=s=>Promise.resolve(answer(s));H.sport='nba';
  fetchTeam();fetchTeam();await flush();
  assert.deepEqual(calls,[['nba',start],['nba',start+wait]]);
  assert.equal(cache.get(oddsPath('nba')).data.sport,'nba');
  assert.ok(teamOdds(row));
})();
""", tmp_path)


def test_team_retries_shared_with_all_stop_at_the_original_budget(tmp_path):
    run(ENGINE + BOARD + """
(async()=>{
  opened='';H.view='games';reply=()=>busy();
  fetchTeam();await flush();
  for(const wait of [4000,8000,16000]){
    H.sport='nfl';await step(wait);
    H.sport='all';fetchTeam();fetchTeam();await flush();
  }
  assert.equal(calls.length,4);
  await step(59999);fetchTeam();await flush();assert.equal(calls.length,4);
  await step(1);assert.equal(calls.length,4); // No fourth retry timer.
  reply=s=>Promise.resolve(answer(s));fetchTeam();await flush();
  assert.equal(calls.length,5);assert.ok(teamOdds(row));
})();
""", tmp_path)


@pytest.mark.parametrize("status", [401, 403, 404])
def test_return_after_refusal_does_not_replay_team_read(tmp_path, status):
    run(ENGINE + BOARD + """
(async()=>{
  opened='';reply=()=>busy();
  fetchTeam();await flush();
  reply=()=>Promise.reject({status:""" + str(status) + """});
  await step(4000);assert.equal(calls.length,2);
  H.sport='nfl';await step(60000);
  H.sport='nba';fetchTeam();await flush();
  assert.equal(calls.length,2);assert.equal(teamOdds(row),null);
})();
""", tmp_path)


def test_busy_refresh_does_not_extend_expiry_lock_or_authorization(tmp_path):
    run(ENGINE + """
(async()=>{
  reply=s=>Promise.resolve(answer(s,66000));await toLoad('nba');
  assert.ok(teamOdds(row));
  const early={...row,event:{...row.event,lock_utc:iso(1200)}};
  assert.ok(teamOdds(early));await step(1200);assert.equal(teamOdds(early),null);
  assert.equal(teamOdds({...row,event:{...row.event,teams:['A','Wrong']}}),null);
  assert.equal(teamOdds({...row,event:{...row.event,status:'started'}}),null);
  await step(58800);reply=()=>busy(10000);await toLoad('nba');
  assert.ok(teamOdds(row));await step(6000);assert.equal(teamOdds(row),null);
  assert.equal(calls.length,2);
  reply=()=>Promise.reject({status:403});await step(4000);
  assert.equal(calls.length,3);assert.equal(V.teamPrices.get('nba').doc,null);
  await step(150000);events.online();await flush();assert.equal(calls.length,3);
})();
""", tmp_path)


def test_three_fast_rechecks_then_only_a_normal_read_and_no_foreign_payload(tmp_path):
    run(ENGINE + """
(async()=>{
  reply=()=>busy();
  await toLoad('nba');
  for(const delay of [4000,8000,16000]){await step(delay);toLoad('nba');}
  await step(59999);assert.equal(calls.length,4);
  reply=()=>Promise.resolve(answer('nfl'));await step(1);await toLoad('nba');
  assert.equal(calls.length,5);assert.equal(teamOdds(row),null);
})();
""", tmp_path)


def test_retry_after_and_server_time_refer_to_the_original_receipt(tmp_path):
    run(ERR + """
let now=1800000000000;
Date.now=()=>now;
const SESSION={},TOKEN='',API='',R={},SKEW=0;
const apiBody={sport:'nba',events:{}};
const fetch=async()=>({status,ok:status===200,headers:{get:k=>k==='Retry-After'?'110':k==='X-Served-At'?new Date(now+33000).toISOString():null},
  json:async()=>{now+=1000;return status===200?apiBody:{error:'temporarily_busy'};}});
const noteServerTime=()=>{},failed=async(status,doc)=>new ApiError(status,doc);
let status=503;
""" + cut(UP, "  function withRetryTime(", "  /* speed-1217:") +
        cut(UP, "  async function apiOnce(", "  /* board-first-1222: the first read of the account") + """
(async()=>{
  const read=()=>apiOnce('team-odds?sport=nba',undefined,false,true);
  const e=await read().catch(e=>e);
  assert.equal(e.retryAt,1800000110000);
  status=200;const at=now;
  assert.deepEqual(await read(),{at,served:at+33000,doc:apiBody});
})();
""", tmp_path)


def test_logout_and_back_forward_eviction_cannot_restore_a_late_result(tmp_path):
    run(ENGINE + QUEUE + """
(async()=>{
  let finish;
  reply=()=>new Promise(resolve=>finish=resolve);
  const path=oddsPath('nba');
  request(path,55000);events.pagehide();
  finish(answer());await flush();
  assert.equal(teamOdds(row),null);assert.equal(cache.has(path),false);
  reply=s=>Promise.resolve(answer(s));events.pageshow({persisted:true});await flush();
  assert.ok(teamOdds(row));assert.equal(calls.length,2);
  request(path,55000,true);await flush();
  assert.equal(cache.get(path).data.sport,'nba');
  await step(60000);reply=()=>new Promise(resolve=>finish=resolve);
  request(path,55000,true);events['scout:session-ended']();
  finish(answer());await flush();
  events.pageshow({persisted:true});events.online();await flush();
  assert.equal(teamOdds(row),null);assert.equal(cache.has(path),false);
  request(path,55000,true);assert.equal(pending.size,0);
  assert.equal(calls.length,3);
})();
""", tmp_path)
