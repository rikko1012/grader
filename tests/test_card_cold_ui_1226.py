"""Deterministic clocks on the actual member price block."""
import json

import pytest

from tests.test_page_restart_1223 import ROOT, NODE, UP, cut, run

pytestmark = pytest.mark.skipif(NODE is None, reason="node is needed")
BOOK = (ROOT / "web/v3/book-lines.js").read_text(encoding="utf8")
ENGINE = """
let now=1800000000000, first=now;
Date.now=()=>now;Math.random=()=>0;
const timers=new Map(), calls=[], box={hidden:false};
const document={hidden:false,getElementById:()=>box,addEventListener(){}}, window={ScoutV3:{}};
const setTimeout=(fn,ms)=>{timers.set(fn,now+ms);return fn;}, clearTimeout=fn=>timers.delete(fn);
const flush=()=>new Promise(r=>setImmediate(r));
async function step(ms){
  now+=ms;
  for(const [fn,t] of Array.from(timers)) if(now>=t&&timers.delete(fn))fn();
  await flush();
}
new Function('module','document','window','setTimeout','clearTimeout',""" + json.dumps(BOOK) + """)(
  undefined,document,window,setTimeout,clearTimeout);
const V=window.ScoutV3, make=n=>({sport:'nba',event:{id:'g'},player:{key:n},market:{stat:'pts',period:'game'},
  offer:{platform:'underdog',offer_id:n,line:8.5}});
const one=make('a'), two=make('b');
function doc(n='a',price=8.5,ms=90000){
  return {sport:'nba',prop:'g|'+n+'|pts|game',over:{order:[0]},under:{order:[0]},
    lines:[{line:price,book:'underdog',book_label:'Underdog',over:{price:1},expires_at:new Date(now+ms).toISOString()}]};
}
const busy=(delay=0)=>Promise.reject({status:503,doc:{error:'lines_unavailable'},retryAt:now+delay});
let active=one, html, answer, paints=0;
const model={features:{card_lines:true},api:path=>{calls.push([path,now]);return answer();},now:()=>now};
function paint(){paints++;html=V.bookLines(active,model,'over',String,paint);}
"""


def test_retry_after_busy_honors_the_wait_only_for_the_same_visible_prop(tmp_path):
    run(ENGINE + """
(async()=>{
  answer=()=>busy(70000);
  paint();paint();await flush();
  assert.match(html,/delayed/);
  await step(30000);paint();await step(39999);
  assert.equal(calls.length,1);
  box.hidden=true;await step(41);
  assert.equal(calls.length,1);
  box.hidden=false;answer=()=>Promise.resolve(doc());
  paint();paint();await flush();
  assert.equal(calls.length,2);
  assert.match(html,/Underdog/);
  await step(60000);await flush();
  assert.equal(calls.length,3);
})();
""", tmp_path)


def test_duplicate_draws_cannot_multiply_the_three_fast_checks(tmp_path):
    run(ENGINE + """
(async()=>{
  answer=()=>busy();
  paint();await flush();
  for(const wait of [4000,8000,16000]){
    for(let n=0;n<5;n++)paint();
    const count=calls.length;
    await step(wait-1);assert.equal(calls.length,count);
    await step(41);assert.equal(calls.length,count+1);
  }
  assert.match(html,/temporarily unavailable/);
  await step(19000);assert.equal(calls.length,4);
  active=two;answer=()=>Promise.resolve(doc('b',12.5));paint();await flush();
  assert.equal(calls.length,5);assert.match(html,/12[.]5/);
  await step(15000);
  assert.equal(calls.length,5);
})();
""", tmp_path)


def test_late_wrong_prop_or_sport_and_older_pack_cannot_replace_the_live_card(tmp_path):
    run(ENGINE + """
(async()=>{
  let finish;
  answer=()=>new Promise(resolve=>finish=resolve);
  paint();
  active=two;answer=()=>Promise.resolve(doc('b',12.5));
  paint();await flush();const before=paints;
  finish(doc('a',29.5));await flush();
  assert.equal(paints,before);assert.match(html,/12[.]5/);
  active=make('c');paint();await flush();assert.doesNotMatch(html,/12[.]5/);
  active=make('d');answer=()=>Promise.resolve({...doc('d',33.5),sport:'nfl'});
  paint();await flush();assert.doesNotMatch(html,/33[.]5/);
  active=make('e');answer=()=>Promise.resolve({...doc('e',44.5),again:4});
  paint();await flush();
  V.bookLinesHeld(active,doc('e',34.5),now-5000);
  paint();assert.match(html,/44[.]5/);assert.doesNotMatch(html,/34[.]5/);
})();
""", tmp_path)


def test_a_failed_recheck_does_not_prolong_a_quote_or_survive_refusal(tmp_path):
    run(ENGINE + """
(async()=>{
  answer=()=>Promise.resolve({...doc('a',10.5,7000),again:4});
  paint();await flush();answer=()=>busy(60000);
  await step(4040);assert.match(html,/10[.]5/);
  await step(2960);paint();assert.doesNotMatch(html,/10[.]5/);
  assert.equal(calls.length,2);
  active=two;answer=()=>Promise.resolve({...doc('b',15.5),again:4});paint();await flush();
  answer=()=>Promise.reject({status:403});
  await step(4040);paint();assert.doesNotMatch(html,/15[.]5/);
  V.bookLinesHeld(two,doc('b',22.5),now);paint();
  await step(120000);assert.equal(calls.length,4);assert.equal(html,'');
})();
""", tmp_path)


def test_common_api_defers_retry_after_to_the_open_card(tmp_path):
    assert 'path.startsWith("card-lines?")' in cut(UP, '        const err = await failed(r.status, doc);', '      if (path === "me")')
    run("""
const ApiError=class extends Error{}; let n=0;
const apiOnce=()=>{n++;return Promise.reject(Object.assign(new ApiError(),{status:503,doc:{error:'busy'}}));};
const setTimeout=fn=>fn();
""" + cut(UP, '  async function api(path,', '  /* journey 2026-11-30:') + """
(async()=>{
  await assert.rejects(api('card-lines?sport=nba&prop=g'));
  assert.equal(n,1);
})();
""", tmp_path)
