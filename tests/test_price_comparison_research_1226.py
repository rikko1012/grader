"""Boundary between public comparison rows and the member's price-only picker.

Run the same index and sheet code as the browser against a server-built row. The
grade overlay on the wire is independent of the view-only price displayed here.
"""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

import supplemental_quotes as sq
from tests.test_comparison_prices_1221 import T, quote, seed


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node required for member scripts")


def example(sport, book, kind, over, under):
    rec = seed(sport)[2]
    q = quote(sport, kind=kind, book=book, over=over, under=under, seen=T-200, expires=T+100)
    return {"anchor": rec, "price": sq._record(sport, rec, q, T+100)}


def test_exact_market_and_display_overlay_in_the_price_picker():
    data = {
        "now": T * 1000,
        "nhl": example("nhl", "novig", "ask", .57, None),
        "soccer": example("soccer", "novig", "ask", None, .43),
        "nba": example("nba", "novig", "ask", .51, .53),
        "au": example("nfl", "unibet_au", "decimal", 1.95, 2.05),
        "dabble": example("nba", "dabble", "raw", 1.72, None),
    }
    js = r"""
const fs=require('fs'), assert=require('assert').strict;
const data=JSON.parse(fs.readFileSync(0,'utf8'));
const M=require('./web/v3/research-metrics.js');
const src=fs.readFileSync('web/v3/research.js','utf8');
const block=src.slice(src.indexOf('   const exchangeBoards='),src.indexOf('   const host=$(\'hub-board-section\')'));
const run=new Function('R','env','M','now','sport',
  "const W={},H={},C={serverNow:()=>now},e=String,display=String,when=String,bookLogo=()=>'',finite=Number.isFinite,"+
  "key=r=>[r.sport,r.offer.platform,r.offer.offer_id].join('|'), allowed=()=>[sport],clearTimeout=()=>{}, setTimeout=()=>{};"+
  block+";return {exchange,quoteHtml,rows:[...exchangeIndex(sport,now).ladders.values()]};");
const fixture=(name,edit=()=>{},offset=0)=>{
  const {anchor,price}=JSON.parse(JSON.stringify(data[name]));
  const sport=anchor.sport;
  price.research_only=true;
  price.market.line_type='standard';
  price.scout={ga:'ga-1',side:'over',p_side:.62,grade:'B',projection:6.3,units:.5,stake_reason:'Internal recommendation'};
  const b={at:data.now,recs:new Map([['anchor',anchor]]),novigRows:[],comparisonRows:[]};
  const field=price.offer.platform==='novig'?'novigRows':'comparisonRows';
  b[field].push(price);
  edit(price,anchor,b,field);
  const env={exchanges:new Set(['kalshi','novig','polymarket']),EXTRA:[{id:'unibet_au'},{id:'dabble'}],unavailableReason:()=>false};
  const before=JSON.stringify(price);
  const result=run({boards:{[sport]:b}},env,M,data.now+offset,sport);
  assert.equal(JSON.stringify(price),before,'original grade and board must not change');
  return result;
};
for(const [name,side,other] of [['nhl','over','under'],['soccer','under','over'],['dabble','over','under']]){
  const {rows,exchange,quoteHtml}=fixture(name);
  assert.equal(rows.length,1,name);
  const x=rows[0];
  assert.ok(x.exchange_only&&x.comparison_only&&x.research_only&&!x.slip_ok);
  for(const k of ['side','p_side','p_over','p_under','grade','stake_reason','units','projection','sizing'])assert.ok(x.scout[k]==null,k);
  assert.ok(exchange.matches(x,side));
  assert.ok(!exchange.matches(x,other));
  assert.equal(exchange.quotePrice(x,other),'');
  const html=quoteHtml(x);
  assert.match(html,/View only/);
  assert.doesNotMatch(html,/Internal recommendation|data-hub="add"/);
  if(name!=='dabble')assert.match(html,/before fees.*Only (Over|Under) is priced/);
}
const au=fixture('au');
assert.equal(au.rows.length,1);
assert.equal(au.exchange.quotePrice(au.rows[0],'under'),'+105');
assert.equal(fixture('nba').rows.length,1);
assert.equal(fixture('nba',p=>{p.market.line_type='alternate';p.scout={side:null};delete p.research_only;}).rows.length,1);
for(const code of ['price_pending','source_only','entry_price','earlier_reason']){
  const z=fixture('nba',p=>Object.assign(p.scout,{units:0,no_stake:code,sizing:{priced:false}}));
  assert.equal(z.rows.length,1);
  assert.ok(z.rows[0].scout.sizing==null&&z.rows[0].scout.units==null);
}
for(const edit of [
  p=>p.offer.revision='bad',p=>p.research_only=false,p=>p.scout.ga='other',p=>p.market.line_type='promo',
  p=>p.offer.price_kind='multiplier',p=>p.offer.price_kind='ask',p=>p.slip_ok=true,
  p=>p.scout.offer_fact={},p=>p.market_chance={},p=>p.payout={},p=>p.extra={},p=>p.player.team='ZZZ',
  p=>p.market.stat_label='Wrong stat',p=>p.market.period='q1',p=>p.offer.source_period='q1',
  p=>p.player.key='other',p=>p.player.id='other',p=>p.event.id='other',p=>p.event.status='started',
  p=>p.offer.expires_at=new Date(data.now).toISOString(),p=>p.offer.seen_at=new Date(data.now+1).toISOString(),
  p=>p.offer.over.offered=false,p=>p.offer.under.offered=false,p=>p.offer.over.price=1,
  (p,a)=>a.inventory_only=true,(p,a,b,field)=>b[field].push(p)
])assert.equal(fixture('au',edit).rows.length,0,String(edit));
assert.equal(fixture('nba',p=>p.offer.under={offered:false}).rows.length,0);
assert.equal(fixture('nhl',p=>p.offer.under.ask=.44).rows.length,0);
assert.equal(fixture('nhl',p=>p.offer.expires_at=new Date(data.now+120000).toISOString(),100000).rows.length,0);
assert.equal(fixture('nba',p=>p.offer.under.ask=.45).rows.length,0);
"""
    result = subprocess.run([NODE, "-e", js], input=json.dumps(data), cwd=ROOT, text=True,
                            capture_output=True, encoding="utf8", timeout=30)
    assert result.returncode == 0, result.stderr
