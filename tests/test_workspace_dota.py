import copy
import time
import json
import pytest
from datetime import datetime, timezone, timedelta

import workspace_dota as d
import dota_history


def test_persisted_board_keeps_real_timestamp_and_expires():
    now=datetime.now(timezone.utc)
    raw=json.dumps({'observed_at':now.isoformat(),'body':feed()})
    body, stamp=dota_history.unpack_board(raw,now+timedelta(minutes=20))
    assert body['data'] and stamp==now.isoformat()
    for moment in (now+timedelta(minutes=31),now-timedelta(seconds=1)):
        with pytest.raises(ValueError): dota_history.unpack_board(raw,moment)
    with pytest.raises(ValueError): dota_history.unpack_board(None,now)


def test_member_board_keeps_a_late_snapshot_as_stale_like_cs2():
    """The collector's snapshot job can run late on GitHub: the member board shows the last snapshot as
    stale up to prizepicks.STALE_MIN (as the CS2 PrizePicks board does), research keeps 30 minutes."""
    import prizepicks
    now=datetime.now(timezone.utc)
    raw=json.dumps({'observed_at':now.isoformat(),'body':feed()})
    body, stamp=dota_history.unpack_board(raw,now+timedelta(minutes=45),prizepicks.STALE_MIN*60)
    assert body['data'] and stamp==now.isoformat()
    assert dota_history.feed_state(stamp,now+timedelta(minutes=20))=='ok'
    assert dota_history.feed_state(stamp,now+timedelta(minutes=45))=='stale'
    with pytest.raises(ValueError): dota_history.unpack_board(raw,now+timedelta(minutes=45))
    with pytest.raises(ValueError): dota_history.unpack_board(raw,now+timedelta(minutes=prizepicks.STALE_MIN+1),prizepicks.STALE_MIN*60)


def feed():
    return {'data':[{'type':'projection','id':'42','attributes':{
        'status':'pre_game','stat_display_name':'MAPS 1-2 Kills','line_score':15.5,
        'odds_type':'standard','allowed_wager_types':['over','under'],
        'start_time':(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()},
        'relationships':{k:{'data':{'type':k,'id':v}} for k,v in
                         [('new_player','1'),('game','2'),('league','174'),('duration','3')]}}],
        'included':[{'type':'new_player','id':'1','attributes':{'name':'Player','team':'Team'}},
                    {'type':'duration','id':'3','attributes':{'name':'Maps 1-2'}}]}


def test_exact_dota_lines_without_invented_grades():
    rows = d.normalize(feed(),time.time())
    assert len(rows)==1
    r=rows[0]
    assert r['sport']=='dota' and r['offer']['line']==15.5
    assert r['market']['period']=='Maps 1-2'
    assert r['scout']['grade'] is None and r['history']['avg'] is None
    assert r['slip_ok'] is False


def test_other_leagues_alternates_started_and_bad_lines_excluded():
    for field,value in [('odds_type','demon'),('line_score',float('nan')),
                        ('start_time','2020-01-01T00:00:00Z')]:
        doc=feed();doc['data'][0]['attributes'][field]=value
        assert d.normalize(doc,time.time())==[]
    doc=feed();doc['data'][0]['relationships']['league']['data']['id']='265'
    assert d.normalize(doc,time.time())==[]


def test_history_uses_complete_exact_map_period_only():
    rec=d.normalize(feed(),time.time())[0]
    at=datetime.now(timezone.utc)
    saved={'player':{'id':10,'role':1,'rows':[
        (11,1,at,5,2,9,'Hero',500,600,1,1,'Team','Opponent'),
        (11,2,at,8,3,7,'Hero',500,600,1,1,'Team','Opponent'),
        (12,1,at,99,2,9,'Hero',500,600,1,1,'Team','Opponent')]}}
    games=dota_history.attach(rec,saved)
    assert len(games)==1 and games[0]['value']==13
    assert rec['history']['l10']=={'n':1,'over':0,'under':1,'push':0}
    assert rec['player']['role']=='Carry'
    assert rec['scout']['grade'] is None


def test_card_history_reads_a_year_of_games(monkeypatch):
    """The collector backfills a year of every active player's series; the card reads all of it."""
    import psycopg2
    seen=[]
    class Cur:
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def execute(self,sql,params=None): seen.append((sql,params)); self.last=sql
        def fetchall(self): return [(7,'Player',1)] if 'FROM dota.players' in self.last else []
    class Con:
        def set_session(self,**k): pass
        def cursor(self): return Cur()
        def close(self): pass
    monkeypatch.setenv('DOTA_READ_DSN','dbname=x')
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW','1')          # the year window is a SHOW-flag read (off: main's 6 months)
    monkeypatch.setattr(psycopg2,'connect',lambda *a,**k:Con())
    rec={'player':{'name':'Player'}}
    out=dota_history.read([rec])
    assert out[dota_history.norm_name('Player')]['id']==7
    sql,params=[x for x in seen if 'dota.game_players' in x[0]][0]
    # one batched statement for every matched player (dota_player_data.history_sql): same window and per-player cap
    assert params['ids']==[7] and params['window']=='12 months' and params['cap']==600 and '%(window)s::interval' in sql
