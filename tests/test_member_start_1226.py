"""Retry deadlines and prices across a newly filled board, using the shipped JavaScript."""
import pytest

from tests.test_member_price_retry_1226 import ENGINE
from tests.test_page_restart_1223 import ERR, HUB, NODE, UP, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")


def test_busy_early_board_spends_one_retry_budget_and_obeys_the_original_clock(tmp_path):
    run(ERR + """
let now=1800000000000, count=0, loaded=0, next;
Date.now=()=>now; Math.random=()=>0;
const firstClear=()=>{},firstHold=()=>null;
const TOKEN='', API='', SESSION={}, BOARD_KEEP=45000, PLATFORMS={};
const b={at:0,recs:new Map()}, R={boards:{nba:b}}, H={section:'board'};
const retryBoards=new Map(), isOpen=()=>true, visibleSports=()=>['nba'], document={hidden:false,dispatchEvent(){},addEventListener(type,fn){assert.equal(type,'visibilitychange');this.onvisible=fn;}};
const timers=new Map(), setTimeout=(fn,ms)=>{timers.set(fn,ms);return fn;}, clearTimeout=fn=>timers.delete(fn);
const load=()=>loaded++, failed=(status,doc)=>new ApiError(status,doc);
const reply=(status,doc,after=null)=>({status,ok:status===200,json:async()=>doc,headers:{get:k=>k==='Retry-After'?after:null}});
const cold=()=>reply(503,{error:'board_starting'},'180');
const pre=cold();pre.scoutAt=now-4000;
let first=pre;
const window={scoutFast:true,scoutEarly:()=>{const r=first;first=null;return r;}};
const fetch=async()=>{count++;return next;};
""" + cut(UP, "  function withRetryTime(", "  // Optional suggestions") +
        cut(UP, "  async function boardRead(", "  document.addEventListener('scout-board-subscribed'") +
        cut(UP, "  async function loadBoard(", "  async function loadHits(") +
        cut(HUB, "  function retryBoard(s){", "  function requestBoard(") + """
(async()=>{
  const deadline=pre.scoutAt+180000;
  const date=Object.assign(cold(),{scoutAt:pre.scoutAt,headers:{get:k=>k==='Retry-After'?new Date(deadline).toUTCString():null}});
  assert.equal(withRetryTime(date,{}).retryAt,deadline);
  await loadBoard('nba',true);
  assert.deepEqual([b.starting,b.error,b.retry,b.retryAt,count],[1,true,true,deadline,0]);
  retryBoard('nba');
  const handle=retryBoards.get('nba');
  assert.equal(timers.get(handle.timer),176000);
  now=deadline-1;
  await loadBoard('nba',true);retryBoard('nba');
  assert.equal(retryBoards.get('nba'),handle);
  assert.equal(count,0);
  assert.equal(timers.size,1);
  for(let n=1;n<=3;n++){
    now=b.retryAt;
    const fn=retryBoards.get('nba').timer;
    timers.delete(fn);fn();
    assert.equal(loaded,n);
    next=n===2?reply(503,{error:'temporarily_busy'},'120'):cold();
    await loadBoard('nba',true);retryBoard('nba');
    assert.equal(count,n);
    assert.equal(b.retry,n<3);
    assert.equal(timers.size,n<3?1:0);
  }
  next=reply(200,{sport:'nba',records:[]});
  await loadBoard('nba',true);
  assert.equal(count,3); // a tap still cannot override the last server wait
  now=b.retryAt;
  await loadBoard('nba',true);retryBoard('nba');
  assert.deepEqual([count,b.starting,b.retry,b.error,b.refreshFailed,b.recs.size],[4,0,false,false,false,0]);
  next=cold();
  await loadBoard('nba',true);retryBoard('nba');
  assert.equal(b.starting,1);
  assert.equal(timers.size,1);
  now=b.retryAt;
  next=reply(403,{error:'denied'});
  await loadBoard('nba',true);retryBoard('nba');
  assert.deepEqual([b.error,b.retry,b.starting,timers.size],[true,false,0,0]);
})();
""", tmp_path)


def test_prices_wait_through_a_new_200_without_extending_old_prices(tmp_path):
    run(ENGINE + """
(async()=>{
  const b=R.boards.nba;
  const r={sport:'nba',offer:{platform:'underdog',offer_id:'a',revision:7,line:10.5},
    event:{id:'g'},player:{key:'k'},market:{stat:'points',period:'game'}};
  const current=s=>{
    const d=doc(s);
    const e={id:['nba','underdog','a',7,'g','k','points','game',10.5],at:now-1,until:now+90000};
    d.rows['underdog|a']={evidence:e,fav:{edge:1.2}};
    return d;
  };
  response=s=>Promise.resolve(doc(s));
  await loadMarketEdge(['nba']);
  const first=H.mx.nba;
  await step(1000);
  response=()=>busy(503,now+180000);
  await loadMarketEdge(['nba']);
  assert.equal(mxDoc(r),first);
  b.recs=new Map([['underdog|a',r]]);b.at=now;
  assert.equal(mxDoc(r),null);
  response=s=>Promise.resolve(current(s));
  for(const delta of [60000,60000,59999]){
    await step(delta);
    edgeIfStale(['nba'],true);
    await flush();
    assert.deepEqual(calls,['nba','nba']);
    assert.equal(mxDoc(r),null);
  }
  await step(1);
  assert.deepEqual(calls,['nba','nba','nba']);
  assert.equal(mxRow(r).fav.edge,1.2);
  assert.equal(mxRow({...r,offer:{...r.offer,revision:8}}),null);
  assert.equal(mxRetry.size,0);
  await step(90000);
  assert.equal(mxRow(r),null);
})();
""", tmp_path)
