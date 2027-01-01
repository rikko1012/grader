"""Exact live sides, no inferred entry prices, and a separate manual worksheet."""
import pytest

from tests.test_desk_pickem_1231 import NODE, run

pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")

SHOP = """
const D = require('./web/v3/desk-data.js');
Object.assign(cfg,{sport:'nba', maxAgeMs:1800000});
function row(i,book='sleeper',held=true){
  const deadline=now+720000;
  return {
    sport:'nba', comparison_only:held, state:{kind:'ok'},
    event:{id:'match'+i,id_kind:'canonical',status:'scheduled',start_utc:deadline,lock_utc:deadline},
    player:{key:'player'+i,id:'nba:player:espn:'+i,id_kind:'canonical',name:'Player '+i,team:'DAL',opponent:'UTA'},
    market:{stat:'points',stat_label:'Points',period:'full_game',line_type:'standard'},
    offer:{platform:book,offer_id:book+i,revision:'r1',revision_kind:'exact',source_period:'full_game',
      seen_at:now-3000,expires_at:deadline,line:25.5,price_kind:'multiplier',
      over:{offered:true,payout:1.84},under:{offered:true,payout:1.72}},
    scout:{p_over:.6,p_under:.4,p_side:.6,side:'over',units:held?0:1}
  };
}
function make(r,side='over'){
  const g=D.build({records:[r]},cfg).groups[0];
  return {g,q:g.quotes[0],side};
}
const pick=(i,b,held)=>make(row(i,b,held)), list=({g,q,side},c=cfg)=>api.listing(g,q,side,c);
const sheet=(legs,terms=['3.5'],mode='straight',c=cfg)=>api.scenario(legs,c,mode,terms);
let a=pick(1), b=pick(2), c=pick(3);
"""

SPLASH = SHOP + """
const source=()=>{
  const v=row(1,'splash');
  v.event.teams=['DAL','UTA'];v.offer.price_kind='chance';
  v.offer.over={offered:true,price:.48,payout:null};
  v.offer.under={offered:true,price:.52,payout:null};
  v.scout.projection=99;
  return v;
};
const build=(comparison_rows=[],records=[],feeds={})=>D.build({records,comparison_rows,feeds},cfg);
const app=data=>data.groups[0]?.quotes.find(x=>x.book==='splash');
"""


def test_splash_implied_data_separate_from_graded_players_odds_and_model():
    run(SPLASH + """
    const x=row(1,'prizepicks',false);x.scout.projection=26.3;
    const before=build([],[x]), raw=source(),data=build([raw],[x]);
    const g=data.groups[0], splash=app(data);
    assert.equal(g.quotes.length,2);
    assert.equal(g.main.book,'prizepicks');
    assert.equal(splash.kind,'pickem');
    assert(splash.extra&&splash.held&&splash.over&&splash.under);
    assert.equal(splash.multiplierOver,null);
    assert.equal(splash.multiplierUnder,null);
    for(const key of ['pOver','pUnder','mean','modelUntil','stakeUntil'])assert.equal(splash[key],undefined);
    const sourcePick={g,q:splash,side:'over'};
    assert.deepEqual(list(sourcePick),{until:now+720000,canStudy:false,modifier:null,implied:.48});
    assert.equal(list({...sourcePick,side:'under'}).implied,.52);
    assert.equal(sheet([sourcePick,sourcePick]),null);
    assert.equal(D.profiles(before).length,1);
    for(const match of [false,true]){
      assert.deepEqual(D.profiles(data,match),D.profiles(before,match));
      assert.deepEqual(D.profiles(build([],[raw,x]),match),D.profiles(before,match));
      const wrong=source();wrong.player.id='wrong-player';
      const bad=build([wrong],[x]);assert.equal(app(bad),undefined);
      assert.deepEqual(D.profiles(bad,match),D.profiles(before,match));
    }
    raw.offer.over.price=.51;
    assert.equal(list(sourcePick),null);
    """)


def test_splash_fails_closed_on_conflicts_expiry_or_wrong_terms():
    run(SPLASH + """
    assert.equal(app(build([source()],[],{splash:{state:'stale'}})),undefined);
    for(const change of [
      s=>s.comparison_only=false,s=>s.offer.price_kind='multiplier',s=>s.offer.expires_at=now,
      s=>s.event.id_kind='unknown',s=>s.offer.revision_kind='derived',s=>s.offer.revision='',
      s=>s.event.teams=['DAL','LAC'],s=>s.offer.source_period='first_half',s=>s.offer.expires_at=undefined,
      s=>s.offer.offer_id='unknown',s=>s.event.live=true,s=>s.offer.suspended=true,
      s=>s.offer.seen_at=now+90000,s=>s.offer.over.price=1.5
    ]){
      const x=source();change(x);
      if(x.offer.over.price===1.5){assert(!app(build([x])).over);continue;}
      assert.equal(app(build([x])),undefined,String(change));
    }
    const x=source(),y=source();
    y.offer.over.price=.49;
    for(const records of [[x,y],[y,x]])assert.equal(app(build(records)),undefined);
    y.offer.seen_at=now-2000;y.offer.closed=true;
    for(const records of [[x,y],[y,x]])assert.equal(app(build(records)),undefined);
    const z=source();z.offer.over.expires_at=now+7000;
    assert.equal(app(build([x,z])).overUntil,now+7000);
    for(const field of [{price:'0.41'},{price:1},{price:0},{payout:2},{ask:.5},{offered:false},{expires_at:now}]){
      const r=source();Object.assign(r.offer.over,field);
      const g=build([r]).groups[0],s=g.quotes[0];
      assert.equal(list({g,q:s,side:'over'}),null);
      assert.equal(list({g,q:s,side:'under'}).implied,.52);
    }
    """)


def test_only_fresh_exact_listings_on_offer_side_and_scope():
    run(SHOP + """
    assert.deepEqual(list(a),{canStudy:true,modifier:1.84,until:now+720000});
    const replay=JSON.stringify([a,b,c]);
    sheet([a,b,c]);
    assert.equal(JSON.stringify([a,b,c]),replay);
    for (const change of [
      x=>x.q.open=false, x=>x.q.ambiguousStandard=true, x=>x.q.stale=true,
      x=>x.q.until=now, x=>x.g.start=now, x=>x.g.lock=now,
      x=>x.q.row.offer.over.offered=false, x=>x.q.row.offer.over.lock_utc=now,
      x=>x.q.row.offer.over.expires_at='bad', x=>x.q.row.offer.over.status='closed',
      x=>x.q.row.offer.revision='r2', x=>x.g.player='new', x=>x.q.row.event.status='started',
      x=>x.q.row.event.expires_at=now, x=>x.q.row.event.lock_utc=now,
      x=>x.q.row.market.period='first_half', x=>x.q.row.offer.source_period='p1',
      x=>x.q.row.offer.line=22.5,x=>x.g.event='other',x=>x.q.book='prizepicks',
      x=>x.q.row.offer.offer_id='different', x=>x.q.multiplierOver=1.5,
      x=>x.q.row.offer.seen_at=now+6000, x=>x.q.row.offer.over.suspended=true,
      x=>x.g.ambiguous=true, x=>x.q.row.stale=true
    ]){
      const bad=pick(1);change(bad);
      assert.equal(list(bad),null,String(change));
      assert.equal(sheet([bad,b]),null,String(change));
    }
    assert.equal(list(a,{...cfg,sport:'cbb'}),null);
    assert.equal(list(a,{...cfg,maxAgeMs:3000}),null);
    assert.equal(list(a,{...cfg,now:now-3001}),null);
    a.q.row.offer.over.expires_at=now+5000;
    assert.equal(sheet([a,b]).until,now+5000);
    assert.equal(sheet([a,b],['3.5'],'straight',{...cfg,now:now+5000}),null);
    assert.equal(list({...a,side:'under'}).until,now+720000);
    """)


def test_payout_requires_exact_players_distinct_matches_and_supported_terms():
    run(SHOP + """
    assert.equal(list(pick(1,'dabble')).modifier,null);
    assert.equal(list(pick(1,'draftkings_pick6')).canStudy,false);
    for(const book of ['draftkings_pick6','parlayplay','betr','fliff_pickem']){
      assert.equal(sheet([pick(1,book),pick(2,book)]),null);
    }
    for(const kind of ['pooled','chance','ask']){
      const r=row(3);r.offer.price_kind=kind;
      assert.equal(list(make(r)).canStudy,false);
    }
    for(const change of [
      r=>r.player.id_kind='placeholder',r=>r.event.id_kind='provider',
      r=>r.offer.revision_kind='unknown',r=>r.offer.revision=null,
      r=>r.market.multi_player=true,r=>r.player.name='Player A + Player B',
      r=>r.player.id='unknown',r=>r.event.id='unknown'
    ]){
      const r=row(3);change(r);
      assert.equal(list(make(r)).canStudy,false);
      assert.equal(sheet([a,make(r)]),null);
    }
    for(const change of [r=>r.player.id=a.g.pid,r=>r.player.key=a.g.player,r=>r.event.id=a.g.event]){
      const r=row(3);change(r);assert.equal(sheet([a,make(r)]),null);
    }
    assert.equal(sheet([a,pick(2,'prizepicks')]),null);
    assert.equal(sheet([a]),null);
    assert.equal(sheet(Array.from({length:9},(_,i)=>pick(i+1))),null);
    assert(sheet(Array.from({length:8},(_,i)=>pick(i+1))));
    """)


def test_threshold_uses_user_schedule_only_no_stakes_or_borrowed_probabilities():
    run(SHOP + """
    const check=sheet([a,b]);
    close(check.threshold,1/Math.sqrt(3.5));
    assert.equal(check.outcomes,null);
    assert.deepEqual(Object.keys(check).sort(),['conditional','outcomes','threshold','tiers','until']);
    for (const v of [null,1,3,'1','.8','1e8','NaN','100.1','-1','','.','9.2x','<script>']){
      assert.equal(sheet([a,b],[v]),null,String(v));
    }
    assert.equal(sheet([a,b],[]),null);
    assert.equal(sheet([a,b],['3','0']),null);
    assert.equal(sheet([a,b],['3'],'other'),null);
    for(const tiers of [['3','1','0'],['3','1','0',''],['3','0','0','0'],['3','1','2','0'],['3','1','0.5','0.5']]){
      assert.equal(sheet([a,b,c],tiers,'flex'),null);
    }
    const flexproof=sheet([a,b,c],['3','1','.25','0'],'flex');
    const t=flexproof.threshold;
    close(3*t**3+3*t*t*(1-t)+.25*3*t*(1-t)**2,1);
    const x=pick(4,'prizepicks',false),y=pick(5,'prizepicks',false);
    const all=sheet([x,y]);
    close(all.outcomes[0],.36);close(all.outcomes[1],.48);close(all.outcomes[2],.16);
    x.q.modelUntil=now+11;
    assert.equal(sheet([x,y]).until,now+11);
    assert.equal(sheet([x,y],['3.5'],'straight',{...cfg,now:now+11}).outcomes,null);
    x.q.extra=true;
    assert.equal(sheet([x,y]).outcomes,null);
    """)
