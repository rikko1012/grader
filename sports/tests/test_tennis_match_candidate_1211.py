import numpy as np
import pytest
from sports.projection_candidates.tennis import Rates,Rules,simulate,summarize

RULES=Rules(3,6,7,6,10)
RATE=Rates(.64,.08,.04)


def test_completed_score_and_opportunities_are_consistent():
    s=simulate(RATE,RATE,RULES,draws=1500,seed=17)
    assert np.all(s['sets_won'].max(axis=1)==2)
    assert np.all(s['sets_played'][:,0]>=2) and np.all(s['sets_played'][:,0]<=3)
    assert np.all(s['games_played'][:,0]==s['games_won'].sum(axis=1))
    assert np.all(s['aces']+s['double_faults']<=s['service_points'])
    assert np.all(s['aces']<=s['service_points_won'])
    assert np.all(s['double_faults']<=s['service_points']-s['service_points_won'])
    assert np.all(s['breakpoints_won']<=s['breakpoint_chances'])
    assert np.all(s['service_points_won']+s['return_points_won'][:,::-1]==s['service_points'])
    assert .44 < (s['sets_won'][:,0]==2).mean() < .56
    r=summarize(s,'aces',5)
    assert r['p_over']+r['p_under']+r['p_push']==pytest.approx(1)
    assert r['grade'] is None and not r['release_allowed']


def test_opponent_changes_match_length_and_player_service_opportunities():
    balanced=simulate(RATE,RATE,RULES,draws=2000,seed=8)
    weak=simulate(RATE,Rates(.40,.03,.04),RULES,draws=2000,seed=8)
    assert weak['sets_won'][:,0].mean()>balanced['sets_won'][:,0].mean()
    assert weak['service_points'][:,0].mean()<balanced['service_points'][:,0].mean()
    assert weak['aces'][:,0].mean()<balanced['aces'][:,0].mean()


def test_best_of_five_is_not_scaled_best_of_three():
    three=simulate(RATE,RATE,RULES,draws=1000)
    five=simulate(RATE,RATE,Rules(5,6,7,6,10),draws=1000)
    assert np.all(five['sets_won'].max(axis=1)==3)
    assert five['games_played'].mean()>three['games_played'].mean()


def test_deterministic_seed_and_no_truncated_results():
    x=simulate(RATE,RATE,RULES,draws=100)
    y=simulate(RATE,RATE,RULES,draws=100)
    assert all(np.array_equal(x[k],y[k]) for k in x)
    with pytest.raises(RuntimeError,match='no incomplete'):
        simulate(RATE,RATE,RULES,draws=100,max_points=1)


@pytest.mark.parametrize('rates',[Rates(.64,.7,.01),Rates(.64,.1,.4),Rates(float('nan'),.1,.1),Rates(1,.1,0)])
def test_invalid_or_incompatible_rates_refused(rates):
    with pytest.raises(ValueError):simulate(rates,RATE,RULES,draws=100)
