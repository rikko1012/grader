from copy import deepcopy

import pytest

from sports.projection_candidates import tennis_fit as model
from sports.projection_candidates.tennis import Rules, simulate, summarize


def rows():
    result = []
    for game, (a,b,wa,wb) in enumerate([('a','b',65,60),('a','c',45,60),('b','c',45,65)]*3):
        for p,o,w in ((a,b,wa),(b,a,wb)):
            result.append({'event_id':str(game),'player_id':p,'opponent_id':o,
                'competition':'atp_challenger','surface':'Hard','start_at':'2026-11-01T12:00:00Z',
                'known_at':'2026-11-02T12:00:00Z','surface_known_at':'2026-11-01T11:00:00Z',
                'service_points':100,'service_points_won':w,'aces':5,'double_faults':3})
    return result


def fitted(data=None):
    return model.fit(rows() if data is None else data, competition='atp_challenger',surface='Hard',
                     fitted_at='2026-11-03T12:00:00Z')


def matchup(artifact, a, b, **changes):
    args=dict(competition='atp_challenger',surface='Hard',context_known_at='2026-11-04T10:00:00Z',
              forecast_at='2026-11-04T12:00:00Z',start_at='2026-11-05T12:00:00Z')
    return model.matchup(artifact,a,b,**{**args,**changes})


def test_opponent_return_changes_fitted_service_probability_and_simulator():
    artifact=fitted()
    ab=matchup(artifact,'a','b'); ac=matchup(artifact,'a','c')
    assert ab.serve_point_win > ac.serve_point_win
    samples=simulate(ab,matchup(artifact,'b','a'),Rules(3,6,7,6,7),draws=200)
    result=summarize(samples,'aces',5.5)
    assert result['release_allowed'] is False and result['grade'] is None
    assert result['p_over']+result['p_under']+result['p_push']==pytest.approx(1)
    assert artifact['events']==9


@pytest.mark.parametrize('bad',['duplicate','future','fraction','wrong_surface','missing_opponent','impossible'])
def test_bad_fit_evidence_is_rejected(bad):
    data=rows()
    if bad=='duplicate':data.append(deepcopy(data[0]))
    if bad=='future':data[0]['known_at']='2026-12-01T12:00:00Z'
    if bad=='fraction':data[0]['service_points']=.65
    if bad=='wrong_surface':data[0]['surface']='Clay'
    if bad=='missing_opponent':data.pop()
    if bad=='impossible':data[0]['aces']=101
    with pytest.raises(ValueError):fitted(data)


def test_artifact_and_pregame_context_cannot_change_silently():
    artifact=fitted()
    with pytest.raises(ValueError):matchup(artifact,'a','b',surface='Clay')
    with pytest.raises(ValueError):matchup(artifact,'a','b',context_known_at='2026-12-01T12:00:00Z')
    with pytest.raises(ValueError):matchup(artifact,'a','unknown')
    artifact['serve'][0]+=1
    with pytest.raises(ValueError):matchup(artifact,'a','b')
