"""Conditional pick'em economics against the server's current in-app payout tables."""
import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from gradecore import payouts, slip

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")
TABLES = [r for r in payouts.entry_types() if payouts.in_app(r["book"], r["entry"], r["n"])]
PLANS = [{"book": r["book"], "type": r["entry"], "n": r["n"], "be": r["break_even"],
          "tiers": {str(r["n"] - k): v for k, v in r["tiers"].items()}} for r in TABLES]
SETUP = """
const fs = require('node:fs'), assert = require('node:assert/strict');
const {plans, cases} = JSON.parse(fs.readFileSync(0, 'utf8'));
const api = require('./web/v3/desk-pickem.js');
const {evaluate, ticket} = api;
const now = 1800000000123, until = now + 12345, cfg = {now, plans};
const plan = (book, type, n) => plans.find(p => p.book===book && p.type===type && p.n===n);
const pp = plan('prizepicks','power',2), ud = plan('underdog','standard',2), flex = plan('prizepicks','flex',4);
function quote(p = pp, extras = {}) {
  const mod = p.book === 'underdog' ? 1 : null;
  return {book:p.book, kind:'pickem', variant:'standard', over:true, under:true,
    pOver:0.56, pUnder:0.44, push:null, multiplierOver:mod, multiplierUnder:mod, until, held:false, ...extras};
}
const q = quote(), f = {over:0.65, under:0.35, until:now+4000};
const leg = (id, q=quote(), side='over', source='model') => ({q, side, source, f, event:'game'+id, player:'nba/'+id});
const close = (a, b) => assert(Number.isFinite(a) && Math.abs(a-b)<1e-10, a+' vs '+b);
const held = item => {assert(item?.why); assert.equal(item.roi,null); assert.equal(item.edge,null); assert.equal(item.be,null);};
const blocked = item => {assert(item?.why); for(const k of ['roi','probabilities','allWin','expectedReturn']) assert.equal(item[k],null);};
"""


def run(js, cases=None):
    p = subprocess.run([NODE, "-e", SETUP + js], cwd=ROOT, input=json.dumps({"plans": PLANS, "cases": cases}),
                       text=True, encoding="utf8", capture_output=True, timeout=15)
    assert p.returncode == 0, p.stderr


def test_browser_and_commonjs_match():
    run("""
const ctx = {window:{}};
require('node:vm').runInNewContext(fs.readFileSync('./web/v3/desk-pickem.js','utf8'), ctx);
const web = ctx.window.PGEntry;
for (const [fn,args] of [['evaluate',[q,'over',pp,'model',cfg,f]],['ticket',[[leg(1),leg(2)],pp,cfg]]]) {
  assert.deepEqual(JSON.parse(JSON.stringify(web[fn](...args))),api[fn](...args));
}
""")


def test_every_verified_tier_break_even_and_equal_chance_roi():
    cases = [[i, p, payouts.tier_return(r["tiers"], r["n"], p) - 1]
             for i, r in enumerate(TABLES) for p in (0, 0.39, 0.5, 0.56, 0.61, 1, r["break_even"])]
    run("""
for (const [i,p,roi] of cases) {
  const plan = plans[i];
  const row = evaluate(quote(plan,{pOver:p,pUnder:1-p,push:0.21}), 'over', {...plan}, 'model',cfg, f);
  assert.equal(row.why,''); assert.equal(row.conditional,true); assert.equal(row.until,until);
  close(row.be,plan.be); close(row.chance,p); close(row.edge,p-plan.be); close(row.roi,roi);
  assert(!Object.hasOwn(row,'units')); assert(!Object.hasOwn(row,'stake'));
}
const a=evaluate(q,'over',pp,'model',cfg), b=evaluate(quote(ud),'over',ud,'model',cfg);
close(a.roi,-0.0592); close(b.roi,0.0976);
assert(a.edge<0 && b.edge>0);
""", cases)


def test_different_leg_probabilities_match_gradecore_all_sizes_and_flex_partials():
    rng = random.Random(6842)
    cases = []
    for i, r in enumerate(TABLES):
        for _ in range(8):
            chances = [rng.random() for _ in range(r["n"])]
            result = slip.slip_ev(chances, r["tiers"])
            cases.append([i, chances, result["ev"], result["p_all_hit"], result["hit_dist"][::-1]])
    run("""
for (const [idx,chances,roi,all,dist] of cases) {
  const p=plans[idx];
  const legs=chances.map((c,i)=>leg(i,quote(p,{pOver:i%2?1-c:c,pUnder:i%2?c:1-c,
    push:0.08,until:until-i}),i%2?'under':'over'));
  const row=ticket(legs,p,cfg);
  assert.equal(row.why,''); assert.equal(row.conditional,true); assert.equal(row.until,until-p.n+1);
  close(row.allWin,all); close(row.expectedReturn,roi+1); close(row.roi,roi);
  assert.equal(row.probabilities.length,p.n+1);
  dist.forEach((m,i)=>close(row.probabilities[i],m));
  close(row.probabilities.reduce((a,b)=>a+b),1);
}
const almost = [0, 1, 1, 1].map((p,i)=>leg(i,quote(flex,{pOver:p,pUnder:1-p})));
close(ticket(almost,flex,cfg).roi,0.5);
""", cases)


def test_exact_clocks_withdrawal_and_one_sided_quotes():
    run("""
for(const change of [{closed:true},{suspended:true},{locked:true},{open:false},{over:false},{over:1},
  {withdrawn:true},{available:false},{stale:true},
  {until:now},{until:now-1},{until:Infinity},{until:String(until)},{seen:now+1},{kind:'book'},{book:''},
  {push:-0.1},{push:1},{push:NaN},{push:'0.2'}]) {
  const bad = {...q,...change};
  assert.equal(evaluate(bad,'over',pp,'model',cfg,f,3),null);
  assert.equal(ticket([leg(1),leg(2,bad)],pp,cfg,3),null);
}
for(const n of [0,-1,Infinity,String(now),null,undefined])
  assert.equal(evaluate(q,'over',pp,'model',{...cfg,now:n},f),null);
for(const n of [0,now-1,now,Infinity,undefined]) {
  assert.equal(evaluate(q,'over',pp,'market',cfg,{...f,until:n}),null);
  assert.equal(evaluate(q,'over',pp,'model',cfg,{...f,until:n}).until,until);
  for(const field of ['modelUntil','stakeUntil']) {
    const bad={...q,[field]:n};
    assert.equal(evaluate(bad,'over',pp,'market',cfg,f),null);
    assert.equal(ticket([leg(1),leg(2,bad)],pp,cfg,4),null);
  }
}
const soon={...q,modelUntil:now+200,stakeUntil:now+90};
assert.equal(evaluate(soon,'over',pp,'market',cfg,f).until,now+90);
assert.equal(ticket([leg(1),leg(2,soon)],pp,cfg).until,now+90);
const timed={...cfg,maxAgeMs:850};
assert.equal(evaluate({...q,seen:now-850},'over',pp,'model',timed),null);
assert.equal(evaluate({...q,seen:now-849},'over',pp,'model',timed).until,now+1);
assert.equal(evaluate(q,'up',pp,'model',cfg),null);
assert.equal(evaluate(q,'over',pp,'blend',cfg),null);
assert.equal(evaluate({...q,under:false},'under',pp,'market',cfg,f,3),null);
held(evaluate({...q,under:false},'over',pp,'market',cfg,f));
""")


def test_promo_and_underdog_modifiers_need_actual_flat_gross():
    run("""
for(const change of [{variant:'goblin'}, {variant:'demon'}, {variant:'alternate'}, {promo:true},
  {under:false}, {multiplierOver:0.8}, {multiplierOver:1.1}]) {
  const row = {...q,...change};
  held(evaluate(row,'over',pp,'model',cfg));
  const priced=evaluate(row,'over',pp,'model',cfg,f,4);
  close(priced.be,0.5); close(priced.roi,4*0.56*0.56-1);
  const slip=ticket([leg(1,row),leg(2,q,'under')],pp,cfg,4);
  close(slip.expectedReturn,4*0.56*0.44);
}
for(const m of [null,undefined,0,true,'1',1.01,0.9,NaN,Infinity]) {
  const row=quote(ud,{multiplierUnder:m});
  held(evaluate(row,'under',ud,'market',cfg,f));
  close(evaluate(row,'over',ud,'model',cfg).roi,0.0976);
}
for(const bad of [false,0,1,-5,'3',Infinity,NaN,{}]) {
  held(evaluate(q,'over',pp,'model',cfg,f,bad));
  blocked(ticket([leg(1),leg(2)],pp,cfg,bad));
}
held(evaluate(q,'over',flex,'model',cfg,f,5));
held(evaluate({...q,variant:'goblin'},'over',flex,'model',cfg,f));
blocked(ticket([leg(1),leg(2),leg(3),leg(4)],flex,cfg,5));
""")


def test_market_lower_bounds_and_conditional_models_stay_separate():
    run("""
const floor={...f,over:0.61,under:0.32,n:2}; // Worst-case bounds can sum to below one
const row=evaluate({...q,push:0.5},'under',pp,'market',cfg,floor);
close(row.chance,0.32); close(row.roi,3*0.32*0.32-1); assert.equal(row.until,f.until);
const leg2={...leg(2,q,'under','market'),f:floor};
const combo=ticket([leg(1,q,'over','market'),leg2],pp,cfg);
close(combo.expectedReturn,3*0.65*0.32); assert.equal(combo.until,f.until);
for(const bad of [null,undefined,{...f,n:1},{...f,n:'2'},{...f,over:null},{...f,under:0.9}])
  held(evaluate(q,'over',pp,'market',cfg,bad));
for(const bad of [{pOver:0.6},{pOver:null},{pUnder:null},{pOver:'0.56'},{pOver:NaN},
  {pOver:0.4,pUnder:0.4},{pUnder:true},{pOver:1.5},{pOver:-1}]) {
  held(evaluate({...q,...bad},'over',pp,'model',cfg,f));
  close(evaluate({...q,...bad},'over',pp,'market',cfg,f).chance,0.65);
}
""")


def test_never_reprice_unknown_book_stale_selection_or_held_pick():
    run("""
for(const bad of [true,undefined,null,0,'false']) {
  const row={...q,held:bad};
  for(const source of ['market','model']) {
    held(evaluate(row,'over',pp,source,cfg,f,4));
    blocked(ticket([leg(1),leg(2,row,'over',source)],pp,cfg,4));
  }
}
for(const p of [null,{},ud,{...pp,verified:false},{...pp,tiers:{0:4}},{...pp,n:9},{...pp,be:0.5}])
  held(evaluate(q,'over',p,'model',cfg,f,2));
for(const config of [{now},{now,plans:[]},{now,plans:[pp,pp]},{now,plans:[{...pp,verified:false}]}])
  held(evaluate(q,'over',pp,'model',config,f,4));
for(const p of [{...pp,book:'unknown-app'},{...pp,type:'unlisted'},{...pp,n:2.5},{...pp,tiers:{2:3}},
  {...pp,be:0.7},{...pp,tiers:{0:1}},{...pp,tiers:{0:'3'}},{...pp,tiers:{0:3,1:1}},
  {...flex,tiers:{0:6,1:-1}},{...flex,tiers:{0:6,2:1.5}},{...flex,tiers:{0:6,1:7}}])
  held(evaluate(quote(p),'over',p,'model',{now,plans:[p]},f,3));
""")


def test_ticket_conflicts_and_missing_identity_fail_closed():
    run("""
for(const patch of [{event:' game1 '},{event:'GAME1'},{event:''},{event:null},{event:'unknown'},
  {player:'NBA/1'},{player:''},{player:0},{player:'N/A'},{q:quote(ud)}]) {
  blocked(ticket([leg(1),{...leg(2),...patch}],pp,cfg,3));
}
for(const legs of [null, [], [leg(1)], [leg(1),leg(2),leg(3)], [leg(1),null]])
  assert.equal(ticket(legs,pp,cfg),null);
const state=[leg(1),{...leg(2),player:'nfl/1'}], before=JSON.stringify(state);
close(ticket(state,pp,cfg).allWin,0.56*0.56);
assert.equal(JSON.stringify(state),before);
""")


def test_side_specific_allocations_and_neutral_payout_study():
    run("""
for (const source of ['model', 'market']) {
  const row = {...q, side:'under'};
  held(evaluate(row,'over',pp,source,cfg,f,6));
  blocked(ticket([leg(1,row,'over',source),leg(2)],pp,cfg,5));
  assert(evaluate(row,'under',pp,source,cfg,f,6).be>0);
}
const hold = {...q, held:true, side:'over'};
const legs = [leg(1,hold),leg(2,q,'under')];
const saved = JSON.stringify(legs);
const preview = api.study(legs,pp,cfg,4.75);
assert.equal(JSON.stringify(legs),saved);
close(preview.allHit,.56*.44);
close(preview.target,1/(.56*.44));
assert.equal(preview.payouts[0].gross,4.75);
for (const k of ['roi','edge','stake','stakeAllowed','expectedReturn','units','eligible']) assert(!(k in preview));
assert.equal(preview.until, until);
assert.equal(api.study(legs,pp,cfg).payouts[0].gross,3);
blocked(ticket(legs,pp,cfg,4.75));
for(const bad of [{until:now},{over:false},{pOver:null},{modelUntil:now},{book:'other'},{kind:'book'}])
  assert.equal(api.study([leg(1,{...hold,...bad}),leg(2)],pp,cfg),null);
for (const bad of [leg(1),{...leg(2),player:legs[0].player},{...leg(3),event:''}])
  assert.equal(api.study([legs[0],bad],pp,cfg,7),null);
const special = [leg(1,{...hold,variant:'goblin'}),leg(2)];
assert.equal(api.study(special,pp,cfg).payouts,null);
assert.equal(api.study(special,pp,cfg,1.01).payouts[0].gross,1.01);
const mix = [1,2,3,4].map(i=>leg(i,quote(flex,{held:true})));
const info = api.study(mix,flex,cfg);
assert.equal(info.target,null);
close(info.payouts[1].chance,4*Math.pow(.56,3)*.44);
assert.equal(api.study(mix,flex,cfg,8).payouts,null);
assert.equal(api.study(mix,{...flex,n:3},cfg),null);
""")


def test_member_cs2_one_published_side_and_whole_line_push():
    from workspace_api import record_of

    base = dict(nick="Example", player_id=123, team="A", opponent="B", match_id="game", book="prizepicks",
                id="offer", grade="B+", over_available=True, under_available=True, units=1, seen_at=1800000000,
                start="2027-01-15T10:00:00Z", prop="kills", line=20.5, proj=22.4, p=.612)
    over = record_of(dict(base, side="More"))
    under = record_of(dict(base, side="Less", prop="hs", line=10, p=.54, model_outcomes={"push": .1}))
    assert over["scout"]["p_under"] is None and under["scout"]["p_over"] is None
    run("""
const build = require('./web/v3/desk-data.js').build;
function row(r) {
  return build({records:[r]}, {sport:r.sport,now,maxAgeMs:60000}).groups[0].quotes[0];
}
const [more,less] = cases;
for(const [rec,side,other,p] of [[more,'over','under',.612],[less,'under','over',.60]]) {
  const v=row(rec), pick=evaluate(v,side,pp,'model',cfg);
  close(pick.chance,p);
  assert.equal(v[side==='over'?'pUnder':'pOver'],undefined);
  const absent=evaluate(v,other,pp,'model',cfg);
  held(absent); assert.equal(absent.chance,null);
  const noAllocation=evaluate(row({...rec,scout:{...rec.scout,units:0}}),side,pp,'model',cfg);
  held(noAllocation);close(noAllocation.chance,p);
  const selected=evaluate({...v,held:false},side,pp,'model',cfg);
  close(selected.edge,p-pp.be);
  const otherSource=evaluate({...v,held:false},side,pp,'market',cfg,{over:p,until});
  held(otherSource); assert.equal(otherSource.chance,null);
}
const missing = {...less,scout:{...less.scout,p_push:null}};
for(const v of [row(missing),row({...less,scout:{...less.scout,p_push:.5}}),
    row({...less,scout:{...less.scout,p_side:.59}}),row({...less,scout:{...less.scout,chance_withheld:true}})]) {
  assert.equal(v.pUnder,undefined);
  held(evaluate(v,'under',pp,'model',cfg));
}
""", [over, under])


def test_decided_probabilities_are_never_rescaled_twice():
    run("""
const desk=require('./web/v3/desk-data.js');
function read(sport, a,b,p=.1,single=false) {
  const side={offered:true}, r={sport,player:{key:'P',name:'Player'},event:{id:'G',start_utc:until,status:'scheduled'},
    market:{stat:'shots',period:'game'},state:{kind:'ok'},
    offer:{platform:'prizepicks',offer_id:'o1',over:side,under:single?{offered:false}:side,line:3,seen_at:now},
    scout:{side:'over',p_over:a,p_under:b,p_side:a,p_push:p,units:1}};
  return desk.build({records:[r]}, {sport,now,maxAgeMs:60000}).groups[0].quotes[0];
}
for (const sport of ['soccer','tennis','nhl','dota','cfb','cbb','wnba','mlb','valorant','cod']) {
  const r=read(sport,.6,.4);
  close(r.pOver,.6);close(r.pUnder,.4);close(r.push,.1);
  close(evaluate(r,'over',pp,'model',cfg).edge,.6-pp.be);
  assert.equal(read(sport,.54,.36).pOver,undefined);
  const one=read(sport,.6,null,.1,true);
  close(one.pOver,.6);assert.equal(one.pUnder,undefined);
  const display=evaluate(one,'over',pp,'model',cfg);
  held(display);close(display.chance,.6);
  assert.equal(evaluate(one,'under',pp,'model',cfg),null);
}
for(const sport of ['nba','nfl','lol']) {
  close(read(sport,.54,.36).pOver,.6);
  assert.equal(read(sport,.6,.4).pOver,undefined);
}
for(const bad of [read('soccer',.6,null),read('soccer',.6,.4,1),read('soccer',.6,.4,null)])
  assert.equal(bad.pOver,undefined);
""")


def test_cs2_standard_and_promo_same_clock_keep_the_standard_offer():
    from datetime import datetime, timezone

    import prizepicks
    from workspace_api import record_of

    player = dict(type="new_player", id="one")
    body = {"included": [dict(player, attributes=dict(name="Example", team="A"))], "data": [
        dict(type="projection", id=oid, relationships={"new_player": {"data": player}},
             attributes=dict(description="B", line_score=20.5, stat_display_name="MAPS 1-2 Headshots",
                             start_time="2027-01-15T10:00:00Z", is_promo=promo, odds_type="standard"))
        for oid, promo in (("111", False), ("222", True))]}
    rows = prizepicks.rows_from(prizepicks.parse_direct(body, datetime.fromtimestamp(1800000000, timezone.utc)))
    records = [record_of(dict(x, nick="Example", player_id=123, match_id="game", grade="B+",
                              units=1, proj=22.4, p=.612, side="More")) for x in rows]
    up = (ROOT / "web" / "upgrade.js").read_text(encoding="utf-8")
    index = up[up.index("  const offerKey ="):up.index("  /* a board read sends back")]
    index += up[up.index("  function indexBoard(sport, doc)"):up.index("  // Notify subscribers")]
    run(index + """
const {build}=require('./web/v3/desk-data.js'), [normal,promo]=cases;
Object.assign(cfg,{sport:'cs2',maxAgeMs:60000});
const pick=records=>build(indexBoard('cs2',{records}),cfg).groups[0]?.quotes[0];
const regular=pick([normal]), special=pick([promo]);
assert.equal(regular.id,'cs2|prizepicks|pp:111');
close(evaluate(regular,'over',pp,'model',cfg).edge,.612-pp.be);
held(evaluate(special,'over',pp,'model',cfg));
for(const pair of [[normal,promo],[promo,normal]])assert.deepEqual(pick(pair),regular);
const closed={...normal,offer:{...normal.offer,offer_id:'pp:333',revision:'withdrawn',closed:true}};
for(const [a,b] of [[normal,promo],[promo,normal]]){
  for(const records of [[closed,a,b],[a,closed,b],[a,b,closed]])assert.equal(pick(records),undefined);
}
const unfunded={...normal,scout:{...normal.scout,units:0}};
const changed={...promo,offer:{...promo.offer,expires_at:now+20},scout:{...promo.scout,p_over:.82,p_side:.82,stake_until:now+10}};
for(const pair of [[normal,changed],[changed,normal]])assert.deepEqual(pick(pair),regular);
held(evaluate(pick([promo,unfunded]),'over',pp,'model',cfg));
const short={...normal,scout:{...normal.scout,stake_until:now+10}};
assert.equal(evaluate(pick([promo,short]),'over',pp,'model',{...cfg,now:now+10}),null);
const freshPromo={...promo,offer:{...promo.offer,seen_at:now}};
for(const pair of [[normal,freshPromo],[freshPromo,normal]])held(evaluate(pick(pair),'over',pp,'model',cfg));
const newer={...promo,offer:{...freshPromo.offer,offer_id:normal.offer.offer_id}};
held(evaluate(pick([normal,newer]),'over',pp,'model',cfg));
assert.equal(pick([normal,{...newer,offer:{...newer.offer,closed:true}}]),undefined);
const conflict={...promo,offer:{...promo.offer,offer_id:normal.offer.offer_id}};
for(const records of [[normal,conflict],[conflict,normal]])assert.equal(build({records},cfg).count,0);
""", records)
