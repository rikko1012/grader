"""Offline regression checks against the real DFS controller, data and solver."""
import pytest

from tests.test_dfs_slate_retry_0101 import NODE, START, check


pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")


def test_unaffordable_auto_slate_keeps_only_current_projected_leaders():
    check(START + r"""
// An extra 90-point board player is not in this authorized salary pool.
rows.push(...rows.filter(r=>r.player.name===players[0].name).map(r=>({...r,
  player:{...r.player,id:'nba:player:espn:999',name:'Not In Contest'},
  scout:{projection:r.market.stat==='points'?90:2},
  offer:{...r.offer,offer_id:'not-in-'+r.offer.offer_id}})));
const expensive=players.map(p=>({...p,salary:7100}));
answers.push({...published(),players:expensive});
await update();
assert.equal(sent.length,1);
assert.equal(sent[0].players.length,9);
assert.equal(sent[0].cap,60000);
assert.equal(sent[0].players.reduce((n,p)=>n+p.salary,0),63900);
assert(!hook.current());
assert(!hook.allowed());
const html=dfs.view();
assert.match(html,/exceeds the cap|over (?:the )?(?:salary )?cap|under (?:the )?(?:salary )?cap/i);
assert.match(html,/<h3>Projected leaders<\/h3>/);
const block=html.split('aria-label="Automatic fantasy projections"')[1].split('</section>')[0];
assert(!block.includes('pgq-total'));
assert(!block.includes('Not In Contest'));
assert.deepEqual(Array.from(block.matchAll(/pgq-identity"><strong>([^<]+)/g),m=>m[1]),
                 players.slice(0,5).map(p=>p.name));
// The new published file restores a normal build without any manual taps.
clock+=500;
answers.push({...published(),revision:'b'.repeat(32)});
await update();
assert(hook.current());
assert(hook.allowed());
assert.match(dfs.view(),/<h3>Projected lineup<\/h3>/);
assert(!dfs.view().includes('Projected leaders'));
""")


@pytest.mark.parametrize("transition", ["panel", "site"])
def test_busy_publication_respects_retry_across_navigation(transition):
    check(START + "const transition='" + transition + "';\n" + r"""
answers.push({pending:true,retryAfter:3});
await update();
const due=clock+3000;
assert.equal(dfs.expiry(),due);
assert.match(dfs.view(),/Projection lineup/);
if(transition==='panel'){
  S.panel='pickem';dfs.activate();
  S.panel='dfs';dfs.activate();
}else{
  dfs.act('site','fanduel');
}
await flush();
assert.deepEqual(calls,['auto']);
assert.equal(dfs.expiry(),due);
clock=due-1;
await update();
assert.deepEqual(calls,['auto']);
assert(!hook.current());
clock=due;
answers.push(published());
dfs.expire(clock);await flush();
assert.deepEqual(calls,['auto',transition==='site'?'fanduel':'auto']);
legal();
""")


def test_busy_publication_does_not_delay_next_member():
    check(START + r"""
answers.push({pending:true,retryAfter:3});
await update();
assert.equal(dfs.expiry(),clock+3000);
dfs.release(true);
answers.push(published());
await update();
assert.deepEqual(calls,['auto','auto']);
legal();
""")


def test_busy_renewal_never_extends_the_first_file_lease():
    check(START + r"""
answers.push(published(1000));
await update();
legal();
clock+=100;
answers.push({pending:true,retryAfter:3});
await update();
assert(hook.current());
clock+=900;
dfs.expire(clock);await flush();
assert(!hook.current());
assert(!hook.allowed());
assert.deepEqual(calls,['auto','fanduel']);
assert.equal(dfs.expiry(),clock+2100);
""")
