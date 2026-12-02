import json
import sqlite3
from datetime import datetime,timezone,timedelta
import pytest
from dota_projection_candidate import project,save,observed_result,card_context
from dota_projection_public import context
from dota_projection import History
from dota_projection_fit import evaluate
from tests.test_dota_projection import game,roster
from tests.test_workspace_dota import feed
from workspace_dota import normalize


def setup():
    maps=[game(n,m) for n in range(55) for m in (1,2)]
    from dota_projection import training_examples
    artifact,scored,_=evaluate(training_examples(maps))
    now=datetime.fromisoformat(game(60)['started_at'])
    doc=feed();doc['data'][0]['attributes']['start_time']=(now+timedelta(hours=1)).isoformat()
    record=normalize(doc,now.timestamp())[0];record['player']['source_id']='11'
    fixture={'series_id':100,'started_at':record['event']['start_utc'],
             'observed_at':now.isoformat(),'players':roster(1)+roster(2)}
    return record,fixture,History(maps),{'artifact':artifact,'residuals':scored},now.isoformat()


def test_candidate_integrates_shared_grade_policy_without_promotion(tmp_path):
    args=setup();forecast=project(*args)
    assert forecast['assessment']['sport']=='dota'
    assert not forecast['assessment']['release_allowed']
    assert all(v['grade']['letter'] is None for v in forecast['assessment']['sides'].values())
    assert [p['role'] for p in forecast['facts']['lane_matchup']['opponents']]==[3,4]
    path=tmp_path/'journal.db';save(path,forecast);save(path,forecast)
    with sqlite3.connect(path) as c: assert c.execute('SELECT count(*) FROM dota_candidates').fetchone()[0]==1
    forecast['projection']+=1
    with pytest.raises(ValueError): save(path,forecast)


def test_wrong_fixture_and_future_roster_refused():
    args=list(setup());args[1]['players']=roster(2)+roster(3)
    with pytest.raises(ValueError): project(*args)
    args=list(setup());args[1]['observed_at']=args[0]['event']['start_utc']
    with pytest.raises(ValueError): project(*args)


def test_card_context_requires_exact_revision_and_freshness(tmp_path,monkeypatch):
    args=setup();forecast=project(*args)
    forecast['made_at']=datetime.now(timezone.utc).isoformat()
    path=tmp_path/'journal.db';save(path,forecast)
    monkeypatch.setenv('DOTA_CANDIDATE_JOURNAL',str(path))
    assert context(args[0])[0]['value']=='23, 24'
    args[0]['offer']['revision']='moved'
    assert context(args[0])==[]


def test_research_results_require_exact_complete_maps_and_keep_corrections():
    forecast={'id':'f','identity':{'scope':'Maps 1-2','stat':'Kills','line':4},'source_series_id':1,'source_player_id':11}
    a,b=game(1,1),game(1,2)
    assert observed_result(forecast,[a]) is None
    original=observed_result(forecast,[a,b])
    assert original['result']=='push' and original['status']=='observed_stat_only'
    b['players'][0]['kills']=3
    correction=observed_result(forecast,[a,b])
    assert correction['result']=='over' and correction['source_revision']!=original['source_revision']
    b['players'][0]['kills']=float('nan')
    assert observed_result(forecast,[a,b]) is None


def test_candidate_reports_void_team_layer_sides_and_lane_card():
    record,fixture,history,bundle,now=setup()
    for g in history.series.values(): g['best_of']=3          # every past series ended 2-0
    fixture['best_of']=3
    record['offer']['under']={'offered':False,'payout':None,'price':None}
    forecast=project(record,fixture,history,bundle,now)
    assert forecast['identity']['sides']==['over'] and set(forecast['assessment']['sides'])=={'over'}
    assert forecast['p_void']==0 and forecast['probabilities']=='conditional_on_all_scoped_maps_played'
    team=forecast['facts']['team_layer']
    assert team['forecast']['projection']==pytest.approx(2*team['means']['kills'])
    assert sum(team['roster_kills'].values())==pytest.approx(team['team_kills'])
    labels=[r['label'] for r in card_context(forecast)]
    assert 'Expected lane' in labels
    assert dict((r['label'],r['value']) for r in card_context(forecast))['Expected lane']=='11 + 15 vs 23 + 24'
    record['offer']['over']={'offered':False}
    with pytest.raises(ValueError,match='no side'): project(record,fixture,history,bundle,now)
