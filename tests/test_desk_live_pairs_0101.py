"""Offline, synthetic full-game comparisons. No feeds, clocks or browser required."""
from pathlib import Path
import shutil
import subprocess

import pytest


def check(body):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is required")
    setup = r"""
const assert=require('node:assert/strict');
const {compare}=require('./web/v3/desk-live-pairs.js');
assert.equal(globalThis.PGDeskLivePairs.compare,compare);
// Jan 1 UTC still belongs to the previous Eastern game day.
const start=Date.UTC(2027,0,1,1), now=start+7200_000;
const series={nba:'KXNBAGAME',nfl:'KXNFLGAME',cbb:'KXNCAAMBGAME',cfb:'KXNCAAFGAME'};
const side=(label,ask)=>({label,ask,bid:ask-.02,size:18.25});
function fixture(sport='cfb'){
  function game(poly) {
    const id=poly?'10001':series[sport]+'-26DEC31FOXOWL';
    const title=poly?'Foxes vs. Owls':'Foxes at Owls';
    const seen=now-(poly?100:1002),stamp=now-(poly?2140:3100);
    const market={id:poly?'22202':id,kind:'winner',title:poly?title:'Game winner',
       seen,until:seen+(poly?25000:12000),
       sides:[side('Foxes',poly?.48:.49),side('Owls',poly?.53:.52)]};
    if(poly)market.scope='moneyline';
    return {id,source:poly?'polymarket':'kalshi',title,start,stamp,until:stamp+(poly?90000:45000),
       score:poly?'17-14':'17 : 14',period:sport==='cbb'?'H1':'Q2',clock:poly?'02:15':'2:13',markets:[market]};
  }
  return [game(true),game(false)];
}
function deny(change){
  const games=fixture(),[a,b]=games;
  change(a,b,a.markets[0],b.markets[0],games);
  assert.deepEqual(compare('cfb',games,now),[],String(change));
}
"""
    out = subprocess.run([node, "-e", setup + body], cwd=Path(__file__).resolve().parents[1],
                         encoding="utf-8", capture_output=True, timeout=12)
    assert out.returncode == 0, out.stderr


def test_each_supported_sport_reversed_teams_score_and_outcome_order():
    check("""
for(const sport of Object.keys(series)){
  const [a,b]=fixture(sport),p=a.markets[0],k=b.markets[0];
  a.title=p.title='Owls vs. Foxes';a.score='14-17';
  k.sides.reverse(); // both markets have side array order opposite to their titles
  a.markets.unshift({id:'28552',kind:'total'});
  const games=[b,a],saved=structuredClone(games);
  const result=compare(sport,games,now+.789);
  assert.equal(result.length,1);
  const pair=result[0];
  assert.deepEqual(Object.keys(pair).sort(),['a','b','sides']);
  assert.equal(pair.a.game,a);assert.equal(pair.b.game,b);
  assert.equal(pair.a.market,p);assert.equal(pair.b.market,k);
  assert.deepEqual(pair.sides.map(({label,a,b})=>[label,a.ask,b.ask]),
    [['Owls',.53,.52],['Foxes',.48,.49]]);
  assert.equal(pair.sides[0].a,p.sides[1]);
  assert.equal(pair.sides[1].b,k.sides[1]);
  assert.deepEqual(saved,games);
}
deny((a,b,p)=>{a.title=p.title='Owls vs. Foxes';}); // score still in original order
for(const sport of ['soccer','tennis','nhl','cs2','constructor','__proto__',null,['cfb']])
  assert.deepEqual(compare(sport,fixture(),now),[]);
""")


def test_aligned_halftime_without_fuzzy_college_matching():
    check("""
for(const sport of ['cfb','cbb','nba','nfl']){
  const [a,b]=fixture(sport);
  a.period=sport==='cbb'?'End H1':'End Q2';b.period='Halftime';a.clock=b.clock='';
  a.stamp=now-31572;b.stamp=now-6262;
  a.until=a.stamp+90000;b.until=b.stamp+45000;
  assert.equal(compare(sport,[a,b],now).length,1);
  a.period='HT';a.clock='00:00';
  assert.equal(compare(sport,[a,b],now).length,1);
  a.clock='01:00';assert.deepEqual(compare(sport,[a,b],now),[]);
  a.clock='';a.stamp=now-38500;a.until=a.stamp+90000;
  assert.deepEqual(compare(sport,[a,b],now),[]);
}
for(const name of ['Fox','Foxes State','Foxes University','FOX','Foxes.','Foxés','Foxes (Women)']){
  deny((a,b,p)=>{a.title=p.title=name+' vs. Owls';p.sides[0].label=name;});
}
for(const name of ['Yes','Draw','Foxes 1st half','Owls','Over','Foxes Q2','Foxes: Home','Foxes set 2']){
  deny((a,b,p,k)=>{a.title=p.title=name+' vs. Owls';b.title=name+' at Owls';p.sides[0].label=k.sides[0].label=name;});
}
""")


def test_rejects_unproven_period_or_market_identity():
    check("""
for(const change of [
  (a,b,p)=>delete p.scope,(a,b,p)=>p.scope='draw',(a,b,p)=>p.scope='first_half_moneyline',
  (a,b,p)=>p.sportsMarketType='draw',(a,b,p)=>p.title+=' : First half',(a,b,p)=>p.period='second_half',
  (a,b,p)=>p.kind='other',(a,b,p)=>p.outcome='yes',(a,b,p)=>p.set=1,(a,b,p)=>p.line=0,
  (a,b,p)=>p.id='winner',(a,b)=>a.id='extra',(a,b,p,k)=>k.id+='-FOX',
  (a,b,p,k)=>k.title='First half winner',(a,b,p,k)=>k.scope='period',
  (a,b,p,k)=>b.id=k.id='KXNCAAFHALF-26DEC31FOXOWL',
  (a,b,p,k)=>b.id=k.id='KXNBAGAME-26DEC31FOXOWL',
  (a,b,p,k)=>b.id=k.id='KXNCAAFGAME-27JAN01FOXOWL',
  (a,b,p,k)=>b.id=k.id='KXNCAAFGAME-26DEC31FOXOWL-FOX',
  (a,b,p)=>p.sides.push(side('Draw',.1)),(a,b,p)=>p.sides[0].label='Yes',
  (a,b,p)=>p.sides[1].label='Foxes',(a,b,p)=>delete p.sides[0],
  (a,b,p,k)=>k.sides[1].label='Away',(a,b)=>a.sport='nba',(a,b)=>b.start+=1,
  (a,b)=>a.score='18-14',(a,b)=>b.score='17:14 (Q2)',(a,b)=>a.period='Q1',
  (a,b)=>a.clock='02:20',(a,b)=>b.clock='',(a,b)=>a.clock='2:60',
  (a,b)=>{a.period=b.period='OT';},(a,b)=>{a.score=b.score='401:12';},
  (a,b)=>{a.clock=b.clock='15:01';},(a,b)=>{a.clock=b.clock='';}
])deny(change);
""")


def test_no_dedup_guess_closed_prices_or_stale_replay():
    check("""
for(const change of [
  (a,b,p,k,all)=>all.push(structuredClone(b)),(a,b,p,k,all)=>all.push({...a,id:'19999'}),
  (a,b,p,k,all)=>all.push({...a,id:'15555',title:'Owls vs. Ravens',markets:[]}),
  (a,b,p,k,all)=>all.push({...a,id:'15555',title:'Blue vs. Gold',markets:[{id:p.id}]}),
  (a,b,p)=>a.markets.push({...p,id:'20000'}),(a,b,p)=>a.markets.push({id:p.id,kind:'other'}),
  (a,b)=>a.stale=true,(a,b)=>b.status='final',(a,b)=>a.delayed=true,
  (a,b,p)=>p.closed=true,(a,b,p,k)=>k.sides[0].withdrawn=true,
  (a,b,p)=>p.sides[0].bid=.49,(a,b,p)=>p.sides[0].ask=NaN,
  (a,b,p)=>p.sides[0].size=0,(a,b,p)=>p.sides[1].size='500',(a,b,p)=>p.sides[0]=side('Foxes',.40),
  (a,b,p)=>p.sides[0]=side('Foxes',.90),(a,b,p)=>p.seen=now+1,
  (a,b)=>a.stamp=now+1,(a,b,p)=>p.until=now,(a,b)=>b.until=now,(a,b)=>a.until+=1,
  (a,b,p,k)=>k.until+=1,(a,b,p,k)=>{k.seen=p.seen-2001;k.until=k.seen+12000;},
  (a,b,p)=>{p.seen=now-26000;p.until=now+100;},
  (a,b)=>{a.stamp-=6500;a.until-=6500;},
  (a,b)=>{a.stamp-=18000;a.until-=18000;b.stamp-=18000;b.until-=18000;}
])deny(change);
const [a,b]=fixture(),expires=b.markets[0].until;
assert.equal(compare('cfb',[a,b],expires-1).length,1);
assert.deepEqual(compare('cfb',[a,b],expires),[]);
for(const t of [NaN,Infinity,null,0,now.toString()])assert.deepEqual(compare('cfb',[a,b],t),[]);
for(const bad of [null,{},[null],[a],[b],Array(129).fill(a)])assert.deepEqual(compare('cfb',bad,now),[]);
""")
