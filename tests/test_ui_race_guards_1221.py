"""Deterministic stale-response and concurrency regression tests for upgrade-hub.js and upgrade.js (PG-499-UI)."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def _src(name):
    return (ROOT / "web" / name).read_text(encoding="utf-8")


def _slice(text, start, end):
    i = text.index(start)
    j = text.index(end, i)
    return text[i:j]


def _node(js, tmp_path, name="test.js"):
    p = tmp_path / name
    p.write_text(js, encoding="utf-8")
    out = subprocess.run([NODE, str(p)], capture_output=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr or out.stdout
    return json.loads(out.stdout)


def test_detail_refresh_null_doc_and_choose_card_line_guards(tmp_path):
    """Item 2: when H.detailDoc is null and a board refresh advances offer.revision or scout.read_rev,
    the refresh starts a reload and ignores a late-arriving first research response (success or error).
    chooseCardLine keeps the last valid view without mixing grades on error, revision mismatch, or tab switch."""
    hub = _src("upgrade-hub.js")
    refresh_block = _slice(
        hub,
        "    // An old completion cannot close or reload an unrelated open card.",
        "    if(!unchanged)paintBoard();",
    )
    detail_fns = _slice(
        hub,
        "  function researchIssue(e) {",
        "  /* card helpers: windows, head-to-head, grouped stats, the chart, HLTV map chances */",
    )
    js = (
        """
const assert = require('node:assert/strict');
function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
const key = r => [r.sport, r.offer.platform, r.offer.offer_id].join('|');
const records = new Map();
const rec = id => records.get(id) || null;
const R = { boards: { nba: { error: false } } };
const boardRequests = new Set();
const H = { expanded: null, detail: null, detailDoc: null, detailRev: null, detailState: 'idle', detailIssue: null, detailReload: null, detailSeq: 0, cardTab: 'lines' };
let openFlag = true, paints = 0, says = [], rafs = [];
const cardOpen = () => openFlag;
const markOpen = () => true;
const closeCard = () => {openFlag=false;H.detailSeq++;H.detail=null;H.detailDoc=null;};
const paintBoard = () => {};
const paintDetail = () => { paints++; };
const requestAnimationFrame = fn => { rafs.push(fn); };
const document = { activeElement: null };
const navigator = { onLine: true };
const contractLife = () => null;
const isExtra = b => b === 'extra', ppCardOption = r => !!r.price_ladder_only;
let boardReads=0, onBoard=()=>{};
async function load(force, sports) {
  assert.equal(force, true);
  assert.deepEqual(sports, ['nba']);
  boardReads++;
  onBoard();
  runRefresh();
}

function makeButton(id) {
  const attrs = new Map([['data-id', id]]);
  return {
    dataset: { id },
    isConnected: true,
    setAttribute(k, v) { attrs.set(k, String(v)); },
    removeAttribute(k) { attrs.delete(k); },
    getAttribute(k) { return attrs.get(k) ?? null; },
    getBoundingClientRect() { return { top: 120 }; },
    closest() { return null; },
    focus() {},
  };
}
let addBtn = { inert: false };
let dockBtn = { inert: false };
let lineBtns = [];
const box = {
  scrollTop: 0,
  contains(el) { return !!el && el.isConnected; },
  querySelectorAll(sel) {
    if (sel === '[data-hub="detail-line"]' || sel === '.h-line-shop [data-hub="detail-line"]') return lineBtns.filter(b => b.isConnected);
    if (sel.includes('detail-add')) return [addBtn, dockBtn];
    return [];
  },
  querySelector(sel) {
    if (sel === '[data-hub="detail-line"][aria-busy]') return lineBtns.find(b => b.isConnected && b.getAttribute('aria-busy')) || null;
    if (sel === '.h-line-shop [data-hub="detail-line"][aria-pressed="true"]') return lineBtns.find(b => b.isConnected && b.getAttribute('aria-pressed') === 'true') || null;
    return null;
  },
};
const $ = id => (id === 'hub-detail' ? box : null);

const queue = [];
const C = {
  siblings() { return [...records.values()]; },
  researchDoc(r) {
    const d = deferred();
    queue.push({ id: key(r), rev: r.offer.revision, read_rev: r.scout.read_rev, d });
    return d.promise;
  },
  say(msg) { says.push(msg); },
};

"""
        + _slice(hub, '  const retiredContract=', '  function expirePrices()')
        + detail_fns
        + """
function runRefresh() {
"""
        + refresh_block
        + """
}

function makeOffer(id, rev, readRev, grade) {
  const [sport, platform, offer_id] = id.split('|');
  return { sport, offer: { platform, offer_id, revision: rev, line: 20.5 }, scout: { read_rev: readRev, grade } };
}

(async () => {
  const idA = 'nba|prizepicks|101';
  const idB = 'nba|prizepicks|102';
  const rA1 = makeOffer(idA, 'rev-1', 'rr-1', 'B');
  const rA2 = makeOffer(idA, 'rev-2', 'rr-2', 'A');
  const rB1 = makeOffer(idB, 'rev-b1', 'rr-b1', 'C');
  records.set(idA, rA1);
  records.set(idB, rB1);
  H.expanded = idA;

  // Case 1: H.detailDoc is null (selectDetail in flight), board refresh updates rev1 -> rev2,
  // rev2 resolves FIRST, then rev1 arrives LAST (success). Must keep rev2 without mixing grades.
  const sel1 = selectDetail(idA);
  assert.equal(H.detailDoc, null);
  assert.equal(H.detailState, 'loading');
  assert.equal(queue.length, 1);

  records.set(idA, rA2);
  runRefresh();
  assert.equal(queue.length, 2);
  assert.equal(queue[1].rev, 'rev-2');

  queue[1].d.resolve({ record: rA2 });
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(H.detailState, 'ready');
  assert.equal(H.detailDoc.record.offer.revision, 'rev-2');
  assert.equal(H.detailDoc.record.scout.grade, 'A');

  // Late first response arrives last.
  queue[0].d.resolve({ record: rA1 });
  await sel1;
  assert.equal(H.detailState, 'ready');
  assert.equal(H.detailDoc.record.offer.revision, 'rev-2');
  assert.equal(H.detailDoc.record.scout.read_rev, 'rr-2');
  assert.equal(H.detailDoc.record.scout.grade, 'A');

  // Case 2: H.detailDoc is null and first response rejects AFTER rev3 already landed.
  const rA3 = makeOffer(idA, 'rev-3', 'rr-3', 'A+');
  records.set(idA, rA2);
  const sel2 = selectDetail(idA);
  const qFirstErr = queue.at(-1);
  records.set(idA, rA3);
  runRefresh();
  const qRev3 = queue.at(-1);
  qRev3.d.resolve({ record: rA3 });
  await Promise.resolve();
  await Promise.resolve();
  qFirstErr.d.reject(new Error('offline'));
  await sel2;
  assert.equal(H.detailState, 'ready');
  assert.equal(H.detailDoc.record.offer.revision, 'rev-3');
  assert.equal(H.detailDoc.record.scout.grade, 'A+');

  // Case 3: chooseCardLine error recovers inert controls and keeps last valid view (A3) intact without mixing grades.
  const btnB = makeButton(idB);
  lineBtns = [btnB];
  const pickErr = chooseCardLine(idB, btnB);
  assert.equal(addBtn.inert, true);
  assert.equal(dockBtn.inert, true);
  assert.equal(btnB.getAttribute('aria-busy'), 'true');
  const qBErr = queue.at(-1);
  qBErr.d.reject(new Error('offer_changed'));
  await pickErr;
  assert.equal(addBtn.inert, false);
  assert.equal(dockBtn.inert, false);
  assert.equal(btnB.getAttribute('aria-busy'), null);
  assert.equal(H.detail, idA);
  assert.equal(H.detailState, 'ready');
  assert.equal(H.detailDoc.record.offer.revision, 'rev-3');
  assert.equal(H.detailDoc.record.scout.grade, 'A+');
  assert.ok(says.at(-1).includes('This line changed'));

  // Case 3b: in-place background repaint (e.g. loadMarketEdge replacing button node) keeps controls inert while pending,
  // still lands the tapped line via the replacement button, and recovers inert controls afterward.
  const rBValid = makeOffer(idB, 'rev-b1', 'rr-b1', 'C');
  records.set(idB, rBValid);
  const btnBOld = makeButton(idB);
  lineBtns = [btnBOld];
  const pickRepaint = chooseCardLine(idB, btnBOld);
  assert.equal(addBtn.inert, true);
  const qBRepaint = queue.at(-1);
  btnBOld.isConnected = false;
  const btnBNew = makeButton(idB);
  addBtn = { inert: false };
  dockBtn = { inert: false };
  lineBtns = [btnBNew];
  syncPendingLine(box);
  assert.equal(addBtn.inert, true);
  assert.equal(dockBtn.inert, true);
  assert.equal(btnBNew.getAttribute('aria-busy'), 'true');
  qBRepaint.d.resolve({ record: rBValid });
  await pickRepaint;
  assert.equal(H.detail, idB);
  assert.equal(H.detailDoc.record.scout.grade, 'C');
  assert.equal(addBtn.inert, false);
  assert.equal(dockBtn.inert, false);
  assert.equal(btnBNew.getAttribute('aria-busy'), null);
  H.detail = idA; H.detailDoc = { record: rA3 }; H.detailRev = detailRev(rA3);

  // Case 4: chooseCardLine succeeds for old read_rev after board updated B's read_rev -> ignored, recovers controls, keeps A3.
  const pickStale = chooseCardLine(idB, btnBNew);
  assert.equal(addBtn.inert, true);
  const qBStale = queue.at(-1);
  records.set(idB, makeOffer(idB, 'rev-b1', 'rr-b2', 'B+'));
  qBStale.d.resolve({ record: rB1 });
  await pickStale;
  assert.equal(addBtn.inert, false);
  assert.equal(H.detail, idA);
  assert.equal(H.detailDoc.record.scout.grade, 'A+');

  // Case 5: User intentionally changes tab away from 'lines' while chooseCardLine is pending -> controls recover immediately and tab is preserved.
  const rB2 = records.get(idB);
  const pickTab = chooseCardLine(idB, btnBNew);
  assert.equal(addBtn.inert, true);
  const qBTab = queue.at(-1);
  H.cardTab = 'overview';
  clearPendingLine();
  assert.equal(addBtn.inert, false);
  assert.equal(dockBtn.inert, false);
  assert.equal(btnBNew.getAttribute('aria-busy'), null);
  qBTab.d.resolve({ record: rB2 });
  await pickTab;
  assert.equal(H.cardTab, 'overview');
  assert.equal(H.detail, idA);
  assert.equal(H.detailDoc.record.scout.grade, 'A+');

  // Case 6: H.detailDoc is null and board refresh removes the offer -> error 'removed' and late doc dropped.
  H.cardTab = 'lines';
  const selRemoved = selectDetail(idA);
  const qRemoved = queue.at(-1);
  records.delete(idA);
  runRefresh();
  assert.equal(H.detailState, 'error');
  assert.equal(H.detailIssue, 'removed');
  qRemoved.d.resolve({ record: rA3 });
  await selRemoved;
  assert.equal(H.detailState, 'error');
  assert.equal(H.detailIssue, 'removed');
  assert.equal(H.detailDoc, null);

  // Case 7: selectDetail resolves with a mismatched doc.record -> transitions to error 'changed' instead of stuck 'loading'.
  records.set(idA, rA3);
  const selMismatch = selectDetail(idA);
  assert.equal(H.detailState, 'loading');
  queue.at(-1).d.resolve({ record: rA2 });
  await selMismatch;
  assert.equal(H.detailState, 'error');
  assert.equal(H.detailIssue, 'changed');
  assert.equal(H.detailDoc, null);
  assert.equal(boardReads, 0);

  // Same offer during a grade refresh. Fetch the board exactly once, then
  // wait for the new detail. A mismatch never enters the displayed card.
  const gradeChange = Object.assign(new Error('offer_changed'), {researchUpdated:true});
  const rA4 = makeOffer(idA, rA3.offer.revision, 'rr-4', 'A+');
  onBoard = () => records.set(idA,rA4);
  const refreshed = selectDetail(idA);
  queue.at(-1).d.reject(gradeChange);
  await refreshed;
  assert.equal(boardReads,1);
  assert.equal(H.detailDoc,null);
  assert.equal(queue.at(-1).read_rev,'rr-4');
  queue.at(-1).d.resolve({record:rA4});
  await Promise.resolve();await Promise.resolve();
  assert.equal(H.detailState,'ready');
  assert.equal(H.detailDoc.record,rA4);

  // A lagging board stays closed and offers a manual retry. Do not loop.
  const lag = selectDetail(idA);
  queue.at(-1).d.reject(gradeChange);
  await lag;
  assert.equal(boardReads,2);
  assert.equal(H.detailDoc,null);
  assert.equal(H.detailState,'error');
  assert.equal(H.detailIssue,'changed');
  for(const guard of [()=>document.hidden=true,()=>navigator.onLine=false,()=>H.book='extra',()=>openFlag=false]){
    document.hidden=false;navigator.onLine=true;H.book='all';openFlag=true;
    const stopped = selectDetail(idA);
    guard();
    queue.at(-1).d.reject(gradeChange);
    await stopped;
    assert.equal(boardReads,2);
  }

  // A confirmed missing line is not an offline read. Refresh only this
  // sport, once, and never select the surviving alternate in its place.
  document.hidden=false;navigator.onLine=true;H.book='all';openFlag=true;
  const missing = Object.assign(new Error('missing'), {status:404,doc:{error:'not found'}});
  rA4.price_ladder_only=true;
  const lost = selectDetail(idA), count = queue.length;
  onBoard=()=>{
    assert.equal(H.detailIssue,'missing');
    assert.equal(H.detailDoc,null);
    assert.equal(H.detailState,'error');
    records.delete(idA);
  };
  queue.at(-1).d.reject(missing);
  await lost;
  assert.equal(boardReads,3);
  assert.equal(H.detailIssue,'removed');
  assert.equal(H.detailDoc,null);
  assert.equal(queue.length,count);
  assert.ok(records.has(idB));

  // A lagging board cannot restore the old decision. A stale tap cannot
  // start a refresh after another selection, even for the same athlete.
  records.set(idA,rA4);onBoard=()=>{};
  const lagged=selectDetail(idA);
  queue.at(-1).d.reject(missing);
  await lagged;
  assert.equal(boardReads,4);
  assert.equal(H.detailIssue,'missing');
  assert.equal(H.detailDoc,null);
  const retry=selectDetail(idA);
  assert.equal(H.detailIssue,'missing');
  queue.at(-1).d.reject({status:503});
  await retry;
  assert.equal(H.detailIssue,'missing');
  assert.equal(boardReads,4);
  const obsolete=selectDetail(idA), pending=queue.at(-1);
  const latest=selectDetail(idB);
  pending.d.reject(missing);
  queue.at(-1).d.resolve({record:rB2});
  await Promise.all([obsolete,latest]);
  assert.equal(boardReads,4);
  assert.equal(H.detailDoc.record,rB2);
  for(const e of [{status:404,doc:null},{status:401},{status:403},{status:429}]){
    const other=selectDetail(idA);
    queue.at(-1).d.reject(e);
    await other;
    assert.equal(boardReads,4);
  }
  // Same price, but the replacement row has unresolved source IDs. No
  // selection of that row or a nearby alternate from the old player's card.
  const changed=Object.assign(new Error('offer_changed'),{inventoryChanged:true});
  const stale=selectDetail(idA), before=queue.length;
  onBoard=()=>records.set(idA,makeOffer(idA,rA4.offer.revision,'refresh',null));
  queue.at(-1).d.reject(changed);
  await stale;
  assert.equal(boardReads,5);
  assert.equal(queue.length,before);
  assert.equal(openFlag,false);
  assert.equal(H.detailDoc,null);

  console.log(JSON.stringify({ ok: true, says }));
})();
"""
    )
    got = _node(js, tmp_path, "detail_refresh.js")
    assert got["ok"] is True


def test_only_same_quote_research_update_can_request_board(tmp_path):
    source = _src('upgrade.js')
    read = _slice(source, '  async function researchRead(', '  /* true while the board still carries')
    js = """
const assert = require('node:assert/strict');
let reply;
const R = {lines:{}}, api = async()=>({record:reply}), cardsReady=()=>false, formExpiry=()=>{};
const propKey=r=>[r.event.id,r.player.key,r.market.stat,r.market.period].join('|');
const rec={sport:'nba',player:{key:'player'},event:{id:'game'},market:{stat:'pts',period:'fg'},
  offer:{platform:'prizepicks',offer_id:'s-1',revision:'r1',line:17.5},scout:{read_rev:'v1'}};
""" + read + """
(async()=>{
  for(const [field,value] of Object.entries({sport:'nfl',player:{key:'other'},event:{id:'other'},
        market:{stat:'fg',period:'fg'},platform:'underdog',offer_id:'s-2',revision:'r2',line:18.5,read_rev:null,
        same:true,early:true})){
    reply=JSON.parse(JSON.stringify(rec));
    reply.scout.read_rev='v2';
    if(field in reply)reply[field]=value;
    if(field in reply.offer)reply.offer[field]=value;
    if(field==='read_rev')reply.scout.read_rev=value;
    await assert.rejects(researchRead(rec,'key',field==='early'),
      e=>e.message==='offer_changed'&&!!e.researchUpdated===(field==='same'));
    assert.deepEqual(R.lines,{});
  }
  console.log(JSON.stringify({ok:true}));
})();
"""
    assert _node(js,tmp_path,'same_quote.js')['ok']


def test_line_only_score_change_rechecks_once_and_retires_the_old_card(tmp_path):
    """Exercise the real detail tap, quiet prefetch, cache keys and refresh response together."""
    up, hub = _src("upgrade.js"), _src("upgrade-hub.js")
    js = """
const assert = require('node:assert/strict');
const R={lines:{},boards:{nba:{}}}, boardRequests=new Set(), document={}, navigator={onLine:true};
const queue=[], api=()=>new Promise(resolve=>queue.push(record=>resolve({record})));
let ready=false;
const tick=()=>new Promise(resolve=>setImmediate(resolve)), formExpiry=()=>{}, cardsReady=()=>ready;
const window={scoutCards:{drop:()=>false,beside:()=>{}}}, BOARD_KEEP=15000;
const propKey=r=>[r.event.id,r.player.key,r.market.stat,r.market.period].join('|');
const key=r=>[r.sport,r.offer.platform,r.offer.offer_id].join('|');
const row=Object.freeze({sport:'nba',inventory_only:true,research_only:true,slip_ok:false,
  player:{key:'one'},event:{id:'game'},market:{period:'q1',stat:'rebounds',line_type:'standard'},
  offer:{platform:'prizepicks',offer_id:'i-one',revision:'price',line:1.5},
  scout:Object.freeze({read_rev:'line-only',side:'under',grade:'Lean',projection:1.19,p_side:.531746,units:0})});
const fresh={...row,scout:{...row.scout,grade:'C',projection:1.07,p_side:.54656}};
const id=key(row), H={expanded:id,detailSeq:0,cardTab:'stats',book:'all'};
let live=row, next=fresh, boards=0, mixed=false;
const rec=k=>k===id?live:null, $=()=>({dataset:{},querySelectorAll:()=>[]});
const cardOpen=()=>true,markOpen=()=>true,retiredContract=()=>false,visibleSiblings=r=>[r];
const isExtra=()=>false,ppCardOption=()=>false,keepPast=()=>false;
const paintDetail=()=>{if(H.detailDoc&&detailRev(H.detailDoc.record)!==detailRev(live))mixed=true;};
""" + _slice(up, '  const rowSig = ', '  /* true while the board still carries') + """
const C={researchDoc, cachedResearch, lineOnlyRead};
""" + _slice(hub, '  function researchIssue(e) {', '  /* card helpers: windows, head-to-head') + """
function refresh(){
""" + _slice(hub, '    // An old completion cannot close or reload an unrelated open card.',
             '    if(!unchanged)paintBoard();') + """
}
async function load(force,sports){
  boards++;
  if(!force||String(sports)!=='nba')mixed=true;
  live=next;refresh();
}
(async()=>{
  const was=researchKey(row), now=researchKey(fresh);
  assert.notEqual(was,now);
  assert.notEqual(detailRev(row),detailRev(fresh));
  for(const change of [{grade:'C'},{projection:1.2},{p_side:.54},{side:'over'}])
    assert.notEqual(researchKey({...row,scout:{...row.scout,...change}}),was);
  const cosmetic={...row,scout:{...row.scout,hold:{short:'New copy'},forecast_at:'later'}};
  assert.equal(detailRev(cosmetic),detailRev(row));
  assert.equal(researchKey(cosmetic),was);
  assert.ok(lineOnlyRead({...row,sport:'nfl',offer:{...row.offer,platform:'underdog'}}));
  for(const other of [{sport:'cbb'},{extra:{kind:'sportsbook'}},{inventory_only:false},
     {offer:{...row.offer,platform:'fanduel'}},{market:{...row.market,line_type:'demon'}},
     {scout:{...row.scout,read_rev:'normal'}},{slip_ok:true}])
    assert.equal(lineOnlyRead({...row,...other}),'');

  // A tap shares the ahead read. Only the active selection requests one board.
  const early=researchShared(row,true);
  const tap=selectDetail(id);
  assert.equal(queue.length,1);
  queue.shift()(fresh);
  await assert.rejects(early,e=>e.message==='offer_changed'&&e.researchUpdated===true);
  await tap;
  assert.equal(boards,1);
  assert.ok(!R.lines[was]&&!LINE_INFLIGHT[was]&&LINE_INFLIGHT[now]);
  assert.equal(H.detailDoc,null);
  assert.equal(queue.length,1);
  queue.shift()(fresh);await tick();
  assert.equal(H.detailDoc.record,fresh);
  assert.equal(cachedResearch(fresh).record,fresh);
  assert.ok(!cachedResearch(row)&&!keptResearch(row));
  await selectDetail(id);
  assert.equal(queue.length,0);

  // An open card cannot mix the old result with the new board during a reload.
  live=row;refresh();
  assert.equal(H.detailDoc,null);
  assert.equal(queue.length,1);
  const late=queue.shift();
  live=fresh;refresh();await tick();
  assert.equal(H.detailDoc.record,fresh);
  late(fresh);await tick();
  assert.equal(H.detailDoc.record,fresh);
  assert.equal(boards,1);

  // A background recheck can evict its own stale copy but cannot read the board.
  const quiet=researchShared(fresh,true);
  queue.shift()(row);
  await assert.rejects(quiet,/offer_changed/);
  assert.ok(!R.lines[now]&&!LINE_INFLIGHT[now]);
  assert.equal(boards,1);
  // A still-lagging board leaves retry available and never loops.
  const lag=selectDetail(id);
  queue.shift()(row);await lag;await tick();
  assert.equal(boards,2);
  assert.equal(queue.length,0);
  assert.equal(H.detailIssue,'changed');
  assert.equal(H.detailDoc,null);
  // A manual retry can now succeed. Earlier quotes and other players
  // still cannot trigger a board check on an unchanged offer ID.
  ready=true;
  for(const other of [{...row,player:{key:'two'}},{...row,offer:{...row.offer,line:2.5}},
                       {...row,market:{...row.market,line_type:'over only'}}]){
    const stale=selectDetail(id);
    queue.shift()(other);await stale;
    assert.equal(boards,2);
    assert.equal(H.detailDoc,null);
  }
  const retry=selectDetail(id);
  queue.shift()(fresh);await retry;
  assert.equal(H.detailDoc.record,fresh);
  assert.equal(boards,2);
  assert.ok(!queue.length&&!Object.keys(LINE_INFLIGHT).length);
  assert.ok(!mixed);
  assert.equal(row.scout.read_rev,'line-only');
  // A changed primary can arrive on a hover read that the tap joins.
  // A quiet read alone never requests a recheck or alters this selection.
  const primary={...row,inventory_only:false,offer:{...row.offer,offer_id:'s-1'},scout:{read_rev:'r-v1'}};
  const replacement={...primary,scout:{read_rev:'r-v2'}};
  const alone=researchShared(primary,true);
  queue.shift()(replacement);
  await assert.rejects(alone,e=>e.message==='offer_changed'&&!e.researchUpdated);
  const ahead=researchShared(primary,true);
  assert.equal(researchDoc(primary),ahead);
  queue.shift()(replacement);
  await assert.rejects(ahead,e=>e.message==='offer_changed'&&e.researchUpdated===true);
  assert.equal(boards,2);
  assert.ok(!queue.length&&!Object.keys(LINE_INFLIGHT).length);
  console.log(JSON.stringify({ok:true}));
})();
"""
    assert _node(js, tmp_path, 'line_only_refresh.js')['ok']


def test_inventory_identity_change_never_validates_an_old_card_or_another_price(tmp_path):
    source = _src("upgrade.js")
    js = """
const assert=require('node:assert/strict');
const propKey=r=>[r.event.id,r.player.key,r.market.stat,r.market.period].join('|');
const R={lines:{}}, LINE_INFLIGHT={}, formExpiry=()=>{}, cardsReady=()=>false;
const cachedResearch=()=>null,researchKey=()=> 'old';
let reply; const api=async()=>{if(reply.status)throw reply;return {record:reply}};
const original={sport:'soccer',player:{key:'espn:player'},event:{id:'espn:match'},
  market:{stat:'shots',period:'full_game',line_type:'standard'},
  offer:{platform:'prizepicks',offer_id:'same',revision:'rev',line:2.5},scout:{read_rev:'graded'}};
""" + _slice(source, '  function researchShared(', '  /* true while the board still carries') + """
(async()=>{
  const raw={...original, player:{key:'source:player'},event:{id:'source:match'},
    inventory_only:true,scout:{read_rev:'refresh'}};
  for(const delta of [{},{inventory_only:false},{sport:'nfl'},{offer:{...raw.offer,revision:'changed'}},
      {offer:{...raw.offer,offer_id:'other'}},{offer:{...raw.offer,platform:'underdog'}},
      {offer:{...raw.offer,line:3.5}},{market:{...raw.market,stat:'saves'}},
      {market:{...raw.market,period:'first_half'}},{market:{...raw.market,line_type:'demon'}}]){
    R.lines.old={doc:{record:original}};reply={...raw,...delta};
    await assert.rejects(researchShared(original,false,true), e=>
      e.message==='offer_changed'&&!e.researchUpdated&&!!e.inventoryChanged===!Object.keys(delta).length);
    assert.deepEqual(R.lines,{});
  }
  for(const [err,retire] of [[{status:404,doc:{error:'not found'}},true],[{status:503},false]]){
    R.lines.other={};R.lines.old={doc:{record:original}};reply=err;
    await assert.rejects(researchShared(original,true,true),e=>e===err);
    assert.equal('old' in R.lines,!retire);
    assert.ok('other' in R.lines);
  }
  console.log(JSON.stringify({ok:true}));
})();
"""
    assert _node(js,tmp_path,"inventory_only.js")["ok"]


def test_unverified_line_does_not_print_the_old_decision_on_any_tab(tmp_path):
    hub = _src("upgrade-hub.js")
    js = """
const assert=require('node:assert/strict');
const H={detailDoc:null},r={scout:{side:'under',p_side:0.775,grade:'A'}};
""" + _slice(hub, "  function researchIssue(e) {", "  const detailRev =") + _slice(
        hub, "  function decisionHtml(r) {", '  /* ---- "Why Grader') + _slice(
        hub, "  function tabHtml(r) {", "  /* H2: the card") + """
for(const issue of ['missing','changed'])for(const tab of ['overview','lines','stats','ask']){
  H.cardTab=tab;H.detailIssue=issue;H.detailState='error';
  assert.equal(decisionHtml(r),'');
  assert.match(tabHtml(r),/Retry research.*Refresh board/);
  H.detailState='loading';assert.equal(decisionHtml(r),'');
  assert.match(tabHtml(r),/Checking this line/);
}
console.log(JSON.stringify({ok:true}));
"""
    assert _node(js,tmp_path,"stale_card.js")["ok"]


def test_generated_batch_replacement_guards_hub_and_upgrade_side_effects(tmp_path):
    """Item 3a: replacing H.batch while useGenerated or openGeneratedSlip recheck is pending
    prevents late success and failure from mutating T.legs, opening the book dialog, calling say(),
    or corrupting the new batch's H.batchCheck / H.batchMsg by index."""
    hub = _src("upgrade-hub.js")
    upg = _src("upgrade.js")
    hub_fns = _slice(hub, "  function slipAnswer(i,e){", "  /* Generate a fresh batch:")
    save_fn = _slice(hub, "  async function saveBatch() {", "  /* R1 2026-11-30: a saved batch reads")
    upg_use = _slice(upg, "  async function useGenerated(slip", "  function removeLeg(id)")
    upg_open = _slice(upg, "  let openRun = null;", "  function entryText(e)")
    js = (
        """
const assert = require('node:assert/strict');
function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
const MAX_LEGS = 6;
const cleanLeg = l => !!l && typeof l.id === 'string';
const esc = s => String(s ?? '');
const cap = s => String(s || '').slice(0, 1).toUpperCase() + String(s || '').slice(1);
const safeBookLink = () => true;
const copyableBookLinks = () => {};
const refusal = (res, fallback) => { const e = new Error(res.text || fallback); e.check = res; return e; };

const T = { legs: [{ id: 'orig-leg', book: 'underdog', rev: 'r0', read_rev: 'rr0', shown_p: 0.6 }], types: { underdog: 'standard' }, check: null, checkSig: '', checkErr: null, openBusy: false };
const sig = () => T.legs.map(l => [l.id, l.rev, l.read_rev, l.shown_p].join(':')).join(';') + '|' + JSON.stringify(T.types);
let slipChanges = 0, trayPaints = 0, dialogOpens = 0, says = [], batchPaints = 0, slipRefreshes = 0;
const slipChanged = () => { slipChanges++; };
const paintTray = () => { trayPaints++; };
const say = msg => { says.push(msg); };
const dialog = { innerHTML: '', showModal() { dialogOpens++; } };
const $ = id => (id === 'u-book-open' ? dialog : null);
const document = { documentElement: { dataset: { launch: 'slip' } } };
"""
        + _slice(hub, "  const launched=part=>", "\n")
        + """

const rechecks = [];
function recheckSlip(slip) {
  const d = deferred();
  rechecks.push({ slip, d });
  return d.promise;
}

const C = (() => {
"""
        + upg_use
        + "\n"
        + upg_open
        + """
  return {
    batchStatus: () => ({ slips: [{ state: 'needs_recheck' }] }),
    useGenerated,
    openGenerated,
    say,
  };
})();
const H = { batch: null, batchSaved: false, batchCheck: {}, batchMsg: {}, usingBatch: null, studioTab: 'build' };
const changedLine = () => '';
const paintBatch = () => { batchPaints++; };
const refreshSlip = () => { slipRefreshes++; };
const stateWrites = [], stateReads = [];
function api(path, body) {
  if (path === 'state' && !body) {
    const d = deferred();
    stateReads.push(d);
    return d.promise;
  }
  stateWrites.push(body);
  return Promise.resolve({ ok: true });
}
"""
        + save_fn
        + "\n"
        + hub_fns
        + """
const slip1 = { platform: 'prizepicks', entry_type: 'power', legs: [{ id: 'b1-l1', book: 'prizepicks', player: 'Alpha', side: 'over', line: 10.5, rev: 'r1', read_rev: 'rr1', shown_p: 0.62 }] };
const slip2 = { platform: 'prizepicks', entry_type: 'power', legs: [{ id: 'b2-l1', book: 'prizepicks', player: 'Beta', side: 'under', line: 22.5, rev: 'r2', read_rev: 'rr2', shown_p: 0.64 }] };

(async () => {
  // 1) useGenerated late SUCCESS after batch replacement must not mutate T.legs or batch 2 state.
  H.batch = { slips: [slip1] };
  const pUse1 = useGenerated(0);
  assert.equal(rechecks.length, 1);
  H.batch = { slips: [slip2] }; H.batchCheck = {}; H.batchMsg = {};
  rechecks[0].d.resolve({ ok: true, doc: { checked_at: '2026-12-21T00:00:00Z' }, changed: [] });
  await pUse1;
  assert.deepEqual(T.legs.map(l => l.id), ['orig-leg']);
  assert.equal(slipChanges, 0);
  assert.equal(trayPaints, 0);
  assert.equal(H.studioTab, 'build');
  assert.deepEqual(H.batchCheck, {});
  assert.deepEqual(H.batchMsg, {});
  assert.equal(says.length, 0);

  // 2) useGenerated late FAILURE (refusal & transport) after batch replacement must not touch batch 2.
  H.batch = { slips: [slip1] };
  const pUseErr = useGenerated(0);
  H.batch = { slips: [slip2] }; H.batchCheck = {}; H.batchMsg = {};
  rechecks.at(-1).d.reject(Object.assign(new Error('network'), { check: { ok: false, transport: true, doc: null, changed: [] } }));
  await pUseErr;
  assert.deepEqual(H.batchCheck, {});
  assert.deepEqual(H.batchMsg, {});

  // 3) While batch 1 useGenerated is still pending, replacing batch allows batch 2 useGenerated to succeed.
  H.batch = { slips: [slip1] }; H.batchCheck = {}; H.batchMsg = {};
  const pSlow1 = useGenerated(0);
  const rSlow1 = rechecks.at(-1);
  H.batch = { slips: [slip2] }; H.batchCheck = {}; H.batchMsg = {};
  const pFast2 = useGenerated(0);
  const rFast2 = rechecks.at(-1);
  rFast2.d.resolve({ ok: true, doc: { checked_at: '2026-12-21T00:01:00Z' }, changed: [] });
  await pFast2;
  rSlow1.d.resolve({ ok: true, doc: { checked_at: '2026-12-21T00:00:00Z' }, changed: [] });
  await pSlow1;
  assert.deepEqual(T.legs.map(l => l.id), ['orig-leg', 'b2-l1']);
  assert.equal(H.batchMsg[0], 'Rechecked and opened in My slip.');

  // 3b) Newer working slip draft (T.legs modified while Auto-build recheck is pending) must NOT be overwritten.
  const newerLeg = { id: 'newer-user-leg', book: 'prizepicks', rev: 'rn', read_rev: 'rrn', shown_p: 0.68 };
  T.legs = [newerLeg];
  H.batch = { slips: [slip1] }; H.batchCheck = {}; H.batchMsg = {};
  const pDraftChanged = useGenerated(0);
  const rDraftChanged = rechecks.at(-1);
  const evenNewerLeg = { id: 'even-newer-user-leg', book: 'prizepicks', rev: 'rn2', read_rev: 'rrn2', shown_p: 0.70 };
  T.legs = [evenNewerLeg];
  rDraftChanged.d.resolve({ ok: true, doc: { checked_at: '2026-12-21T00:02:00Z' }, changed: [] });
  await pDraftChanged;
  assert.deepEqual(T.legs.map(l => l.id), ['even-newer-user-leg']);
  assert.ok(H.batchMsg[0].includes('Your working draft changed'));

  // 4) openGeneratedSlip late SUCCESS & FAILURE after batch replacement must not open dialog, say(), or corrupt batch 2.
  says = []; dialogOpens = 0;
  H.batch = { slips: [slip1] }; H.batchCheck = {}; H.batchMsg = {};
  const pOpenOk = openGeneratedSlip(0);
  const rOpenOk = rechecks.at(-1);
  H.batch = { slips: [slip2] }; H.batchCheck = {}; H.batchMsg = {};
  rOpenOk.d.resolve({ ok: true, entry: { open: { url: 'https://app.prizepicks.com/board?projections=1-o-10.5', label: 'Open in PrizePicks', legs: [] } }, changed: [] });
  await pOpenOk;
  assert.equal(dialogOpens, 0);
  assert.equal(says.length, 0);
  assert.deepEqual(H.batchCheck, {});
  assert.deepEqual(H.batchMsg, {});

  H.batch = { slips: [slip1] }; H.batchCheck = {}; H.batchMsg = {};
  const pOpenErr = openGeneratedSlip(0);
  const rOpenErr = rechecks.at(-1);
  H.batch = { slips: [slip2] }; H.batchCheck = {}; H.batchMsg = {};
  // Batch 2 can open immediately without being blocked by superseded batch 1's T.openBusy.
  const pOpen2 = openGeneratedSlip(0);
  const rOpen2 = rechecks.at(-1);
  rOpen2.d.resolve({ ok: true, entry: { open: { url: 'https://app.prizepicks.com/board?projections=2-u-22.5', label: 'Open in PrizePicks', legs: [] } }, changed: [] });
  await pOpen2;
  rOpenErr.d.reject(new Error('timeout'));
  await pOpenErr;
  assert.equal(dialogOpens, 1);
  assert.equal(says.length, 0);
  assert.equal(H.batchMsg[0], '');
  assert.equal(H.batchCheck[0].ok, true);

  // 5) saveBatch for an older batch must not overwrite a newer H.batch on the server.
  const bOld = { slips: [slip1], id: 'old' }, bNew = { slips: [slip2], id: 'new' };
  H.batch = bOld; H.batchSaved = false;
  const pSaveOld = saveBatch();
  assert.equal(stateReads.length, 1);
  H.batch = bNew; H.batchSaved = true;
  stateReads[0].resolve({ rev: 7 });
  await pSaveOld;
  assert.equal(stateWrites.length, 0);
  assert.equal(H.batch, bNew);
  assert.equal(H.batchSaved, true);

  console.log(JSON.stringify({ ok: true }));
})();
"""
    )
    assert _node(js, tmp_path, "batch_guards.js") == {"ok": True}


def test_replace_leg_rechecks_removed_and_reordered_leg_after_load_board(tmp_path):
    """Item 3b: replaceLeg rechecks source leg and draft after awaiting loadBoard;
    a removed or reordered leg never crashes or overwrites the wrong leg."""
    upg = _src("upgrade.js")
    fn = _slice(upg, "  const gaGuards =", "  function addRefusal") + _slice(upg, "  async function replaceLeg(id) {", "  const onSlip = ")
    js = (
        """
const assert = require('node:assert/strict');
function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
const offerKey = (b, id) => b + '|' + id;
const started = () => false;
const cap = s => s.slice(0, 1).toUpperCase() + s.slice(1);
const makeLeg = (rec, side) => ({
  id: 'leg-' + rec.offer.offer_id,
  book: rec.offer.platform,
  sport: rec.sport,
  player: rec.player.name,
  player_key: rec.player.key,
  side,
  line: rec.offer.line,
  rev: 'rev-new',
  read_rev: 'rr-new',
  shown_p: 0.65,
});

const repRec = {
  sport: 'nba',
  offer: { platform: 'prizepicks', offer_id: '999', line: 24.5, over: {offered: true} },
  player: { name: 'Replacement', key: 'replacement' },
};
const R = { me:{features:{ga_guards:true}}, boards: { nba: { recs: new Map([['prizepicks|999', repRec]]) } } };
const T = { legs: [], types: { prizepicks: 'power' }, advice: null };
const sig = () => T.legs.map(l => [l.id, l.rev, l.read_rev, l.shown_p].join(':')).join(';') + '|' + JSON.stringify(T.types);
let loads = [], says = [], changes = 0;
const loadBoard = () => { const d = deferred(); loads.push(d); return d.promise; };
const say = msg => { says.push(msg); };
const slipChanged = () => { changes++; };
"""
        + fn
        + """
const legA = { id: 'leg-a', book: 'prizepicks', sport: 'nba', player: 'Alpha', player_key: 'alpha', side: 'over', line: 18.5, rev: 'r1', read_rev: 'rr1', shown_p: 0.6 };
const legB = { id: 'leg-b', book: 'prizepicks', sport: 'nba', player: 'Beta', player_key: 'beta', side: 'over', line: 21.5, rev: 'r2', read_rev: 'rr2', shown_p: 0.6 };

(async () => {
  // 1) Removed leg while awaiting loadBoard -> no crash, no wrong-index overwrite.
  T.legs = [legA, legB];
  T.advice = { sig: sig(), legs: { 'leg-b': { replacement: { sport: 'nba', book: 'prizepicks', row_id: '999', side: 'over' } } } };
  const pRemoved = replaceLeg('leg-b');
  T.legs = [legA];
  loads.at(-1).resolve();
  await pRemoved;
  assert.deepEqual(T.legs.map(l => l.id), ['leg-a']);
  assert.equal(changes, 0);

  // 2) Removed leg where another leg shifts into old index -> still must not overwrite shifted leg.
  const legC = { id: 'leg-c', book: 'prizepicks', sport: 'nba', player: 'Gamma', player_key: 'gamma', side: 'under', line: 15.5, rev: 'r3', read_rev: 'rr3', shown_p: 0.59 };
  T.legs = [legA, legB, legC];
  T.advice = { sig: sig(), legs: { 'leg-b': { replacement: { sport: 'nba', book: 'prizepicks', row_id: '999', side: 'over' } } } };
  const pShifted = replaceLeg('leg-b');
  T.legs = [legA, legC];
  loads.at(-1).resolve();
  await pShifted;
  assert.deepEqual(T.legs.map(l => l.id), ['leg-a', 'leg-c']);
  assert.equal(changes, 0);

  // 3) Reordered legs while awaiting loadBoard -> must not overwrite legA now sitting at index 1.
  T.legs = [legA, legB];
  T.advice = { sig: sig(), legs: { 'leg-b': { replacement: { sport: 'nba', book: 'prizepicks', row_id: '999', side: 'over' } } } };
  const pReordered = replaceLeg('leg-b');
  T.legs = [legB, legA];
  loads.at(-1).resolve();
  await pReordered;
  assert.deepEqual(T.legs.map(l => l.id), ['leg-b', 'leg-a']);
  assert.equal(changes, 0);

  // 4) Unchanged draft -> swaps legB in place cleanly.
  T.legs = [legA, legB];
  T.advice = { sig: sig(), legs: { 'leg-b': { replacement: { sport: 'nba', book: 'prizepicks', row_id: '999', side: 'over' } } } };
  const pOk = replaceLeg('leg-b');
  loads.at(-1).resolve();
  await pOk;
  assert.deepEqual(T.legs.map(l => l.id), ['leg-a', 'leg-999']);
  assert.equal(changes, 1);

  console.log(JSON.stringify({ ok: true, says }));
})();
"""
    )
    got = _node(js, tmp_path, "replace_leg.js")
    assert got["ok"] is True


def test_load_board_coalesces_force_preserves_throttle_retry_at_etag_and_bounds_storm(tmp_path):
    """Item 4: loadBoard coalesces concurrent force requests into at most one bounded follow-up read,
    preserves throttling, retryAt, and ETag, and prevents recursive publishBoard storms."""
    upg = _src("upgrade.js")
    fn = _slice(upg, "  async function loadBoard(", "  async function loadHits(")
    error_class = next(line for line in upg.splitlines() if "class ApiError extends" in line)
    js = (
        error_class
        + """
const assert = require('node:assert/strict');
function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
const BOARD_KEEP = 45000, PLATFORMS = {}, own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
const offerKey = (p, i) => p + '|' + i, sportKey = (...a) => a.join('|'), propKey = r => r.player.key;
const R = { boards: { nba: { at: 0, busy: null, recs: new Map(), props: new Map(), keys: new Map(), feeds: {}, error: false } } };

let publishCalls = 0, stormTrigger = false;
globalThis.CustomEvent ??= class CustomEvent extends Event {
  constructor(type, init) { super(type); this.detail = init?.detail; }
};
globalThis.document = new EventTarget();
document.addEventListener('scout-board-committed', ev => {
  publishCalls++;
  // Simulate a subscriber synchronously trying to force-refresh on commit.
  if (stormTrigger) loadBoard(ev.detail.sport, true);
});

const calls = [];
function boardRead(path, etag) {
  const d = deferred();
  calls.push({ path, etag, d });
  return d.promise;
}
"""
        + fn
        + """
const makeRec = line => ({
  sport: 'nba', state: {}, history: {}, scout: {},
  offer: { platform: 'underdog', offer_id: '1', line },
  event: { id: 'e' }, player: { key: 'p' }, market: { stat: 'points', period: 'full_game' },
});

(async () => {
  // 1) Coalescing: 1 normal read in flight + 5 concurrent force=true calls -> exactly 2 reads,
  // read #2 uses read #1's ETag, and more force=true calls during read #2 do not add read #3.
  const p1 = loadBoard('nba', false);
  const pNonForce = loadBoard('nba', false);
  const forced = Array.from({ length: 5 }, () => loadBoard('nba', true));
  assert.equal(calls.length, 1);
  assert.equal(calls[0].etag, null);

  calls[0].d.resolve({ doc: { sport: 'nba', records: [makeRec(20.5)], platforms: {}, feeds: {} }, etag: 'e1' });
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(calls.length, 2);
  assert.equal(calls[1].etag, 'e1');

  // Additional force requests while follow-up read #2 is already in flight remain bounded at 2.
  const pDuringSecond = loadBoard('nba', true);
  calls[1].d.resolve({ doc: { sport: 'nba', records: [makeRec(22.5)], platforms: {}, feeds: {} }, etag: 'e2' });
  const results = await Promise.all([p1, pNonForce, ...forced, pDuringSecond]);
  assert.equal(calls.length, 2);
  assert.equal(R.boards.nba.recs.get('underdog|1').offer.line, 22.5);
  assert.equal(R.boards.nba.etag, 'e2');
  assert.equal(R.boards.nba.busy, null);
  assert.ok(results.every(b => b === R.boards.nba));

  // 2) Throttling: non-forced call within BOARD_KEEP does 0 reads.
  await loadBoard('nba', false);
  assert.equal(calls.length, 2);

  // 3) ETag 304 preserved on coalesced follow-up.
  const p3 = loadBoard('nba', true);
  const p3Follow = loadBoard('nba', true);
  assert.equal(calls.length, 3);
  assert.equal(calls[2].etag, 'e2');
  calls[2].d.resolve({ same: true });
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(calls.length, 4);
  assert.equal(calls[3].etag, 'e2');
  calls[3].d.resolve({ same: true });
  await Promise.all([p3, p3Follow]);
  assert.equal(calls.length, 4);
  assert.equal(R.boards.nba.etag, 'e2');
  assert.equal(R.boards.nba.error, false);

  // 4) retryAt preserved: 429 with retryAt skips queued follow-up read.
  const p4 = loadBoard('nba', true);
  const p4Follow = loadBoard('nba', true);
  assert.equal(calls.length, 5);
  const err429 = new ApiError(429);
  err429.retryAt = Date.now() + 60000;
  calls[4].d.reject(err429);
  await Promise.all([p4, p4Follow]);
  assert.equal(calls.length, 5);
  assert.ok(R.boards.nba.retryAt > Date.now());
  await loadBoard('nba', true);
  assert.equal(calls.length, 5);

  // 4b) Transient 503 failure without retryAt also does NOT immediately fire an unthrottled back-to-back retry.
  R.boards.nba.retryAt = 0;
  const p503 = loadBoard('nba', true);
  const p503Follow = loadBoard('nba', true);
  assert.equal(calls.length, 6);
  calls[5].d.reject(new ApiError(503));
  await Promise.all([p503, p503Follow]);
  assert.equal(calls.length, 6);
  assert.equal(R.boards.nba.refreshFailed, true);

  // 5) No recursive storm when publishBoard subscriber synchronously calls loadBoard(sport, true).
  R.boards.nba.retryAt = 0;
  stormTrigger = true;
  const beforePub = publishCalls;
  const pStorm = loadBoard('nba', true);
  assert.equal(calls.length, 7);
  calls[6].d.resolve({ same: true });
  await pStorm;
  assert.equal(calls.length, 7);
  assert.equal(publishCalls, beforePub + 1);
  assert.equal(R.boards.nba.busy, null);

  console.log(JSON.stringify({ ok: true, reads: calls.length, publishCalls }));
})();
"""
    )
    got = _node(js, tmp_path, "load_board.js")
    assert got["ok"] is True and got["reads"] == 7


def test_ev_autoslip_expired_or_replaced_during_recheck(tmp_path):
    """Even if identical legs are priced again, old checks cannot copy or open them."""
    src = _src("upgrade-ev.js")
    helpers = "\n".join([_slice(src, "const nowMs =", "\n"), _slice(src, "const sigOf =", "\n"),
                         _slice(src, "const onScreen =", "\n"), _slice(src, "const side =", "\n"),
                         _slice(src, "const ENTRY =", "\n"), _slice(src, "function offerDeadline(", "function autoSlips(")])
    js = """
const assert = require('node:assert/strict');
const A = {msg:{}}, S = {p:{app:'prizepicks'}}, render = () => {};
const document = {hidden:false}, box = {isConnected:true, closest:() => null};
let clock = Date.parse('2026-12-21T20:00:00Z'), used = 0, fetched = 0, copied = 0, priced = 0, prepared = 0;
const fetchAuto = () => fetched++;
const navigator = { clipboard:{writeText:async () => copied++} };
const C = { serverNow: () => clock, useGenerated: async () => used++ };
""" + helpers + "\n" + _slice(src, 'function autoFind(', '/* "not enough eligible legs') + """
(async () => {
  for (const action of ['auto-add','auto-open','auto-copy']) {
    for (const stage of ['prices','action']) for (const expire of [true,false]) {
      const iso = ms => new Date(clock+ms).toISOString();
      const legs = ['A','B'].map((id,i) => ({sport:'nba',book:'prizepicks',row_id:id,revision:'r'+i,
        player:id,side:'over',line:8.5+i,start_utc:iso(3600000)}));
      const original = {platform:'prizepicks', entry_type:'power', expires_at:iso(60000), legs};
      const entry = {slips:[original]};
      A.doc = {ev:{state:'ok',as_of:iso(0),max_age_s:180,entries:[entry]}};
      const replace = () => { if(expire) clock+=61000; else entry.slips[0]={...original}; };
      C.api = async url => {
        assert.equal(url, 'pickem-ev?app=prizepicks&entry=power&n=2&min_books=2');
        priced++;
        const prices = {app:original.platform,entry:original.entry_type,n:legs.length,
          as_of:iso(0),options:{freshness_s:{sportsbook:300}},rows:legs.map(l => ({...l,
          key:legKey(l),basis:'market',ev:.03,independent_books:2,
          sources:['a','b'].map(book=>({book,kind:'sportsbook',age_s:15}))}))};
        if(stage==='prices') replace();
        return prices;
      };
      C.checkEV = async () => replace();
      C.openEV = async (slip, valid) => { replace(); if (valid()) used++; };
      C.autoSlip = async s => { prepared++; if(action==='auto-add') replace(); return s; };
      await autoAct(action,'0:0');
      assert.deepEqual(A.msg,{});
      assert.equal(A.busy,'');
      assert.notEqual(autoFind('0:0'), original);
    }
  }
  assert.equal(priced,12);
  assert.equal(prepared,6);
  console.log(JSON.stringify([used,fetched,copied]));
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    assert _node(js, tmp_path) == [0, 0, 0]

def test_cs2_history_recovery_and_backoff(tmp_path):
    body = _slice(_src("upgrade.js"), "  let hitsFailures", "  /* the shared pass has not reached")
    result = _node("""
const assert = require('node:assert/strict');
let now = 100000, calls = 0, reply;
const Date = { now: () => now }, BOARD_KEEP = 45000, HITS_RETRY = 10000;
const R = {hitsAt:0, hitsComplete:false, hits:{a:{line:22}}};
async function api(){calls++; if(reply?.status)throw reply;return reply;}
""" + body + """
(async()=>{
  reply={status:502};await loadHits();await loadHits();
  assert.equal(calls,1);assert.equal(R.hitsComplete,false);
  now+=10500;reply={};await loadHits();assert.equal(R.hits.a.line,22);
  now+=10500;await loadHits();assert.equal(R.hitsComplete,true);
  now+=10500;await loadHits();assert.equal(calls,3);
  now+=45000;reply={rows:{b:{line:21}},complete:true};await loadHits();
  assert.deepEqual(R.hits,reply.rows);
  now+=45000;reply={status:403};await loadHits();assert.equal(R.hitsComplete,true);
  now+=45000;reply={status:502};await loadHits();assert.equal(R.hitsComplete,false);
  console.log(JSON.stringify({calls}));
})();
""", tmp_path)
    assert result["calls"] == 6
