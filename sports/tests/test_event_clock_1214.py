"""End-to-end as-of proofs for the opportunity comparison, kept out of grading."""
import sqlite3
from datetime import datetime, timezone

import pytest

from forecast_feedback import event_clock as ec, opportunity as op, workload_evidence as api
from scripts.opportunity_report import evaluate

T = op.ts(op.REGISTERED)+300
ISO = op.iso
IDS = {"soccer":"esp.1:soccer:espn:esp.1:2:2", "tennis":"atp:atp:espn:atp:1:2",
       "lol":"lol:series:42","dota":"313","cs2":"hltv:42"}


def key(sp):
    return IDS.get(sp,sp+":"+ec.SOURCES[sp]+":123")


@pytest.fixture(autouse=True)
def source(monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID","clock-test")
    monkeypatch.setattr(op, "MIN_FREE", 0)


def seed(root,sp):
    row=op.prediction(sport=sp,event=key(sp),player="p",stat="stat",period="full",platform="underdog",
        offer="1",revision="a",line=3.5,base=3,model="base",variant="candidate",baseline_at=ISO(T-10),
        known=ISO(T-1),start=ISO(T+1200),ref="entry",result=op.estimate(4),
        quote=("standard",["over","under"],ISO(T-12)))
    op.write(root, [row], clock=lambda:T, budget=1.)


def settle(root,sp):
    op.write(root,outcomes=[op.resolution(sp,"entry",4,ISO(T+2400))],clock=lambda:T+2700,budget=1.)


def view(root,sp):
    status, data=api.response(root,sp,{})
    assert status==200
    return data


def unverified(root,sp):
    summary=evaluate([view(root,sp)],now=T+4000)
    group,=summary["groups"]
    assert not group["automatic_release"] and not group["projection_review"]
    return group["timing_unconfirmed"]


def event(sp, **kwargs):
    return dict({"sport":sp,"source":ec.SOURCES[sp],"id":key(sp),"start":ISO(T+1200),
                 "status":"scheduled","observed_at":ISO(T+400)}, **kwargs)


@pytest.mark.parametrize("sp",sorted(set(ec.SOURCES)-ec.FIRST))
def test_official_pregame_after_seal_reaches_report_without_editing_forecast(tmp_path,sp):
    seed(tmp_path,sp)
    before = view(tmp_path,sp)["rows"][0]
    assert ec.log_schedule(tmp_path,sp,[event(sp)],clock=lambda:T+450)==1
    assert ec.log_schedule(tmp_path,sp,[event(sp)],clock=lambda:T+490)==0
    settle(tmp_path,sp)
    assert unverified(tmp_path,sp)==0
    after = view(tmp_path,sp)["rows"][0]
    assert (before["digest"],before["row"])==(after["digest"],after["row"])


@pytest.mark.parametrize("change",[
    {"id":"nhl:nhl:234"},{"source":"other"},{"observed_at":ISO(T-1)},{"observed_at":ISO(T)},
    {"observed_at":ISO(T+600)},{"sport":"mlb"},{"status":"live"},{"start":ISO(T+1500)},
    {"observed_at":None},{"id":"nhl:nhl:"},
])
def test_identity_clock_and_lock_are_mandatory(tmp_path,change):
    seed(tmp_path,"nhl")
    ec.log_schedule(tmp_path,"nhl",[event("nhl",**change)],clock=lambda:T+500)
    settle(tmp_path,"nhl")
    assert unverified(tmp_path,"nhl")==1


def test_changed_start_and_clock_corrections_are_never_silently_selected(tmp_path):
    seed(tmp_path,"cfb")
    for t,offset in [(200,1600),(800,1200)]:
        e=event("cfb",observed_at=ISO(T+t),start=ISO(T+offset))
        assert ec.log_schedule(tmp_path,"cfb",[e],clock=lambda:T+t+1)==1
    settle(tmp_path,"cfb")
    assert unverified(tmp_path,"cfb")==1


def test_cs2_scrape_time_does_not_become_worker_time(tmp_path):
    seed(tmp_path,"cs2")
    class Cur:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,q):
            assert 'scraped_at' in q and 'live IS FALSE' in q
        def fetchall(self):
            utc=lambda t:datetime.fromtimestamp(t,timezone.utc)
            return [(42,utc(T+1200),False,utc(T-400)),(42,utc(T+1200),True,utc(T+50))]
    class Conn:
        def cursor(self):return Cur()
        def close(self):pass
    assert ec.hltv_clock(tmp_path,Conn,clock=lambda:T+150)==1
    settle(tmp_path,"cs2")
    assert unverified(tmp_path,"cs2")==1


def series(**kw):
    return dict({"number":1,"series_id":"313","id":"37","timing_verified":True,"started_at":ISO(T+1250),
                 "ended_at":ISO(T+2280),"observed_at":ISO(T+2330)},**kw)


@pytest.mark.parametrize("kw,expected", [({},0),({"timing_verified":False},1),
    ({"number":2},1),({"started_at":ISO(T-90)},1),({"series_id":"325"},1),({"ended_at":ISO(T+2370)},1)])
def test_actual_first_game_only(tmp_path,kw,expected):
    seed(tmp_path,"dota")
    ec.game_clocks(tmp_path,"dota",[series(**kw)],clock=lambda:T+2480)
    settle(tmp_path,"dota")
    assert unverified(tmp_path,"dota")==expected


def test_clock_cannot_be_inserted_retroactively(tmp_path):
    seed(tmp_path,"dota")
    settle(tmp_path,"dota")
    assert ec.game_clocks(tmp_path,"dota",[series()],clock=lambda:T+2800)==1
    assert unverified(tmp_path,"dota")==1


def test_lol_requires_actual_map_one_with_duration(tmp_path):
    seed(tmp_path,"lol")
    with sqlite3.connect(tmp_path/"center.db") as con:
        con.execute("CREATE TABLE c_games(sid,gid,game_n,length_s,start_utc,remake,chronobreak)")
        for n,length,remake in ((2,30,0),(1,0,0),(1,30,1),(1,30,0)):
            con.execute("INSERT INTO c_games VALUES(?,?,?,?,?,?,0)", (key("lol"),"g",n,length,ISO(T+1240),remake))
        assert ec.lol(con,clock=lambda:T+2460)==1
    settle(tmp_path,"lol")
    assert unverified(tmp_path,"lol")==0


def test_expansion_provider_must_be_a_prematch_singles_or_soccer_fixture(tmp_path,monkeypatch):
    seed(tmp_path,"tennis")
    m={"status":"scheduled","competition":"atp","event_id":"atp:espn:atp:1:2",
       "start":ISO(T+1200),"source_status":"STATUS_SCHEDULED"}
    original=ec.log_schedule
    monkeypatch.setattr(ec,"log_schedule",lambda *a:original(*a,clock=lambda:T+500))
    assert ec.expansion(tmp_path,"tennis",[dict(m,source_status="STATUS_SUSPENDED")],ISO(T+490))==0
    assert ec.expansion(tmp_path,"tennis",[m],ISO(T+490))==1
    settle(tmp_path,"tennis")
    assert unverified(tmp_path,"tennis")==0
    report=view(tmp_path,"tennis")
    report["rows"][0]["result"]["timing"]["source"]["event"]="elsewhere"
    with pytest.raises(ValueError,match="witness"):
        evaluate([report],now=T+4000)


def test_off_switch_full_and_unavailable_do_not_block_grading(tmp_path,monkeypatch):
    assert ec.log_schedule(tmp_path,"nhl",[event("nhl")])==0 and not (tmp_path/op.FILE).exists()
    seed(tmp_path,"nhl")
    monkeypatch.setenv("SCOUT_OPPORTUNITY_CLOCKS","0")
    assert ec.log_schedule(tmp_path,"nhl",[event("nhl")],clock=lambda:T+600)==0
    monkeypatch.delenv("SCOUT_OPPORTUNITY_CLOCKS")
    monkeypatch.setattr(op,"MIN_FREE",10**20)
    assert ec.log_schedule(tmp_path,"nhl",[event("nhl")],clock=lambda:T+600)==0
    assert ec.record("schedule",tmp_path,"nhl",[None]) == {"added":0}
    def unavailable(*args,**kwargs):
        raise sqlite3.OperationalError("busy")
    monkeypatch.setattr(ec,"_persist", unavailable)
    assert ec.record("schedule",tmp_path,"nhl",[event("nhl")]) == {"error":"OperationalError"}
    monkeypatch.setattr(op,"MIN_FREE",0)
    settle(tmp_path,"nhl")
    assert unverified(tmp_path,"nhl")==1
