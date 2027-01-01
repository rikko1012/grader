"""Operator salary refreshes through the real DFS controller, offline."""
import pytest

from tests.test_desk_dfs_availability_0101 import NODE, check


pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")

START = r"""
globalThis.PGDfsInstant=require(root+'dfs-instant.js');
const calls=[], answers=[];
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const published=(duration=90000)=>({slate,players,available:true,now:clock,until:clock+duration,revision:'a'.repeat(32)});
Date.now=()=>clock+20000; // HTTP retryAt uses wall time, not the member board clock.
Math.random=()=>0; // Minimum backoff in this suite. Outage tests exercise positive jitter.
const busy=ms=>Object.assign(new Error('busy'),{status:429,retryAt:Date.now()+ms});
GraderBoard.deskGames=async path=>{
  calls.push(new URL(path,'https://local.invalid').searchParams.get('site'));
  const answer=answers.shift();
  if(answer instanceof Error)throw answer;
  return answer||{available:false};
};
const dfs=PGDeskDFS({S,now:()=>clock,active:()=>true,draw(){},notify(){},next(){}});
S.board={records:rows};
async function update(preview=false,pending=preview){
  S.loading=true;
  S.cfg={...cfg,slates:true,receipts:{pending}};
  install();
  dfs.reconcile(true);
  if(!preview)S.loading=false;
  await flush();
}
"""


def test_slow_prices_only_read_salary_once_but_next_refresh_checks_withdrawal():
    check(START + r"""
answers.push(published(),{available:false});
await update(true);
assert.equal(sent.length,0);
clock+=300;
await update();
assert.deepEqual(calls,['auto']);
legal();
// A forced refresh can return the same board object. This time it is a
// separate generation and must promptly invalidate the old lineup.
clock+=100;
await update();
assert.equal(calls[1],'fanduel');
assert(!hook.current());
""")


def test_retry_after_survives_final_prices_tab_activation_and_expiry():
    check(START + r"""
const end=clock+95000;
answers.push(busy(95000));
await update(true);
clock+=300;
await update();
assert.deepEqual(calls,['auto']);
S.panel='pickem';dfs.activate();S.panel='dfs';dfs.activate();
clock=end-1;
await update();
dfs.expire(clock);
await flush();
assert.deepEqual(calls,['auto']);
assert.equal(dfs.expiry(),end);
clock++;
answers.push(published(120000));
dfs.expire(clock);
await flush();
assert.deepEqual(calls,['auto','auto']);
legal();
""")


def test_renewal_429_never_extends_proof_or_reopens_polling_on_expiry():
    check(START + r"""
answers.push(published(12000));
await update();
legal();
clock+=5000;
answers.push(busy(1000));
await update();
const end=clock+60000;
assert(hook.current());
clock+=7000;
dfs.expire(clock);await flush();
assert(!hook.current());
assert.deepEqual(calls,['auto','fanduel']);
assert.equal(dfs.expiry(),end);
dfs.act('site','draftkings');
await flush();
assert.equal(calls.length,2);
clock=end;
dfs.expire(clock);await flush();
assert.deepEqual(calls,['auto','fanduel','draftkings']);
""")


def test_no_preview_when_final_prices_are_pending_and_next_refresh_reuses_board():
    check(START + r"""
await update(false,true);
await update();
assert.deepEqual(calls,['auto','auto']);
""")


def test_alternate_429_also_holds_primary_until_deadline():
    check(START + r"""
answers.push({...published(),slate:{...slate,site:'draftkings'},players:players.slice(0,2)},busy(90000));
await update();
assert.deepEqual(calls,['auto','fanduel']);
clock+=46000;
await update();
assert.deepEqual(calls,['auto','fanduel']);
clock+=30000;
dfs.expire(clock);await flush();
assert.deepEqual(calls,['auto','fanduel']);
clock+=14000;
answers.push(published());
dfs.expire(clock);await flush();
assert.deepEqual(calls,['auto','fanduel','auto']);
legal();
""")


def test_late_429_does_not_block_new_member():
    check(START + r"""
let reject;
answers.push(new Promise((_,r)=>reject=r));
await update();
dfs.release(true);
reject(busy(80000));await flush();
answers.push(published());
await update();
assert.deepEqual(calls,['auto','auto']);
legal();
""")
