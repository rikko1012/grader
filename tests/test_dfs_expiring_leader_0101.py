"""A player deadline can precede both the board and the salary-file deadline."""
import pytest

from tests.test_dfs_slate_retry_0101 import NODE, START, check


pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")


def test_unaffordable_pool_reranks_remaining_leaders_on_player_deadline():
    check(START + r"""
const extra={...players[1],id:'123-999',name:'Extra Prime',salary:7100,average:110};
const due=clock+900;
rows.push(...rows.filter(r=>r.player.name===players[1].name).map(r=>({...r,
  player:{...r.player,id:'nba:player:espn:999',name:extra.name,lock_utc:iso(due)},
  scout:{projection:r.market.stat==='points'?90:2},
  offer:{...r.offer,offer_id:'extra-'+r.offer.offer_id}})));
const expensive=[...players.map(p=>({...p,salary:7100})),extra];
answers.push({...published(),players:expensive});
await update();
const leaders=()=>{
  const html=dfs.view(),block=html.split('aria-label="Automatic fantasy projections"')[1]?.split('</section>')[0]||'';
  assert(!hook.current()&&!hook.allowed());
  assert(!block.includes('pgq-total'));
  return Array.from(block.matchAll(/pgq-identity"><strong>([^<]+)/g),m=>m[1]);
};
assert.equal(dfs.expiry(),due);
assert(S.data.expires>due);
const original=[extra.name,...players.slice(0,4).map(p=>p.name)];
assert.deepEqual(leaders(),original);
clock=due-1;dfs.expire(clock);await flush();
assert.deepEqual(leaders(),original);
clock=due;dfs.expire(clock);await flush();
assert(!leaders().includes(extra.name));
assert.deepEqual(leaders(),players.slice(0,5).map(p=>p.name));
assert.deepEqual(calls,['auto']);
""")
