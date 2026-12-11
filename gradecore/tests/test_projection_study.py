import copy
import pytest
from gradecore.projection_study import compare

REG='2026-12-01T00:00:00Z'


def row(sport='nhl',event='1'):
    return {'sport':sport,'event_id':event,'player_id':'p','market':'shots','period':'full_game',
            'platform':'prizepicks','offer_id':event+'-offer','line':3.5,
            'forecast_at':'2026-12-02T00:00:00Z','start_at':'2026-12-03T00:00:00Z',
            'quote_known_at':'2026-12-02T00:00:00Z',
            'settled_at':'2026-12-03T04:00:00Z','status':'played','actual':4,
            'baseline':{'version':'baseline-1','artifact_sha256':'a'*64,'projection':2,'fitted_through':REG,'inputs_known_through':REG},
            'candidate':{'version':'candidate-1','artifact_sha256':'b'*64,'projection':3,'fitted_through':REG,'inputs_known_through':REG}}


def run(rows):return compare(rows,registered_at=REG,test_start=REG,reps=100)


@pytest.mark.parametrize('sport',['cs2','lol','dota','valorant','cod','nba','wnba','cbb','nfl','cfb','mlb','nhl','soccer','tennis'])
def test_same_projection_contract_for_every_sport(sport):
    result=run([row(sport,'1'),row(sport,'2')]);c=result['cohorts'][0]
    assert c['mae_delta']=={'mean':-1.0,'ci95':[-1.,-1.]}
    assert c['candidate']['mae']==1 and c['baseline']['mae']==2
    # Both projections still select the losing side: better MAE is not a win.
    assert c['point_side_diagnostics']['candidate']['under']=={'n':2,'correct':0}
    assert result['release_allowed'] is False


def test_multibook_repetitions_do_not_inflate_projection_sample():
    a=row();b=copy.deepcopy(a);b.update(platform='underdog',offer_id='second',line=2.5)
    c=run([a,b])['cohorts'][0]
    assert c['offers']==2 and c['projection_pairs']==1 and c['events']==1
    assert c['mae_delta']['ci95'] is None
    with pytest.raises(ValueError,match='duplicate'):run([a,a])


@pytest.mark.parametrize('change', ['future_input','later_fit','pre_registration','missing_line','mixed_versions','nan','future_quote','changed_artifact'])
def test_invalid_evidence_cannot_pass(change):
    a=row();b=row(event='2')
    if change=='future_input':b['candidate']['inputs_known_through']='2026-12-03T00:00:00Z'
    if change=='later_fit':b['candidate']['fitted_through']='2026-12-02T00:00:00Z'
    if change=='pre_registration':b['forecast_at']='2026-11-30T00:00:00Z'
    if change=='missing_line':b['line']=None
    if change=='mixed_versions':b['candidate']['version']='changed-after-seeing-test'
    if change=='nan':b['actual']=float('nan')
    if change=='future_quote':b['quote_known_at']='2026-12-03T00:00:00Z'
    if change=='changed_artifact':b['candidate']['artifact_sha256']='c'*64
    with pytest.raises(ValueError):run([a,b])


def test_pushes_voids_and_different_markets_stay_separate():
    a=row();a['line']=4
    b=row(event='2');b.update(status='void',actual=None)
    c=row(event='3');c.update(market='saves',actual=30)
    result=run([a,b,c]);shots=next(x for x in result['cohorts'] if x['market']=='shots')
    assert len(result['cohorts'])==2 and shots['voids']==1
    assert shots['point_side_diagnostics']['candidate']['equal_results']==1
    assert shots['point_side_diagnostics']['candidate']['under']['n']==0
