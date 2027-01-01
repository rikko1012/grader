"""A failed salary refresh is not evidence of withdrawal."""
import pytest

from tests.test_dfs_slate_retry_0101 import NODE, START, check

pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")

PIN = START + r"""
const extra={...players[1],id:'123-999',name:'Unused'};
rows.push(...rows.filter(r=>r.player.name===players[1].name).map(r=>({...r,
  player:{...r.player,id:'nba:player:espn:999',name:extra.name},
  offer:{...r.offer,offer_id:'extra-'+r.offer.offer_id}})));
const current=()=>({...published(300000),players:[...players,extra]});
answers.push(current());
await update();legal();
assert(sent[0].players.some(p=>p.id===extra.id));
dfs.act('lock',first);
dfs.act('omit',extra.id);
dfs.act('solve');
assert(hook.current());
assert.deepEqual(sent.at(-1).lock,[first]);
assert(!sent.at(-1).players.some(p=>p.id===extra.id));
const expire=async()=>{
  clock+=75000;
  answers.push(new TypeError('offline'));
  dfs.expire(clock);await flush();
  assert(!hook.current());assert(!hook.player(first));
  assert.equal(hook.items().length,0);
  assert.equal(hook.allowed(),false);
  assert(Number.isFinite(dfs.expiry())&&dfs.expiry()>clock);
};
"""


def test_failed_refresh_and_busy_cannot_withdraw_or_extend_the_lease():
    check(PIN + r"""
for(const response of [new TypeError('offline'),{pending:true,retryAfter:3},
    {bad:true},... [500,502,503,504,520,521,522,523,524].map(status=>Object.assign(new Error(),{status}))]){
  answers.push(response);
  await update();
  assert(hook.current());assert.deepEqual(sent.at(-1).lock,[first]);
  const checkAt=dfs.expiry(),count=calls.length;
  assert(checkAt>clock&&checkAt<=clock+30000);
  clock=checkAt-1;
  await update();assert.equal(calls.length,count);
  clock++;
  answers.push(current());
  await update();assert(hook.current());
}
""")


def test_only_matching_slate_restores_constraints_and_rebuilds_on_new_inputs():
    check(PIN + r"""
await expire();
clock=dfs.expiry();
answers.push(current());
rows[0].scout.projection=34;
await update();
assert(hook.current());
assert.equal(calls.at(-1),'fanduel');
assert.deepEqual(sent.at(-1).lock,[first]);
assert(!sent.at(-1).players.some(p=>p.id===extra.id));
assert.notEqual(sent.at(-1).players[0].points,sent[0].players[0].points);
""")


@pytest.mark.parametrize('reply', ['{available:false}', "{...current(),revision:'b'.repeat(32)}",
                                   "{...current(),slate:{...slate,id:'other'}}"])
def test_withdrawal_or_changed_contest_never_recovers_old_locks(reply):
    check(PIN + """
await expire();
clock=dfs.expiry();
answers.push(""" + reply + """);
await update();
assert(!hook.current());assert(!hook.player(first));
const count=calls.length;
answers.push(current());await update();
assert.equal(calls.length,count);
""")


def test_full_member_switch_forgets_constraints():
    check(PIN + r"""
await expire();
dfs.release(true);
answers.push(current());
await update();
assert(hook.current());assert.deepEqual(sent.at(-1).lock,[]);
""")


def test_waits_past_retry_after_with_bounded_jitter():
    check(PIN + r"""
Math.random=()=>0.5;
answers.push(busy(64000));
await update();assert(hook.current());
const at=dfs.expiry();
assert(at>clock+64000&&at<=clock+69000);
const n=calls.length;
clock=at-1;
await update();assert.equal(calls.length,n);
clock++;
answers.push(current());
dfs.expire(clock);await flush();
assert.equal(calls.length,n+1);assert(hook.current());
""")
