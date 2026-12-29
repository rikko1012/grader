"""The NFL card must still identify the same live offer when opened."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_nfl_pair_chart_requires_matching_price_scope_fixture_and_freshness():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for player-card rendering")
    path = Path(__file__).resolve().parents[1] / "web/v3/player.js"
    source = path.read_text(encoding="utf8")
    body = source[source.index("  function pairGames("):source.index("  function componentGames(")]
    code = r"""
const assert = require('node:assert/strict');
const esc = String, num = Number.isFinite, now = Date.now()/1000;
const r = {
    sport: 'nfl', player: {id: 'nfl:prizepicks:12', name: 'One Kicker + Two Kicker'},
    offer: {platform:'prizepicks', offer_id:'i-1', revision:'d-1', line:1.5},
    event: {id:'nfl:combo:abc', start_utc:'2026-12-27T18:00:00Z'},
    market: {stat:'pp_combo_36db7a16e2cbb328', period:'second_half', stat_label:'FG Made (Combo)'}
};
const names = r.player.name.split(' + ');
const d = {
    period:r.market.period, line:1.5, stat:'field_goals', market:r.market.stat, event:r.event.id,
    platform:r.offer.platform, revision:r.offer.revision, offer_id:r.offer.offer_id, valid_until:now+120,
    source:'ESPN final boxes and plays',
    players:names.map((name,i)=>({name, id:'nfl:player:espn:'+(11+i), team:['IND','CIN'][i],
        games:[{date:'2026-12-13', opponent:['CIN','IND'][i], value:i+1}]})),
    common:[{date:'2026-12-13',parts:[1,2],value:3}]
};
function draw(update, change) {
    const raw = JSON.parse(JSON.stringify(r));
    const detail = JSON.parse(JSON.stringify(d));
    if (change) change(detail);
    return pairGames(Object.assign({}, r, update), {record:raw, pair_history:detail});
}
assert(draw().includes('Second half'));
assert(draw().includes('One Kicker'));
assert(draw().includes('Played in the same game'));
for (const change of [
    v=>v.period='full_game', v=>v.line++, v=>v.revision+='x', v=>v.valid_until=now-1,
    v=>v.event+='x', v=>v.market+='x', v=>v.source='other', v=>v.offer_id+='x',
    v=>v.players[0].id=v.players[1].id, v=>v.players[0].games[0].value=-1,
    v=>v.players[0].games[0].date='2026-12-27', v=>v.common[0].value=99
]) assert.equal(draw({},change),'');
assert.equal(draw({offer:{...r.offer,revision:'changed'}}),'');
assert.equal(draw({market:{...r.market,period:'first_half'}}),'');
assert.equal(draw({player:{...r.player,name:'Other Player + Two Kicker'}}),'');
r.market.period = d.period = 'q1';
assert.equal(draw(),''); // never show a combined quarter tally
d.common = [];
d.players[1].games[0].value = 0;
assert(draw().includes('First quarter'));
assert(draw().includes('One Kicker') && draw().includes('Two Kicker') && draw().includes('>0</b>'));
assert(!draw().includes('Played in the same game'));
for (const change of [
    v=>v.period='first_half', v=>v.valid_until=now-1, v=>v.source='ESPN final box scores',
    v=>v.players[1].games=[], v=>v.revision+='x', v=>v.event+='x'
]) assert.equal(draw({},change),'');
r.market.stat = d.market = 'pp_combo_0000000000000000';
assert.equal(draw(),'');
"""
    subprocess.run([node, "-"], input=body + code, encoding="utf-8", capture_output=True, check=True, timeout=12)
