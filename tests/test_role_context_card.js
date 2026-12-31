const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync('web/v3/player.js', 'utf8');
const context = vm.createContext({
  num: Number.isFinite,
  esc: s => String(s).replaceAll('<', '&lt;').replaceAll('>', '&gt;')
});
for (const f of ['unitOf', 'rolePanel']) {
  const start = source.indexOf('  function ' + f + '(');
  assert.notEqual(start, -1);
  vm.runInContext(source.slice(start, source.indexOf('\n  }', start) + 4), context);
}
const sample = {
  player_avg: 12.55, games: 10, label: 'Point guards', peer_avg: 25.1, peers: 54,
  recent_avg: 0, previous_avg: 18, recent_games: 3, previous_games: 7,
  unit: 'points', basis: 'Past year', kind: 'position'
};
const show = (overrides, sport='nba') => context.rolePanel(
  {sport, player:{name:'A <B>'}}, {role_context:{...sample,...overrides}});
assert.equal(context.rolePanel({sport:'nba'}, {}), '');
assert.equal(show({games:0, peers:0}), '');
assert.equal(show({peer_avg:null, recent_avg:null}), '');
assert.match(show(), /Role comparison/);
assert.match(show(), /All tracked players in this group · Past year/);
assert.match(show(), /A &lt;B&gt;/);
assert.match(show(), /width:50.0%/);
assert.match(show(), /Last 3 <b>0.0/);
assert.match(show(), /Previous 7 <b>18.0/);
assert.match(show({role_change:'<img>'}), /&lt;img&gt;/);
assert.doesNotMatch(show({previous_games:0}), /Last 3/);
assert.doesNotMatch(show({player_avg:-1}), /width:/);
assert.doesNotMatch(show({peer_avg:NaN}), /Point guards|NaN/);
assert.match(show({player_avg:0,peer_avg:0}), /<b>0.0/);
const groupOnly = show({games:0,player_avg:null});
assert.doesNotMatch(groupOnly, /null|Last 3|A &lt;|width:/);
assert.match(groupOnly, /Role average/);
assert.match(groupOnly, /54 players/);
for (const sport of ['cs2','dota','lol','valorant','cod']) assert.match(show({},sport), /10 series/);
for (const sport of ['nba','wnba','nfl','nhl','cbb','cfb','mlb']) assert.match(show({},sport), /10 games/);
assert.match(show({},'soccer'), /10 matches/);
assert.match(show({kind:'format'}, 'tennis'), /Format comparison.*10 matches/);
assert.equal(source.match(/\+ rolePanel\(r, doc\)/g).length, 3);
console.log('Role comparison card passed for all 14 sports, group-only, individual-only and missing data.');
