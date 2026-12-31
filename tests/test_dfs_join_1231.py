"""Synthetic, pre-lock salary fixtures replayed through the real desk projection."""
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="Node is required")


def check(js):
    setup = """
const assert=require('node:assert/strict');
const desk=require('./web/v3/desk-data.js');
const {score}=require('./web/v3/dfs-score.js');
const now=Date.parse('2026-12-31T07:23:00Z'),start=now+3600000;
const teams={nba:['SAS','CHA'],nfl:['BAL','CIN'],nhl:['COL','UTA'],cbb:['UCONN','BUTLE'],cfb:['UF','NEB']};
const roles={nba:'C',nfl:'RB',nhl:'D',cbb:'G',cfb:'WR'};
function make(sport,stat='points',change={}) {
  const [team,opponent]=teams[sport],role=roles[sport];
  const game={id:'game',home:opponent,away:team,start};
  const slate={sport,site:'draftkings',games:[game],start};
  const player={name:'Jordan Lewis Jr.',id:'csv-1',game:'game',positions:[role],team,opponent};
  const root=sport==='nhl'?'nhl:nhl':sport+':espn';
  const event={id:root+':700',id_kind:'canonical',status:'scheduled',start_utc:start};
  const official=(['nba','nfl'].includes(sport)?sport+':player:espn':root)+':501';
  function row(stat,options={}) {
    const {pid=official,name=player.name,role:position=role,market={},offer={},scout={},source={},fixture={},...rest}=options;
    const open={offered:true};
    return {sport,player:{id:pid,key:pid,name,team,opponent,role:position,...source},
      event:{...event,...fixture},market:{stat,period:'full_game',line_type:'standard',...market},
      offer:{platform:'underdog',offer_id:stat,line:14.5,seen_at:now-10,over:open,under:open,...offer},
      scout:{projection:15,p_over:.65,p_under:.35,p_push:0,grade:'B',units:0,...scout},
      state:{kind:'ok'},research_only:true,...rest};
  }
  const board=(records,at=now)=>desk.build({records},{sport,now:at,maxAgeMs:60000});
  const join=(records,pool=[player],game=slate,at=now)=>desk.match(board(records,at),pool,game).matched;
  const lookup=(records,pool,game,at)=>join(records,pool,game,at).get(player.id);
  return {row,slate,game,player,official,board,join,lookup,first:row(stat,change)};
}
"""
    proc = subprocess.run([NODE, "-e", setup + js], cwd=ROOT, text=True,
                          encoding="utf8", capture_output=True, timeout=15)
    assert proc.returncode == 0, proc.stderr


def test_team_aliases_same_verified_athlete_only_and_strict_name_suffixes():
    check("""
const {row,lookup,first,player,official}=make('nba');
const guard=row('rebounds',{source:{team:'SA'},name:'Jordán Lewis, Jr'});
const item=lookup([first,guard]);
assert.deepEqual(Object.keys(item.stats),['points','rebounds']);
assert(item.stats.points.held); // No prop funding from salary research.
for (const change of [
  {pid:'nba:player:espn:502'}, {name:'Jordan Lewis Sr.'}, {name:'Jordan Lewis'},
  {source:{team:'CHA',opponent:'SAS'}}, {fixture:{id:'nba:espn:701'}},
  {fixture:{start_utc:start+500}}, {fixture:{id_kind:'provider'}}
]) {
  const other=row('rebounds',change);
  const got=lookup([first,other]);
  assert(!got||!got.stats.rebounds);
}
assert(!lookup([first],[{...player,name:'Jordan Lewis'}]));
assert(!lookup([first],[player,{...player,id:'x',name:'Jordan Lewis Sr.'}]));
assert(!lookup([first],[player,{...player,name:'Other Person'}]));
assert(!lookup([first],[{...player,out:true}]));
assert(!lookup([first,row('points',{pid:'nba:player:espn:502'})]));
assert.equal(lookup([first]).pid,official);
""")


def test_official_profile_is_never_blended_with_provider_profiles():
    check("""
for(const sport of ['nfl','nhl','cbb']){
  const {row,first,lookup,official}=make(sport);
  const prop=row('assists',{pid:sport+':prizepicks:111'});
  const foreign=row('rebounds',{pid:sport+':underdog:123',fixture:{id:sport+':underdog:4',id_kind:'provider'}});
  for(const records of [[first,prop,foreign],[prop,foreign,first]]){
    const got=lookup(records);
    assert.equal(got.pid,official);
    assert.deepEqual(Object.keys(got.stats),['points']);
  }
  assert(!lookup([prop]));
  assert(!lookup([first,prop,row('goals',{pid:sport+':prizepicks:222'})]));
  assert(!lookup([first,row('goals',{pid:sport+':other:333'})]));
}
""")


def test_college_receiving_coverage_is_decided_without_looking_at_score_or_merging_players():
    check("""
const {row,lookup,official,player}=make('cfb');
const base=row('rec_td',{source:{team:'FLA'},scout:{projection:7}});
const provider={pid:'cfb:underdog:u1',source:{team:'FLA'}};
const rec=row('rec',{...provider,scout:{projection:4}});
const yards=row('rec_yds',{...provider,scout:{projection:50}});
const td=row('rush_rec_td',{...provider,scout:{projection:0.5}});
for (const rows of [[base,rec,yards,td],[rec,td,yards,base]]){
  const got=lookup(rows);
  assert.equal(got.pid,official);
  assert.equal(got.sourcePid,provider.pid);
  assert(!got.stats.rec_td);
  const scored=score('cfb','draftkings',player,got.stats);
  assert.equal(scored.type,'projection');
  assert.equal(scored.points,12);
}
assert(!lookup([rec,yards,td]));
assert(!lookup([base,rec,yards,row('rush_rec_td',{...provider,role:'RB'})]));
assert(!lookup([base,rec,yards,td],[{...player,positions:['RB']}]));
assert(!lookup([base,rec,yards,row('rush_rec_td',{...provider,name:'Jordan Lewis Sr.'})]));
assert.equal(lookup([base,rec]).pid,official);
// A provider tie can never be resolved by whichever high forecast arrived first.
const other={pid:'cfb:prizepicks:p1',source:{team:'FLA'}};
const rival=[row('rec',other),row('rec_yds',other)];
assert.equal(lookup([base,rec,yards,...rival]).pid,official);
assert.equal(lookup([...rival,yards,rec,base]).pid,official);
""")


def test_unverified_expired_or_partial_period_proofs_do_not_enter_dfs():
    check("""
const {lookup,row,first,board,slate,player}=make('nba');
for(const change of [
  {stale:true}, {scout:{stale:true}}, {scout:{unsupported:true}}, {offer:{stale:true}},
  {scout:{projection:null}}, {scout:{donor_until:now}}, {scout:{alternate_until:now}},
  {scout:{exchange_until:'bad'}}, {offer:{seen_at:now+1}}, {offer:{seen_at:now-60000}},
  {market:{period:'first_half'}}, {offer:{source_period:'q1'}}, {comparison_only:true},
  {state:{kind:'unsupported'}}, {offer:{closed:true}}, {fixture:{lock_utc:now}}, {fixture:{status:'live'}},
  {fixture:{id_kind:'provider'}}, {source:{team:'SAS+CHA'}}, {name:'Jordan Lewis Jr. + Joe'}
])assert(!lookup([row('points',change)]),JSON.stringify(change));
for(const stat of ['combo_points','pp_combo_fantasy','pp_fantasy','fantasy_score'])assert(!lookup([row(stat)]));
const fast=row('points',{offer:{expires_at:now+5}});
for(const rows of [[first,fast],[fast,first]]){
  const built=board(rows);
  assert.equal(desk.match(built,[player],slate).matched.get(player.id).stats.points.until,now+5);
  assert.equal(desk.match({...built,now:now+5},[player],slate).matched.size,0);
}
const soon=row('points',{scout:{donor_until:now+10}});
assert.equal(lookup([soon]).stats.points.until,now+10);
assert(!lookup([soon],undefined,undefined,now+10));
""")


def test_game_clock_cannot_cross_slates_or_reassign_a_goalie():
    check("""
const {first,row,lookup,slate,game,player}=make('nhl');
assert(!lookup([first],[{...player,positions:['G']}]));
assert(!lookup([row('saves',{role:'G'})]));
const withStart=at=>({...slate,games:[{...game,start:at}]});
assert(!lookup([first],[player],withStart(start+1)));
assert(!lookup([first],[player],{...slate,start:now}));
assert(!lookup([first],[player],withStart('bad')));
assert(!lookup([first],[player],{...slate,games:[{...game,away:'BOS'}]}));
const undated={...withStart(null),site:'fanduel'};
assert(lookup([first],[player],undated));
assert(!lookup([first],[player],{...undated,start:start+30}));
assert(!lookup([first,row('goals',{fixture:{id:'nhl:nhl:701',start_utc:start+1}})],[player],undated));
assert(!lookup([first,row('goals',{fixture:{id:'nhl:nhl:701'}})]));
assert(!lookup([first,row('goals',{fixture:{start_utc:start+1}})]));
""")


def test_public_profiles_and_file_view_share_exact_identity_and_never_join_unknown_teams():
    check("""
const {first,row,lookup,official,board}=make('cfb','rec_td');
const peer={pid:'cfb:underdog:u1'};
const rows=[first,row('rec',peer),row('rec_yds',peer)];
const roster=desk.profiles(board(rows));
assert.equal(roster.length,1);
assert.equal(roster[0].pid,official);
assert.equal(roster[0].id,first.player.key);
assert.equal(roster[0].player,first.player.key);
assert.equal(roster[0].sourcePid,peer.pid);
assert.deepEqual(roster[0].stats,lookup(rows).stats);
assert(!roster[0].stats.rec_td);
for(const a of ['',null,'TBD','UNKNOWN','N/A','--','NEB','NEB/UF']){
  assert.equal(desk.profiles(board([row('rec_td',{source:{team:a}})])).length,0);
}
assert.equal(desk.profiles(board([first,row('rec',{pid:'cfb:espn:999'})])).length,0);
assert.equal(desk.profiles(board([first,row('rec',{name:'Jordan Lewis Sr.'})])).length,0);
for(const teams of [['UNK','NEB'],['FLA','UMD'],['UF','UF'],[]]){
  assert.equal(desk.profiles(board([row('rec',{fixture:{teams}})])).length,0);
}
assert.equal(desk.profiles(board([row('rec',{fixture:{teams:['NEB','FLA']}})])).length,1);
""")


def test_exact_second_line_prices_yard_bonus_without_moving_the_primary_projection():
    check("""
const {row,lookup,player}=make('nfl');
const base={model_version:'sm-1',forecast_at:now-20000,projection:84,range80:[25,130],p_over:.53,p_under:.47};
const main=row('rush_yds',{offer:{line:82.5},scout:base});
const alt=row('rush_yds',{market:{line_type:'alternate'},offer:{offer_id:'r2',line:99.5,seen_at:now-600},
  scout:{...base,p_over:.24,p_under:.76,donor_until:now+1200}});
const stats=[main,row('rec_yds'),row('rush_td'),row('rec_td'),row('rec')];
for(const site of ['draftkings','fanduel']){
 const before=score('nfl',site,player,lookup(stats).stats);
 assert.equal(before.type,'projection');
 assert(before.missing.includes('100+ rushing yards'));
 for(const order of [[...stats,alt],[alt,...stats]]){
  const a=lookup(order);
  assert.equal(a.stats.rush_yds.line,82.5);
  assert.equal(a.stats.rush_yds.mean,84);
  const result=score('nfl',site,player,a.stats);
  const bonus=result.parts.filter(x=>x.stat==='rush_yds_100_plus');
  assert.equal(bonus.length,1);
  assert.equal(bonus[0].mean,.24);
  assert.equal(bonus[0].line,99.5);
  assert.equal(bonus[0].points,.72);
  assert.equal(bonus[0].source,'underdog');
  assert.equal(result.coverage.count,before.coverage.count+1);
  assert(Math.abs(result.points-before.points-.72)<.0001);
  assert(!result.missing.includes('100+ rushing yards'));
  assert.equal(result.parts.find(i=>i.stat==='rush_yds').line,82.5);
  const expired=score('nfl',site,player,lookup(order,undefined,undefined,now+1200).stats);
  assert.deepEqual(expired,before);
 }
 const explicit=row('rush_yds_100_plus',{offer:{line:.5},scout:{projection:.21,p_over:.21,p_under:.79}});
 const x=score('nfl',site,player,lookup([...stats,alt,explicit]).stats);
 assert.deepEqual(x.parts.filter(p=>p.stat==='rush_yds_100_plus').map(p=>p.mean),[.21]);
}
""")


def test_extra_threshold_cannot_bridge_forecast_clock_line_or_identity():
    check("""
const {row,lookup,player}=make('nfl');
const base={model_version:'sm-1',forecast_at:now-20000,projection:84,range80:[25,130],p_over:.53,p_under:.47};
const main=row('rush_yds',{offer:{line:82.5},scout:base});
const stats=[main,row('rec_yds'),row('rush_td'),row('rec_td'),row('rec')];
const extra=({offer={},scout={},...rest}={})=>row('rush_yds',{
 market:{line_type:'alternate'},offer:{offer_id:'r2',line:99.5,seen_at:now-600,...offer},
 scout:{...base,p_over:.24,p_under:.76,...scout},...rest});
const bonus=rows=>{
 const profile=lookup(rows);
 return profile&&score('nfl','draftkings',player,profile.stats).parts.find(p=>p.stat==='rush_yds_100_plus');
};
assert.equal(bonus([...stats,extra()]).points,.72);
for(const bad of [{forecast_at:null},{forecast_at:now-19999},{forecast_at:now+1},{model_version:'sm-2'},
  {model_version:null},{range80:[25,135]},{range80:null},{projection:84.1},{p_over:.81,p_under:.19},
  {chance_withheld:true},{p_over:.23,p_under:.75,p_push:.02},{donor_until:now}]){
 assert(!bonus([...stats,extra({scout:bad})]),JSON.stringify(bad));
}
for(const bad of [{offer:{line:100.5}},{offer:{line:98.5}},{offer:{over:{offered:false}}},
  {offer:{over:{offered:true,expires_at:now}}},{offer:{expires_at:now}},{offer:{seen_at:now+2000}},
  {offer:{source_period:'first_half'}},{promo:true},{market:{line_type:'standard'}},{market:{line_type:'goblin'}},{comparison_only:true},
  {market:{period:'first_half'}},{pid:'nfl:player:espn:9'},{fixture:{id:'nfl:espn:420'}},
  {fixture:{start_utc:start+400}},{name:'Second Player'}, {role:'WR'}]){
 assert(!bonus([...stats,extra(bad)]),JSON.stringify(bad));
}
const closed=extra({offer:{seen_at:now-100,over:{offered:false},under:{offered:false}}});
assert(!bonus([...stats,extra(),closed]));
const conflict=extra({offer:{offer_id:'r3',line:100},scout:{p_over:.21,p_push:.04,p_under:.75}});
assert(!bonus([...stats,extra(),conflict]));
""")


def test_extra_threshold_counts_integer_push_once_and_applies_only_to_the_named_stat():
    check("""
const {row,lookup,player}=make('nfl');
const qb={...player,positions:['QB']};
const base={model_version:'sm-1',forecast_at:now-20000,projection:273,range80:[219,317],p_over:.46,p_under:.54};
const mk=(line,p,push,key)=>row('pass_yds',{role:'QB',market:{line_type:'alternate'},offer:{offer_id:key,line,seen_at:now-400},
 scout:{...base,p_over:p,p_under:1-p-push,p_push:push}});
const main=row('pass_yds',{role:'QB',offer:{line:274.5},scout:base});
function read(...more){
 const a=lookup([main,...more,row('pass_td',{role:'QB'})],[qb]);
 return score('nfl','draftkings',qb,a.stats).parts.filter(p=>p.stat==='pass_yds_300_plus');
}
for(const extra of [[mk(300,.2,.05,'a')],[mk(299,.25,.03,'b')],[mk(299.5,.25,0,'c')],
 [mk(299.5,.25,0,'c'),mk(300,.2,.05,'a')]]){
 const p=read(...extra);
 assert.equal(p.length,1);
 assert.equal(p[0].mean,.25);
 assert.equal(p[0].points,.75);
}
assert.equal(read(mk(300,.2,.05,'a'),mk(299,.29,.03,'b')).length,0);
assert.equal(read(mk(301,.2,.05,'a')).length,0);
""")


def test_only_sites_with_the_matching_scoring_bonus_use_the_extra_quote():
    check("""
const source={model_version:'stat-v1',forecast_at:now-10000,projection:3,range80:[1,7],p_over:.48,p_under:.52};
for(const [sport,measure,cut,primary,other,key] of [
  ['cfb','rec_yds',100,69.5,['rec','rec_td'],'rec_yds_100_plus'],
  ['nhl','shots_on_goal',5,2.5,['goals','assists'],'shots_on_goal_5_plus']
]){
 const {row,lookup,player}=make(sport);
 const base=sport==='cfb'?{...source,projection:71,range80:[20,125]}:source;
 const xs=[row(measure,{offer:{line:primary},scout:base}),...other.map(v=>row(v))];
 const additional=row(measure,{market:{line_type:'alternate'},offer:{line:cut-.5,offer_id:'bonus'},
   scout:{...base,p_over:.26,p_under:.74}});
 const profile=lookup([...xs,additional]);
 const dk=score(sport,'draftkings',player,profile.stats),fd=score(sport,'fanduel',player,profile.stats);
 assert.equal(dk.parts.find(x=>x.stat===key).points,.78);
 assert(!fd.parts.some(x=>x.stat===key));
 assert.equal(profile.stats[measure].line,primary);
 assert(!Object.hasOwn(profile.stats,key));
}
""")
