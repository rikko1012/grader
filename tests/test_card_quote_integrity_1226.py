"""Verify the actual desktop and mobile price summaries with tiny local offers."""
from pathlib import Path
import shutil
import subprocess

import pytest


PROBE = r"""
const fs=require('node:fs'), assert=require('node:assert/strict');
const src=fs.readFileSync('web/upgrade-hub.js','utf8').replace(/\r\n/g,'\n');
function fn(n){const i=src.indexOf('  function '+n+'(');assert(i>0,n);return src.slice(i,src.indexOf('\n  }\n',i)+5);}
function arrow(n){const i=src.indexOf('  const '+n);assert(i>0,n);return src.slice(i).match(/^[\s\S]*?;\n(?=  [^\s}])/)[0];}
const ageCut=null, BOOK_SHORT={}, PICKEM=['underdog','prizepicks'], H={par:{odds:'american'},research:{}};
const C={lineLabel:()=>'Standard',priceText:()=>{throw Error('raw app odds');},siblings:r=>r.peers||[r]}, age=()=>'',emOf=x=>x.length*.5,esc=String,num=Number.isFinite,isExchange=()=>false;
const R={boards:{nba:{},cs2:{}}},expiredOffer=r=>r.held==='Price expired';
const compareCell=()=>'<button class="h-compare"><b>1 app</b></button>',bestOf=r=>r.best||null,nfSide=r=>r.scout.side,sideWord=s=>s==='over'?'Over':'Under';
const placeCount=n=>n+' books',listedPrices=()=>[];
const [phone,desktop,summary]=eval([arrow('contractLife'),arrow('retiredContract'),fn('visibleSiblings'),arrow('fmtDec'),arrow('priceRow'),arrow('cardPrice'),arrow('unavailableReason'),fn('quoteSide'),fn('appPriceTerm'),fn('priceSummary'),fn('cardBooks'),fn('bookPriceSummary'),'[cardBooks,bookPriceSummary,priceSummary]'].join('\n'));
const row=(id='fanduel',side='over')=>({sport:'nba',state:{kind:'ok'},market:{line_type:'standard'},scout:{side},offer:{platform:id,platform_label:id,line:2.5,over:{offered:true,price:1.85},under:{offered:true,price:2.3}}});
const text=(r,fn=phone)=>fn(r).replace(/<[^>]*>/g,' ').replace(/\s+/g,' ').trim();
"""


def run_renderer(checks):
    if not shutil.which("node"):
        pytest.skip("Node is required for browser component checks")
    p = subprocess.run(["node", "-e", PROBE + checks], cwd=Path(__file__).resolve().parents[1],
                       capture_output=True, encoding="utf8", timeout=15)
    assert p.returncode == 0, p.stderr


def test_a_paused_price_cannot_reappear_through_the_mobile_or_desktop_fallback():
    run_renderer(r"""
function noPrice(r){
  assert(!/pc-quote-pair|<em>|pc-mark/.test(phone(r)),phone(r));
  assert.equal(desktop(r),'');
}
const active=row();
assert.equal(text(active),'fanduel O -118 U +130');
assert.equal(text(active,desktop),'Over -118 Under +130');
for (const flag of [{closed:true},{locked:true},{suspended:true},{status:'Suspended'},{status:'CLOSED'}]){
  const whole=row();Object.assign(whole.offer,flag);noPrice(whole);
  const one=row();Object.assign(one.offer.over,flag);
  assert.equal(text(one),'fanduel U +130');
  assert.equal(text(one,desktop),'Under +130');
  one.offer.under.offered=false;
  noPrice(one);
}
const held=row();held.held='Price expired';noPrice(held);
const hidden=row('fanduel',null);
hidden.offer.over.offered=false;
hidden.offer.under.suspended=true;
hidden.best={bk:[['fanduel',2.5,'fanduel','1.85','2.30']]};
noPrice(hidden);
const stale=row();stale.offer.over.offered=false;stale.offer.under.offered=false;
stale.best={bk:[['fanduel',2.5,'fanduel','1.85','2.30'],['other',3.5,'other','2.40','1.70']],over:{book:'fanduel',line:2.5}};
assert(!/pc-mark|118/.test(phone(stale)),phone(stale));
const base=row('prizepicks');base.offer.over.price=null;
const sibling=row('bovada');base.peers=[sibling];
assert(text(base).includes('bovada'));
sibling.offer.over.locked=true;
assert(!text(base).includes('bovada'));
""")


def test_app_prices_keep_their_units_on_both_sides_and_in_the_compare_label():
    run_renderer(r"""
const examples=[
  ['dabble',{price_comparable:false,price_label:'Dabble price'},1.85,2.30,'1.85','2.30','Dabble price 1.85'],
  ['epick',{price_comparable:false,price_label:'ProphetX price'},1.84,2.10,'1.84','2.10','ProphetX price 1.84'],
  ['splash',{price_chance:true,price_comparable:false},.516,.484,'51.6%','48.4%','implied 51.6%'],
  ['sleeper',{},1.72,2.14,'1.72x','2.14x','1.72x']
];
for(const [book,flags,a,b,over,under,full] of examples){
  const r=row(book);
  r.extra={kind:'pickem',...flags};
  if(book==='sleeper'){r.offer.over.payout=a;r.offer.under.payout=b;}
  else{r.offer.over.price=a;r.offer.under.price=b;}
  assert.equal(text(r),book+' O '+over+' U '+under);
  assert(text(r,desktop).includes(full));
  assert(summary(r).includes(full));
  r.offer.under.suspended=true;
  assert.equal(text(r),book+' O '+over);
  assert(!summary(r).includes('U '));
  r.offer.over.payout=null;r.offer.over.price=null;
  r.best={bk:[[book,2.5,book,'1.91','1.94']]};
  assert.equal(text(r),book);
}
const cs=row('underdog');cs.sport='cs2';
assert.equal(summary(cs),'Standard line');
""")


def test_first_page_source_hold_and_absent_board_suppress_all_summary_prices():
    run_renderer(r"""
const r=row('underdog');r.sport='cs2';
C.cs2Pays=()=> 'Pays 0.91x';
R.boards.cs2={feeds:{underdog:{state:'ok'}}};
function visible(expected){
  assert.equal(summary(r),expected?'Pays 0.91x':'Standard line');
  assert.equal(phone(r).includes('Pays 0.91x'),expected);
  assert.equal(desktop(r).includes('Pays 0.91x'),expected);
}
visible(true);
R.boards.cs2.first={feeds:{underdog:{state:'offline'}}};
visible(false);
delete R.boards.cs2;
visible(false);
delete R.boards.nba;
assert.equal(text(row()),'fanduel');
assert.equal(text(row(),desktop),'');
""")


def test_older_best_line_cannot_overrule_the_same_listing_or_read_out_a_raw_cs2_price():
    run_renderer(r"""
const key=x=>x.offer.platform, myBooks=xs=>xs, otherAppLists=()=>false, different=()=>false;
C.priceText=(r,sd)=>r.offer[sd].price;
const compare=eval(['(function(){const priceSummary=summary;',arrow('unavailableReason'),"const PICKEM=['prizepicks','underdog'];",arrow('askCents').split('\n')[0],arrow('bestText').split('\n')[0],arrow('bestSay').split('\n')[0],
                    fn('quoteSide'),arrow('priceRow'),fn('compareCell'),'return compareCell;})()'].join('\n'));
const r=row();r.player={name:'Player'};
const book={book:'fanduel',label:'FanDuel',short:'FD',line:2.5};
r.best={n:1,over:{...book,price:'1.85'},under:{...book,price:'2.30'},bk:[['FD',2.5,'fanduel','1.85','2.30']]};
assert(compare(r).includes('Best Over: FanDuel 2.5'));
r.offer.over.offered=false;
assert(!compare(r).includes('Best Over')&&compare(r).includes('Best Under'));
r.offer.over.offered=true;r.offer.over.price=1.92;
assert(!compare(r).includes('1.85'));
r.offer.over.price=null;r.offer.under.offered=false;
assert(!phone(r).includes('<em>'));
r.best.bk.push(['other',3.5,'other','2.30','2.3']);
assert(!phone(r).includes('pc-mark'));
r.best.over.line=1.5;
assert(compare(r).includes('Best Over: FanDuel 1.5'));
r.best.over={...book,book:'bovada',label:'Bovada',price:'1.85'};
assert(compare(r).includes('Best Over: Bovada 2.5'));
r.sport='cs2';r.offer.platform='underdog';
r.best.over={...book,book:'underdog',label:'Underdog',price:'1.85'};
const mobileLabel=compare(r);
assert(!mobileLabel.includes('1.85')&&mobileLabel.includes('Best Over: Underdog 2.5'));
""")
