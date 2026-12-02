from datetime import datetime, timezone, timedelta
import copy
import pytest
from dota_projection import History, lane_matchup, training_examples
from dota_projection_fit import fit, predict_map, evaluate, distribution

BASE=datetime(2026,6,1,tzinfo=timezone.utc)


def roster(team):
    return [dict(player_id=team*10+role,team_id=team,role=role,nickname=str(team*10+role),
                 kills=role+team,assists=6+role,deaths=3,gpm=300+role*10,xpm=400,damage=1000,hero_id=role) for role in range(1,6)]


def game(n,number=1):
    start=BASE+timedelta(days=n)
    return dict(map_id=n*10+number,series_id=n,number=number,started_at=start.isoformat(),
                ended_at=(start+timedelta(hours=3)).isoformat(),observed_at=(start+timedelta(hours=4)).isoformat(),
                duration_seconds=2400,winner_team_id=1,players=roster(1)+roster(2))


@pytest.mark.parametrize('role,enemy_roles',[(1,[3,4]),(5,[3,4]),(2,[2]),(3,[1,5]),(4,[1,5])])
def test_opposing_lane_not_same_role(role,enemy_roles):
    a,b=roster(1),roster(2)
    got=lane_matchup(a[role-1],a,b)
    assert [p['role'] for p in got['opponents']]==enemy_roles
    assert [p['role'] for p in got['same_role_opponents']]==[role]
    assert got['basis']=='expected_from_roles'


def test_observed_lane_swap_and_roaming():
    a,b=roster(1),roster(2)
    for p in a+b: p.update(lane='mid',lane_confirmed=True)
    assert lane_matchup(a[0],a,b)['basis']=='confirmed'
    a[0]['lane']='roaming'
    assert lane_matchup(a[0],a,b)['opponents']==[]


def test_no_future_or_same_series_inputs():
    games=[game(n) for n in range(12)]
    history=History(games)
    a,b=roster(1),roster(2)
    facts=history.features(a[0],a,b,game(8)['started_at'],7)
    assert facts['sample_maps']==7
    assert 81 not in facts['input_map_ids'] and 71 not in facts['input_map_ids']
    assert facts['values']['lane_opponent_coverage']==2
    assert facts['values']['opponent_allowed_kills']==2


def test_scraped_later_is_not_available_earlier():
    g=game(0);g['observed_at']=game(20)['ended_at']
    facts=History([g]).features(roster(1)[0],roster(1),roster(2),game(10)['started_at'])
    assert facts['sample_maps']==0
    assert facts['values']['player_kills'] is None


def test_missing_stats_not_zero_and_duplicates_not_weighted():
    g=game(0);g['players'][0]['kills']=None
    h=History([g,g])
    facts=h.features(roster(1)[0],roster(1),roster(2),game(2)['started_at'])
    assert facts['sample_maps']==1 and facts['values']['player_kills'] is None
    assert facts['values']['player_kill_share'] is None


def test_historical_draft_cannot_leak_into_training():
    examples=training_examples([game(n) for n in range(12)])
    assert examples and all(e['facts']['values']['hero_sample']==0 for e in examples)


def test_fit_holdout_and_distribution_contract():
    examples=training_examples([game(n,m) for n in range(55) for m in (1,2)])
    artifact,scored,report=evaluate(examples)
    assert not set(artifact['training_series']) & {str(e['series_id']) for e in scored}
    assert not report['release_allowed']
    facts=History([game(n,m) for n in range(55) for m in (1,2)]).features(roster(1)[0],roster(1),roster(2),game(60)['started_at'])
    out=distribution(artifact,facts,scored,[1,2],'kills',4)
    assert sum(out[k] for k in ('p_over','p_under','p_push'))==pytest.approx(1)
    assert out['p_push']>0 and not out['release_allowed']
    with pytest.raises(ValueError): distribution(artifact,facts,scored,[1,1],'kills',4)
    with pytest.raises(ValueError): distribution(artifact,facts,scored,[1,2],'fantasy',4)
    facts['as_of']=BASE.isoformat()
    with pytest.raises(ValueError): distribution(artifact,facts,scored,[1,2],'kills',4)
