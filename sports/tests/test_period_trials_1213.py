"""PG-09 using real compact stores and an isolated provider fixture. No betting outcomes."""
import hashlib
import json
import math
import time
from contextlib import closing
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sports import api_model, config
from sports.new_sports import member, store, splits, period_model as m, period_trials as t
from sports.new_sports.period_outcomes import numeric

NOW=m.instant("2026-12-13T21:23:00Z")
PLAYER="nhl:nhl:12"
EVENT="nhl:nhl:g"


def date(hours=0):
    return (NOW+timedelta(hours=hours)).isoformat()


def nhl(value, eid=EVENT, start=3, seen=7):
    return dict(sport="nhl",source="nhl",event_id=eid,player_id=PLAYER,name="Real Fixture",scope="full_game",
                team=3,opponent=6,stats={"plus_minus":value},start=date(start),
                context={"completed":True},observed_at=date(seen),known_at=date(seen))


def setup(root):
    d=root/"nhl"
    store.append(d/"history.db",[nhl(v,"nhl:nhl:"+str(i),-24*i,-24*i+6)for i,v in enumerate([2,-1,0,1],1)])
    ev=dict(id=EVENT,start=date(3),status="scheduled",observed_at=date(),sport="nhl",source="nhl",
            teams=[dict(id=3,aliases=["NYR"]),dict(id=6,aliases=["BOS"])])
    person=dict(id=PLAYER,team_id=3,name="Real Fixture",sport="nhl",observed_at=date())
    o=dict(start=date(3),sport="nhl",platform="prizepicks",offer_id="prop",player="Real Fixture",
           player_id="nhl:prizepicks:p",event_id="nhl:prizepicks:e",team="NYR",opponent="BOS",
           observed_at=date(),variant="standard",line=0,sides={"over":{},"under":{}},
           stat="plus_minus",scope="full_game",revision="a"*64)
    row=member._bare_row("nhl",member.row_id("nhl","prizepicks","prop"),o,NOW)
    row['offer']['teams'] = ["NYR","BOS"]
    lines=[["nhl:nhl:"+str(i),date(-24*i),6,v]for i,v in enumerate([2,-1,0,1],1)]
    point=m.history_point.estimate([(g[0],g[1],g[-1])for g in lines],EVENT,before=date())
    row["research_log"]=dict(player_id=PLAYER,event_id=EVENT,stat="plus_minus",scope="full_game",point=point,games=lines)
    row["meetings"]=deepcopy(lines)
    doc=dict(schema=member.SCHEMA,sport="nhl",rows=[row],feeds={},built_at=date())
    (d/member.SNAPSHOT_NAME).write_text(json.dumps(doc))
    return doc,([ev],[person])


def get(owner="admin",**kw):
    return api_model.admin_model(SimpleNamespace(role=owner,rest="period-evidence",query={"sport":"nhl",**kw}))


def test_protocol_immutable():
    raw=(Path(__file__).parents[2]/"docs"/"PG09-uncovered-markets.md").read_text(encoding="utf-8")
    assert hashlib.sha256(raw.encode()).hexdigest()==m.PROTOCOL


def test_capture_and_revisions(tmp_path,monkeypatch):
    monkeypatch.setattr(config,"DATA_DIR",tmp_path)
    root=tmp_path/"new_sports"
    assert get("member")[0]==403 and get()[1]["top"]==0 and not root.exists()
    doc,fixtures=setup(root)
    running=lambda:t.run_one(root,"nhl",time.monotonic()+3,clock=lambda:NOW,known=fixtures)
    result=running()
    assert result["pass"]["recorded"]==1
    assert not running()["pass"]
    assert json.loads((root/"nhl"/member.SNAPSHOT_NAME).read_bytes())==doc
    status,d=get()
    assert status==200 and not d["release"] and d["top"]==1 and d["last"]==0
    val=d["rows"][0]["record"]
    assert not {"side","grade","stake","slip_ok"}&val.keys()
    assert val["predictions"]["h2h_n"]==4 and val["predictions"]["reference"]["tie_rate"]>0
    assert val["predictions"]["p1"]==doc["rows"][0]["research_log"]["point"]
    assert val["issued_at"]==date()
    assert get(after="1")[0]==400 and get(last="-1",top="1")[0]==400
    assert get(top="1",last="0",after="1")[1]["rows"]==[]
    for step,raw,expected in ((8,nhl(0),0),(10,nhl(-1,seen=10),-1),
                              (12,nhl(-1,seen=12,start=3.5),None),(14,nhl(-1,seen=14),-1)):
        store.append(root/"nhl"/"history.db",[raw])
        cut=NOW+timedelta(hours=step)
        assert t.run_one(root,"nhl",time.monotonic()+4,clock=lambda:cut)["corrections_or_results"]==1
        assert get()[1]["rows"][0]["outcome"]==expected
        assert get(top="1",last="0")[1]["rows"][0]["status"]=="pending"
    assert get()[1]["last"]==4 and get(top="1",last="1")[1]["rows"][0]["outcome"]==0
    assert get(top="1",last="3")[1]["rows"][0]["status"]=="revision_or_start"


@pytest.mark.parametrize("issue",["forecast","stat","scope","role","clock","duplicate","sides","stale","combos",
                                  "title","future","conflict","identity","reference","malformed","log","stopped"])
def test_do_not_guess(tmp_path,issue):
    doc,fixtures=setup(tmp_path)
    row=doc["rows"][0]
    o=row["offer"]
    if issue=="forecast":row["forecast"]={}
    if issue=="stat":o["stat"]="points"
    if issue=="scope":o["scope"]="first_half"
    if issue=="role":fixtures[1][0]["team_id"]=9
    if issue=="clock":fixtures[0][0]["start"]=date(3.1)
    if issue=="duplicate":row["research_log"]["games"][2]=row["research_log"]["games"][0]
    if issue=="sides":o["sides"]={"more":{}}
    if issue=="stale":o["observed_at"]=date(-1)
    if issue=="combos":o["variant"]="goblin"
    if issue=="title":o["sport"]="cfb"
    if issue=="future":fixtures[1][0]["observed_at"]=date(1)
    if issue=="conflict":
        alt=deepcopy(row)
        alt["offer"]["sides"]["over"]["multiplier"]=1.5
        doc["rows"].append(alt)
    if issue=="identity":row["research_log"]["player_id"]="nhl:nhl:13"
    if issue=="reference":row["research_log"]["point"]["projection"]+=1
    if issue=="malformed":o["line"]=True
    if issue=="log":row["research_log"]["games"][0][-1]+=1
    end=time.monotonic()+(3 if issue!="stopped" else -1)
    with closing(t.ledger(tmp_path/"test.db"))as db:
        stats=t.acquire(db,tmp_path/"nhl",doc,end,clock=lambda:NOW,known=fixtures)
        assert not stats.get("recorded") and sum(stats.values())==len(doc["rows"])


def test_discrete_masses():
    for result,line in (([-1,0,1],0),([1,0,0],.5),([18.25,19,22.5],18.25)):
        p=m.distribution(result,line,4)
        assert 0 < p["over_given_decision"] < 1 and 0 <= p["tie_rate"] < 1 and 0 < p["effective"] <=3
    assert m.distribution([0,0,0],0,8)["over_given_decision"] is None
    assert m.target("plus_minus",-1) and m.target("minutes",21.57)
    assert not m.target("first_goal_scorer",2) and not m.target("sacks",-1)
    assert not m.target("pass_yds",False) and not m.target("pass_yds",math.inf)


def f2(sport,stat,scope="full_game",combo=False):
    src=m.SOURCES[sport]
    return dict(sport=sport,stat=stat,scope=scope,issued_at=date(),start=date(3),
                event=f"{sport}:{src}:g",players=[f"{sport}:{src}:{n}"for n in range(1,3 if combo else 2)],
                team="3",opponent="6",title=11,team_tag="ALA",opponent_tag="FOO")


def item(rec,scope,person=0):
    obs=dict(sport=rec["sport"],source=m.SOURCES[rec["sport"]],event_id=rec["event"],
             player_id=rec["players"][person],start=date(3),scope=scope,team=3,opponent=6,
             context={"completed":True},observed_at=date(6),known_at=date(6),_revision="hash",stats={})
    if rec["sport"]=="cfb":
        obs.update(team="ALA",opponent="FOO")
        obs["context"]["opponent_id"]="6"
    if rec["sport"]=="cod":
        pos=int(scope[-1])
        obs["context"].update(map_id=pos+12345,map_position=pos,best_of=5,title_id=11)
        obs["stats"].update(kills=10*pos+person,deaths=9)
    return obs


def final(r,gs,ds=None,scores=None):
    return numeric(r,gs,ds or [],scores or {},date(9))


@pytest.mark.parametrize("scope",["q1","first_half"])
def test_cfb_split_signed_zeros_team_and_full_revision(scope):
    rec=f2("cfb","rush_yds",scope)
    whole=item(rec,"full_game")
    whole["stats"]["rush_yds"]=199
    detail=item(rec,splits.SCOPE)
    detail["context"]["base"]=splits.binding(whole)
    assert final(rec,[whole])["status"]=="missing_split"
    assert final(rec,[whole],[detail])["result"] is None
    for x in (0,-6,21):
        detail["stats"][scope+":rush_yds"]=x
        assert final(rec,[whole],[detail])["result"]==x
    assert final(rec,[whole],[detail,detail])["status"]=="ambiguous"
    whole["stats"]["rush_yds"]=200
    assert final(rec,[whole],[detail])["status"]=="split_revision"
    whole["context"]["opponent_id"]="wrong"
    assert final(rec,[whole],[detail])["status"]=="teams"


def test_first_scorer_is_not_multiple_counts():
    rec=f2("nhl","first_goal_scorer")
    whole=item(rec,"full_game")
    detail=item(rec,splits.SCOPE)
    detail["context"]["base"]=splits.binding(whole)
    for value,expect in [(2,None),(1,1),(0,0),(False,None)]:
        detail["stats"]["full_game:first_goal_scorer"]=value
        assert final(rec,[whole],[detail])["result"]==expect


@pytest.mark.parametrize("problem,reason",[("dnp","did_not_play"),("future","revision_or_start"),("title","game_version"),
                                               ("differentmap","missing_maps_or_score"),("sides","teams")])
def test_cod_combo_same_team_two_players_and_versions(problem,reason):
    r=f2("cod","combo_kills","maps1_2",True)
    observations=[item(r,"map"+str(pos),p)for pos in (1,2)for p in (0,1)]
    assert final(r,observations)["result"]==62
    assert final(r,observations[:-1])["result"] is None
    wrong=observations[-1]
    if problem=="dnp":wrong["context"]["did_not_play"]=True
    if problem=="future":wrong["known_at"]=date(10)
    if problem=="title":wrong["context"]["title_id"]=12
    if problem=="differentmap":wrong["context"]["map_id"]=900
    if problem=="sides":wrong.update(team=6,opponent=3)
    assert final(r,observations)["status"]==reason


def test_aggregate_kd_not_per_map_average():
    r=f2("cod","kd_ratio","map3")
    observed=[item(r,"map"+str(i))for i in range(1,4)]
    observed[0]["stats"]["deaths"]=3
    assert final(r,observed)["result"]==30/9
    assert final(r,observed[:2])["result"] is None
    r["scope"]="series"
    score={r["event"]:dict(n=3,checked=date(8),teams=[3,6],best_of=5,start=r["start"])}
    assert final(r,observed)["result"] is None
    assert final(r,observed,scores=score)["result"]==60/21
    score[r["event"]]["checked"]=date(10)
    assert final(r,observed,scores=score)["result"] is None


def test_off_and_clock_control(tmp_path,monkeypatch):
    monkeypatch.setenv("SPORTS_PERIOD_TRIAL","0")
    assert t.run(tmp_path)["status"]=="off"
    assert not list(tmp_path.iterdir())
    monkeypatch.setenv("SPORTS_PERIOD_TRIAL","1")
    assert t.run(tmp_path,seconds=.02)["status"]=="inactive"
    monkeypatch.setattr(t,"utcnow",lambda:t.WATCH_TO)
    assert t.run(tmp_path)["status"]=="inactive"


def test_optional_worker_rotates_past_missing_sport_and_binds_expiry(tmp_path,monkeypatch):
    monkeypatch.setattr(t,"utcnow",lambda:NOW)
    monkeypatch.setenv("SPORTS_PERIOD_TRIAL","1")
    seen=[]
    monkeypatch.setattr(t,"run_one",lambda _,sport,deadline:seen.append(sport) or {"status":"no_history"})
    for _ in range(3):
        t.run(tmp_path)
    assert set(seen)==set(m.SOURCES)
    doc,fixtures=setup(tmp_path)
    times=iter([NOW,NOW+timedelta(minutes=6)])
    with closing(t.ledger(tmp_path/"proof.db"))as db:
        assert t.acquire(db,tmp_path/"nhl",doc,time.monotonic()+3,clock=lambda:next(times),known=fixtures)["expired"]==1
        assert not db.execute("select * from predictions").fetchall()


def test_pregame_uses_first_offer_only(tmp_path):
    doc,fixtures=setup(tmp_path)
    row=doc["rows"][0]
    o=row["offer"]
    o["sides"]={"over":{"multiplier":1.09}}
    with closing(t.ledger(tmp_path/"test.db"))as db:
        def capture():
            return t.acquire(db,tmp_path/"nhl",doc,time.monotonic()+3,clock=lambda:NOW,known=fixtures)
        assert capture()["recorded"]==1
        o["sides"]["over"]["multiplier"]=1.99
        assert capture()["retained"]==1
        o["sides"]["under"]={"multiplier":.92}
        assert capture()["recorded"]==1
        o["line"]+=1.5
        assert capture()["recorded"]==1
        first=t.unpack(db.execute("SELECT data FROM predictions ORDER BY seq LIMIT 1").fetchone()[0])
        assert first["sides"]=={"over":{"multiplier":1.09}}


def test_busy_unknown_or_full_do_not_change_live_data(tmp_path,monkeypatch):
    doc,fixtures=setup(tmp_path)
    running=lambda:t.run_one(tmp_path,"nhl",time.monotonic()+3,clock=lambda:NOW,known=fixtures)
    monkeypatch.setattr(t,"ROOM_MB",10**12)
    assert running()=={"status":"reserve"}
    monkeypatch.setattr(t,"ROOM_MB",0)
    monkeypatch.setattr(t,"SOFT_MB",0)
    assert running()["pass"]["limit"]==1
    assert json.loads((tmp_path/"nhl"/member.SNAPSHOT_NAME).read_bytes())==doc
