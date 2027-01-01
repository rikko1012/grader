"""Canonical NHL goalie forecasts and fail-closed salary scoring."""

import pytest

from tests.test_dfs_join_1231 import NODE, check

pytestmark = pytest.mark.skipif(not NODE, reason="Requires Node")


def test_nhl_goalie_scorer_counts_one_goals_allowed_term_and_keeps_old_alias():
    check("""
const p={positions:['G']};
for(const [site,total] of [['draftkings',15.6],['fanduel',20.4]]) {
  const base={saves:{mean:28},win:{mean:.5},shots_on_goal:{mean:9},goals:{mean:4}};
  const current={mean:2,source:'Board'},old={mean:2,source:'Previous'};
  for(const stats of [{goals_allowed:current},{goals_against:old},
                       {goals_allowed:current,goals_against:old}]){
    const value=score('nhl',site,p,{...base,...stats});
    assert.equal(value.type,'projection');
    assert.equal(value.points,total);
    assert.equal(value.parts.length,3);
    assert.equal(value.coverage.count,3);
    const goal=value.parts.find(x=>x.label==='Goals allowed');
    assert.equal(goal.stat,stats.goals_allowed?'goals_allowed':'goals_against');
    assert.equal(goal.source,stats.goals_allowed?'Board':'Previous');
  }
  const conflict={...base,goals_allowed:current,goals_against:{mean:3}};
  assert.equal(score('nhl',site,{...p,average:11},conflict).type,'none');
}
""")


def test_no_assumed_win_or_goals_allowed_from_shots_saves_or_prior_results():
    check("""
const p={positions:['G']},site='draftkings';
const stats={saves:{mean:28},goals_allowed:{mean:2},shots_against:{mean:30},wins:{mean:1}};
const partial=score('nhl',site,p,stats);
assert.equal(partial.type,'partial');
assert.equal(partial.points,12.6);
assert.equal(partial.coverage.core,false);
assert(partial.missing.includes('Win'));
for(const bad of [undefined,{mean:2,period:'first_period'},{mean:2,prior_only:true},
                  {mean:2,withdrawn:true},{mean:2,inactive:true},{mean:-1}]){
  const result=score('nhl',site,p,{...stats,goals_allowed:bad,win:{mean:.5}});
  assert.equal(result.type,'none');
  assert(result.missing.includes('Goals allowed'));
}
for(const state of [{out:true},{inactive:true},{status:'INACTIVE'},{withdrawn:true},{locked:true}])
  assert.equal(score('nhl',site,{...p,...state},{...stats,win:{mean:.5}}).type,'none');
""")


def test_nhl_official_player_and_full_game_required_before_adding_goalie_points():
    check("""
const {row,player,lookup}=make('nhl');
const p={...player,positions:['G']};
const goalie=(stat,mu,extra={})=>row(stat,{role:'G',scout:{projection:mu},...extra});
const base=[goalie('saves',28),goalie('win',.5)];
const from=goals=>score('nhl','draftkings',p,lookup([...base,goals],[p])?.stats);
assert.equal(from(goalie('goals_allowed',2)).type,'projection');
for(const patch of [{history:{prior_only:true}},{scout:{projection:2,prior_only:true}},
                    {source:{out:true}},{fixture:{status:'started'}},{offer:{source_period:'first_period'}},
                    {market:{period:'first_period'}},{pid:'nhl:nhl:999'}]){
  assert.equal(from(goalie('goals_allowed',2,patch)).type,'none',JSON.stringify(patch));
}
""")
