/* Run in the checked out repo with node --test tests/test_game_impact_1226.js. */
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const test = require('node:test');
const V = {esc: x => String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')};
vm.runInNewContext(fs.readFileSync('web/v3/line-inspector.js', 'utf8'), {
  window: {ScoutV3: V}, document: {addEventListener() {}}
});

function sample(values, line=20.5, side='under', sport='nba') {
  const r = {sport, player:{key:'p',name:'A',team:'B',opponent:'C'},event:{id:'xy'},
    market:{stat:'points',period:'full_game'},offer:{line},scout:{side,stake:0,chance_withheld:true}};
  const list = values.map((value,i) => ({value, date:'2026-12-' + (23-i), opponent:'C'}));
  return {r,doc:{history:{scope:r.market.period}},stat:'Points',side,line,list,period:r.market.period,sel:-1};
}
function check(x) {
  const copy = JSON.stringify(x);
  const html = V.inspectLine(x);
  assert.equal(JSON.stringify(x),copy);
  assert.doesNotMatch(html, /NaN|Infinity|undefined|<script>|data-hub=|fetch\(/i);
  const impact = html.match(/<section class="li-impact"[^]*?<\/section>/)?.[0] || '';
  return impact.split(/<div data-impact-panel="\d+"/).map(s => s.replace(/^ hidden>/,'').replace(/^>/,'')
    .replace(/<[^>]*>/g,' ').replace(/\s+/g,' ').trim());
}
for (const sport of 'nba nfl cfb cbb wnba mlb nhl soccer tennis cs2 lol dota valorant cod'.split(' ')) {
  test(sport + ' uses the visible window, the chosen side and only one result', () => {
    const unit = /^(cs2|lol|dota|valorant|cod)$/.test(sport) ? 'series' :
      /^(soccer|tennis)$/.test(sport) ? 'match' : 'game';
    const x = sample([24,18,25,19,22,17,26,15,21,16],20.5,'under',sport);
    if (unit === 'series') {
      x.period = x.r.market.period = x.doc.history.scope = 'maps_1_2';
      x.r.market.stat = 'kills';
      x.stat = 'Kills';
    }
    assert.match(check(x)[0],/Latest Highest Lowest/);
    x.sel = 1;
    const [row, picked, high, low] = check(x);
    assert.ok(row.includes('one ' + unit + ' to compare'));
    assert.match(row, /Selected Highest Lowest/);
    assert.match(picked,/Dec 22 · C 18 .*All 10 20.3 5\/10 Under/);
    assert.ok(picked.includes('Without this ' + unit + ' 20.56 4/9 Under Average moves above 20.5'));
    assert.match(high,/26 .*19.67 5\/9 Under Average stays below 20.5/);
    assert.match(low,/15 .*20.89 4\/9 Under Average moves above 20.5/);
  });
}
test('whole lines remove exactly one push or decision from both denominators', () => {
  const x=sample([10,10,10,12],10,'over');
  const [, push, high] = check(x);
  assert.match(push,/1\/1 Over · 3 pushes .*1\/1 Over · 2 pushes/);
  assert.match(high,/No decisions · 3 pushes Average lands on 10/);
  const [, , tie] = check(sample([0,2,2,1],1,'over'));
  assert.match(tie,/2\/3 Over · 1 push .*2?\s*1\/2 Over · 1 push/);
});
test('negative and fractional values, repeated highs, no unescaped markup', () => {
  const x=sample([0,-2.5,1.25,1.25],0,'under');
  x.list[2].opponent='<script>text</script>';
  const [, latest, high, low] = check(x);
  assert.match(latest, /0 Points All 4 0 1\/3 Under · 1 push/);
  assert.match(high, /Dec 21 · &lt;script&gt;text.*-0.42 1\/2 Under · 1 push Average moves below 0/);
  assert.match(low, /0.83 0\/2 Under · 1 push/);
});
test('no extra tool on tiny samples, identical outcomes, scope mismatch, bad data or missing side', () => {
  for (const x of [sample([1]), sample([1,4]), sample([1,1,1]), sample([1,4,null]), sample([1,4,3],2,null)]) {
    assert.deepEqual(check(x),['']);
  }
  const x=sample([1,3,7]);
  x.r.market.period='q1';
  assert.deepEqual(check(x),['']);
  x.r.market.period='full_game';
  x.r.offer.line=99;
  assert.deepEqual(check(x),['']);
});
