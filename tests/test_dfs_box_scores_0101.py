"""A same-build CBB box proof may fill one missing fantasy component only."""
import pytest

from tests.test_dfs_join_1231 import NODE, check
from tests.test_dfs_cbb_form_0101 import SETUP

pytestmark = pytest.mark.skipif(not NODE, reason="Requires Node")

BOXES = SETUP + """
const sample=(row,mean=.81)=>({
  source:'research_boxes',scope:'full_game',stat:'blocks',event_id:row.event.id,
  player_id:row.player.id,offer_id:row.offer.offer_id,row_id:row.offer.offer_id,
  revision:row.offer.revision,observed_at:row.offer.seen_at,expires_at:new Date(now+11111).toISOString(),
  point:{model:'history-p1',projection:mean,n:13,through:'2026-12-22'}});
const proof=base[0];proof.history.l20={n:13};proof.dfs_blocks=sample(proof);
"""


def test_single_missing_defensive_stat_has_exact_source_but_no_betting_offer():
    check(BOXES + """
const saved=JSON.stringify(base),data=board(base),a=resolved(base);
assert.equal(data.expires,now+11111);
assert.deepEqual(desk.profiles(data)[0],a);
assert.equal(data.groups.length,5);
assert(!data.groups.some(g=>g.stat==='blocks'||g.stat==='stocks'));
assert.equal(a.stats.blocks.mean,.81);
assert.equal(a.stats.blocks.source,'Box scores · 13 games');
assert.equal(a.stats.blocks.until,now+11111);
assert(!a.byStat.has('blocks'));
assert.equal(a.stats.points.mean,1);
const projection=score('cbb','draftkings',player,a.stats);
assert(projection.coverage.core);
assert.equal(projection.parts.find(p=>p.stat==='blocks').points,1.62);
assert.equal(projection.parts.find(p=>p.stat==='blocks').line,null);
for(const x of ['line','push','pOver','pUnder','grade','side','units'])assert(!(x in a.stats.blocks));
assert.equal(JSON.stringify(base),saved);
assert.equal(resolved(base,now+11110).stats.blocks.mean,.81);
assert(!resolved(base,now+11111).stats.blocks);
const tick=board(base,now+11111);tick.now=now;
assert(!desk.profiles(tick)[0].stats.blocks);
assert(!added(base.slice(0,4)));
proof.dfs_blocks.point.projection=0;
assert.equal(resolved(base).stats.blocks.mean,0);
assert.equal(resolved([...base,stat('blocks',2)]).stats.blocks.mean,3);
assert(!added([...base,stat('stocks',3)]));
assert(!added([...base,alternate('blocks',3)]));
""")


def test_reject_wrong_box_scope_receipt_or_clock_and_conflicting_siblings():
    check(BOXES + """
for(const invalid of [{offer_id:'x'},{row_id:'x'},{event_id:'cbb:espn:99'},{player_id:'cbb:espn:99'},
 {revision:'old'},{observed_at:now-9},{stale:true},{unsupported:true},{prior_only:true},{source:'league'},
 {scope:'first_half'},{stat:'stocks'},{expires_at:now},{expires_at:'soon'},{expires_at:null},{point:null}]){
  const rows=structuredClone(base);
  Object.assign(rows[0].dfs_blocks,invalid);
  assert(!added(rows), JSON.stringify(invalid));
}
for(const invalid of [{n:2},{n:12},{n:21},{model:'ns-base-3'},{through:'2026-12-31'},
 {through:'2026-02-30'},{projection:null},{projection:-.5},{projection:NaN},{projection:Infinity},
 {unsupported:true},{prior_only:true},{stale:true}]){
  const rows=structuredClone(base);Object.assign(rows[0].dfs_blocks.point,invalid);
  assert(!added(rows),JSON.stringify(invalid));
}
for(const change of [{scout:{forecast_at:now+5000}},{scout:{forecast_at:'bad'}},{offer:{boosted:true}},{offer:{platform:'other'}},{market:{line_type:'goblin'}},
 {event:{teams:['CONN','OTHER']}},{player:{inactive:true}},{history:{scope:'first_half'}}]){
  const rows=structuredClone(base);for(const [k,v] of Object.entries(change))Object.assign(rows[0][k],v);
  assert(!added(rows));
}
const other=structuredClone(proof);other.offer.platform='prizepicks';other.offer.offer_id='second';
other.dfs_blocks=sample(other,1.51);
assert(!added([other,...base])&&!added([...base,other]));
const duplicate=structuredClone(proof);duplicate.dfs_blocks.point.projection=8;
assert(!added([duplicate,...base])&&!added([...base,duplicate]));
""")


def test_defensive_total_cannot_be_smaller_than_its_verified_block_component():
    check(BOXES + """
for(const rows of [[alternate('stocks',.30),...base],[...base,alternate('stocks',.30)]]){
  const a=resolved(rows),x=score('cbb','draftkings',player,a.stats);
  assert(!a.formProof&&!a.stats.stocks&&!a.stats.blocks&&!x.coverage.core);
}
for(const n of [.81,1.14]){
  const a=resolved([...base,alternate('stocks',n)]);
  assert(a.formProof&&a.stats.stocks.mean===n&&!a.stats.blocks);
}
const other=alternate('blocks',.81);
other.point_estimate.n=other.history.l20.n=12;
assert(!added([...base,other]));
""")
