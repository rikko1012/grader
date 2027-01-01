"""Optional regression for a busy alternate received on a short primary slate."""
import pytest

from tests.test_dfs_slate_retry_0101 import NODE, START, check


pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")


def test_busy_alternate_retries_after_delay_without_early_repoll():
    check(START + r"""
const short=()=>({...published(),slate:{...slate,site:'draftkings'},players:players.slice(0,3)});
answers.push(short(),{pending:true,retryAfter:3});
await update();
assert.deepEqual(calls,['auto','fanduel']);
assert(!hook.current());
assert(dfs.view().includes('Projected leaders'));
const due=clock+3000;
assert.equal(dfs.expiry(),due);
clock=due-1;
await update();
assert.deepEqual(calls,['auto','fanduel']);
assert(!hook.current());
clock=due;
answers.push(short(),published());
dfs.expire(clock);await flush();
assert.deepEqual(calls,['auto','fanduel','draftkings','fanduel']);
legal();
""")


def test_busy_alternate_received_while_backgrounded_respects_delay_on_return():
    check(START + r"""
const short=()=>({...published(),slate:{...slate,site:'draftkings'},players:players.slice(0,3)});
let answer;
const deferred=new Promise(resolve=>{answer=resolve;});
answers.push(short(),deferred);
await update();
assert.deepEqual(calls,['auto','fanduel']);
document.hidden=true;
clock+=100;
const due=clock+3000;
answer({pending:true,retryAfter:3});await flush();
assert.deepEqual(calls,['auto','fanduel']);
assert(!hook.current());
document.hidden=false;
dfs.resume();await flush();
assert.equal(dfs.expiry(),due);
clock=due-1;
await update();
assert.deepEqual(calls,['auto','fanduel']);
assert(!hook.current());
clock=due;
answers.push(short(),published());
dfs.expire(clock);await flush();
assert.deepEqual(calls,['auto','fanduel','draftkings','fanduel']);
legal();
""")
