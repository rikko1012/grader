import copy
import json
from datetime import datetime,timezone

import pytest
import requests

from sports.new_sports import automatic,collect,research
from sports.tests.test_new_sports_1210 import rows

NOW=datetime(2026,12,11,tzinfo=timezone.utc).timestamp()


def success(sport,day,root,max_details):
    return {'sport':sport,'date':str(day),'cycle_complete':True,'fetched':1,'new_rows':10}


def test_automatic_restarts_continue_history_and_do_not_lose_queue(tmp_path):
    a=automatic.tick(tmp_path,now=NOW,collector=success)
    assert a['kind']=='backfill' and a['date']=='2026-12-09'
    with automatic.connect(tmp_path) as con:
        assert con.execute('SELECT day FROM jobs WHERE sport=? AND kind=?',(a['sport'],a['kind'])).fetchone()[0]=='2026-12-08'
        assert con.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]==31
    b=automatic.tick(tmp_path,now=NOW,collector=success,entity_collector=success)
    assert (a['sport'],a['kind'])!=(b['sport'],b['kind'])


def test_partial_day_does_not_advance_backfill(tmp_path):
    def partial(*args,**kwargs):return {**success(*args,**kwargs),'cycle_complete':False}
    a=automatic.tick(tmp_path,now=NOW,collector=partial)
    with automatic.connect(tmp_path) as con:
        assert con.execute('SELECT day FROM jobs WHERE sport=? AND kind=?',(a['sport'],a['kind'])).fetchone()[0]=='2026-12-09'


@pytest.mark.parametrize('sport',automatic.NEW_SPORTS)
def test_serving_worker_never_runs_historical_backfills(tmp_path,sport):
    with automatic.connect(tmp_path) as con:
        automatic.seed(con,datetime.fromtimestamp(NOW,timezone.utc).date(),NOW)
        before=[tuple(r) for r in con.execute("SELECT * FROM jobs WHERE kind IN ('backfill','archive','priority')")]
    def forbidden(*args,**kwargs):
        raise AssertionError('Historical collection belongs on GitHub, not the serving worker')
    selected=[]
    for _ in range(4):
        result=automatic.tick(tmp_path,now=NOW,sport=sport,recent_only=True,
                              collector=success,entity_collector=success,
                              archive_collector=forbidden,priority_collector=forbidden)
        if result.get('kind'):selected.append(result['kind'])
    assert selected and set(selected)<= {'recent','previous','entities'}
    with automatic.connect(tmp_path) as con:
        after=[tuple(r) for r in con.execute("SELECT * FROM jobs WHERE kind IN ('backfill','archive','priority')")]
    assert before==after
    status=automatic.status(tmp_path,now=NOW,recent_only=True)
    assert status['historical_backfill_location']=='github'
    assert all(j['kind'] in ('recent','previous','entities') for j in status['jobs'])


def test_killed_worker_lease_recovers_and_prevents_concurrency(tmp_path):
    with automatic.connect(tmp_path) as con:
        con.execute('INSERT INTO lease VALUES(1,?,?)',('killed',NOW+240))
    assert automatic.tick(tmp_path,now=NOW,collector=success)=={'status':'busy'}
    assert automatic.tick(tmp_path,now=NOW+241,collector=success)['status']=='collected'


def test_rate_limit_is_persistent_shared_source_hold_not_busy_retry(tmp_path):
    def blocked(*args,**kwargs):
        r=requests.Response();r.status_code=429;r.headers['Retry-After']='7200'
        raise requests.HTTPError('secret URL must not be logged',response=r)
    a=automatic.tick(tmp_path,now=NOW,collector=blocked)
    assert a['status']=='retry_scheduled' and a['retry_at']==NOW+7200
    assert 'secret' not in json.dumps(a)
    b=automatic.tick(tmp_path,now=NOW+1,collector=success,archive_collector=success)
    assert b['sport'] not in ('wnba','cbb','cfb')
    with automatic.connect(tmp_path) as con:
        assert con.execute("SELECT until FROM source_holds WHERE source='espn'").fetchone()[0]==NOW+7200


def test_date_rollover_refreshes_today_not_previous_worker_day(tmp_path):
    automatic.tick(tmp_path,now=NOW,collector=success)
    with automatic.connect(tmp_path) as con:
        con.execute('UPDATE jobs SET due=?',(NOW+99999,))
        con.execute("UPDATE jobs SET due=? WHERE sport='mlb' AND kind='recent'",(NOW,))
    a=automatic.tick(tmp_path,now=NOW+86400,collector=success)
    assert a['date']=='2026-12-12'


def test_collect_checkpoints_each_event_before_later_error(tmp_path,monkeypatch):
    fixture=rows('nhl')[:1]
    monkeypatch.setattr(collect,'targets',lambda *a:[('one',{'id':'1'}),('two',{'id':'2'})])
    monkeypatch.setattr(collect.history,'nhl_box',lambda *a:fixture)
    class Client:
        def get(self,url):
            if 'api.nhle.com/stats/rest' in url:return '{"data":[],"total":0}'
            if url=='two':raise TimeoutError()
            return '{}'
    with pytest.raises(TimeoutError):collect.collect('nhl',datetime(2026,12,10).date(),tmp_path,client=Client())
    assert json.loads((tmp_path/'nhl/cursors/2026-12-10.json').read_text())['offset']==1


def test_card_uses_corrected_map_totals_and_numeric_line():
    r=rows('valorant');p=r[0]['player_id'];c=copy.deepcopy(r[0]);c['known_at']='2026-12-12T00:00:00Z';c['stats']['kills']+=10
    old=research.card(r,'valorant',p,'kills','38.5',positions=[1,2],before='2026-12-15T00:00:00Z')
    new=research.card(r+[c],'valorant',p,'kills','38.5',positions=[1,2],before='2026-12-15T00:00:00Z')
    assert new['games'][0]['value']==old['games'][0]['value']+10
    assert new['windows']['l10']['n']==1 and new['probability'] is None


def test_scheduler_does_not_change_without_enable_switch(monkeypatch):
    from sports import scheduler
    monkeypatch.delenv('SCOUT_NEW_SPORTS_HISTORY',raising=False)
    assert 'new-sports-history' not in scheduler.default_jobs()
    monkeypatch.setenv('SCOUT_NEW_SPORTS_HISTORY','1')
    spec=scheduler.default_jobs()['new-sports-history']
    assert spec['timeout_s']<automatic.LEASE_SECONDS
    assert spec['cls']==scheduler.LIGHT and not spec.get('lane')
    assert '--recent-only' in spec['argv']


@pytest.mark.parametrize('sport',['mlb','nhl','wnba','cbb','cfb'])
def test_source_error_body_is_not_a_successful_empty_slate(sport):
    class Client:
        def get(self,url):return '{}'
    with pytest.raises(ValueError):collect.targets(sport,datetime(2026,12,10).date(),Client())


def test_missing_match_stats_do_not_starve_remaining_games(tmp_path,monkeypatch):
    fixture=rows('nhl')[:1]
    monkeypatch.setattr(collect,'targets',lambda *a:[('one',{'id':'1'}),('two',{'id':'2'})])
    monkeypatch.setattr(collect.history,'nhl_box',lambda raw,at:[] if raw['id']==1 else fixture)
    class Client:
        def get(self,url):
            if 'api.nhle.com/stats/rest' in url:return '{"data":[],"total":0}'
            return json.dumps({'id':1 if url=='one' else 2})
    report=collect.collect('nhl',datetime(2026,12,10).date(),tmp_path,client=Client())
    assert report['fetched']==2 and report['new_rows']==1 and report['cycle_complete']
    assert report['errors']==[{'event':'1','reason':'completed_event_without_stats'}]


def test_status_does_not_create_a_store_and_surfaces_failures(tmp_path):
    p=tmp_path/'missing'
    assert automatic.status(p)['state']=='not_started' and not p.exists()
    def fail(*a,**k):raise TimeoutError()
    automatic.tick(p,now=NOW,collector=fail)
    status=automatic.status(p,now=NOW)
    assert status['state']=='attention'
    assert any(j['state']=='retrying' for j in status['jobs'])

def test_isolated_github_worker_only_advances_requested_sport(tmp_path):
    a=automatic.tick(tmp_path,now=NOW,collector=success,sport='nhl',kind='backfill',catch_up=True)
    assert a['sport']=='nhl' and a['kind']=='backfill'
    with automatic.connect(tmp_path) as con:
        assert con.execute("SELECT due FROM jobs WHERE sport='nhl' AND kind='backfill'").fetchone()[0]==NOW+30
        assert con.execute("SELECT COUNT(*) FROM jobs WHERE sport!='nhl' AND last_success IS NOT NULL").fetchone()[0]==0
    assert automatic.tick(tmp_path,now=NOW+1,collector=success,sport='nhl',kind='backfill')['status']=='idle'


def test_github_backfill_keeps_persistent_source_hold_in_catchup(tmp_path):
    def blocked(*args,**kwargs):
        r=requests.Response();r.status_code=429;r.headers['Retry-After']='7200'
        raise requests.HTTPError(response=r)
    automatic.tick(tmp_path,now=NOW,collector=blocked,sport='cbb',kind='backfill',catch_up=True)
    assert automatic.tick(tmp_path,now=NOW+60,collector=success,sport='cbb',kind='backfill',catch_up=True)['status']=='idle'
