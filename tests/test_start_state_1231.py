"""speed-09: the page start reads the account's saved state once for its two readers (settings and slip), and never keeps an old one."""
import shutil

import pytest

from tests.test_ui_race_guards_1221 import _node, _slice, _src

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")


def test_one_answer_serves_each_start_reader_once(tmp_path):
    js = """
const assert=require('node:assert/strict');
let now=1000,calls,server,R,SESSION,fail,gate=null;
Date.now=()=>now;
class ApiError extends Error{}
async function apiOnce(path,body){
  calls.push(body===undefined?'get':'post');
  if(gate)await gate;
  if(fail){fail=false;throw new Error('down');}
  if(body!==undefined)server={...server,...body,rev:server.rev+1};
  return JSON.parse(JSON.stringify(server));
}
""" + _slice(_src("upgrade.js"), "  const START = {", "  /* journey 2026-11-30: a sign-in") + """
function fresh(){now=1000;calls=[];fail=false;gate=null;server={rev:1,slip:{legs:[]}};R={me:{member:'m1'}};SESSION={};Object.assign(START,{p:null,member:null,at:0,had:new Set()});}
(async()=>{
  for(const order of [['settings','slip'],['slip','settings']]){
    fresh();
    const a=await startState(order[0]), b=await startState(order[1]);
    assert.deepEqual(calls,['get']);assert.deepEqual(a,b);assert.notEqual(a.slip,b.slip);
    server.rev=9;                                                     // changed on another phone
    assert.equal((await startState(order[1])).rev,9);                 // a second read by the same reader is a real one
    assert.equal((await api('state')).rev,9);                         // and so is every other read (syncState, a save)
    assert.deepEqual(calls,['get','get','get']);
  }
  fresh();                                                            // both at once: the second joins the read under way
  let open;gate=new Promise(r=>open=r);
  const both=[startState('settings'),startState('slip')];open();
  assert.equal((await Promise.all(both)).length,2);assert.deepEqual(calls,['get']);
  fresh();await startState('settings');await api('state',{prefs:{}});   // saved in between
  assert.equal((await startState('slip')).rev,2);assert.deepEqual(calls,['get','post','get']);
  fresh();gate=new Promise(r=>open=r);                                // saved while the first read was still out
  const early=startState('settings'),late=startState('slip'),save=api('state',{prefs:{}});open();
  await Promise.all([early,late,save]);assert.deepEqual(calls,['get','post','get']);
  fresh();await startState('settings');now+=10001;await startState('slip');assert.deepEqual(calls,['get','get']);
  fresh();await startState('settings');R.me={member:'m2'};await startState('slip');assert.deepEqual(calls,['get','get']);
  fresh();await startState('settings');SESSION.ended={};await startState('slip');assert.deepEqual(calls,['get','get']);
  fresh();fail=true;await assert.rejects(startState('settings'));     // a failed read is never handed on
  assert.equal((await startState('slip')).rev,1);assert.deepEqual(calls,['get','get']);
  fresh();fail=true;gate=new Promise(r=>open=r);
  const lost=startState('settings'),kept=startState('slip');open();
  await assert.rejects(lost);assert.equal((await kept).rev,1);assert.deepEqual(calls,['get','get']);
  console.log(JSON.stringify({ok:true}));
})().catch(e=>{console.error(e);process.exit(1);});
"""
    assert _node(js, tmp_path) == {"ok": True}
