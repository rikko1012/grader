import copy
import json
import pytest
from pathlib import Path
from datetime import datetime
from sports.new_sports import underdog,quotes,preview

FIX=Path(__file__).parent/'fixtures/new_sports_1210/ud_cbb.json'
AT='2026-12-11T04:00:00+00:00'


def test_scheduled_sweep_has_headroom_for_all_enabled_leagues(tmp_path,monkeypatch):
    from sports import scheduler
    monkeypatch.setenv('SCOUT_NEW_SPORTS_UNDERDOG','1')
    every=scheduler.default_jobs()['new-sports-underdog']['every_s']
    monkeypatch.setattr(quotes,'ensure_quote_history',lambda *a:None)
    monkeypatch.setattr(quotes,'record_quote_history',lambda *a,**kw:{'state':'ok'})
    monkeypatch.setattr(underdog,'parse',lambda body,sport,at:{'received':1,'offers':[],'excluded':{}})
    seen={sport:[] for sport in underdog.SPORT_IDS}
    start=datetime.fromisoformat(AT).timestamp()
    # Worst positive cadence jitter; provider pacing and durable fair queue are real.
    for tick in range(30):
        now=start+tick*every*1.1
        r=quotes.tick(tmp_path,now=now,platform='underdog',reader=lambda sport:{})
        if r['status']=='captured':seen[r['sport']].append(now)
    for times in seen.values():
        assert len(times)>=3
        assert max(b-a for a,b in zip(times,times[1:]))<300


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


@pytest.mark.parametrize('sport,filename,stat,scope,sides',[
    ('nhl','ud_nhl.json','shots_on_goal','full_game',{'over','under'}),
    ('valorant','ud_val.json','kills','maps1_2',{'over'}),
])
def test_real_nhl_and_valorant_preserve_exact_offer(sport,filename,stat,scope,sides):
    body=json.loads((FIX.parent/filename).read_text())
    rows=underdog.parse(body,sport,AT)['offers']
    assert len(rows)==1
    row=rows[0]
    assert row['sport']==sport and row['stat']==stat and row['scope']==scope
    assert row['player_id'].startswith(sport+':underdog:')
    assert row['event_id'].startswith(sport+':underdog:')
    assert set(row['sides'])==sides
    assert row['line']==float(body['over_under_lines'][0]['stat_value'])
    for side,offer in row['sides'].items():
        option=next(o for o in body['over_under_lines'][0]['options']
                    if o['choice']=={'over':'higher','under':'lower'}[side])
        assert offer['option_id']==option['id']
        assert offer['multiplier']==float(option['payout_multiplier'])


@pytest.mark.parametrize('sport,filename',[('nhl','ud_nhl.json'),('valorant','ud_val.json')])
@pytest.mark.parametrize('mutation',['wrong_sport','wrong_period','alternate','started'])
def test_new_underdog_formats_do_not_accept_other_markets(sport,filename,mutation):
    body=json.loads((FIX.parent/filename).read_text())
    if mutation=='wrong_sport':body['games'][0]['sport_id']='NBA'
    elif mutation=='wrong_period':
        body['over_under_lines'][0]['over_under']['appearance_stat']['stat']='kills_on_maps_1_3' if sport=='valorant' else 'period_1_shots'
    elif mutation=='alternate':body['over_under_lines'][0]['line_type']='alternate'
    else:body['games'][0]['scheduled_at']='2026-12-10T00:00:00Z'
    assert not underdog.parse(body,sport,AT)['offers']


def test_real_nhl_offer_resolves_to_official_player_and_game_only():
    from sports.new_sports import entities,identity
    observed='2026-12-11T10:00:00+00:00'
    load=lambda filename:json.loads((FIX.parent/filename).read_text())
    offer=underdog.parse(load('ud_nhl.json'),'nhl',observed)['offers'][0]
    events=entities.schedule(load('nhl_calendar_sjs.json'),'nhl',observed)
    players=entities.roster(load('nhl_roster_sjs.json'),'nhl',28,observed)
    proof=identity.resolve(offer,events,players,now=observed)
    assert proof['resolved'] and proof['event_id']=='nhl:nhl:2026020513'
    assert proof['team_id']==28 and proof['opponent_id']==26
    assert next(p['name'] for p in players if p['id']==proof['player_id'])=='Macklin Celebrini'
    assert not identity.resolve({**offer,'opponent':'NYR','teams':['NYR','SJ']},events,players,now=observed)['resolved']
    assert not identity.resolve({**offer,'player':'Unknown Player'},events,players,now=observed)['resolved']
