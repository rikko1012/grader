"""Official NHL skater roles in salary-free research, independent of book order."""
from tests.test_dfs_join_1231 import check


def test_nhl_forward_specificity_and_competing_roles_without_salary():
    check("""
const {row,board}=make('nhl');
const broad=row('goals',{role:'F',offer:{platform:'prizepicks'}});
const detail=(role,opts={})=>row('goals',{role,...opts});
for(const role of ['C','LW','RW']){
  for(const rows of [[broad,detail(role)],[detail(role),broad]]){
    const before=JSON.stringify(rows),data=board(rows);
    const [p]=desk.profiles(data);
    assert.equal(p.role,role);
    assert.deepEqual(Object.keys(p.stats),['goals']);
    assert.equal(p.stats.goals.mean,15);
    assert.equal(JSON.stringify(rows),before);
    assert(!score('nhl','draftkings',{positions:[role]},p.stats).coverage.core);
  }
}
for(const roles of [['C','LW'],['RW','C'],['LW','RW']]){
  const a=detail(roles[0]),b=row('assists',{role:roles[1]});
  for(const lines of [[a,b,broad],[broad,b,a]]){
    assert.equal(desk.profiles(board(lines))[0].role,'F');
  }
  assert(!desk.profiles(board([a,b]))[0].role);
}
for(const role of ['D','G']){
  assert.equal(desk.profiles(board([broad,detail(role)])).length,0);
  assert.equal(desk.profiles(board([detail(role),broad])).length,0);
}
for(const pair of [['C','RW'],['LW','C']]){
  const p=desk.profiles(board([broad,...pair.map(x=>detail(x))]))[0];
  assert.equal(p.role,'F'); // A collapsed duplicate quote cannot prove a role.
}
""")


def test_nhl_current_role_only_on_eligible_rows_and_original_deadline():
    check("""
const {row,board}=make('nhl');
const base=row('goals',{role:'F',offer:{platform:'prizepicks'}});
function role(change,at=now){
  const x=row('goals',{role:'C',...change});
  for(const rows of [[x,base],[base,x]]){
    const data=board(rows,at);
    data.now=now; // desk.install preserves the original snapshot clock.
    const [p]=desk.profiles(data);
    assert.equal(p?.role,'F',JSON.stringify(change));
  }
}
for(const patch of [
  {stale:true},{offer:{closed:true}},{offer:{stale:true}},{offer:{withdrawn:true}},
  {offer:{seen_at:now+1}},{offer:{seen_at:now-60000}},{offer:{source_period:'first_period'}},
  {market:{period:'first_period'}},{state:{kind:'unsupported'}},{comparison_only:true},
  {fixture:{id_kind:'provider'}},{view_only:true},{price_ladder_only:true},{inventory_only:true},
  {scout:{unsupported:true}},{scout:{stale:true}},{scout:{prior_only:true}},{scout:{projection:null}},
  {scout:{forecast_at:now+1}},{history:{prior_only:true}},{history:{stale:true}},
  {scout:{donor_until:now}},{history_until:now},{history_until:'bad'}
])role(patch);
for(const patch of [{offer:{expires_at:now+50}},{history_until:now+50},{scout:{donor_until:now+50}},
                    {offer:{over:{offered:true,expires_at:now+50},under:{offered:false}}}]){
  const data=board([base,row('goals',{role:'C',...patch})],now+49);
  assert.equal(desk.profiles(data)[0].role,'C');
  assert.equal(data.expires,now+50);
  role(patch,now+50);
}
for(const change of [{source:{out:true}},{source:{lock_utc:now}},{fixture:{status:'cancelled'}}]){
  const p=desk.profiles(board([base,row('assists',{role:'C',...change})]))[0];
  assert(!p||p.out);
}
""")


def test_nhl_exact_fixture_and_identity_no_position_transfer_to_csv():
    check("""
const {row,board,lookup,player,official}=make('nhl');
const base=row('goals',{role:'F',offer:{platform:'prizepicks'}});
const other=row('assists',{role:'C',fixture:{id:'nhl:nhl:701',start_utc:start+1000}});
const players=desk.profiles(board([base,other]));
assert.deepEqual(players.map(x=>[x.event,x.role]),[['nhl:nhl:700','F'],['nhl:nhl:701','C']]);
for(const bad of [
 {pid:'nhl:nhl:502'},{pid:'nhl:underdog:abc'},{source:{team:'BOS'}},
 {fixture:{id:'nhl:nhl:702'}},{fixture:{start_utc:start+1}},{name:'Jordan Lewis Sr.'}
]){
 const pool=desk.profiles(board([base,row('assists',{role:'C',...bad})]));
 assert(!pool.some(p=>p.pid===official&&p.event==='nhl:nhl:700'&&p.start===start&&p.team==='COL'&&p.name===player.name&&p.role==='C'));
}
const lines=[base,row('assists',{role:'C'})],wing={...player,positions:['RW']};
const data=board(lines),record=JSON.stringify(data.groups);
assert.equal(desk.profiles(data)[0].role,'C');
assert.equal(desk.profiles(data,true).roster[0].role,'F');
assert.equal(lookup(lines,[wing]).role,'F');
assert.deepEqual(wing.positions,['RW']);
assert(!lookup(lines,[{...wing,positions:['G']}]));
assert.equal(JSON.stringify(data.groups),record);
""")


def test_nhl_no_file_two_game_projection_keeps_each_core_once():
    check("""
const V=require('./web/v3/dfs-instant.js'),{row,board}=make('nhl');
const slots=['C','C','LW','RW','LW','D','D','F'],rows=[];
slots.forEach((role,i)=>{
  const game=i%2,meta={name:'Skater '+i,pid:'nhl:nhl:'+(501+i),fixture:{id:'nhl:nhl:'+(700+game)},
    source:game?{team:'NSH',opponent:'FLA'}:{}};
  for(const stat of ['goals','assists','shots_on_goal']){
    rows.push(row(stat,{...meta,role:role==='D'?'D':'F',offer:{platform:'prizepicks',offer_id:'p'+stat+i}}));
  }
  if(role!=='D'&&role!=='F')rows.push(row('goals',{...meta,role,offer:{offer_id:'u'+i}}));
});
for(const site of ['draftkings','fanduel']){
 function read(lines){
  const players=desk.profiles(board(lines)).map(p=>{
    const a={...p,game:p.event,positions:[p.role]},v=score('nhl',site,a,p.stats);
    return {...a,basis:v.type,score:v,points:v.points};
  });
  return V.build(players,'nhl',site,now);
 }
 const good=read(rows);
 assert.equal(good.kind,'lineup');
 assert.equal(good.games,2);
 assert.equal(new Set(good.rows.map(r=>r.id)).size,8);
 assert.deepEqual(good,read([...rows].reverse()));
 assert.deepEqual(good,read([...rows].sort((a,b)=>a.offer.platform.localeCompare(b.offer.platform))));
 const noCenter=read(rows.filter(r=>r.offer.offer_id!=='u0'));
 assert.equal(noCenter.kind,'leaders');
 assert.equal(noCenter.total,null);
}
""")
