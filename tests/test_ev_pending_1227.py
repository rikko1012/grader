"""Only the visible price list may ask for a deferred read. No stored answer crosses that wait."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import time
from types import SimpleNamespace

import pytest

import background_turn
import server
import workspace_api as api
import workspace_ev as ev
import workspace_listings as listing
from tests.test_ev_open_withdrawal_1226 import board, positives, reference_tables  # noqa: F401
from tests.test_pickem_ev import iso
from tests.test_web_headroom_1226 import limits  # noqa: F401


@pytest.fixture
def prices(board, limits, monkeypatch):
    monkeypatch.setenv("SCOUT_PICKEM_EV", "1")
    monkeypatch.setattr(background_turn, "COLD_WAIT_S", 0)
    monkeypatch.setattr(api, "access", lambda *a: {"nba": True})
    handler = SimpleNamespace(send=lambda st, doc, headers=None: (st, doc, headers),
                              send_shared=lambda key, st, body: (st, json.loads(body), None))

    def read(**kw):
        q = dict(app="prizepicks", entry="flex", n="6", open="1", ev_wait="1")
        return api.get_pickem_ev(handler, server, dict(q, **kw), None, None, None)

    limits["container_anon_mb"] = 3990
    return read


DEFERRED = (202, {"state": "pending", "retry_after_s": 5}, {"Retry-After": "5"})


@pytest.mark.parametrize("entry", ["", "flex"])
def test_real_admission_failure_and_cached_refusal_only_invite_bounded_page_retry(prices, board, limits, entry):
    assert prices(entry=entry) == prices(entry=entry) == DEFERRED
    assert prices(entry=entry, ev_wait="0") == (503, {"error": "ev_busy"}, None)
    assert prices(entry=entry, ev_wait="") == (503, {"error": "busy"}, None)
    assert not board.calls and not ev._LAST and not ev._FIT and not server._INFLIGHT
    board.now += 5
    limits["container_anon_mb"] = 1650
    status, data, _ = prices(entry=entry)
    assert status == 200 and positives(data) == ["over"]


@pytest.mark.parametrize("change", ["expired", "locked", "pulled", "payout", "still_current"])
def test_concurrent_foreground_retries_use_current_evidence_only(prices, board, limits, monkeypatch, change):
    builds, build = [], ev.build

    def counted(*a, **kw):
        builds.append(1)
        time.sleep(.025)
        return build(*a, **kw)

    monkeypatch.setattr(ev, "build", counted)
    if change == "expired":
        board.rows[0]["offer"]["expires_at"] = iso(board.now + 5)
    if change == "locked":
        board.rows[0]["event"]["lock_utc"] = iso(board.now + 5)
    assert prices() == DEFERRED and not builds
    board.now += 5
    if change in ("pulled", "payout"):
        listing.LIVE["nba"] = {"at": board.now, "cards": {}, "omit": {board.key} if change == "pulled" else set(),
                               "payouts": {board.key: {}} if change == "payout" else {}}
    limits["container_anon_mb"] = 1650
    with ThreadPoolExecutor(max_workers=8) as pool:
        answers = list(pool.map(lambda _: prices(), range(32)))
    st, doc, _ = answers[0]
    assert st == 200 and all(a == answers[0] for a in answers)
    assert builds == [1] and not server._INFLIGHT
    if change == "still_current":
        assert positives(doc) == ["over"]
    else:
        assert not doc["rows"] and not doc["model_only"]


def test_lookalike_busy_reply_and_real_errors_are_not_pending(prices, monkeypatch):
    monkeypatch.setattr(ev, "shared", lambda *a: tuple(list(server._ADMISSION_BUSY)))
    assert prices() == (503, {"error": "ev_busy"}, None)
    monkeypatch.setattr(ev, "shared", lambda *a: (503, b"{}"))
    assert prices() == (503, {"error": "pickem_ev_unavailable"}, None)
    monkeypatch.setattr(ev, "shared", lambda *a: 1 / 0)
    assert prices() == (503, {"error": "pickem_ev_unavailable"}, None)


PROBE = r"""
const assert = require('node:assert/strict'), vm = require('node:vm'), fs = require('node:fs');
const source = fs.readFileSync('web/upgrade-ev.js','utf8').replace('export function paint(', 'function paint(');
const pending = {state:'pending',retry_after_s:5};
const doc = {app:'prizepicks',entry:'power',n:2,rows:[],model_only:[],as_of:new Date().toISOString()};
const busy = Object.assign(new Error(),{status:503,doc:{error:'ev_busy'}});
const abort = Object.assign(new Error(),{name:'AbortError'});
const settle = () => new Promise(ok=>setImmediate(ok));
function setup(...replies) {
  const calls=[], delays=[], panel={dataset:{},isConnected:true,closest:()=>null,querySelectorAll:()=>[]};
  const ctx={URLSearchParams,panel,document:{documentElement:{dataset:{}},hidden:false},
    clearTimeout(){}, setTimeout(fn,ms){delays.push({fn,ms});return delays.length;},
    async api(url, body){assert.equal(body,undefined);calls.push(url);const r=replies.shift();
      assert(r);if(r instanceof Error)throw r;return r;}};
  vm.runInNewContext(source+'\n'+
    'C={api,esc:String};box=panel;const original=paintBox;paintBox=()=>{if(S.doc)panel.innerHTML="prices";else original();};'+
    'this.read=fetchDoc;this.state=S;this.tick=tick;this.verified=recheckPrices;',ctx);
  return {ctx,calls,panel,delays,async wake(){
    assert.equal(delays.length,1);const {fn,ms}=delays.shift();assert(ms>=5000&&ms<5750);fn();await settle();
  }};
}
(async()=>{
  const first=setup(pending, doc);
  first.ctx.state.doc=doc;
  const finish=first.ctx.read(); await settle();
  assert.equal(first.ctx.state.doc,null);assert.match(first.panel.innerHTML,/Checking again/);
  first.ctx.tick();assert.equal(first.calls.length,1);
  await first.wake();await finish;
  assert.equal(first.calls.length,2);assert.equal(first.calls[0],first.calls[1]);
  assert.equal(first.ctx.state.doc,doc);assert.equal(first.ctx.state.loading,false);
  for(const action of ['hide','leave','query','new']){
    const t=setup(pending,doc);
    const done=t.ctx.read();await settle();
    if(action==='hide')t.ctx.document.hidden=true;
    if(action==='leave')t.panel.isConnected=false;
    if(action==='query')t.ctx.state.p.min_books=3;
    if(action==='new'){t.ctx.state.p.entry='power';await t.ctx.read();}
    await t.wake();await done;
    assert.equal(t.calls.length,action==='new'?2:1);
    assert.equal(t.ctx.state.loading,false);assert.equal(t.delays.length,0);
    if(action==='new')assert.equal(t.ctx.state.doc,doc);
  }
  for(const final of [busy,pending]){
    const t=setup(pending,pending,final,doc);
    const done=t.ctx.read();await settle();await t.wake();await t.wake();await done;
    assert.deepEqual(t.calls.map(x=>new URL(x,'https://test.invalid/').searchParams.get('ev_wait')),['1','1','0']);
    assert.equal(t.ctx.state.doc,null);assert.equal(t.delays.length,0);assert.equal(t.ctx.state.loading,false);
    assert.match(t.panel.innerHTML,/Prices did not load/);assert.match(t.panel.innerHTML,/Try again/);
    await t.ctx.read();assert.equal(t.ctx.state.doc,doc);
  }
  const moved=setup(busy,doc);
  moved.ctx.state.doc=doc;
  const landed=moved.ctx.read();await settle();assert.equal(moved.ctx.state.doc,null);
  const retry=moved.delays.shift();assert(retry.ms>=3000&&retry.ms<3750);retry.fn();await landed;
  assert.equal(moved.ctx.state.doc,doc);
  const mixed=setup(abort,pending,busy);
  const done=mixed.ctx.read();await settle();await mixed.wake();await done;
  assert.equal(mixed.calls.length,3);assert.equal(mixed.delays.length,0);
  const invalid=setup({state:'pending',retry_after_s:86400});
  await invalid.ctx.read();assert.equal(invalid.calls.length,1);assert.equal(invalid.delays.length,0);
  const check=setup(busy);
  await assert.rejects(check.ctx.verified({},'app=prizepicks'));
  assert.deepEqual(check.calls,['pickem-ev?app=prizepicks']);assert.equal(check.delays.length,0);
})().catch(e=>{console.error(e);process.exitCode=1;});
"""


def test_delayed_page_reads_are_visible_bounded_and_cancelled_off_screen():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    subprocess.run([node, "-"], cwd=Path(__file__).resolve().parents[1], text=True, encoding="utf-8",
                   input=PROBE, check=True, timeout=10)
