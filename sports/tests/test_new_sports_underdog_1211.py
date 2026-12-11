import copy
import json
from pathlib import Path
from datetime import datetime
from sports.new_sports import underdog,quotes,preview

FIX=Path(__file__).parent/'fixtures/new_sports_1210/ud_cbb.json'
AT='2026-12-11T04:00:00+00:00'


def test_real_one_sided_offer_keeps_only_supplied_side():
    body=json.loads(FIX.read_text());result=underdog.parse(body,'cbb',AT)
    assert len(result['offers'])==2
    row=result['offers'][0]
    assert row['scope']=='full_game' and row['team']=='GONZ'
    assert row['team_name']=='Gonzaga Bulldogs'
    assert set(row['sides'])=={'over'}
    assert row['sides']['over']['multiplier']==1


def test_wrong_game_scope_and_inactive_options_do_not_leak():
    body=json.loads(FIX.read_text())
    for row in body['over_under_lines']:row['over_under']['appearance_stat']['match_type']='SoloGame'
    assert not underdog.parse(body,'cbb',AT)['offers']
    body=json.loads(FIX.read_text())
    for row in body['over_under_lines']:
        for option in row['options']:option['status']='suspended'
    assert not underdog.parse(body,'cbb',AT)['offers']


def test_underdog_worker_isolated_from_prizepicks_and_logs_history(tmp_path):
    body=json.loads(FIX.read_text());now=datetime.fromisoformat(AT).timestamp()
    result=quotes.tick(tmp_path,platform='underdog',reader=lambda sport:body,now=now)
    assert result['offers']==2 and result['history_error'] is None
    assert (tmp_path/'cbb/underdog-offers.json').exists()
    assert not (tmp_path/'cbb/offers.json').exists()
    report=preview.build(tmp_path,'cbb',now=AT)
    assert report['sources']['underdog']['fresh']
    assert len(report['rows'])==2 and not report['member_ready']
