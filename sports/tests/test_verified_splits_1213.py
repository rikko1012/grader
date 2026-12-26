"""Score log, binding, transport, and member regression cases independent of the network."""
from datetime import datetime
import json

import pytest

from scripts.upload_sport_history import upload
from sports.new_sports import automatic, handoff, member_research, split_collect, splits, store


START = "2025-12-10T21:00:00+00:00"
AT = "2025-12-11T21:00:00+00:00"
ASOF = "2025-12-11T22:00:00+00:00"
NEXT = "2025-12-12T21:00:00+00:00"
API = "https://sports.core.api.espn.com/v2/sports/football/leagues/college-football/"
ROOT = API + "events/123/competitions/123"


def _base(sport, pid, stats):
    nhl = sport=="nhl"
    source = "nhl" if nhl else "espn"
    prefix = f"{sport}:{source}:"
    return dict(sport=sport,source=source,player_id=prefix+str(pid),event_id=prefix+"123",
                observed_at=AT,known_at=AT,start=START,team=1 if nhl else "AAA",
                opponent=2 if nhl else "BBB",scope="full_game",stats=stats,
                context=dict(completed=True,role="skater" if nhl else None,opponent_id=2))


def _role(kind, who):
    return {"type":kind,"athlete":{"$ref":API+f"seasons/2025/athletes/{who}?lang=en"},
            "statistics":{"$ref":ROOT+f"/competitors/1/roster/{who}/statistics/0"}}


def _cfb():
    home={"id":"1","homeAway":"home","score":"7","team":{"abbreviation":"AAA"}}
    away={"id":"2","homeAway":"away","score":"0","team":{"abbreviation":"BBB"}}
    comp=dict(id="123",competitors=[home,away],status={"type":{"completed":True}},date=START)
    summary=dict(header=dict(id="123",competitions=[comp]),scoringPlays=[])
    page={"$ref":ROOT+"/plays?limit=500","pageIndex":1,"pageCount":1,"items":[]}
    def play(q, kind, yards=0, score=0, td=False, roles=()):
        k=str(len(page["items"])+1)
        p={"id":k,"$ref":ROOT+"/plays/"+k,"period":{"number":q},"type":{"text":kind},"statYardage":yards,
           "scoringPlay":td,"scoreValue":6 if td else 0,"homeScore":score,"awayScore":0,
           "participants":[_role(*it) for it in roles]}
        page["items"].append(p)
        if td:
            summary["scoringPlays"].append(dict(id=k,homeScore=score,awayScore=0,period={"number":q},
                                                team={"id":"1"},scoringType={"abbreviation":"TD"}))
    play(1,"Sack",-5,roles=[("passer","4")])
    play(1,"Pass Incompletion",roles=[("passer","4")])
    play(1,"End Period")
    play(2,"Pass Reception",13,7,True,[("passer","4"),("receiver","3"),("scorer","3")])
    play(2,"End of Half",score=7)
    play(3,"End Period",score=7)
    play(4,"Rush",4,7,roles=[("rusher","3")])
    play(4,"End of Game",score=7)
    page["count"]=len(page["items"])
    boxes=[_base("cfb","4",dict(rush_att=1,rush_yds=-5,rush_td=0,pass_att=2,pass_cmp=1,pass_yds=13,pass_td=1)),
           _base("cfb","3",dict(rush_att=1,rush_yds=4,rush_td=0,rec=1,rec_yds=13,rec_td=1))]
    return summary,page,boxes


def test_whole_game_evidence_subperiod_zero_negative_and_first_score():
    a,b,c=_cfb()
    qb,wr=splits.football(a,b,c,ASOF)
    assert qb["stats"]=={"q1:pass_yds":0,"q1:pass_td":0,"first_half:pass_yds":13,"first_half:pass_td":1,
                         "q1:rush_yds":-5,"q1:rush_td":0,"first_half:rush_yds":-5,"first_half:rush_td":0,
                         "full_game:first_td_scorer":0,"full_game:rush_rec_td":0,"full_game:longest_completion":13,
                         "full_game:pp_anytime_td":0}
    assert wr["stats"]["full_game:pp_anytime_td"] == 1 and splits.anytime_packet(wr)
    assert wr["stats"]["q1:rec"]==0 and wr["stats"]["first_half:rec_yds"]==13
    assert wr["stats"]["first_half:rec_td"]==wr["stats"]["full_game:first_td_scorer"]==1
    assert wr["stats"]["full_game:rush_rec_td"]==1 and wr["stats"]["first_half:rush_yds"]==0
    assert all(r["known_at"]==ASOF for r in (qb,wr)) and c[0]["known_at"]==AT
    c[0]["stats"]["pass_yds"]=14
    mismatch=splits.football(a,b,c,ASOF)[0]
    assert not any("pass_yds" in k for k in mismatch["stats"])
    assert "full_game:longest_completion" not in mismatch["stats"]
    c[0]["stats"].pop("rush_att")
    assert all(z["player_id"]!=qb["player_id"] for z in splits.football(a,b,c,ASOF))


@pytest.mark.parametrize("mutate",[
   lambda a,b,c:b.update(pageCount=2),
   lambda a,b,c:b["items"].pop(),
   lambda a,b,c:b["items"][0].update(id="2"),
   lambda a,b,c:b.update({"$ref":ROOT.replace("123","234")+"/plays"}),
   lambda a,b,c:b["items"][3].update({"$ref":ROOT+"/plays/65"}),
   lambda a,b,c:b["items"][3].update(period={"number":3}),
   lambda a,b,c:b["items"][3].update(participants=[]),
   lambda a,b,c:a.update(scoringPlays=[]),
   lambda a,b,c:a["header"]["competitions"][0]["status"]["type"].update(completed=False),
   lambda a,b,c:a["header"]["competitions"][0]["competitors"][1].update(score="6"),
   lambda a,b,c:a["scoringPlays"][0].update(team={"id":"2"}),
   lambda a,b,c:a["scoringPlays"][0].update(period={"number":1}),
])
def test_no_derived_facts_from_missing_or_mismatched_play_log(mutate):
    a,b,c=_cfb()
    mutate(a,b,c)
    assert not splits.football(a,b,c,ASOF)


def test_wrong_athlete_or_game_in_participant_ref_is_rejected():
    a,b,c=_cfb()
    b["items"][3]["participants"][0]["statistics"]["$ref"]=ROOT.replace("123","777")+"/competitors/1/roster/4/statistics/0"
    with pytest.raises(ValueError):
        splits.football(a,b,c,ASOF)


def _nhl():
    goal=dict(period=1,periodDescriptor={"number":1,"periodType":"REG"},timeInPeriod="04:10",
              playerId=4,teamAbbrev="AAA",homeScore=1,awayScore=0,strength="pp",assists=[{"playerId":3}])
    game=dict(id=123,gameState="OFF",gameDate="2025-12-10",gameOutcome={"lastPeriodType":"REG"},
              homeTeam=dict(id=1,abbrev="AAA",score=1),awayTeam=dict(id=2,abbrev="BBB",score=0),
              goals=[goal],startTimeUTC=START)
    boxes=[_base("nhl",4,dict(goals=1,assists=0,pp_goals=1,minutes=12,points=1)),
           _base("nhl",3,dict(goals=0,assists=1,pp_goals=0,minutes=13,points=1)),
           _base("nhl",6,dict(goals=0,assists=0,pp_goals=0,minutes=14,points=0))]
    return game,boxes


def test_assists_are_power_play_points_and_first_goal_is_not_goals_total():
    game,boxes=_nhl()
    a,b,c=splits.hockey(game,boxes,AT)
    assert a["stats"]=={"full_game:first_goal_scorer":1,"full_game:power_play_points":1}
    assert b["stats"]=={"full_game:first_goal_scorer":0,"full_game:power_play_points":1}
    assert c["stats"]=={"full_game:first_goal_scorer":0,"full_game:power_play_points":0}
    boxes[1]["stats"]["assists"]=2
    boxes[2]["context"]["role"]="goalie"
    assert splits.hockey(game,boxes,AT)==[a]


@pytest.mark.parametrize("mutate",[
    lambda g:g.update(gameState="LIVE"),
    lambda g:g.update(goals=[]),
    lambda g:g["homeTeam"].update(score=2),
    lambda g:g["goals"][0].update(homeScore=2),
    lambda g:g["goals"][0].update(strength="unknown"),
    lambda g:g["goals"][0].update(assists=[{"playerId":4}]),
    lambda g:g["goals"][0].update(teamAbbrev="XXX"),
])
def test_no_hockey_stats_from_incomplete_scoring_ledger(mutate):
    g,rows=_nhl()
    mutate(g)
    assert not splits.hockey(g,rows,AT)


def test_never_score_shootout_attempt_as_first_goal():
    g,rows=_nhl()
    g.update(gameOutcome={"lastPeriodType":"SO"},goals=[{"periodDescriptor":{"periodType":"SO"}}])
    assert splits.hockey(g,rows,AT)[0]["stats"]=={"full_game:power_play_points":0}


def test_game_log_only_on_matching_current_revision_period_and_availability():
    g,rows=_nhl()
    d=splits.hockey(g,rows,ASOF)
    o={"scope":"full_game","stat":"power_play_points","start":NEXT}
    proof=dict(event_id="nhl:nhl:246",player_id="nhl:nhl:3",source_start=NEXT)
    assert [r["value"] for r in splits.games("nhl",o,proof,rows,d,ASOF)]==[1]
    assert not splits.games("nhl",o,proof,rows,d,AT)
    assert not splits.games("nhl",dict(o,scope="q1"),proof,rows,d,ASOF)
    assert not splits.games("nhl",o,dict(proof,event_id="nhl:nhl:123"),rows,d,ASOF)
    rows[1]["stats"]["assists"]=0
    assert not splits.games("nhl",o,proof,rows,d,ASOF)


def test_automation_only_on_isolated_worker_and_obeys_cooldown(tmp_path,monkeypatch):
    import requests
    from datetime import timezone
    now=datetime.fromisoformat(ASOF).timestamp()
    con=automatic.connect(tmp_path)
    automatic.seed(con,datetime.fromtimestamp(now,timezone.utc).date(),now+999)
    con.commit()
    def blocked(*args,**kwargs):
        res=requests.Response()
        res.status_code=429
        res.headers["Retry-After"]="7200"
        raise requests.HTTPError(response=res)
    monkeypatch.setattr(split_collect,"batch",blocked)
    assert automatic.tick(tmp_path,now=now,sport="nhl",catch_up=True)["status"]=="idle"
    r=automatic.tick(tmp_path,now=now,sport="nhl",catch_up=True,include_splits=True)
    assert r["status"]=="retry_scheduled" and r["retry_at"]>=now+7200
    assert automatic.tick(tmp_path,now=now+1000,sport="nhl",include_splits=True,catch_up=True)["status"]=="idle"
    con.close()


def test_real_collector_cursor_transfer_and_idempotent_replay(tmp_path):
    destination=tmp_path/"render"
    directory=tmp_path/"new_sports"
    s="nhl"
    g,boxes=_nhl()
    store.append(directory/s/"history.db",boxes)
    primary=(directory/s/"history.db").read_bytes()
    class C:
        calls=0
        def get(self,url):
            if "/skater/faceoffwins?" in url:
                self.calls+=1
                return json.dumps({"total":0,"data":[]})
            assert url.endswith("/score/2025-12-10")
            self.calls+=1
            return json.dumps({"currentDate":"2025-12-10","games":[g]})
    c=C()
    now=lambda:datetime.fromisoformat(ASOF)
    assert split_collect.batch(s,None,directory,client=c,clock=now)["new_rows"]==3
    assert split_collect.batch(s,None,directory,client=c,clock=now)["new_rows"]==0 and c.calls==2
    assert (directory/s/"history.db").read_bytes()==primary
    def send(body=None,packet_id=None):
        assert handoff.decode(body)["version"]==2
        handoff.flush(body,tmp_path/"inbox")
        assert not handoff.drain(tmp_path/"inbox",destination)["errors"]
        return handoff.status(body["id"],tmp_path/"inbox")
    assert upload(tmp_path,s,send=send,supplement=True)["uploaded"]==3
    assert upload(tmp_path,s,send=send,supplement=True)["uploaded"]==0
    assert not (destination/s/"history.db").exists()
    assert not (directory/s/"handoff-cursor.json").exists()
    path=destination/s/"splits"/"history.db"
    assert store.history(path,s,boxes[0]["player_id"])[0]["stats"]["full_game:first_goal_scorer"]==1
    assert not store.history(path,s,boxes[0]["player_id"],as_of=NEXT)
    with pytest.raises(ValueError):
        handoff.pack(s,[["r",s,"p","e",splits.SCOPE,"date","time","payload"],
                         ["b",s,"p","e","full_game","date","time","payload"]])


def test_pair_results_reach_member_log_but_never_grades_or_eligibility(tmp_path,monkeypatch):
    g,boxes=_nhl()
    for ix,day in enumerate(("06","08","10")):
        start=START.replace("-10T","-"+day+"T")
        g.update(id=123+ix,startTimeUTC=start)
        for b in boxes:b.update(event_id=f"nhl:nhl:{123+ix}",start=start)
        store.append(tmp_path/"history.db",boxes)
        store.append(tmp_path/"splits"/"history.db",splits.hockey(g,boxes,AT))
    ev=dict(sport="nhl",id="nhl:nhl:900",source="nhl",observed_at=AT,start=NEXT,
            status="scheduled",teams=[dict(id=1,aliases=["AAA"]),dict(id=2,aliases=["BBB"])])
    p=dict(sport="nhl",id="nhl:nhl:3",name="Example",team_id=1,observed_at=AT)
    monkeypatch.setattr(member_research.discover,"load",lambda *args:([ev],[p]))
    offer=dict(sport="nhl",platform="underdog",event_id="nhl:underdog:7",player_id="nhl:underdog:6",
               start=NEXT,player="Example",team="AAA",opponent="BBB",teams=["AAA","BBB"],
               stat="power_play_points",scope="full_game",line=.5)
    row={"offer":offer}
    assert member_research.attach(tmp_path,"nhl",[row],ASOF,50000,2)==1
    assert row["research_log"]["point"]["projection"]==1 and len(row["meetings"])==3
    assert "forecast" not in row and "policy" not in row
    assert member_research.attach(tmp_path,"nhl",[{"offer":dict(offer,scope="q1")}],ASOF,50000,2)==0

def test_longest_completion_requires_an_actual_catch_and_verified_totals():
    a,b,c=_cfb()
    # Q1 pass for 28 and Q2 TD for 13. Neither a sack nor rushing yardage counts.
    b["items"][1].update(type={"text":"Pass Reception"},statYardage=28,
                         participants=[_role("passer","4"),_role("receiver","3")])
    c[0]["stats"].update(pass_cmp=2,pass_yds=41)
    c[1]["stats"].update(rec=2,rec_yds=41)
    qb,wr=splits.football(a,b,c,ASOF)
    assert qb["stats"]["full_game:longest_completion"]==28
    assert "full_game:longest_completion" not in wr["stats"]
    proof=dict(player_id=c[0]["player_id"],event_id="cfb:espn:999",source_start=NEXT)
    offer=dict(scope="full_game",stat="longest_completion",start=NEXT)
    def read():return [g["value"] for g in splits.games("cfb",offer,proof,c,[qb,wr],ASOF)]
    assert read()==[28]
    c[0]["stats"]["longest_completion"]=31
    assert "full_game:longest_completion" not in splits.football(a,b,c,ASOF)[0]["stats"]
    assert read()==[31]
    c[0]["stats"]["pass_cmp"]=0
    assert not read()
    del c[0]["stats"]["longest_completion"]
    assert not read()
    assert "full_game:longest_completion" not in splits.football(a,b,c,ASOF)[0]["stats"]
