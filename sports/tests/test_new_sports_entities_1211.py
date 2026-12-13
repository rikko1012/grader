import copy
import json
from pathlib import Path
import pytest
from sports.new_sports import esports_entities as es, entities, esports_discover, identity
from sports.new_sports.archive import save

FIX=Path(__file__).parent/'fixtures/new_sports_1210'
AT='2026-12-10T21:00:00+00:00'


def test_real_cod_event_roster_and_title():
    e,p=es.cod((FIX/'cod_upcoming.html').read_text(),AT)
    assert e['context']['title_id']==15 and e['context']['best_of']==5
    assert len(p)==8 and all(x['event_id']==e['id'] for x in p)
    offer={'sport':'cod','player':'CleanX','team':'TOR','opponent':'M8',
           'start':e['start'],'event_id':'cod:prizepicks:1','player_id':'cod:prizepicks:2'}
    assert identity.resolve(offer,[e],p,now=AT)['resolved']
    other={**e,'id':'cod:breakingpoint:999'}
    assert not identity.resolve(offer,[other],p,now=AT)['resolved']


def test_cod_wrong_tournament_roster_does_not_resolve():
    from bs4 import BeautifulSoup
    s=BeautifulSoup((FIX/'cod_upcoming.html').read_text(),'html.parser')
    data=json.loads(s.script.string)
    for q in data['props']['pageProps']['trpcState']['json']['queries']:
        q['queryKey'][1]['input']['eventId']=123
    e,p=es.cod('<script id="__NEXT_DATA__">'+json.dumps(data)+'</script>',AT)
    assert not p


def test_real_valorant_rosters_are_deduped_and_pregame_agents_not_invented():
    e,p=es.valorant((FIX/'vlr_upcoming.html').read_text(encoding='utf-8'),'795965',AT)
    assert len(p)==10 and len({x['id'] for x in p})==10
    assert e['teams'][0]['aliases']==['Murash Gaming','MRG']
    assert all(x['context']['agents_known'] is False for x in p)
    assert e['context']['best_of']==3


def test_removed_or_live_event_does_not_survive_cached_roster(tmp_path):
    d=tmp_path/'cod';e,p=es.cod((FIX/'cod_upcoming.html').read_text(),AT)
    save(d/'upcoming/358257.json',{'event':e,'players':p})
    save(d/'upcoming/index.json',{'observed_at':AT,'ids':['358257']})
    assert len(esports_discover.load(d,AT)[0])==1
    save(d/'upcoming/index.json',{'observed_at':AT,'ids':[]})
    assert esports_discover.load(d,AT)==([],[])


def test_espn_rejects_wrong_roster_and_preserves_actual_roles():
    body={'team':{'id':'1'},'athletes':[{'items':[{'id':'5','displayName':'Test QB','position':{'abbreviation':'QB'}}]}]}
    p=entities.roster(body,'cfb','1',AT)
    assert p[0]['id']=='cfb:espn:5' and p[0]['role']=='QB'
    with pytest.raises(ValueError):entities.roster(body,'cfb','2',AT)


def test_nhl_roster_supplies_full_names_with_same_box_score_id():
    body={'forwards':[{'id':8484145,'firstName':{'default':'Zach'},'lastName':{'default':'Benson'},'positionCode':'L'}]}
    p=entities.roster(body,'nhl',7,AT)
    assert p[0]['id']=='nhl:nhl:8484145' and p[0]['name']=='Zach Benson'


def test_mlb_doubleheader_keeps_distinct_game_identity():
    game={'gamePk':1,'gameDate':'2026-12-11T19:00:00Z','status':{'abstractGameState':'Preview'},
          'teams':{'home':{'team':{'id':1,'name':'A'}},'away':{'team':{'id':2,'name':'B'}}},'doubleHeader':'Y','gameNumber':1}
    second={**copy.deepcopy(game),'gamePk':2,'gameNumber':2,'gameDate':'2026-12-12T00:00:00Z'}
    e=entities.schedule({'dates':[{'games':[game,second]}]},'mlb',AT)
    assert len({x['id'] for x in e})==2
    assert [x['context']['game_number'] for x in e]==[1,2]

def test_bad_upcoming_match_cannot_starve_other_rosters(tmp_path):
    from datetime import date
    from sports.new_sports.history import cod_page
    good=cod_page((FIX/'cod_upcoming.html').read_text())
    bad=copy.deepcopy(good);bad['initialMatchState']['id']=358261
    bad['initialMatchState']['team1']=None;bad['initialMatchState']['team2']=None
    def page(p):return '<script id="__NEXT_DATA__">'+json.dumps({'props':{'pageProps':p}})+'</script>'
    index=page({'trpcState':{'json':{'queries':[{'queryKey':[['fetchUpcomingMatches']],
        'state':{'data':[{'id':358261,'status':'upcoming'},{'id':358257,'status':'upcoming'}]}}]}}})
    class Client:
        def get(self,url):
            if url in ('https://breakingpoint.gg/matches', 'https://www.vlr.gg/matches/?all=1'):return index
            return page(bad if url.endswith('/358261') else good)
    first=esports_discover.batch('cod',date(2026,12,11),tmp_path,max_details=1,client=Client())
    assert first['errors']==[{'event':'358261','reason':'invalid_event_or_roster'}]
    assert esports_discover.load(tmp_path/'cod',first['checked_at'])==([],[])
    second=esports_discover.batch('cod',date(2026,12,11),tmp_path,max_details=1,client=Client())
    events,players=esports_discover.load(tmp_path/'cod',second['checked_at'])
    assert [e['id'] for e in events]==['cod:breakingpoint:358257']
    assert len(players)==8

def test_cod_team_payload_must_match_match_team_id():
    from sports.new_sports.history import cod_page
    page=cod_page((FIX/'cod_upcoming.html').read_text())
    page['initialMatchState']['team1']['id']=999999
    raw='<script id="__NEXT_DATA__">'+json.dumps({'props':{'pageProps':page}})+'</script>'
    with pytest.raises(ValueError,match='team mismatch'):
        es.cod(raw,AT)


def test_schedule_fact_is_not_available_before_response_arrives(tmp_path,monkeypatch):
    from datetime import datetime,timezone,date,timedelta
    from sports.new_sports import discover,facts
    class Clock(datetime):
        current=datetime(2026,12,11,0,0,tzinfo=timezone.utc)
        @classmethod
        def now(cls,tz=None):return cls.current
    monkeypatch.setattr(discover,'datetime',Clock)
    start='2026-12-11T19:00:00+00:00'
    save(tmp_path/'mlb/offers.json',{'offers':[{'team':'A','start':start}]})
    game={'gamePk':1,'gameDate':start,'status':{'abstractGameState':'Preview'},
          'teams':{'home':{'team':{'id':1,'name':'A'}},'away':{'team':{'id':2,'name':'B'}}}}
    class Client:
        def get(self,url):
            Clock.current+=timedelta(seconds=20)
            if '/schedule?' in url:return json.dumps({'dates':[{'games':[game]}]})
            return json.dumps({'roster':[{'person':{'id':10,'fullName':'Player'}}]})
    discover.batch('mlb',date(2026,12,11),tmp_path,client=Client())
    assert facts.as_of(tmp_path/'mlb','mlb','event','mlb:mlb:1','2026-12-11T00:00:10Z') is None
    stored=facts.as_of(tmp_path/'mlb','mlb','event','mlb:mlb:1','2026-12-11T00:00:20Z')
    assert stored['known_at']=='2026-12-11T00:00:20+00:00'


@pytest.mark.parametrize("sport", ["cod", "valorant"])
def test_placeholder_is_revisited_and_never_graded(tmp_path, sport):
    from datetime import date
    from sports.new_sports.history import cod_page
    from scripts.github_sport_backfill import outcome

    def page(data):
        return '<script id="__NEXT_DATA__">' + json.dumps({'props': {'pageProps': data}}) + '</script>'

    if sport == 'cod':
        good = (FIX/'cod_upcoming.html').read_text(encoding='utf8')
        data = cod_page(good)
        match = data['initialMatchState']
        mid = str(match['id'])
        index = page({'trpcState': {'json': {'queries': [{'queryKey': [['fetchUpcomingMatches']],
            'state': {'data': [{'id': mid, 'status': 'upcoming'}]}}]}}})
        match.update(team1={'record': {}}, team2={'record': {}}, team_1_id=None, team_2_id=None)
        placeholder = page(data)
        broken = page({'initialMatchState': {**match, 'id': 'wrong'}})
    else:
        good = (FIX/'vlr_upcoming.html').read_text(encoding='utf8')
        mid = '795965'
        index = '<a class="match-item" href="/795965/example"></a>'
        placeholder = ('<div class="match-header-date"><span data-utc-ts="2027-01-01 12:00:00"></span></div>'
                       '<div class="match-header-vs-note mod-upcoming"></div>' + '<a class="match-header-link">TBD</a>' * 2)
        broken = placeholder.replace('TBD', 'unknown')

    class Client:
        detail = placeholder
        def get(self, url):
            return index if url in ('https://breakingpoint.gg/matches', 'https://www.vlr.gg/matches/?all=1') else self.detail

    client = Client()
    def collect():
        return esports_discover.batch(sport, date(2026,12,11), tmp_path, client=client)
    first = collect()
    assert first['pending_teams'] == [mid] and not first['errors']
    assert outcome(sport, dict(first, status='collected')) == 'collected'
    assert esports_discover.load(tmp_path/sport, first['checked_at']) == ([], [])
    client.detail = good
    second = collect()
    events, players = esports_discover.load(tmp_path/sport, second['checked_at'])
    assert len(events) == 1 and players
    client.detail = placeholder
    assert esports_discover.load(tmp_path/sport, collect()['checked_at']) == ([], [])
    client.detail = broken
    assert collect()['errors'] == [{'event':mid,'reason':'invalid_event_or_roster'}]


def test_index_pending_is_not_a_detail_request():
    pending=set()
    row=dict(id=12, status="upcoming", team_1_id=None, team1=None)
    data={"trpcState":{"json":{"queries":[{"queryKey":[["fetchUpcomingMatches"]],"state":{"data":[row]}}]}}}
    html='<script id="__NEXT_DATA__">'+json.dumps({"props":{"pageProps":data}})+'</script>'
    esports_discover.targets("cod",html,unresolved=pending)
    assert pending=={"12"}


def test_detail_missing_rotates_but_throttle_stops_batch(tmp_path):
    import requests
    class Client:
        status=404
        def get(self,url):
            if url in ('https://breakingpoint.gg/matches', 'https://www.vlr.gg/matches/?all=1'):
                return ('<a class="match-item" href="/11/a">'+
                        '<div class="match-item-vs-team-name">TBD</div>'*2+
                        '</a><a class="match-item" href="/12/b"></a><a class="match-item" href="/795965/c"></a>')
            assert '/11/' not in url
            if '/12/' in url:
                response=requests.Response()
                response.status_code=self.status
                raise requests.HTTPError(response=response)
            return (FIX/'vlr_upcoming.html').read_text(encoding='utf8')
    client=Client()
    result=esports_discover.batch('valorant',None,tmp_path,client=client)
    assert result['pending_teams']==['11']
    assert result['errors']==[{'event':'12','reason':'detail_unavailable','http':404}]
    assert len(esports_discover.load(tmp_path/'valorant',result['checked_at'])[0])==1
    client.status=429
    with pytest.raises(requests.HTTPError):
        esports_discover.batch('valorant',None,tmp_path,client=client)
