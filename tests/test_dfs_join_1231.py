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
