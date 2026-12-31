"""Exact-price comparisons against an offline, synthetic sportsbook market."""
import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from gradecore import devig
from workspace_price_slips import split_stakes


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")
SETUP = """
const assert = require('node:assert/strict'), fs = require('node:fs');
const calc = require('./web/v3/market-calc.js');
const now = 1800000000123, arbMs = 300000, fairMs = 600000;
const cfg = {now, arbMs, fairMs, maxVig: 0.08, books: {}};
function quote(book, over, under, extras = {}) {
  cfg.books[book] = {family: book, known: true, arb: true, pickem: true, rule: 'void+OT', refund: true};
  return {book, over, under, label:book, kind:'book', seen:now-500, until:now+800000, ...extras};
}
const a = quote('a', 2.32, 1.64), b = quote('b', 1.71, 2.18);
const g = {sport:'nfl', line:3.5, quotes:[a,b]};
const close = (a,b) => assert(Math.abs(a-b)<1e-10, a+' vs '+b);
"""


def check(js, payload=None):
    proc = subprocess.run([NODE, "-e", SETUP + js], cwd=ROOT, input=json.dumps(payload),
                          text=True, encoding="utf8", capture_output=True, timeout=20)
    assert proc.returncode == 0, proc.stderr


def test_split_matches_server_for_random_clocked_pairs():
    rng = random.Random(193)
    cases = []
    for _ in range(160):
        total = rng.randint(2, 250000)
        over, under = (rng.randrange(19400, 32500) / 10000 for _ in range(2))
        pair = split_stakes(total / 100, over, under)
        prices = [*[int(x * 100) for x in pair[0]], int(pair[1] * 100) - total] if pair else None
        cases.append([total, over, under, prices])
    check("""
for (const [total, over, under, expected] of JSON.parse(fs.readFileSync(0))) {
  const quotes = [quote('first', over, 1/(1.04-1/over)), quote('second', 1/(1.04-1/under), under)];
  const result = calc.pairs({...g,quotes},cfg,{total});
  if (!expected) { assert(!result.some(q => q.over.book==='first')); continue; }
  assert.equal(result.length,1);
  const [x] = result;
  assert.deepEqual([x.overCents,x.underCents,x.profitCents],expected);
  close(x.roi,x.profitCents/total);
  assert.equal(x.until,now-500+arbMs);
}
""", cases)


def test_capped_pairs_respect_exact_increments_and_use_spent_budget_for_roi():
    check("""
const [result] = calc.pairs(g,cfg,{total:12095,caps:{a:2100},step:100});
assert.equal(result.overCents,2100);
assert.equal(result.underCents%100,0);
const used = result.overCents+result.underCents;
assert(used<12095);
assert.equal(result.profitCents,Math.floor(Math.min(2320*2100,2180*result.underCents)/1000)-used);
close(result.roi,result.profitCents/used);
for(const caps of [null,[],{a:0},{a:'2100'},{b:100.4},{b:NaN},{a:Infinity}]) {
  assert.deepEqual(calc.pairs(g,cfg,{caps}),[]);
}
for (const opts of [{total:2},{total:1e20},{total:null},{step:2},{step:NaN},{step:0}]) {
  assert.deepEqual(calc.pairs(g,cfg,opts),[]);
}
const near = [quote('a',2.0009,1.9),quote('b',1.9,2.0009)];
assert.deepEqual(calc.pairs({...g,quotes:near},cfg),[]); // no positive cent after truncation
cfg.books.a.arb=false;
assert.deepEqual(calc.pairs(g,cfg),[]);
""")


def test_void_refunds_families_withdrawals_clock_and_settlement_exclusions():
    check("""
function reject(group,config=cfg) {
  assert.deepEqual(calc.pairs(group,config),[]);
  assert.equal(calc.consensus(group,config),null);
  for(const basis of ['next','fair','pinnacle']) assert.deepEqual(calc.outliers(group,config,{basis}),[]);
}
for (const patch of [{kind:'exchange'},{kind:'reference'},{kind:'pickem'},{kind:''},
  {over:null},{under:1},{over:1e9},{under:''},{over:NaN},{under:Infinity},
  {sport:'nba'},{line:3},{closed:true},{suspended:true},{locked:true},{withdrawn:true},{stale:true},
  {open:false},{open:0},{open:null},{open:'false'},
  {seen:now+1},{seen:now-fairMs},{seen:0},{seen:'1'},{until:now},{until:Infinity},{until:null}]) {
  reject({...g,quotes:[{...a,...patch},b]});
}
for (const patch of [{family:'b'},{family:'unlisted'},{family:''},{known:false},
  {rule:'different'},{rule:''},{rule:'unknown'},{rule:null}]) {
  reject(g,{...cfg,books:{...cfg.books,a:{...cfg.books.a,...patch}}});
}
for (const now of [NaN,null,0,'1234',Infinity]) reject(g,{...cfg,now});
reject(g,{...cfg,books:{a:cfg.books.a}});
reject({...g,quotes:[a,b,{...a,closed:true}]});
assert.equal(calc.pairs({...g,quotes:[{...a,open:true},{...b,open:1}]},cfg).length,1);
reject({...g,quotes:[a,{...b,book:'constructor'}]});
for (const line of [undefined,'3.5',true,null,3.25]) reject({...g,line});
const whole = {...g,line:3};
assert(calc.pairs(whole,cfg)[0].conditional);
assert(calc.consensus(whole,cfg).conditional);
assert(calc.outliers(whole,cfg)[0].conditional);
cfg.books.a.refund=false;
reject(whole);
assert.equal(calc.pairs(g,cfg).length,1);
const expired = {...cfg,now:now-500+arbMs};
assert.deepEqual(calc.pairs(g,expired),[]);
assert(calc.consensus(g,expired));
reject(g,{...cfg,now:now-500+fairMs});
""")


@pytest.mark.parametrize("method", [*devig.METHODS, "worst"])
def test_fair_consensus_matches_gradecore_equal_family_weighting(method):
    odds = [[2.32, 1.64], [1.71, 2.18], [2.01, 1.88]]
    if method == "worst":
        de = [[devig.worst_case(x, i)[0] for i in (0, 1)] for x in odds]
    else:
        de = [devig.METHODS[method](x) for x in odds]
    expected = [(de[0][i] + (de[1][i] + de[2][i]) / 2) / 2 for i in (0, 1)]
    check("""
const {method,expected} = JSON.parse(fs.readFileSync(0));
const peer = quote('b_twin',2.01,1.88,{until:now+199});
cfg.books.b_twin.family='b';
g.quotes.push(peer);
const ref=calc.consensus(g,cfg,{method});
assert.equal(ref.n,2);
assert.equal(ref.sources.length,3);
assert.equal(ref.until,now+199);
close(ref.over,expected[0]);
close(ref.under,expected[1]);
if(method==='worst') assert(ref.over+ref.under<1);
else close(ref.over+ref.under,1);
assert.equal(calc.consensus(g,cfg,{method,target:'b'}),null);
cfg.books.a.pickem=false;
assert.equal(calc.consensus(g,cfg,{method}),null);
const other = quote('other',1.92,1.92,{until:now+100});
g.quotes.push(other);
const prior = calc.consensus(g,cfg,{method,target:'b'});
assert.deepEqual(prior.sources,[a,other]);
assert.equal(prior.until,now+100);
assert.equal(calc.consensus(g,cfg,{method,target:'missing'}),null);
""", {"method": method, "expected": expected})


def test_price_gap_fair_and_sharp_are_separate_and_expire_at_earliest_input():
    check("""
const p = quote('pinnacle',1.96,1.96,{until:now+45});
g.quotes.push(p);
const all = calc.outliers(g,cfg,{basis:'next'});
assert.equal(all.length,2);
const [first] = all;
assert.equal(first.quote,a);
assert.deepEqual(first.sources,[p]);
assert.equal(first.side,'over');
assert.equal(first.until,now+45);
close(first.reference,1/1.96);
close(first.edge,1/1.96-1/2.32);
close(first.roi,2.32/1.96-1);
const sharp = calc.outliers(g,cfg,{basis:'pinnacle'});
assert.equal(sharp.length,2);
assert.deepEqual(sharp[0].sources,[p]);
close(sharp[0].reference,0.5);
assert.equal(sharp[0].until,now+45);
const fair = calc.outliers(g,cfg,{basis:'fair'});
const row = fair.find(r=>r.quote===a);
assert.equal(row.n,2);
assert.deepEqual(row.sources,[b,p]);
close(row.reference,(.5+2.18/(2.18+1.71))/2);
close(row.roi,row.reference*a.over-1);
assert.equal(row.until,now+45);
assert.deepEqual(calc.outliers(g,cfg,{basis:'other'}),[]);
const late={...cfg,now:now+45};
assert.deepEqual(calc.outliers(g,late,{basis:'pinnacle'}),[]);
assert.deepEqual(calc.outliers(g,late,{basis:'fair'}),[]);
assert(calc.outliers(g,late,{basis:'next'}).every(x=>!x.sources.includes(p)));
p.over=1.25; p.under=1.25;
assert.deepEqual(calc.outliers(g,cfg,{basis:'pinnacle'}),[]);
assert.equal(calc.consensus(g,cfg,{target:'a'}),null);
assert.equal(calc.consensus(g,cfg,{method:'unknown'}),null);
""")


def test_browser_late_pricing_load_fails_closed_and_never_changes_group():
    check("""
const vm = require('node:vm'), win={};
const ctx = vm.createContext({window:win});
vm.runInContext(fs.readFileSync('web/v3/market-calc.js','utf8'),ctx);
const browser=win.PGMarketCalc;
assert.equal(browser.pairs(g,cfg).length,0);
assert.equal(browser.consensus(g,cfg),null);
win.ScoutPricing=require('./web/v3/pricing.js');
for (const obj of [a,b,g,g.quotes,cfg.books.a,cfg.books.b,cfg.books,cfg]) Object.freeze(obj);
for (const action of ['pairs','consensus','outliers']) {
  assert.equal(JSON.stringify(browser[action](g,cfg)),JSON.stringify(calc[action](g,cfg)));
}
""")


def test_manual_input_modes_limits_and_decimal_thresholds():
    check("""
    assert.equal(calc.manual('+110','us'),2.1);
    close(calc.manual('−115','us'),1+100/115);
    assert.equal(calc.manual('1.904','decimal'),1.904);
    for (const x of ['1.0051','1','1.','-1','1e2','1,000','Infinity','NaN',''])assert.equal(calc.manual(x,'decimal'),null);
    for (const x of ['1.005','99','-90','-0','+','1e4', '5000000'])assert.equal(calc.manual(x,'us'),null);
    const slow = { ...g, quotes:[quote('z',2,1.76),quote('y',1.75,1.94)]};
    assert.equal(calc.pairs(slow,cfg).length,0);
    const target = calc.targets(slow,cfg);
    assert.equal(target.target,2.001);
    assert.equal(target.over.book,'z');
    assert.equal(target.under.book,'y');
    assert.ok(target.excess>0);
    assert.equal(calc.targets(slow,{...cfg,now:now+arbMs}),null);
    cfg.books.z.family='y';assert.equal(calc.targets(slow,cfg),null);
    cfg.books.z.family='z';cfg.books.z.arb=false;assert.equal(calc.targets(slow,cfg),null);
    cfg.books.z.arb=true;cfg.books.z.rule='other';assert.equal(calc.targets(slow,cfg),null);
    """)


def test_confirmation_is_a_second_check_and_resets_after_discontinuity():
    check("""
    const h=calc.observations();
    const pair=calc.pairs(g,cfg)[0];
    const record=(at,x=pair)=>{const row={r:x,g:{...g,id:'g'}};h.update([row],now+at);return row.observed;};
    assert.equal(record(0),0);
    assert.equal(record(0),0);
    assert.equal(record(15000),15000);
    assert.equal(record(60000),60000);
    const other={...pair,under:{...pair.under,under:2.2}};
    assert.equal(record(61000,other),0);
    assert.equal(record(62000),0);
    assert.equal(record(154000),0);
    h.update([],now+155000);assert.equal(record(160000),0);
    assert.equal(record(190000,{...pair,until:now+191000}),30000);
    assert.equal(record(191000),0);
    h.clear();assert.equal(record(192000),0);
    assert.equal(record(180000),0);
    """)


def test_expired_arb_window_is_only_an_age_labelled_price_watch():
    check("""
cfg.maxAgeMs = 1800000;
assert.equal(calc.watchPair(g,cfg), null);
b.seen=now-arbMs;
assert.deepEqual(calc.pairs(g,cfg,{total:10000}), []);
assert.equal(calc.targets(g,cfg),null);
const pair = calc.watchPair(g,cfg);
assert.deepEqual(Object.keys(pair).sort(),['left','right','seen','until']);
assert.equal(pair.seen, b.seen);
assert.equal(pair.until, Math.min(a.until,b.until));
for (const patch of [{until:now},{seen:now-1800000},{stale:true},{withdrawn:true},{unconfirmed:true},
                      {locked:true},{kind:'pickem'},{kind:'exchange'},{under:null}]) {
  assert.equal(calc.watchPair({...g,quotes:[a,{...b,...patch}]},cfg),null);
}
assert.equal(calc.watchPair(g,{...cfg,receipts:{pending:true}}),null);
for (const patch of [{family:'a'},{rule:'other'},{arb:false},{compareOnly:true}]) {
  assert.equal(calc.watchPair(g,{...cfg,books:{...cfg.books,b:{...cfg.books.b,...patch}}}),null);
}
""")
