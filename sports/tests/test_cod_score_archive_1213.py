"""A historical team score can be observed without a publishable player result."""
import json
from contextlib import closing
from datetime import date, timedelta

import pytest
from scripts.github_sport_backfill import outcome
from sports.new_sports import archive, collect, store

DAY=date(2026,12,13)
TOUR=dict(id=178, name="CDC EMEA Cup #13", season_id=2026, enable_bracket_games=False,
          start_date="2026-06-20", end_date="2026-06-21")
SCORE=dict(id=349711, event_id=178, team_1_id=1085, team_2_id=682, best_of=5, winner_id=682,
           team_1_score=0, team_2_score=3, datetime="2026-06-21T13:00:00+00:00",
           deleted_at=None,status="complete")


class Source:
    def __init__(self, **overrides):
        self.detail=dict(SCORE,events=dict(TOUR),games=[])
        self.detail.update(overrides)
        self.tournament=dict(TOUR)
        self.scheduled=dict(SCORE)
        self.calls=0

    def get(self,url):
        if url.endswith('/matches'):
            p={'allEvents':[self.tournament]}
        elif url.endswith('/events/178'):
            p={'event':self.tournament,'matches':[self.scheduled]}
        else:
            self.calls+=1
            p={'initialMatchState':self.detail}
        return '<script id="__NEXT_DATA__">'+json.dumps({'props':{'pageProps':p}})+'</script>'


def test_series_without_player_box_is_visible_revisited_and_never_imputed(tmp_path):
    client=Source()
    for n in (1,2):
        report=archive.batch('cod',DAY,tmp_path,client=client)
        assert client.calls==n
        assert not report['errors'] and report['new_rows']==0 and report['fetched']==1
        score,=report['series_only']
        assert score['event']=='349711' and score['scores']==[0,3] and score['teams']==[1085,682]
        assert score['reason']=='series_score_without_map_boxes'
        with closing(store.open_store(tmp_path/'cod'/'history.db')) as db:
            assert db.execute('SELECT player_rows,problem FROM coverage').fetchall()==[(0,score['reason'])]
            assert db.execute('SELECT count(*) FROM observations').fetchone()[0]==0
        cur=json.loads((tmp_path/'cod'/'cursors'/'event-178.json').read_text())
        assert cur['series_only']['349711']==score
    # A real detail replaces the gap through the normal parser. A subsequent
    # outage cannot clear an old result or pass as a score-only tournament.
    player=dict(player_id=1,team_id=682,match_id=349711,game_id=1,kills=0,player_tag='P')
    game=dict(game_num=1,winner_id=682,id=1,map_id=1,player_stats=[player])
    client.detail['games']=[game]
    report=archive.batch('cod',DAY,tmp_path,client=client)
    assert report['new_rows']==1 and not report.get('series_only')
    assert not json.loads((tmp_path/'cod'/'cursors'/'event-178.json').read_text()).get('series_only')
    client.detail['games']=[]
    assert archive.batch('cod',DAY,tmp_path,client=client)['errors']
    with closing(store.open_store(tmp_path/'cod'/'history.db')) as db:
        assert db.execute('SELECT count(*) FROM observations').fetchone()[0]==1


@pytest.mark.parametrize("change",['bracket','schedule','old_id','same','bad_winner','missing',
                                   'game','recent','wrong_kind','dated','flag','mismatch','wrong_team'])
def test_normal_failures_remain_loud(tmp_path,change,monkeypatch):
    c=Source()
    day=DAY
    if change=='bracket':c.detail['events']['enable_bracket_games']=True
    if change=='schedule':c.scheduled['team_2_score']=2
    if change=='old_id':c.detail['id']=349712
    if change=='same':c.detail['team_1_id']=c.scheduled['team_1_id']=682
    if change=='bad_winner':c.detail['winner_id']=c.scheduled['winner_id']=1085
    if change=='missing':c.detail.pop('games')
    if change=='game':c.detail['games']=[dict(game_num=1,winner_id=682,player_stats=[])]
    if change=='recent':day=date.fromisoformat(TOUR['end_date'])+timedelta(days=6)
    if change=='wrong_kind':c.tournament['name']=c.detail['events']['name']='CDL Major'
    if change=='dated':c.detail['datetime']=c.scheduled['datetime']='2026-06-25T12:00:00Z'
    if change=='flag':monkeypatch.setenv("SCOUT_COD_SERIES_ONLY_1213","0")
    if change=='mismatch':c.tournament['name']='CDC EMEA Cup #14'
    if change=='wrong_team':c.scheduled["team_2_id"]=444
    report=archive.batch('cod',day,tmp_path,client=c)
    assert not report.get('series_only') and report['errors']
    assert outcome('cod',dict(report,status='collected'))=='failed'


@pytest.mark.parametrize("hour,allowed", [(2, True), (10, False)])
def test_na_final_crosses_utc_midnight_without_changing_start(tmp_path,hour,allowed):
    c=Source()
    c.tournament["name"]=c.detail["events"]["name"]="CDC North America Cup #13"
    for m in (c.scheduled,c.detail):
        m.update(best_of=7,team_2_score=4,datetime=f"2026-06-22T{hour:02d}:00:00+00:00")
    report=archive.batch("cod",DAY,tmp_path,client=c)
    assert bool(report.get("series_only")) is allowed
    assert bool(report["errors"]) is not allowed


def test_archive_boundary_does_not_revisit_head_or_skip_it_next_pass(tmp_path):
    seen=[]
    c=Source()
    events=[(f'https://example.test/{i}',dict(SCORE,id=i)) for i in range(100,106)]
    def read(url):
        mid=int(url.rsplit('/',1)[1])
        seen.append(mid)
        c.detail['id']=mid
        return c.get(url)
    from types import SimpleNamespace
    client=SimpleNamespace(get=read)
    path=tmp_path/'cod'/'cursors'/'event-178.json'
    path.parent.mkdir(parents=True)
    # A previous six-match tournament finished by wrapping two matches.
    path.write_text(json.dumps(dict(offset=2)))
    for _ in range(2):
        seen.clear()
        for n in (4,2):
            report=collect.collect("cod",DAY,tmp_path,4,client,target_list=events,
                                   cursor_name='event-178',tournament=TOUR)
            assert report['fetched']==n
            assert report['cycle_complete']==(n==2)
        assert seen==list(range(100,106))
        assert json.loads(path.read_text())['offset']==0


def test_live_empty_box_still_fails(tmp_path):
    r=collect.collect('cod',DAY,tmp_path,1,Source(),target_list=[('url',SCORE)])
    assert r['errors']==[dict(event='349711',reason='completed_event_without_stats')]


@pytest.mark.parametrize("region",["Asia Pacific","Latin America","EMEA","North America"])
def test_completed_regional_cup_is_an_explicit_gap_without_player_coverage(tmp_path,region):
    c=Source()
    c.tournament["name"]=c.detail["events"]["name"]=f"CDC {region} Cup #11"
    c.detail["datetime"]=c.scheduled["datetime"]="2026-06-21T04:00:00+00:00"
    report=archive.batch("cod",DAY,tmp_path,client=c)
    assert not report["errors"] and report["new_rows"]==0
    assert report["series_only"][0]["reason"]=="series_score_without_map_boxes"
    with closing(store.open_store(tmp_path/"cod"/"history.db")) as db:
        assert db.execute("SELECT count(*) FROM observations").fetchone()[0]==0
        assert db.execute("SELECT problem FROM coverage").fetchone()[0]=="series_score_without_map_boxes"
    # The old score does not excuse a partial data page on the next pass.
    c.detail['games']=[{"id": 1, "game_num":1, "player_stats":[]}]
    assert archive.batch("cod",DAY,tmp_path,client=c)["errors"]


@pytest.mark.parametrize("name",["CDC Asia Pacific Finals","CDC Latin America Cup #0","CDL Latin America Cup #1",
                                  "CDC Latin America Cup #1 Qualifier","CDC Other Cup #11"])
def test_region_never_substitutes_for_event_type(tmp_path,name):
    c=Source()
    c.tournament["name"]=c.detail["events"]["name"]=name
    assert archive.batch("cod",DAY,tmp_path,client=c)["errors"]


def final(region, at, best, score):
    c=Source()
    c.tournament["name"]=c.detail["events"]["name"]=f"CDC {region} Cup #11"
    for r in (c.scheduled,c.detail):
        r.update(round_id=1, round=dict(id=1,name="Grand Finals",bracket_side="grand_final",stage="playoffs"),
                 is_tiebreaker=False, winner_next_match_id=None, loser_next_match_id=None,
                 best_of=best,team_1_score=score,team_2_score=4,datetime=at)
    return c


@pytest.mark.parametrize("hour,region,proof,ok",[
    (1,"Latin America",True,True),(3,"Latin America",True,False),
    (1,"Asia Pacific",True,False),(1,"Latin America",False,False)])
def test_cup_grand_final_retains_utc_clock_and_checks_two_rounds(tmp_path,hour,region,proof,ok):
    c=final(region,f"2026-06-22T{hour:02d}:00:00+00:00",7,2)
    if not proof:
        c.detail["round"]["bracket_side"]="upper"
    r=archive.batch("cod",DAY,tmp_path,client=c)
    assert bool(r.get("series_only")) is ok
    assert bool(r["errors"]) is not ok
    if ok:
        assert r["series_only"][0]["start"]==c.detail["datetime"]


@pytest.mark.parametrize("bad",[None,"side","round","games","field","week","bracket","winner","ordinary"])
def test_inconsistent_cup_grand_final_is_quarantined_not_accepted(tmp_path,bad):
    c=final("EMEA","2026-06-21T21:00:00+00:00",5,3)
    if bad=="side":c.detail["team_2_score"]=3
    if bad=="round":c.scheduled.pop("round")
    if bad=="games":c.detail["games"]=[dict(game_num=1,winner_id=682,player_stats=[])]
    if bad=="field":c.scheduled["winner_next_match_id"]=2
    if bad=="week":c.detail["events"]["season_id"]=2024
    if bad=="bracket":c.tournament["enable_bracket_games"]=True
    if bad=="winner":c.scheduled["winner_id"]=c.detail["winner_id"]=1085
    if bad=="ordinary":c.scheduled["team_1_score"]=c.detail["team_1_score"]=4
    r=archive.batch("cod",DAY,tmp_path,client=c)
    assert r["new_rows"]==0
    if bad:
        assert r["errors"] and not r.get("series_only")
        return
    item,=r["series_only"]
    assert item["reason"]=="series_format_conflict" and not r["errors"]
    assert item["declared_best_of"]==5 and item["reported_scores"]==[3,4]
    assert "scores" not in item
    with closing(store.open_store(tmp_path/"cod"/"history.db")) as db:
        assert db.execute("SELECT count(*) FROM observations").fetchone()[0]==0
        assert db.execute("SELECT problem FROM coverage").fetchone()[0]=="series_format_conflict"
    # Corrected publication must be re-read on rotation and reclassified.
    c.scheduled["best_of"]=c.detail["best_of"]=7
    r=archive.batch("cod",DAY,tmp_path,client=c)
    assert r["series_only"][0]["reason"]=="series_score_without_map_boxes"
