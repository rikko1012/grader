"""A grade renewal can briefly orphan a live NBA alternate. Re-open it at most once."""
import json
import shutil

import pytest

from tests.test_ui_race_guards_1221 import _node, _slice, _src

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")


def _program(replay=None, *, standard=False):
    hub, up = _src("upgrade-hub.js"), _src("upgrade.js")
    refresh = _slice(hub, "    // An old completion cannot close or reload an unrelated open card.",
                     "    if(!unchanged)paintBoard();")
    return "const standard=" + json.dumps(standard) + "; const replay=" + json.dumps(replay) + ";\n" + r"""
const assert = require('node:assert/strict');
const base=Date.parse('2026-12-29T12:40:23Z'), stamp=base/1000+97, clone=q=>JSON.parse(JSON.stringify(q));
const example={
  sport:'nba', event:{id:'nba:espn:11',start_utc:'2026-12-30T00:00:00Z',lock_utc:'2026-12-30T00:00:00Z',status:'scheduled'},
  player:{name:'Test Player',key:'same',id:'nba:player:espn:1',team:'CHA',opponent:'ORL'},
  market:{stat:'points',period:'full_game',line_type:'goblin'},
  offer:{platform:'prizepicks',offer_id:'i-v-'+'a'.repeat(24),line:7.5,revision:'d-v1',revision_kind:'exact',
    seen_at:'2026-12-29T12:38:15Z',over:{offered:true},under:{offered:true}},
  state:{kind:'ok'},scout:{side:'over',units:0,grade:null,read_rev:'line-only',projection:9.53,alternate_until:stamp},
  inventory_only:true,inventory_until:stamp,price_ladder_only:true,view_only:true,research_only:true,slip_ok:false,history:{}
};
if(standard){
  example.offer.offer_id='i-'+'b'.repeat(24);
  example.market.line_type='standard';
  example.scout.grade='Lean';
  example.scout.no_stake='unmatched_forecast';
  delete example.scout.alternate_until;
  delete example.price_ladder_only;
  example.view_only=false;
}
const initial=replay?.before||example, refreshed=replay?.after||example, detail=replay?.doc||{record:example};
const key=r=>[r.sport,r.offer.platform,r.offer.offer_id].join('|'), id=key(initial);
let now, H, R, b, mode, calls, open;
Date.now=()=>now;
const serverNow=Date.now, num=Number.isFinite, noteDeadline=()=>{}, contractLife=()=>null, formExpiry=()=>{};
const boardRequests=new Map(), cardOpen=()=>open, isOpen=()=>true, isExtra=()=>false;
const ppCardOption=r=>!!r.price_ladder_only, markOpen=()=>true, paintBoard=()=>{}, paintDetail=()=>{};
const $=()=>({dataset:{},querySelectorAll:()=>[]}), closeCard=()=>{open=false;H.detailSeq++;};
const document={hidden:false}, navigator={onLine:true}, window={scoutCardUI:{lines:{end:lineEnd}}};
const cardsReady=()=>false, BOARD_KEEP=30000, firstHold=()=>{}, publishBoard=()=>{}, ApiError=class extends Error{};
const PLATFORMS={}, own=()=>false, periodHistory=()=>{}, noop=()=>{};
const rec=k=>[...b.recs.values()].find(x=>key(x)===k), feeds={prizepicks:{state:'ok'}};
const missing={status:404,doc:{error:'not found'}};
""" + _slice(_src("v3/player.js"), "  function lineEnd(r, now)", "  function samePlayer(") + \
        _slice(up, "  const offerKey =", "  /* a board read sends back") + \
        _slice(up, "  const locks = new WeakMap();", "  const startWord =") + \
        _slice(up, "  async function loadBoard(sport, force)", "  // 1P evidence") + \
        _slice(up, "  function indexBoard(sport, doc)", "  // Notify subscribers") + \
        _slice(up, "  const rowSig = ", "  /* true while the board still carries") + \
        _slice(hub, "  function expiredOffer(r)", "  function expirePrices()") + \
        _slice(hub, "  const unavailableReason = r =>", "  function matches(") + \
        _slice(hub, "  function researchIssue(e)", "  /* card helpers: windows, head-to-head") + r"""
const C={researchDoc,cachedResearch,confirmAlternate,started,serverNow,offerKey,formExpiry,siblings:r=>[r],say:noop};
function reconcile(){
""" + refresh + r"""
}
async function load(force,sports){
  assert.deepEqual(sports,['nba']);assert.ok(force);
  await loadBoard('nba',true);
  if(mode.startsWith('before-'))race[mode.slice(7)]();
  reconcile();
}
const changes={
  price:q=>q.offer.line+=.5, move:q=>q.offer.moved_from=6.5, source:q=>q.offer.seen_at='2026-12-29T12:38:12Z',
  revision:q=>q.offer.revision='new', form:q=>q.scout.projection=0, grade:q=>q.scout.grade='A',
  expires:q=>q.inventory_until--, proof:q=>q.scout.alternate_until--, side:q=>q.offer.over.offered=false,
  payout:q=>q.offer.over.payout=2, player:q=>q.player.id+='9', game:q=>q.event.id+='8', team:q=>q.player.team='NYK',
  option:q=>q.market.line_type='demon', stat:q=>q.market.stat='assists', period:q=>q.market.period='q1',
  inactive:q=>q.event.status='suspended', closed:q=>q.offer.closed=true, slip:q=>q.slip_ok=true
};
if(standard)Object.assign(changes,{
  promoted:q=>{q.offer.offer_id='s-'+'f'.repeat(24);q.offer.revision='new';delete q.inventory_only;},
  units:q=>q.scout.units=1, sourceHold:q=>q.scout.source_hold=true, eligibility:q=>q.research_only=false,
  donor:q=>q.scout.donor_until=base/1000, type:q=>q.scout.no_stake='expired'
});
const race={
  hidden:()=>document.hidden=true, offline:()=>navigator.onLine=false, closed:()=>open=false, angle:()=>H.histSide='under',
  other:()=>H.detailSeq++, switched:()=>H.going=true, account:()=>R.me.member='another', expired:()=>now=stamp*1000,
  selection:()=>H.cardTab='lines', stale:()=>b.refreshFailed=true
};
async function boardRead(){
  calls.push('board');assert.equal(H.detailIssue,'missing');
  if(mode==='failed')throw Error('held board');
  if(mode==='304')return {same:true};
  const row=clone(refreshed);
  if(mode.startsWith('change-'))changes[mode.slice(7)](row);
  return {etag:'new',doc:{sport:'nba',records:mode==='withdrawn'?[]:[row],feeds}};
}
async function api(path){
  calls.push('line');assert.ok(path.endsWith(initial.offer.offer_id));
  if(mode==='retry-at')throw {...missing,retryAt:now+10000};
  if(mode==='forbidden')throw {status:403};
  throw missing;
}
async function apiOnce(path){
  calls.push('confirm');assert.equal(path,'line?sport=nba&book=prizepicks&id='+initial.offer.offer_id);
  if(mode==='twice')throw missing;
  if(mode==='busy')throw {status:503,doc:{error:'busy'}};
  if(mode==='edition')b.recs=new Map(b.recs);
  if(mode.startsWith('during-'))race[mode.slice(7)]();
  const doc=clone(detail);
  if(mode.startsWith('reply-'))changes[mode.slice(6)](doc.record);
  return doc;
}

(async()=>{
  let checked=0;
  async function run(name, confirm, recovered=false){
    mode=name; now=base; calls=[]; document.hidden=false;navigator.onLine=true;open=true;
    const r=clone(initial);
    b={at:now-(name==='same-ms'?0:27000),error:false,etag:'old',feeds,recs:new Map([[offerKey(r.offer.platform,r.offer.offer_id),r]])};
    R={boards:{nba:b},lines:{},me:{member:'test'}};
    H={expanded:id,detailSeq:0,book:'all',histSide:'over',cardTab:'overview'};
    if(name==='held')b.retryAt=now+60000;
    if(name==='early')b.early=true;
    if(name==='secondary')H.cardRecs=new Map([[id,r]]);
    await selectDetail(id);
    assert.equal(calls.filter(x=>x==='line').length,1,name);
    assert.ok(calls.filter(x=>x==='board').length<=1,name);
    assert.equal(calls.includes('confirm'),confirm,name+' '+calls);
    if(confirm)assert.deepEqual(calls,['line','board','confirm'],name);
    assert.equal(!!H.detailDoc,recovered,name);
    assert.equal(H.detailState==='ready',recovered,name);
    if(recovered)assert.deepEqual(H.detailDoc,detail,name);
    assert.deepEqual(R.lines,{},name);
    checked++;
  }
  for(const name of ['renewed','same-ms','304'])await run(name,true,true);
  for(const name of ['twice','busy','edition'])await run(name,true);
  for(const name of ['withdrawn','failed','held','early','retry-at','secondary','forbidden'])await run(name,false);
  for(const name of Object.keys(changes)){
    await run('change-'+name,false);
    await run('reply-'+name,true);
  }
  for(const name of Object.keys(race)){
    await run('before-'+name,false);
    await run('during-'+name,true);
  }
  console.log(JSON.stringify({checked}));
})().catch(e=>{console.error(e);process.exit(1);});
"""


def test_only_one_recheck_after_exact_successful_publication(tmp_path):
    assert _node(_program(), tmp_path)["checked"] >= 70


def test_standard_research_cannot_carry_over_to_a_primary_or_changed_terms(tmp_path):
    assert _node(_program(standard=True), tmp_path)["checked"] >= 82


def test_quick_touch_or_click_cancels_late_speculative_reads(tmp_path):
    hub = _src("upgrade-hub.js")
    press = _slice(hub, "    let hoverT=null,pressT=null,press=null;", "  /* cards-1222 (owner 2026-12-22")
    result = _node("""
const assert=require('node:assert/strict'), listeners={}, timers=new Set();
const document={addEventListener:(k,cb)=>listeners[k]=cb};
let reads=0;
const C={cardsReady:()=>true,researchDoc:async()=>{reads++;}};
const clearTimeout=k=>timers.delete(k),setTimeout=cb=>{timers.add(cb);return cb;};
const rec=id=>({sport:'nba',offer:{offer_id:id}});
const el={closest:()=>el,dataset:{hub:'expand',record:'test'}};
const fire=(k,pointerType)=>listeners[k]({target:el,pointerType});
function tick(){for(const f of timers)f();timers.clear();}
{
""" + press + """
fire('pointerdown','touch');fire('pointerup','touch');tick();assert.equal(reads,0);
fire('pointerdown','touch');tick();fire('pointerup','touch');assert.equal(reads,1);
fire('pointerover','mouse');fire('pointerdown','mouse');fire('pointerup','mouse');tick();
console.log(JSON.stringify({reads}));
""", tmp_path)
    assert result["reads"] == 2
