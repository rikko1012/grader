"""Private evidence uses distinct membership and market records. No fabricated control."""
import pytest
from forecast_feedback import workload_evidence as evidence
from scripts import opportunity_report as report
from scripts.private_comparisons import rivals
from sports.model import fwdrec, nmr1, nop1
from sports.tests.test_nop1 import (hist, news, world, _call, START, SEEN, TEST_REG, ODUNZE)
from sports.tests.test_market_rivals_1214 import trial, row, quote, base, db, KICK, AT


def test_market_attachments_are_frozen_in_first_seal_only(monkeypatch,tmp_path):
    monkeypatch.setenv("RENDER_SERVICE_ID","unit-test")
    monkeypatch.setenv("SPORTS_MARKET_RIVALS","1")
    monkeypatch.setattr(fwdrec, "_now",lambda:AT)
    rec=nmr1.Recorder(None,None,AT,path=tmp_path/"shadow.db",art={"sha":"fake"})
    rec.rivals=trial(rec.con)
    target=quote(stat="points")
    rec.rivals.quotes[("e0","p0","points")]=[
        ("r-"+k,quote(k,stat="points"),None,None)for k in ("fanduel","betrivers")]
    control=base(projection_mean=27.1,forecast_at=AT,forecast_id="b0",artifact_version="sm1:a",
                 p_over=.58,p_under=.42,p_push=0.)
    pending=[("r0",target,dict(game_id="game",player_id="p0"),KICK,
              dict(ok=False,reason="no_game_data"),control,dict(observed_at=AT,revision=1))]
    assert rec._write("points",pending)==1
    rec.rivals.quotes.clear()
    assert rec._write("points",pending)==0
    assert rec.close()["market_rivals"]["consensus"]==1
    code,page=evidence.response(tmp_path,"nba",{})
    assert code==200
    assert page["rows"][0]["row"]["rivals"]["estimates"]["market"]==.5
    g=report.evaluate([page],now=2e9)["groups"][0]
    assert g["market_comparison"]["cohorts"][0]["coverage"]=={"priced":1}
    assert g["pending"]==1 and g["projection_review"] is False
    page["rows"][0]["row"]["rivals"]["estimates"]["market"]=.7
    with pytest.raises(ValueError,match="changed batch"):
        report.evaluate([page],now=2e9)


def test_scored_market_rivals_require_verified_outcome_and_fresh_market(db):
    r=row()
    trial(db).attach(r,quote(),base())
    played=dict(verified=True,status="played",actual=29,sealed=AT)
    summary=rivals([(r,played),(r,dict(played,verified=False)),(r,dict(played,actual=25.5)),
                    (r,dict(played,sealed="2026-12-15T10:31:00Z"))])["cohorts"][0]
    comparison=summary["vs_independent"]["market"]
    assert comparison["rival"]["decisions"]==1
    assert comparison["control"]["brier"]==pytest.approx(.42**2)
    assert comparison["rival"]["brier"]==.25
    assert comparison["brier_delta"]["ci95"] is None
    assert summary["coverage"]["expired_before_seal"]==1


def test_line_control_has_no_grade_or_sm1_baseline(tmp_path,monkeypatch,hist,news,world):
    monkeypatch.setenv("RENDER_SERVICE_ID","test-control")
    out,_,path=_call(tmp_path,monkeypatch,world,hist,news)
    assert out["written"]==7
    assert evidence.study("nfl","line")==("nop1",nop1.REGISTRATION,nop1.PROTOCOL)
    assert evidence.response(tmp_path,"nba",{"basis":"line"})[0]==400
    _,page=evidence.response(tmp_path,"nfl",{"basis":"line"})
    # Frozen unit fixture predates registration. The actual reader must reject it.
    with pytest.raises(ValueError,match="incomplete batch"):
        report.evaluate([page],now=2e9)
    monkeypatch.setattr(report,"study",lambda *_:("nop1",TEST_REG,nop1.PROTOCOL))
    data=report.evaluate([page],now=2e9)
    assert data["selected"]==9 and data["automatic_release"] is False
    assert all(x["played"]==0 and x["counts"]["pending"] for x in data["groups"])
    facts=dict(status="final",start_utc=START,final_at="2026-11-03T04:30:00Z",
               not_started=dict(seen_at="2026-11-02T20:10:00Z",record_id="s",observed_at=SEEN,
                                status="scheduled",start_utc=START),
               first_live=dict(observed_at="2026-11-03T01:20:00Z",record_id="l",status="in_progress"))
    monkeypatch.setattr(fwdrec,"_event_facts",lambda *_:facts)
    monkeypatch.setattr(fwdrec,"_stat_result",lambda con,sport,event,player,stat:
                        ("void",None,"2026-11-03T05:00:00Z",[],"did_not_play")if player.endswith(ODUNZE)else
                        ("played",5.0,"2026-11-03T05:00:00Z",["src"],None))
    assert nop1.settle(None,now="2026-11-03T06:00:00Z",path=path)["played"]==8
    _,page=evidence.response(tmp_path,"nfl",{"basis":"line"})
    scored=report.evaluate([page],now=2e9)
    assert all(x['comparison']=='line_only' and x['actual_entry_roi'] is None and
               x['projection_review'] is False and 'baseline' not in x for x in scored['groups'])
    assert sum(x["counts"].get("void",0) for x in scored["groups"])==1
    assert sum(x["played"] for x in scored["groups"]) in {6,7}  # the held quarterback/receiver depends on evidence
    page["rows"][0]["result"]["player"]="wrong-player"
    with pytest.raises(ValueError,match="unmatched result"):
        report.evaluate([page],now=2e9)
