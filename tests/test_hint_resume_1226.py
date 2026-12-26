"""Exercise actual direct-link retry code without a browser, timers or requests."""
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="node unavailable")
def test_hint_due_hidden_or_covered_resumes_once_and_respects_latest_deadline():
    js = (Path(__file__).resolve().parents[1] / "web/upgrade-hub.js").read_text(encoding="utf8")
    logic = js[js.index("  const warmingSports="):js.index("  function listedSports()")]
    resume = js[js.index("  const POLL_MS="):js.index("  document.addEventListener('visibilitychange',resumeBoards)")]
    section = js[js.index("    H.section=name;\n    if(name==='board')"):js.index("    const games=name==='board'&&H.view")]
    script = r"""
const assert=require('node:assert/strict'), R={boards:{nhl:{}}}, H={section:'board',sport:'nba',polledAt:{}},
  document={hidden:false},slateHints=new Map(),hintBusy=new Set(),isOpen=()=>true,allowed=()=>['nhl'],
  visibleSports=()=>[],boardStarting=()=>false,syncSportTabs=()=>{},discoverSports=()=>{},resumeDiscovery=()=>{},boardRequests=new Map();
const timers=[], setTimeout=(f,n)=>{timers.push({f,n});return f}, clearTimeout=()=>{},setInterval=()=>{};
let now=1000000,calls=0;
Date.now=()=>now; Math.random=()=>0;
const api=async()=>{assert.equal(document.hidden,false);assert.equal(H.section,'board');calls++;
  return {sport:'nhl',books:['underdog']}};
const readHint=(s,f)=>Promise.resolve().then(f), settle=()=>new Promise(r=>setImmediate(r));
""" + logic + resume + "\nfunction resumeSection(name){ const from=H.section;\n" + section + r"""
}
(async()=>{
  const known={books:[],at:now-1000};
  slateHints.set('nhl',known);
  retryHint('nhl',{status:503,retryAt:now+5000});
  now+=4999;resumeBoards();await settle();assert.equal(calls,0);
  now+=31;document.hidden=true;timers.shift().f();resumeBoards();await settle();
  assert.equal(calls,0);assert.strictEqual(slateHints.get('nhl'),known);
  document.hidden=false;resumeBoards();resumeBoards();await settle();
  assert.equal(calls,1);assert.deepEqual(slateHints.get('nhl').books,['underdog']);
  retryHint('nhl',{status:503,retryAt:now+5000});
  H.section='tools';now+=5030;timers.shift().f();await settle();
  assert.equal(calls,1);resumeSection('board');await settle();
  assert.equal(calls,2);assert.equal(timers.length,0);
  // A successful full board arriving after scheduling owns the next hint.
  retryHint('nhl',{status:503,retryAt:now+5000});
  R.boards.nhl.at=now+100;now+=5030;timers.shift().f();await settle();
  assert.equal(calls,2);assert.equal(hintFailures.has('nhl'),false);
  // The early retries are exhausted. A later 429 still gates manual and
  // ordinary reads. It cannot create a fourth background timer.
  hintAttempts.set('nhl',3);now+=62000;
  retryHint('nhl',{status:429,retryAt:now+90000});
  assert.equal(timers.length,0);now+=61000;
  refreshHints(['nhl']);resumeBoards();await settle();assert.equal(calls,2);
  now+=29000;resumeBoards();await settle();assert.equal(calls,3);
  assert.equal(timers.length,0);assert.equal(hintFailures.size,0);
  console.log('done');
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    run = subprocess.run(["node", "-e", script], capture_output=True, timeout=8, text=True)
    assert run.returncode == 0 and "done" in run.stdout, run.stderr
