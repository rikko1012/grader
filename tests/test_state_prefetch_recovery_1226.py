"""Exercise the shipped settings reader against a real partial HTTP response on loopback."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def run_probe(source, tmp_path):
    start = source.index("  async function apiOnce(")
    end = source.index("  async function api(path", start)
    probe = tmp_path / "member-prefetch.cjs"
    probe.write_text(
        r"""
const http = require('node:http');
const calls = [], prefetchedAt = [];
let stalledClosed = false, mode, served;
const server = http.createServer((req, res) => {
  calls.push([mode,req.method,req.url,req.headers['x-upgrade-member']]);
  res.writeHead(200,{'Content-Type':'application/json'});
  if(mode==='stall' && calls.filter(x=>x[0]===mode).length===1){
    res.write('{"rev":');
    res.on('close',()=>{stalledClosed=true;});
    served();
    return;  // Never finishes the body. Only aborting the original fetch frees the socket.
  }
  res.end(JSON.stringify({member: mode==='different'?'another-member':'member-A', rev:7}));
  served();
});
function client(API){
  const SESSION={}, FIRST_ON=true, TOKEN=null, R={me:{member:'member-A'}};
  const firstClear=()=>{}, noteServerTime=r=>prefetchedAt.push([mode,r.scoutAt]), accountChanged=()=>Error('changed'), sessionError=()=>Error('ended');
  // Scale only the application's deadlines. HTTP fetch, aborts and response streaming are real.
  const setTimeout=(f,n)=>global.setTimeout(f,Math.round(n/10));
""" + source[start:end] + r"""
  return {askPrefs, apiOnce, SESSION};
}
(async()=>{
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const results=[];
  for (mode of ['stall','ok','different','expired']){
    const c=client('http://127.0.0.1:'+server.address().port+'/api/upgrade/');
    const started=new Promise(resolve=>{served=resolve});
    c.askPrefs('member-A');
    await started;
    const op=c.apiOnce('state').then(doc=>doc?.rev,err=>err.message);
    if(mode==='expired')c.SESSION.ended=true;
    const result=await Promise.race([op,new Promise(resolve=>global.setTimeout(()=>resolve('timeout'),3800).unref())]);
    results.push([mode,result]);
    if(result==='timeout')break;
  }
  await new Promise(resolve=>global.setTimeout(resolve,50));
  console.log(JSON.stringify({results,calls,stalledClosed,prefetchedAt}));
})().catch(err=>{console.error(err);process.exitCode=1;}).finally(()=>{server.close();server.closeAllConnections();});
""", encoding="utf-8")
    out = subprocess.run([NODE, str(probe)], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(not NODE, reason="Node is not installed")
def test_partial_prefetch_is_aborted_then_read_once_and_account_checked(tmp_path):
    state = run_probe((ROOT / "web/upgrade.js").read_text(encoding="utf-8"), tmp_path)
    assert state["results"] == [["stall", 7], ["ok", 7], ["different", "changed"], ["expired", "ended"]], state
    assert state["stalledClosed"]
    assert dict(state["prefetchedAt"])["ok"] > 0
    assert state["calls"] == [[scenario, "GET", "/api/upgrade/state", "member-A"]
                             for scenario in ("stall", "stall", "ok", "different", "expired")]


@pytest.mark.skipif(not NODE, reason="Node is not installed")
def test_empty_market_sheet_recovers_on_resume_and_timer_without_parallel_reads(tmp_path):
    src = (ROOT / "web/upgrade-hub.js").read_text(encoding="utf-8")
    action = src[src.index("    async 'refresh-markets'()"):src.index("    /* QOL 2026-11-07: the empty alerts")]
    action = action[:action.index("    /* QOL")]
    listeners = src[src.index("  const mtOld="):src.index("  // Consume the signed-in app's one-time")]
    probe = tmp_path / "sheet-recovery.cjs"
    probe.write_text(r"""
const assert=require("node:assert/strict"), document=new EventTarget(), window=new EventTarget();
const H={marketError:'unavailable'}, MT_ON=true, mtNow=Date.now;
let on=true, open=true, tools=true, reads=0, finish, tick;
const navigator={get onLine(){return on;}};
const $=()=>({contains:()=>false}), setInterval=f=>{tick=f;};
const isOpen=()=>open, mtSection=()=>tools, paintMarkets=()=>{}, paintMarketResults=()=>{};
const api=()=>{reads++;return new Promise(r=>{finish=r;});};
const actions={
""" + action + "\n};\n" + listeners + r"""
(async()=>{
  const online=()=>window.dispatchEvent(new Event("online"));
  const visible=()=>document.dispatchEvent(new Event("visibilitychange"));
  const resume=()=>window.dispatchEvent(Object.assign(new Event("pageshow"),{persisted:true}));
  document.hidden=true; online(); tick(); resume(); assert.equal(reads,0);
  document.hidden=false; on=false; visible(); tick(); assert.equal(reads,0);
  on=true; tools=false; online(); tick(); assert.equal(reads,0);
  tools=true; open=false; visible(); online(); tick(); assert.equal(reads,0);
  open=true; online(); visible(); online(); tick(); resume(); assert.equal(reads,1);
  finish({as_of:new Date().toISOString()});await new Promise(setImmediate);
  online(); visible(); tick(); resume(); assert.equal(reads,1);
  H.marketDoc=null; H.marketError='failed'; tick(); tick(); assert.equal(reads,2);
  finish({as_of:new Date(Date.now()-180000).toISOString()});await new Promise(setImmediate);
  resume(); assert.equal(reads,3);
  finish(null);await new Promise(setImmediate);
  tick(); tick(); assert.equal(reads,4);
})().catch(e=>{console.error(e);process.exitCode=1;});
""", encoding="utf-8")
    out = subprocess.run([NODE, str(probe)], capture_output=True, text=True, timeout=12)
    assert out.returncode == 0, out.stderr
