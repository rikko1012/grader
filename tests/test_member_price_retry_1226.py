"""Controlled clocks on the actual JavaScript. No account, browser or provider."""
import pytest

from tests.test_page_restart_1223 import ERR, HUB, NODE, UP, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")

ENGINE = '''
let now=1800000000000;
Date.now=()=>now;
const H={section:'board',sport:'all',mx:{},mxAt:{}},MX=true;
const R={boards:{nba:{at:4,recs:new Map()},nfl:{at:8,recs:new Map()}}},boardRequests=new Map();
const document={hidden:false},isOpen=()=>true,allowed=()=>Object.keys(R.boards);
const draws=[],cardOpen=()=>!!H.detail,paintDetail=()=>draws.push(H.detail);
const paintBoardSoon=()=>{},noteDeadline=()=>{},unpricedPP=()=>false;
const C={serverNow:()=>now,started:r=>r.started},expiredOffer=r=>r.expired;
const calls=[],timers=new Map();
Math.random=()=>0;
function setTimeout(fn,ms){timers.set(fn,now+ms);return fn;}
function clearTimeout(fn){timers.delete(fn);}
const flush=()=>new Promise(resolve=>setImmediate(resolve));
async function step(ms){
  now+=ms;
  for(const [fn,at] of Array.from(timers))if(now>=at){timers.delete(fn);fn();}
  await flush();
}
let response;
function api(path){
  const s=path.split('=')[1];calls.push(s);return response(s);
}
const doc=s=>({sport:s,as_of:new Date(now).toISOString(),rows:{},props:{}});
const busy=(status=503,retryAt)=>Promise.reject({status,retryAt,doc:{error:'temporarily_busy'}});
''' + cut(HUB, '  const visibleSports =', '  /* QOL 2026-11-07: the refresh button') + cut(
    HUB, '  function readQueue(', '  const slateHints=') + cut(
    HUB, '  const mxEditions=', '  const mxValue =') + cut(
    HUB, '  const edgeVisible =', '  /* ---- Dota model estimates')


def test_busy_is_one_retry_budget_per_sport(tmp_path):
    run(ENGINE + """
(async()=>{
  response=s=>busy(503,s==='nba'&&calls.length===1?now+12000:0);
  await loadMarketEdge(['nba','nfl']);
  await loadMarketEdge(['nba','nfl']);
  await step(4999);
  assert.deepEqual(calls,['nba','nfl']);
  await step(1);
  assert.deepEqual(calls,['nba','nfl','nfl']);
  document.hidden=true;
  await step(7000);
  assert.equal(calls.length,3);
  document.hidden=false;
  resumePrices();resumePrices();
  await flush();
  assert.deepEqual(calls,['nba','nfl','nfl','nba']);
  await step(3000);
  await step(7000);
  await step(13000);
  await step(7000);
  await step(100000);
  assert.deepEqual(calls,['nba','nfl','nfl','nba','nfl','nba','nfl','nba']);
  assert.equal(timers.size,0);
  response=s=>Promise.resolve(doc(s));
  await loadMarketEdge(['nba']);
  assert.equal(mxDoc({sport:'nba'}).sport,'nba');
  response=()=>busy(403);
  await loadMarketEdge(['nba']);
  assert.equal(mxDoc({sport:'nba'}),null);
  assert.equal(timers.size,0);
  const before=calls.length;
  resumePrices();await flush();
  assert.equal(calls.length,before);
})();
""", tmp_path)


def test_original_lifetimes_and_market_join(tmp_path):
    from workspace_market_edge import STALE_S, TTL
    assert TTL + STALE_S == 90
    run(ENGINE + """
(async()=>{
  const row={sport:'nba',offer:{platform:'underdog',offer_id:'id',revision:1,line:8.5},
    event:{id:54},player:{key:'p'},market:{stat:'pts',period:'game'}};
  const d=doc('nba'), e={id:['nba','underdog','id',1,54,'p','pts','game',8.5],at:now-1,until:now+9000};
  d.rows['underdog|id']={evidence:e,fav:{edge:1}};
  response=()=>Promise.resolve(d);
  await loadMarketEdge(['nba']);
  assert.equal(mxRow(row).fav.edge,1);
  assert.equal(mxRow({...row,offer:{...row.offer,line:9.5}}),null);
  assert.equal(mxRow({...row,offer:{...row.offer,revision:2}}),null);
  assert.equal(mxDoc({...row,expired:true}),null);
  assert.equal(mxDoc({...row,started:true}),null);
  response=()=>busy();
  now+=1000;
  await loadMarketEdge(['nba']);
  assert.equal(mxRow(row).fav.edge,1);
  now+=8000;
  assert.equal(mxRow(row),null);
  assert.equal(mxDoc(row),d);
  now+=80999;
  assert.equal(mxDoc(row),d);
  now+=1;
  assert.equal(mxDoc(row),null);
  assert.equal(keepPrices('nba',d,mxEdition('nba')),false);
  const epoch=mxEdition('nba');
  assert.equal(keepPrices('nba',doc('nba'),epoch),true);
  R.boards.nba.recs=new Map();
  assert.equal(mxDoc(row),null);
  assert.equal(keepPrices('nba',doc('nba'),epoch),false);
  assert.equal(keepPrices('nba',doc('nfl'),mxEdition('nba')),false);
  assert.equal(keepPrices('nba',doc('nba'),mxEdition('nba')),false);
  mxRetry.clear();timers.clear();
  response=()=>Promise.resolve(doc('nba'));
  await loadMarketEdge(['nba']);
  assert.equal(mxRetry.get('nba').at-now,30000);
  now+=1000;
  assert.equal(keepPrices('nba',doc('nba'),mxEdition('nba')),true);
  response=()=>Promise.resolve(doc('nba'));
  now+=90000;
  mxRetry.clear();
  expireMarketPrices();expireMarketPrices();
  await flush();
  assert.equal(calls.length,4);
})();
""", tmp_path)


def test_generic_busy_retry_does_not_compound_or_ignore_retry_after(tmp_path):
    run("""
let count=0;
const ApiError=class extends Error{};
const setTimeout=fn=>fn();
const apiOnce=async ()=>{count++;throw Object.assign(new ApiError(),{status:503,doc:{error:'busy'}});};
""" + cut(UP, '  function withRetryTime(', '  /* speed-1217: an answer') +
        cut(UP, '  async function api(path,', '  /* journey 2026-11-30:') + """
(async()=>{
  const now=Date.now();
  const err=withRetryTime({status:503,headers:{get:k=>k==='Retry-After'?'17':null}},{});
  assert.ok(err.retryAt>=now+17000);
  await assert.rejects(api('market-edge?sport=nba'));
  assert.equal(count,1);
  await assert.rejects(api('anything-else'));
  assert.equal(count,4);
})();
""", tmp_path)
    assert 'path.startsWith("market-edge?") ? withRetryTime(r, err)' in UP


# A starred player opens above the current page without changing the board's sport.
HIDDEN_CARD = """
  H.sport='nba';H.detail='nfl|app|line';H.cardTab='lines';
  response=()=>busy(503,now+7000);
  await loadMarketEdge(['nfl']);
  document.hidden=true;await step(7000);resumePrices();await flush();
  assert.deepEqual(calls,['nfl']);
  assert.equal(mxRetry.get('nfl').due,true);
  response=s=>Promise.resolve(doc(s));
"""


@pytest.mark.parametrize('section', ['board', 'studio', 'all'])
def test_price_retry_resumes_only_once_for_the_open_card(tmp_path, section):
    view = "H.sport='all';" if section == "all" else f"H.section='{section}';"
    run(ENGINE + "(async()=>{" + HIDDEN_CARD + view + """
  if(H.section==='board')assert.ok(keepPrices('nba',doc('nba'),mxEdition('nba')));
  document.hidden=false;resumePrices();resumePrices();await flush();resumePrices();await flush();
  assert.deepEqual(calls,['nfl','nfl']);
  assert.deepEqual(draws,[H.detail]);
  assert.ok(mxDoc({sport:'nfl'}));
  assert.equal(mxRetry.size,0);
})();
""", tmp_path)


@pytest.mark.parametrize('away', ["H.detail=null", "H.detail='nba|app|other'", "document.hidden=true", "delete R.boards.nfl"])
def test_queued_card_retry_rechecks_visibility_before_sending(tmp_path, away):
    run(ENGINE + "(async()=>{" + HIDDEN_CARD + """
  H.section='studio';document.hidden=false;resumePrices();
  assert.ok(mxQueued.has('nfl'));
  """ + away + """;
  await flush();resumePrices();await flush();
  assert.deepEqual(calls.filter(s=>s==='nfl'),['nfl']);
  assert.equal(mxQueued.has('nfl'),false);
  assert.equal(mxRetry.get('nfl').due,true);
  assert.equal(mxDoc({sport:'nfl'}),null);
})();
""", tmp_path)


@pytest.mark.parametrize('during', [False, True], ids=['queued', 'in-flight'])
def test_resumed_card_cannot_send_or_commit_after_an_account_change(tmp_path, during):
    # Exercise the real preflight and response account gates on the resumed read.
    api = cut(UP, '  async function apiOnce(', '  /* board-first-1222:') + cut(
        UP, '  async function api(path,', '  /* journey 2026-11-30:')
    engine = ENGINE.replace(cut(ENGINE, "function api(path){", "const doc=s=>"), "")
    run(ERR + engine + """
  let release;
  const SESSION={},TOKEN='',API='',noteServerTime=()=>{},firstClear=()=>{};
  const accountChanged=()=>new ApiError(401,{error:'account_changed'});
  const fetch=()=>new Promise(resolve=>{calls.push('nfl');release=resolve;});
  """ + api + """
(async()=>{
  H.section='studio';H.sport='nba';H.detail='nfl|app|line';H.cardTab='lines';
  document.hidden=true;retryPrice('nfl',{status:503});await step(5000);
  const during=""" + ('true' if during else 'false') + """;
  document.hidden=false;resumePrices();
  assert.ok(mxQueued.has('nfl'));
  if(during)await flush();
  SESSION.changed=true;
  if(during)release({ok:true,json:async()=>doc('nfl')});
  await flush();resumePrices();await step(60000);
  assert.deepEqual(calls,during?['nfl']:[]);
  assert.equal(mxDoc({sport:'nfl'}),null);
  assert.equal(timers.size,0);
})();
""", tmp_path)


def test_pending_all_prices_follow_only_the_foreground_sport(tmp_path):
    run(ENGINE + """
(async()=>{
  response=()=>busy(503,now+7000);
  await loadMarketEdge(['nba','nfl']);
  document.hidden=true;await step(7000);resumePrices();await flush();
  assert.deepEqual(calls,['nba','nfl']);
  H.sport='nba';document.hidden=false;response=s=>Promise.resolve(doc(s));
  resumePrices();await flush();
  assert.deepEqual(calls,['nba','nfl','nba']);
  assert.equal(mxRetry.get('nfl').due,true);
  H.sport='nfl';edgeIfStale();await flush();
  assert.deepEqual(calls,['nba','nfl','nba','nfl']);
  assert.equal(mxRetry.size,0);
})();
""", tmp_path)
