from copy import deepcopy
import pytest
from sports.projection_candidates import soccer


def training():
    rows=[]
    for i in range(80):
        starter=i%2;allowance=(i//2)%2;minutes=90 if starter else 30
        rows.append({'sport':'soccer','event_id':str(i),'player_id':'p','market':'shots','period':'regulation',
                     'features_known_at':'2026-10-01T00:00:00Z','forecast_at':'2026-10-02T00:00:00Z',
                     'start_at':'2026-10-03T00:00:00Z','result_known_at':'2026-10-03T04:00:00Z',
                     'features':{'starter':starter,'opponent_allowance':allowance},'minutes':minutes,
                     'actual':int(minutes/30*(1+allowance))})
    return rows


def fit(rows=None):
    return soccer.fit(rows or training(),market='shots',period='regulation',
                      columns=['starter','opponent_allowance'],fitted_at='2026-11-01T00:00:00Z',max_minutes=90)


def project(a,starter,opponent):
    return soccer.project(a,{'starter':starter,'opponent_allowance':opponent},
                          known_at='2026-11-02T00:00:00Z',forecast_at='2026-11-02T01:00:00Z',
                          start_at='2026-11-02T02:00:00Z',draws=1000)


def test_minutes_and_opponent_effects_are_fitted_separately():
    a=fit();bench=project(a,0,0);start=project(a,1,0);weak=project(a,1,1)
    assert bench['expected_minutes']<35 and start['expected_minutes']>85
    assert start['projection']>2.5*bench['projection']
    assert weak['rate_per_minute']>1.8*start['rate_per_minute']
    assert start['rate_per_minute']==pytest.approx(bench['rate_per_minute'],rel=.03)
    assert start['grade'] is None and not start['release_allowed']


@pytest.mark.parametrize('change',['future_input','future_result','different_period','duplicate','missing_feature','no_minutes'])
def test_bad_training_evidence_refused(change):
    rows=training()
    if change=='future_input':rows[0]['features_known_at']='2026-10-03T02:00:00Z'
    if change=='future_result':rows[0]['result_known_at']='2026-12-01T00:00:00Z'
    if change=='different_period':rows[0]['period']='first_half'
    if change=='duplicate':rows.append(deepcopy(rows[0]))
    if change=='missing_feature':del rows[0]['features']['starter']
    if change=='no_minutes':rows[0]['minutes']=None
    with pytest.raises(ValueError):fit(rows)


def test_missing_live_role_is_not_zero_filled():
    with pytest.raises(ValueError,match='missing'):
        project(fit(),None,0)


def test_frozen_artifact_cannot_be_silently_changed():
    a=fit();a['minute_beta'][0]+=10
    with pytest.raises(ValueError,match='changed after fitting'):project(a,1,0)
