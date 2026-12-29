"""Use the actual iPhone first-frame handlers and a fake clock. No browser or network."""
import pytest

from tests.test_page_restart_1223 import NODE, ROOT, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")

FRAME = (ROOT / "web/v3/app-first.html").read_text(encoding="utf-8")
START = """
const start=1800000000000, pending=new Map(), events={}, calls=[], reloads=[], storage=new Map();
let now=start, bad=0, said=false, send, t0=start, calm=1200, iv, light=false;
Date.now=()=>now; Math.random=()=>0;
const setTimeout=(fn,ms)=>{pending.set(fn,now+ms);return fn}, clearTimeout=fn=>pending.delete(fn);
async function advance(ms){
  const end=now+ms;
  for(let n=0;n<24;n++){
    await new Promise(resolve=>setImmediate(resolve));
    const next=[...pending].sort((a,b)=>a[1]-b[1])[0];
    if(!next||next[1]>end){now=end;return;}
    pending.delete(next[0]);now=next[1];next[0]();
  }
  assert.fail('retry loop');
}
const sessionStorage={getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)};
const L={origin:'https://app.invalid',pathname:'/',search:'?sport=nba',hash:'#/board?sport=nba',reload:()=>reloads.push(now-start)};
const addEventListener=(key,fn)=>events[key]=fn;
const D={readyState:'complete',hidden:false,addEventListener};
const f={parentNode:true,addEventListener,classList:{add:k=>f[k]=true,contains:k=>!!f[k]}};
const r={classList:{contains:k=>!!r[k]}},fit=()=>{},css=()=>false;
const W={AbortController,addEventListener,fetch:async(url,opt)=>{
  assert.equal(url,'https://app.invalid/?sport=nba');
  assert.equal(opt.method,'HEAD');assert.equal(opt.cache,'no-store');
  assert.equal(opt.credentials,'same-origin');assert.equal(opt.redirect,'error');
  calls.push(now-start);
  return send(opt.signal);
}};
Object.defineProperty(globalThis,'navigator',{value:{onLine:true},configurable:true});
const reply=(status,after='',type='text/html; charset=utf-8')=>({status,headers:new Headers({'Retry-After':after,'Content-Type':type})});
const lose=async()=>{events.error({target:{tagName:'SCRIPT',src:L.origin+'/v3/member.js'}});await advance(1500);look();await advance(0);};
""" + cut(FRAME, "f.addEventListener('click'", "var links=")


def check(tmp_path, code):
    assert run(START + "(async()=>{\n" + code + """
  assert.equal(pending.size,0);
  console.log('true');
})().catch(e=>{console.error(e);process.exitCode=1});
""", tmp_path)


def test_proxy_502_does_not_replace_the_only_frame_then_recovers_once(tmp_path):
    check(tmp_path, """
  send=()=>reply(now-start<5000?502:200);
  look();assert.deepEqual(calls,[]);
  await lose();assert.deepEqual(reloads,[]);assert.deepEqual(calls,[1500]);
  await advance(3499);look();assert.deepEqual(reloads,[]);
  await advance(120000);look();events.online();
  assert.deepEqual(calls,[1500,5500]);assert.deepEqual(reloads,[5500]);
  assert.equal(+storage.get('scout-app-retry'),start+5500);
""")


@pytest.mark.parametrize("result,n", [
    ("reply(503)", 2), ("reply(504,'20')", 1), ("reply(403)", 1),
    ("reply(200,'','application/json')", 1),
    ("new Promise((_,reject)=>signal.addEventListener('abort',reject))", 2),
])
def test_no_automatic_reload_loop_and_manual_retry_remains_available(tmp_path, result, n):
    check(tmp_path, f"send=signal=>{result};const count={n};" + """
  await lose();await advance(90000);assert.equal(f['a-fail'],true);
  events.online();events.online();look();await advance(30000);
  assert.equal(calls.length,count);assert.deepEqual(reloads,[]);
  events.click({target:{closest:key=>key==='button'}});assert.deepEqual(reloads,[121500]);
""")


def test_offline_waits_for_network_and_online_bursts_share_one_probe(tmp_path):
    check(tmp_path, """
  navigator.onLine=false;send=()=>reply(200);await lose();
  assert.ok(f['a-fail']);assert.deepEqual(calls,[]);assert.deepEqual(reloads,[]);
  navigator.onLine=true;events.online();events.online();await advance(0);
  assert.deepEqual(calls,[1500]);assert.deepEqual(reloads,[1500]);
""")


def test_same_session_retry_guard_needs_no_probe(tmp_path):
    check(tmp_path, """
  storage.set('scout-app-retry',start-2000);await lose();events.online();
  assert.ok(f['a-fail']);assert.deepEqual(calls,[]);assert.deepEqual(reloads,[]);
""")


def test_hidden_app_defers_all_checks_and_retries_only_on_return(tmp_path):
    check(tmp_path, """
  D.hidden=true;send=()=>reply(calls.length===1?503:200);
  await lose();await advance(5000);assert.deepEqual(calls,[]);
  D.hidden=false;events.visibilitychange();await advance(0);
  D.hidden=true;await advance(7000);
  assert.deepEqual(calls,[6500]);assert.deepEqual(reloads,[]);
  D.hidden=false;events.visibilitychange();await advance(0);
  assert.deepEqual(calls,[6500,13500]);assert.deepEqual(reloads,[13500]);
""")


def test_a_nonessential_file_never_probes_when_app_and_hub_are_ready(tmp_path):
    check(tmp_path, """
  W.ScoutV3=true;r['scout-upgrade']=true;await lose();
  assert.deepEqual(calls,[]);assert.deepEqual(reloads,[]);assert.ok(!f['a-fail']);
""")


@pytest.mark.parametrize("recovered", ["f.parentNode=false", "W.ScoutV3=true;r['scout-upgrade']=true"])
def test_a_late_answer_cannot_reload_a_working_app(tmp_path, recovered):
    check(tmp_path, """
  let resolve;send=()=>new Promise(done=>resolve=done);await lose();
  assert.equal(calls.length,1);
""" + recovered + """;resolve(reply(200));await advance(90000);
  assert.deepEqual(reloads,[]);assert.equal(calls.length,1);
""")
