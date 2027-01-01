"""Offline CBB full-game game-log proof. No price or grade is derived here."""

import pytest

from tests.test_dfs_join_1231 import NODE, check

pytestmark = pytest.mark.skipif(not NODE, reason="Requires Node")


SETUP = """
const {row,slate,player,board,lookup}=make('cbb');
function stat(k,i){
  return row(k,{fixture:{teams:['CONN','BUT']},history:{scope:'full_game'},
    offer:{offer_id:'id-'+k,revision:'current-'+k,revision_kind:'exact',expires_at:now+40000},
    scout:{projection:i+1,model_version:'ns-base-3'}});
}
const base=['points','rebounds','assists','turnovers','steals'].map(stat);
function alternate(k='blocks',mean=1.04) {
  const r=stat(k,0);
  r.market.line_type='goblin';
  Object.assign(r.offer,{platform:'prizepicks',line:.5,under:{offered:false}});
  r.scout={hold:{code:'std_line'},read_rev:'no-forecast',validation:{kind:'research'},units:0,units_model:0};
  r.history.l20={n:13,over:8,under:5,push:0};
  return Object.assign(r,{research_only:true,view_only:true,price_ladder_only:true,slip_ok:false,
    inventory_until:now+30000,point_estimate:{model:'history-p1',projection:mean,n:13,through:'2026-12-22'}});
}
const form=alternate(),before=score('cbb','draftkings',player,lookup(base).stats);
const resolved=(rows,at)=>lookup(rows,[player],slate,at);
const added=rows=>resolved(rows)?.formProof;
"""


def test_cbb_only_dfs_recovers_block_points_with_no_quoted_forecast_or_price():
    check(SETUP + """
assert.equal(before.type,'partial');
for(const order of [[form,...base],[...base,form],[alternate('stocks',6.04),form,...base]]){
  const copy=JSON.stringify(order), data=board(order);
  const q=data.groups.find(g=>g.stat==='blocks').quotes[0];
  const was=JSON.stringify(q);
  const a=desk.profiles(data)[0], b=desk.match(data,[player],slate).matched.get(player.id);
  assert.deepEqual(a,b);
  const blocks=a.stats.blocks;
  assert.equal(blocks.mean,1.04);
  assert.equal(blocks.source,'Weighted form · 13 games');
  assert.equal(blocks.through,'2026-12-22');
  assert.equal(blocks.until,now+30000);
  assert.equal(a.stats.stocks,undefined);
  assert(!a.byStat.has('blocks'));
  for(const site of ['draftkings','fanduel']){
    const out=score('cbb',site,player,a.stats);
    assert.equal(out.type,'projection');assert(out.coverage.core);
    assert.equal(out.parts.find(t=>t.stat==='blocks').points,2.08);
    assert.equal(out.parts.find(t=>t.stat==='blocks').line,null);
  }
  for(const x of ['mean','pOver','pUnder','push'])assert.equal(q[x],undefined);
  for(const x of ['over','under','line','push','bonusLines','pOver','pUnder','grade','side'])assert.equal(blocks[x],undefined);
  assert(q.held&&q.side===''&&q.grade==='');
  assert.equal(was,JSON.stringify(q));
  assert.equal(copy,JSON.stringify(order));
}
assert.equal(resolved([...base,alternate('blocks',0)]).stats.blocks.mean,0);
assert(!added([form])&&!added([stat('points',0),form]));
assert(!added([...base.map(x=>({...x,scout:{projection:2}})),form]));
const combo=alternate('stocks',6.04);combo.market.line_type='demon';
for(const parts of [base,base.slice(0,4)]){
  const a=resolved([...parts,combo]);
  const out=score('cbb','draftkings',player,a.stats);
  assert(out.coverage.core);
  assert.equal(out.parts.find(x=>x.stat==='stocks').points,12.08);
  assert(!out.parts.some(x=>['steals','blocks'].includes(x.stat)));
}
for(const k of ['blocks','stocks']){
  const fitted=stat(k,1);fitted.offer.line=2.5;
  const a=resolved([...base,form,combo,fitted]);
  assert.equal(a.stats[k].mean,2);assert(!a.formProof);
}
""")


def test_cbb_form_requires_exact_official_active_and_verified_history():
    check(SETUP + """
for(const change of [
  {player:{id:'cbb:espn:991'}},{player:{key:'other'}},{player:{role:'F'}},
  {player:{team:'X'}},{player:{opponent:'Y'}},{player:{name:'Jordan Lewis Sr.'}},
  {player:{id_kind:'provider'}},{player:{out:true}},{player:{status:'inactive'}},{player:{withdrawn:true}},
  {event:{id:'cbb:espn:777'}},{event:{id_kind:'provider'}},{event:{teams:['CONN','WASH']}},
  {event:{start_utc:start+1}},{event:{cancelled:true}},{event:{status:'live'}},{event:{started:true}},
  {offer:{revision_kind:'provider'}},{offer:{revision:''}},{offer:{expires_at:null}},
  {offer:{platform:'underdog'}},{offer:{boosted:true}},{offer:{seen_at:now+1}},
  {offer:{source_period:'first_half'}},{offer:{withdrawn:true}},{offer:{stale:true}},
  {market:{period:'first_half'}},{market:{line_type:'standard'}},
  {history:{scope:'first_half'}},{history:{prior_only:true}},{history:{l20:{n:9}}},
  {scout:{hold:{code:'no_history'}}},{scout:{p_over:.6}},{scout:{grade:'A'}},{scout:{units:1}},
  {scout:{side:'under'}},{scout:{prior_only:true}},{scout:{unsupported:true}},{scout:{source_hold:true}},
  {point_estimate:{through:'2026-12-31'}},{point_estimate:{through:'2026-02-29'}},
  {point_estimate:{prior_only:true}},{point_estimate:{stale:true}},{point_estimate:{unsupported:true}},
  {point_estimate:{projection:-1}},{point_estimate:{projection:'1.25'}},{point_estimate:{model:'unknown'}},
  {point_estimate:{n:2},history:{l20:{n:2}}},{point_estimate:{n:21},history:{l20:{n:21}}},
  {view_only:false},{prior_only:true},{inventory_only:true},{unsupported:true},{slip_ok:true},{comparison_only:true},
  {state:{kind:'pending'}},{stale:true},{history_until:'bad date'},{inventory_until:null}
]){
  const r=alternate();
  for(const [k,v] of Object.entries(change))r[k]=typeof v==='object'&&v!==null?{...r[k],...v}:v;
  assert(!added([...base,r]),JSON.stringify(change));
}
for(const flag of ['prior_only','unsupported','stale']){
  const first=stat('points',0);first.history[flag]=first.scout[flag]=true;
  assert(!added([first,...base.slice(1),form]));
}
for(const pid of ['cbb:prizepicks:501','cbb:espn:0']){
  const provider=[...base,form].map(r=>({...r,player:{...r.player,id:pid,key:pid}}));
  assert(!added(provider));
}
assert(!added([...base,form,stat('points',1),row('rebounds',{pid:'cbb:espn:888'})]));
const extras=desk.build({records:base,comparison_rows:[form]},{now,sport:'cbb',maxAgeMs:60000});
assert(!desk.profiles(extras)[0].formProof);
const paused=desk.build({records:[...base,form],feeds:{prizepicks:{state:'error'}}},{now,sport:'cbb',maxAgeMs:60000});
assert(!desk.profiles(paused)[0].formProof);
""")


def test_cbb_form_conflict_or_withdrawal_does_not_reuse_old_proof():
    check(SETUP + """
const first=resolved([...base,form]);
const other=alternate('blocks',2);
for(const line of [.5,1.5]){
  other.offer.line=line;
  for(const rows of [[form,other],[other,form]])assert(!added([...base,...rows]));
}
assert(!added([...base,form,alternate('stocks',.42)]));
const newer=alternate();
newer.offer.seen_at=now-1;
newer.offer.revision='new';
for(const rows of [[form,newer],[newer,form]]){
  const changed=resolved([...base,...rows]);
  assert.notDeepEqual(first.formProof,changed.formProof);
  assert.equal(changed.stats.blocks.mean,first.stats.blocks.mean);
}
newer.offer.withdrawn=true;
for(const rows of [[form,newer],[newer,form]])assert(!added([...base,...rows]));
assert(!added(base));
for(const alter of [r=>r.offer.expires_at=now+100,r=>r.inventory_until=now+100,
  r=>r.history_until=now+100,r=>r.scout.donor_until=now+100,r=>r.event.lock_utc=now+100,
  r=>r.offer.over.expires_at=now+100,r=>r.offer.lock_utc=now+100]){
  const clone=alternate();alter(clone);
  const rows=[...base,clone],data=board(rows,now+99);
  assert.equal(data.expires,now+100);
  assert.equal(desk.profiles(data)[0].stats.blocks.until,now+100);
  assert(!addedAt(rows,now+100));
  const timer=board(rows,now+100);
  timer.now=now; // desk.js keeps this field at the last network snapshot
  assert(!desk.profiles(timer).some(a=>a.formProof));
}
function addedAt(rows,at){return resolved(rows,at)?.formProof;}
const closed=stat('blocks',1);
closed.offer.line=.5; closed.offer.status='closed';
closed.event.lock_utc=closed.offer.expires_at=now+100;
const exact=[...base,form,closed];
assert(addedAt(exact,now+99));
assert.equal(board(exact).expires,now+100);
assert(!addedAt(exact,now+100));
""")


def test_same_mean_replacement_and_exact_cutoff_clear_real_solver_and_handoff():
    # Use the actual DFS controller + solver. The handoff callback inspects
    # export eligibility without invoking downloads or any browser API.
    check(SETUP + """
let handoff,clock=now;
const rows=[],pool=[];
for(let i=0;i<6;i++){
  const id='athlete-'+i,name='Player '+i,pid='cbb:espn:'+(501+i);
  const team=i%2?'CONN':'BUT',opponent=i%2?'BUT':'CONN';
  pool.push({...player,name,id,team,opponent,salary:7000,captain_salary:10500});
  for(const input of [...base,i?stat('blocks',1):form]){
    rows.push({...input,player:{...input.player,name,id:pid,key:pid,team,opponent},
      offer:{...input.offer,offer_id:id+'-'+input.market.stat}});
  }
}
const publish={slate:{...slate,id:'showdown',format:'showdown'},players:pool,available:true,
  now,until:now+60000,revision:'a'.repeat(32)};
const w=global.window={PGDeskData:desk,PGDeskUI:{finite:Number.isFinite},
  PGDfsRules:require('./web/v3/dfs-rules.js'),PGDfsScore:{score},
  PGDfsInstant:require('./web/v3/dfs-instant.js'),...require('./web/v3/dfs-solver.js'),
  PGDfsHandoff:api=>{handoff=api;return {reset(){},act(){return false;}};},
  GraderBoard:{deskGames:async()=>publish}};
global.document={hidden:false,querySelector(){return {clientWidth:1000};}};
require('./web/v3/dfs-set.js');require('./web/v3/desk-dfs.js');
const S={sport:'cbb',panel:'dfs',cfg:{slates:true},data:board(rows)};
const ctrl=w.PGDeskDFS({S,now:()=>clock,active:()=>true,notify(){},draw(){},next(){}});
async function settle(){
  for(let i=0;i<80&&!handoff.current();i++)await new Promise(ok=>setTimeout(ok,10));
}
(async()=>{
  ctrl.reconcile(true);await settle();
  assert(handoff.current());assert.equal(handoff.items()[0].ids.length,6);
  ctrl.act('auto-solve');
  function reload(timer=false){S.data=board(rows,clock);if(timer)S.data.now=now;ctrl.reconcile(false);}
  clock+=10;reload();assert(handoff.current());
  const held=rows.find(r=>r.point_estimate);
  held.offer.revision='replacement';
  reload();assert(!handoff.current());assert.equal(handoff.items().length,0);
  ctrl.act('solve');await settle();assert(handoff.current());
  held.history_until=now+100;reload();assert(handoff.current());
  clock=now+100;
  assert(!handoff.current()); // Already denied before the scheduled repaint.
  reload(true);assert.equal(handoff.items().length,0);
  assert.equal(handoff.player('athlete-0').basis,'partial');
  assert(!handoff.player('athlete-0').profile.formProof);
  ctrl.release(true);
})().catch(error=>{console.error(error);process.exitCode=1;});
""")
