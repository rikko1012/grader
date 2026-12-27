"""start-1223: what the member page does while the server restarts (every release): the last board stays, the page asks again by itself."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")
UP = (ROOT / "web" / "upgrade.js").read_text(encoding="utf-8")
HUB = (ROOT / "web" / "upgrade-hub.js").read_text(encoding="utf-8")


def cut(src, a, b):
    i = src.index(a)
    return src[i:src.index(b, i)]


def run(js, tmp_path):
    (tmp_path / "t.js").write_text("const assert=require('node:assert/strict');\n" + js, encoding="utf-8")
    r = subprocess.run([NODE, str(tmp_path / "t.js")], capture_output=True, text=True, timeout=30, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout) if r.stdout.strip() else None


ERR = next(x for x in UP.splitlines() if "class ApiError extends" in x) + "\n"


def test_the_last_board_stays_on_screen_through_a_restart(tmp_path):
    run(ERR + """
let clock=1e12, answer; const RealDate=Date; Date.now=()=>clock;
const document={hidden:false,dispatchEvent(e){assert.equal(e.type,"scout-board-committed");},addEventListener(type,fn){assert.equal(type,"visibilitychange");this.onvisible=fn;}};
const serverNow=()=>clock;
const BOARD_KEEP=45000, PLATFORMS={}, own=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const offerKey=(p,i)=>p+'|'+i, sportKey=(...a)=>a.join('|'), propKey=r=>r.player.key;
const boardRead=async()=>{if(answer instanceof Error)throw answer;return answer;};
const R={boards:{nba:{at:0,recs:new Map(),props:new Map(),keys:new Map()}}};
""" + cut(UP, "  async function loadBoard(", "  async function loadHits(") + """
const C={serverNow:()=>clock}, expiredOffer=()=>false;
""" + cut(HUB, "  const unavailableReason = r =>", "  function matches(") + """
(async()=>{
  const at=new Date(clock).toISOString();
  const rec={sport:'nba',state:{kind:'fresh'},history:{},scout:{},offer:{platform:'underdog',offer_id:'1',line:20.5,seen_at:at},event:{id:'e'},player:{key:'p'},market:{stat:'points',period:'full_game'}};
  answer={doc:{records:[rec],feeds:{underdog:{state:'ok',at}}},etag:'a'};
  const b=await loadBoard('nba',true);
  clock+=120000;                                          // the next NBA read, two minutes later, meets the restart
  for(const err of [new TypeError('Failed to fetch'),new ApiError(502),new ApiError(503)]){
    answer=err; await loadBoard('nba',true);
    assert.deepEqual([b.recs.size,b.error,b.refreshFailed,b.retry,b.etag],[1,false,true,true,'a']);
    assert.equal(unavailableReason(rec),null);
    clock+=10000;
  }
  clock=1e12+240000;                                      // four minutes: no longer the board of a moment ago
  assert.equal(unavailableReason(rec),'Refresh failed');
  await loadBoard('nba',true); assert.equal(b.error,true);
  answer={doc:{records:[rec],feeds:{}},etag:'b'}; await loadBoard('nba',true);
  assert.deepEqual([b.error,b.refreshFailed,b.retry],[false,false,false]);
  answer=new ApiError(403); await loadBoard('nba',true); assert.equal(b.error,true);      // no membership: gone at once
})();
""", tmp_path)


def test_the_retries_come_soon_grow_and_are_spread(tmp_path):
    got = run("""
const waits=[]; const setTimeout=(f,ms)=>{waits.push(ms);return 1;}, clearTimeout=()=>{};
const b={retry:true,refreshFailed:true}, R={boards:{nba:b}}, retryBoards=new Map(); let roll=0; Math.random=()=>roll;
""" + cut(HUB, "  function retryBoard(s){", "  function requestBoard(") + """
for(let i=0;i<8;i++)retryBoard('nba');
const low=waits.splice(0); roll=.999; retryBoards.clear(); for(let i=0;i<8;i++)retryBoard('nba');
const high=waits.splice(0); roll=0; retryBoards.clear(); b.refreshFailed=false; for(let i=0;i<5;i++)retryBoard('nba');
console.log(JSON.stringify([low,high,waits]));
""", tmp_path)
    low, high, normal = got
    assert low == [2500, 4000, 7000, 12000, 20000, 30000, 30000, 30000] and sum(low[:4]) < 30000
    assert all(h - x > x * .35 for x, h in zip(low, high))
    assert normal == [4000, 12000, 25000, 55000, 55000]


def test_a_page_opened_during_a_restart_starts_when_the_server_is_back(tmp_path):
    run(ERR + """
const naps=[]; const setTimeout=(f,ms)=>{naps.push(ms);queueMicrotask(f);return 1;}, clearTimeout=()=>{}, window={}, covers=[];
const BOOT={covered:true,wake:null}, bootCover=t=>covers.push(t), isObj=x=>!!x&&typeof x==='object', addEventListener=()=>{}, removeEventListener=()=>{};
const document={hidden:false,addEventListener(){},removeEventListener(){}};
Object.defineProperty(globalThis,'navigator',{value:{onLine:true},configurable:true});
let api;
""" + cut(UP, "  const refused = (e) =>", "  /* the app's own files: asked for again") + cut(UP, "  const START_PAUSES", "  async function start() {") + """
(async()=>{
  // who the member is: asked until the server answers, however long the restart takes; an answer about the member is final at once
  let n=0; const down=[new TypeError('x'),new ApiError(502),new ApiError(503),new ApiError(429),new ApiError(502),new ApiError(500),new TypeError('y'),new ApiError(504),new ApiError(502)];
  api=async()=>{if(n<down.length)throw down[n++];return {name:'me'};};
  assert.deepEqual(await askMe(),{name:'me'});
  assert.equal(naps.length,9); assert.deepEqual(naps.slice(0,3),[1000,3000,8000]); assert.ok(naps[3]>=27000&&naps[3]<=33000);
  assert.ok(covers.length&&covers.at(-1)==='');                     // the note is gone when the app opens
  for(const s of [401,403,404]){n=0;api=async()=>{n++;throw new ApiError(s);};assert.equal(await askMe(),null);assert.equal(n,1);}
  // the app's file: four tries, then the page says so
  naps.length=0; n=0; const lost=e=>e instanceof TypeError;
  assert.equal(await patiently(async()=>{if(n++<3)throw new TypeError('x');return 'hub';},lost),'hub');
  assert.equal(naps.length,3); assert.ok(naps[0]<naps[1]&&naps[1]<naps[2]);
  n=0; await assert.rejects(patiently(async()=>{n++;throw new TypeError('x');},lost)); assert.equal(n,4);
  n=0; await assert.rejects(patiently(async()=>{n++;throw new SyntaxError('x');},lost)); assert.equal(n,1);
})();
""", tmp_path)
    assert 'R.me = await askMe();' in UP and 'import("/upgrade/hub.js?r=" + n)' in UP and "await askMe(); if (lostApp()) return;" in UP


def test_an_open_card_waits_for_the_server_too(tmp_path):
    run(ERR + """
const naps=[]; const setTimeout=(f,ms)=>{naps.push(ms);queueMicrotask(f);};
Object.defineProperty(globalThis,'navigator',{value:{onLine:true},configurable:true});
const H={detailSeq:1}, cardOpen=()=>true, document={hidden:false}, detailRev=()=>1, rec=()=>1, key=()=>1; let n=0, fail=3;
const C={researchDoc:async()=>{n++;if(n<fail)throw new ApiError(502);return 'card';}};
""" + cut(HUB, "  async function cardRead(", "  let pendingLine=null;") + """
(async()=>{
  assert.equal(await cardRead(C.researchDoc(),{},1,()=>true),'card'); assert.equal(n,3);
  n=0;fail=99; await assert.rejects(cardRead(C.researchDoc(),{},1,()=>true)); assert.equal(n,5);
  n=0; await assert.rejects(cardRead(C.researchDoc(),{},1,()=>false)); assert.equal(n,1);       // another card is open now
  n=0; C.researchDoc=async()=>{n++;throw new ApiError(404);}; await assert.rejects(cardRead(C.researchDoc(),{},1,()=>true)); assert.equal(n,1);
})();
""", tmp_path)
