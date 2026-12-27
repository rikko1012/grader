"""Deterministic first-request turns using the deployed browser queue and actual board reader."""
import pytest

from tests.test_page_restart_1223 import ERR, HUB, NODE, UP, cut, run


pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")


JS = ERR + """
let now=1800000000000;
Date.now=()=>now;
const H={section:'board',sport:'all'}, document={hidden:false,dispatchEvent(){},addEventListener(type, fn){assert.equal(type, 'visibilitychange');this.onvisible=fn;}}, window={};
const names=['nba','nfl','nhl','soccer','cfb','cbb'];
const R={me:{features:{sport_discovery:true,discovery_pending:true}},boards:{}};
for(const s of names)R.boards[s]={at:0,recs:new Map()};
const timers=new Map(), setTimeout=(fn,ms)=>{timers.set(fn,now+ms);return fn;}, clearTimeout=fn=>timers.delete(fn);
const flush=()=>new Promise(resolve=>setImmediate(resolve));
async function advance(ms){
  now+=ms;
  for(const [fn,at] of Array.from(timers))if(now>=at){timers.delete(fn);fn();}
  await flush();
}
const firstClear=()=>{},firstHold=()=>null,TOKEN='', API='', SESSION={}, BOARD_KEEP=45000, PLATFORMS={};
const failed=(status,doc)=>new ApiError(status,doc), calls=[], pending=new Map();
const fetch=path=>{
  const sport=path.split('=')[1];calls.push(sport);
  return new Promise(resolve=>pending.set(sport,resolve));
};
async function answer(sport,error='',wait='2'){
  assert.ok(pending.has(sport));
  const complete=pending.get(sport);pending.delete(sport);
  complete({status:error?503:200,ok:!error,json:async()=>error?{error}:{sport,records:[]},headers:{get:k=>k==='Retry-After'?wait:null}});
  await flush();
}
const allowed=()=>Object.keys(R.boards).filter(s=>s!=='cbb');
""" + cut(UP, "  function withRetryTime(", "  // Optional suggestions") + cut(
    UP, "  async function boardRead(", "  document.addEventListener('scout-board-subscribed'") + cut(
    UP, "  async function loadBoard(", "  async function loadHits(") + cut(
    HUB, "  function readQueue(", "  const slateHints=") + cut(
    HUB, "  let waitingSport=", "  if(R.me.features?.discovery_pending)discoverAgain();")


def test_pending_deep_link_leaves_a_turn_and_does_not_refill_behind_tap(tmp_path):
    run(JS + """
(async()=>{
  waitingSport=waitForSport('cbb')?'cbb':null;
  assert.equal(waitingSport,'cbb');
  names.slice(0,4).forEach(s=>loadBoard(s));await flush();
  assert.deepEqual(calls,['nba']);
  await advance(4100);
  H.sport='cbb';waitingSport=null;
  R.readBoard.drain();loadBoard('cbb');await flush();
  assert.deepEqual(calls,['nba','cbb']);
  await answer('nba');
  assert.equal(calls.length,2);
  await answer('cbb');
  assert.deepEqual(calls,['nba','cbb','nfl','nhl']);
  await answer('nfl');await answer('nhl');await answer('soccer');
  assert.equal(new Set(calls).size,5);
})();
""", tmp_path)


def test_unavailable_target_cannot_leave_fallback_serial_or_stuck(tmp_path):
    run(JS + """
(async()=>{
  waitingSport='cbb';
  names.slice(0,4).forEach(s=>loadBoard(s));await flush();
  assert.equal(calls.length,1);
  await advance(5000);assert.equal(calls.length,2);
  await answer('nfl');assert.equal(calls.length,3);
  await answer('nba');await answer('nhl');await answer('soccer');
  assert.equal(timers.size,0);
})();
""", tmp_path)


def test_all_and_tap_use_two_plus_one_even_while_discovery_is_pending(tmp_path):
    run(JS + """
(async()=>{
  waitingSport='all';
  names.forEach(s=>loadBoard(s));await flush();
  assert.deepEqual(calls,['nba','nfl']);
  waitingSport=null;H.sport='cfb';R.readBoard.drain();await flush();
  assert.deepEqual(calls,['nba','nfl','cfb']);
  await answer('nba');await answer('nfl');
  assert.equal(calls.length,3);
  H.sport='all';R.readBoard.drain();await flush();
  assert.deepEqual(calls,['nba','nfl','cfb','nhl']);
  await answer('cfb');await answer('nhl');await answer('soccer');await answer('cbb');
  assert.equal(calls.length,6);
})();
""", tmp_path)


@pytest.mark.parametrize("error", ["board_starting", "temporarily_busy"])
def test_cold_pressure_preserves_503_and_original_retry_deadline(tmp_path, error):
    run(JS + """
(async()=>{
  names.forEach(s=>loadBoard(s));await flush();
  await answer('nba','ERROR','60');
  const b=R.boards.nba;
  assert.equal(b.error,true);assert.equal(b.refreshFailed,true);assert.equal(b.retry,true);
  assert.equal(b.starting,1);assert.equal(b.retryAt,now+60000);
  assert.deepEqual(calls,['nba','nfl']);
  await advance(2000);
  assert.deepEqual(calls,['nba','nfl','nhl']);
  await loadBoard('nba',true);assert.equal(calls.length,3);
  await answer('nhl');await answer('nfl');await answer('soccer');await answer('cfb');await answer('cbb');
  assert.equal(timers.size,0);
})();
""".replace("ERROR", error), tmp_path)


def test_real_unavailable_and_warm_refresh_never_dampen_normal_all(tmp_path):
    run(JS + """
(async()=>{
  R.boards.nfl.at=now-1000;
  names.forEach(s=>loadBoard(s,true));await flush();
  await answer('nba','board_unavailable');assert.equal(calls.length,3);
  assert.equal(R.boards.nba.error,true);assert.equal(R.boards.nba.starting,0);
  await answer('nfl','board_starting');assert.equal(calls.length,4);
  assert.equal(R.boards.nfl.refreshFailed,true);assert.equal(R.boards.nfl.at,now-1000);
  await answer('nhl');await answer('soccer');await answer('cfb');await answer('cbb');
  assert.equal(timers.size,0);
})();
""", tmp_path)


def test_single_cold_tab_still_discovers_other_sports_and_prices_stay_independent(tmp_path):
    run(JS + """
(async()=>{
  H.sport='nba';loadBoard('nba');await flush();
  const hints=[],prices=[];
  for(const s of names.slice(1)){
    readHint(s,()=>new Promise(done=>hints.push(done)));
    readPrice(s,()=>new Promise(done=>prices.push(done)));
  }
  await flush();
  assert.equal(hints.length,1);assert.equal(prices.length,2);
  await answer('nba');assert.equal(hints.length,2);
  for(let n=0;n<5;n++){hints[n]();prices[n]();await flush();}
  assert.deepEqual(calls,['nba']);
})();
""", tmp_path)


def test_explicit_all_releases_fallback_immediately_and_timer_never_repeats_a_read(tmp_path):
    run(JS + """
(async()=>{
  waitingSport='cbb';
  for(const s of names.slice(0,4))loadBoard(s);
  await advance(200);assert.deepEqual(calls,['nba']);
  waitingSport=null;H.sport='all';R.readBoard.drain();
  await flush();assert.deepEqual(calls,['nba','nfl']);
  await advance(5000);assert.equal(calls.length,2);
  await answer('nba');await answer('nfl');await answer('nhl');await answer('soccer');
  assert.equal(calls.length,4);assert.equal(timers.size,0);
})();
""", tmp_path)


def test_short_retry_limits_the_brief_slowdown_and_does_not_block_a_tap(tmp_path):
    run(JS + """
(async()=>{
  names.forEach(s=>loadBoard(s));await flush();
  await answer('nba','temporarily_busy','1');
  await advance(999);assert.deepEqual(calls,['nba','nfl']);
  await advance(1);assert.deepEqual(calls,['nba','nfl','nhl']);
  await answer('nhl','board_starting');
  H.sport='cbb';R.readBoard.drain();await flush();
  assert.deepEqual(calls,['nba','nfl','nhl','cbb']);
  await answer('cbb');await answer('nfl');
  await advance(2000);await answer('soccer');await answer('cfb');
  assert.equal(calls.length,6);assert.equal(timers.size,0);
})();
""", tmp_path)
