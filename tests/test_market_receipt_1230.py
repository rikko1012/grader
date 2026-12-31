"""A comparison has its own delivery clock even while unrelated HTTP responses finish."""
import http.client
import json
from datetime import datetime, timezone

import pytest

import whop_auth
import workspace_books
import workspace_market_edge
from tests.test_member_price_retry_1226 import ENGINE
from tests.test_page_restart_1223 import ERR, HUB, NODE, UP, cut, run
from tests.test_workspace_api import API, env  # noqa: F401


def test_shared_market_body_and_revalidation_get_a_delivery_time_only_after_success(env, monkeypatch):
    monkeypatch.setenv('SCOUT_MARKET_EDGE', '1')
    body = b'{"sport":"cs2","as_of":"2026-12-30T20:00:00+00:00","rows":{},"props":{}}'
    monkeypatch.setattr(workspace_market_edge, 'shared', lambda *_: (200, body))

    def get(**headers):
        conn = http.client.HTTPConnection('127.0.0.1', env.port, timeout=8)
        try:
            conn.request('GET', API + 'market-edge?sport=cs2', headers=headers)
            response = conn.getresponse()
            return response.status, response.headers, response.read()
        finally:
            conn.close()

    status, head, _ = get()
    assert status != 200 and 'X-Served-At' not in head
    member = {'Cookie': f'{whop_auth.COOKIE}=good-u1'}
    before = datetime.now(timezone.utc).timestamp()
    status, head, data = get(**member)
    assert status == 200 and data == body
    sent = datetime.fromisoformat(head['X-Served-At'])
    assert sent.isoformat(timespec='milliseconds') == head['X-Served-At']
    assert int(before * 1000) <= int(sent.timestamp() * 1000)
    status, head, data = get(**member, **{'If-None-Match': head['ETag']})
    assert status == 304 and data == b''
    assert sent <= datetime.fromisoformat(head['X-Served-At']) <= datetime.now(timezone.utc)
    monkeypatch.setattr(workspace_market_edge, 'shared', lambda *_: (503, b''))
    status, head, data = get(**member)
    assert status == 503 and head['Retry-After'] == '4' and 'X-Served-At' not in head
    assert json.loads(data) == {'error': 'market_edge_unavailable'}


# Use the real reader and one expiry timer, with delayed headers and JSON bodies.
CLOCK = (
    'const window={},TOKEN="",API="",SESSION={};\n' + ERR
    + cut(UP, '  let SKEW = 0;', '  function withRetryTime(')
    + cut(UP, '  const hitCopies =', '  /* board-first-1222: the first read of the account')
    + cut(UP, '  async function api(path,', '  /* journey 2026-11-30:')
    + ENGINE.replace(cut(ENGINE, 'function api(path){', 'const doc=s=>'), '')
            .replace('serverNow:()=>now', 'serverNow,marketReceipt:doc=>marketReceipts.get(doc)')
            .replace('noteDeadline=()=>{},', '')
    + cut(HUB, '  let nextPriceExpiry=', '  // A contract belongs')
    + cut(HUB, '  function expirePrices(){', '  function redrawExpired(')
    + """
const $=()=>({isConnected:true}),base=now;
let paints=0;
function redrawExpired(){paints++;}
const market={sport:'nba',as_of:AS_OF,rows:{},props:{}};
const reply=(sent,json,stamp=new Date(sent).toISOString())=>({status:200,ok:true,json,
  headers:{get:k=>k==='Date'?new Date(sent).toUTCString():k==='X-Served-At'?stamp:null}});
""".replace('AS_OF', json.dumps(workspace_books._iso(1800000000.019)))
)
node = pytest.mark.skipif(NODE is None, reason='node is needed')


@node
def test_delayed_index_cannot_rewind_a_fresh_market_body_or_trigger_a_second_request(tmp_path):
    run(CLOCK + """
let indexReply,edgeBody;
async function fetch(path){
  if(path.startsWith('research-index'))return new Promise(resolve=>indexReply=()=>resolve(reply(base-30,async()=>({}),null)));
  calls.push(path);
  return reply(base+20,()=>new Promise(resolve=>edgeBody=()=>resolve(market)));
}
(async()=>{
  H.sport='nba';
  now=base-35;const index=apiOnce('research-index?sport=nba');await flush();
  now=base+30;const check=loadMarketEdge(['nba']);await flush();
  now=base+85;indexReply();await index;
  now=base+175;edgeBody();await check;
  // First Date was base at +30 ms. The late index must not rewind the board.
  assert.equal(serverNow(),base+145);
  assert.equal(mxDoc({sport:'nba'}),market);
  assert.equal(mxDoc({sport:'nba',started:true}),null);
  assert.equal(mxDoc({sport:'nba',expired:true}),null);
  assert.equal(mxRetry.size,0);
  await step(5000);resumePrices();await flush();
  assert.deepEqual(calls,['market-edge?sport=nba']);
})();
""", tmp_path)


@node
@pytest.mark.parametrize("delivery", ["older", "earlier-second", "newer", "missing"])
def test_comparison_after_undated_board_cannot_reopen_a_stake(tmp_path, delivery):
    run(CLOCK + """
let elapsed=0,send;
const performance={now:()=>elapsed};
const fetch=async()=>send();
(async()=>{
  now=base;
  R.me={member:'active'};
  const kind="DELIVERY",marketAt=base+({older:2000,'earlier-second':3999,newer:5000,missing:2000})[kind];
  now=base+4000;elapsed=4000;
  const end=now;
  send=()=>{const r=reply(marketAt,async()=>market);
    if(kind==="missing"){const h=r.headers;r.headers={get:k=>k==="Date"?null:h.get(k)};}
    return r;};
  const view=await apiOnce("market-edge?sport=nba");
  assert.equal(C.marketReceipt(view).served,marketAt);
  assert.equal(serverNow(),kind==="newer"?base+5000:end);
  // A normal server response can still correct a fast or slow phone.
  now+=2000;elapsed+=2000;
  send=()=>reply(kind==="newer"?base+9000:base+5000,async()=>({}));
  await apiOnce("research-index?sport=nba");
  assert.equal(serverNow(),kind==="newer"?base+9000:base+5000);
})();
""".replace("DELIVERY", delivery), tmp_path)


@node
@pytest.mark.parametrize('fault', ['unavailable', 'backward', 'idle'])
def test_successful_clock_survives_retries_and_device_drift(tmp_path, fault):
    run(CLOCK + """
let elapsed=0,send;
const performance={now:()=>elapsed};
const fetch=async()=>send();
const get=()=>apiOnce('research-index?sport=nba');
const date=at=>reply(at,async()=>({}),null);
(async()=>{
  send=()=>date(base);
  await get();elapsed=3000;now+=3000;
  if (FAULT==='unavailable') {
    send=()=>({...date(base+120000),status:503,ok:false});
    await assert.rejects(get());
    send=()=>date(base+3000);
    await get();assert.equal(serverNow(),base+3000);
  } else {
    // Some devices suspend the elapsed timer while asleep.
    now+=2000;
    if (FAULT==='backward') elapsed+=2000;
    assert.equal(serverNow(),base+5000);
    if (FAULT==='backward') now-=120000;
    assert.equal(serverNow(),base+5000);
    send=()=>date(base+3000);
    await get();assert.equal(serverNow(),base+5000);
    elapsed+=1000;now+=1000;
    send=()=>date(base+6000);
    await get();assert.equal(serverNow(),base+6000);
  }
})();
""".replace('FAULT', repr(fault)), tmp_path)


@node
@pytest.mark.parametrize('skew', [-420000, 420000])
def test_server_calibration_survives_late_reads_and_a_device_clock_change(tmp_path, skew):
    run(CLOCK + """
let elapsed=0,send;
const performance={now:()=>elapsed};
const fetch=async()=>send();
const get=()=>apiOnce('research-index?sport=nba');
const date=at=>reply(at,async()=>({}),null);
const early=async()=>date(base+1000);
const askPrefs=()=>{};
const advance=ms=>{now+=ms;elapsed+=ms;};
(async()=>{
  // Neither a slow nor a fast device can supply the initial server time.
  now=base+DEVICE;
  send=()=>date(base);
  await get();assert.equal(serverNow(),base);
  advance(4500);
  send=()=>date(base+2000);
  await get();assert.equal(serverNow(),base+4500);
  // The membership reply can arrive behind a more recent quote as well.
  await apiOnce('me');assert.equal(serverNow(),base+4500);
  // A held first-page response used its original receipt, not the decode time.
  noteServerTime({...date(base+1000),scoutAt:base+DEVICE+1000});
  assert.equal(serverNow(),base+4500);
  // Device jumps forward while this request is outstanding. Its old reply
  // cannot calibrate the changed device. A subsequent request can.
  send=()=>{advance(1500);now+=3600000;return date(base+4000);};
  await get();
  // A delayed sample can correct only the wall jump, not erase elapsed time.
  send=()=>date(base+4000);
  await get();assert.equal(serverNow(),base+6000);
  send=()=>date(base+6000);
  await get();assert.equal(serverNow(),base+6000);
  // An earlier response waiting for its consumer used the old device clock.
  noteServerTime({...date(base+1000),scoutAt:base+DEVICE+1000});
  assert.equal(serverNow(),base+6000);
  // A delayed 304 still returns the originally validated body, without
  // moving the calibrated clock back or giving the body more time.
  window.scoutFast=true;R.me={member:'local'};R.hits={};
  const kept={rows:R.hits};hitCopies.set(R.hits,{member:'local',doc:kept,tag:'test'});
  advance(3000);
  send=()=>({...date(base+7000),status:304,ok:false});
  assert.equal(await apiOnce('hits'),kept);
  assert.equal(serverNow(),base+9000);
  now-=3600000;
  send=()=>date(base+9000);
  await get();assert.equal(serverNow(),base+9000);
  send=()=>date(base+12000);
  await get();assert.equal(serverNow(),base+12000);
})();
""".replace('DEVICE', str(skew)), tmp_path)


@node
def test_future_at_delivery_is_rejected_even_after_body_decode_and_no_header_preserves_date(tmp_path):
    run(CLOCK + """
let sent=base+50, stamp=new Date(sent).toISOString();
const fetch=async()=>reply(sent,async()=>{now+=500;return {...market};},stamp);
(async()=>{
  const edition=mxEdition('nba'),read=()=>apiOnce('market-edge?sport=nba');
  market.as_of=new Date(sent+1).toISOString();
  assert.equal(keepPrices('nba',await read(),edition),false);
  market.as_of=new Date(sent).toISOString();
  assert.equal(keepPrices('nba',await read(),edition),true);
  for(stamp of [null,'invalid']){
    const original=await read();
    assert.equal(C.marketReceipt(original),undefined);
    assert.equal(keepPrices('nba',original,edition),true);
  }
  stamp=new Date(sent).toISOString();
  assert.equal(C.marketReceipt(await apiOnce('market-tools')),undefined);
})();
""", tmp_path)


@node
def test_receipt_ages_document_rows_and_best_price_on_one_timer_with_no_extra_lifetime(tmp_path):
    run(CLOCK + """
const fetch=async()=>reply(base+920,async()=>market);
(async()=>{
  // A shared body with 80ms of its original 90s lifetime remaining.
  market.as_of=new Date(base-89000).toISOString();
  const row={sport:'nba',offer:{platform:'app',offer_id:'1',revision:'r',line:5},
    event:{id:'e'},player:{key:'p'},market:{stat:'points',period:'game'}};
  const e={id:['nba','app','1','r','e','p','points','game',5],at:base+920,until:base+960};
  market.rows['app|1']={evidence:e};
  now=base+930;
  const d=await apiOnce('market-edge?sport=nba'),clock=C.marketReceipt(d);
  assert.equal(keepPrices('nba',d,mxEdition('nba')),true);
  assert.equal(mxRow(row),market.rows['app|1']);
  const prop={expires_at:new Date(e.until).toISOString()};
  assert.equal(currentBest(prop,clock),prop);
  e.at++;assert.equal(mxRow(row),null);e.at--;
  assert.equal(timers.size,1);
  await step(39);assert.equal(mxRow(row),market.rows['app|1']);
  await step(1);assert.equal(paints,1);assert.equal(mxRow(row),null);
  assert.equal(currentBest(prop,clock),null);
  await step(39);assert.equal(mxDoc(row),d);
  await step(1);assert.equal(paints,2);assert.equal(mxDoc(row),null);
  assert.equal(keepPrices('nba',d,mxEdition('nba')),false);
  assert.equal(timers.size,0);
})();
""", tmp_path)


@node
@pytest.mark.parametrize('cutoff', ['start_utc', 'lock_utc', 'expires_at'])
def test_delivery_clock_cannot_show_a_comparison_past_a_game_or_offer_cutoff(tmp_path, cutoff):
    js = cut(UP, '  const locks = new WeakMap();', '  const startWord') + CLOCK.replace(
        'started:r=>r.started', 'started,lockTime:event=>locks.get(event)?.at')
    run(js + """
const fetch=async()=>reply(base+920,async()=>market);
(async()=>{
  const later=new Date(base+60000).toISOString(),soon=new Date(base+1000).toISOString();
  const row={sport:'nba',event:{start_utc:later,lock_utc:later},offer:{}};
  const field='FIELD';
  (field==='expires_at'?row.offer:row.event)[field]=soon;
  now=base+930;
  const d=await apiOnce('market-edge?sport=nba');
  assert.equal(keepPrices('nba',d,mxEdition('nba')),true);
  assert.equal(mxDoc(row),d);
  await step(79);assert.equal(mxDoc(row),d);
  await step(1);assert.equal(paints,1);
  // The separate whole-second board clock is still behind.
  assert.equal(C.started(row),false);assert.equal(mxDoc(row),null);
})();
""".replace('FIELD', cutoff), tmp_path)
