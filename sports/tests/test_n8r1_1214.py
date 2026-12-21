"""Additional NBA models must remain isolated from sm-1 and member outcomes."""
import json
import sqlite3
from types import SimpleNamespace

import numpy as np
import pytest

from forecast_feedback import opportunity as op, workload_evidence as evidence
from scripts import opportunity_report
from sports import store
from sports.contracts import SideQuote
from sports.model import forward, fwdrec, n8r1 as trial, nba8, nmr1

AT = "2026-12-15T18:00:00Z"
START = "2026-12-15T20:00:00Z"
PLAYER, EVENT = "nba:espn:42", "nba:espn:54"


def _context(m=35, rate=0.72, usage=0.):
    return dict(ok=True, minutes=m, minutes_base=25, rates=dict(pts=rate,reb=.18,ast=.12),
                x=dict(x_use=usage, x_ast=0, x_fc=0), flags=[],
                components=dict(minutes=dict(value=m),teammates=dict(basis="rotation_state_known")),
                box_known_at="2026-12-14T03:00:00Z",availability_observed_at="2026-12-15T17:59:30Z")


def _src():
    return dict(ew_min=25.,in_pop=True,pos_g="G",mu=dict(pts=19.,reb=5.,ast=7.,stl=1.,blk=.6,tov=2.3))


@pytest.mark.parametrize("stat", list(nba8.MARKETS))
def test_every_joint_or_defensive_market_uses_minutes_and_correlated_distribution(stat):
    joint, p = nba8.load(), nmr1.load()["params"]
    a = trial.joint(stat,_src(),_context(m=16),joint,p)
    b = trial.joint(stat,_src(),_context(m=34),joint,p)
    assert a["mean"] < b["mean"]
    mus = {s:[d["after"]] for s,d in b["components"]["component_rates"].items()}
    assert set(mus) == set(nba8.MARKETS[stat])
    assert np.allclose(b["pmf"],nba8.pmf(joint,stat,mus,"G")[0])
    assert b["pmf"].sum() == pytest.approx(1)
    assert not trial.joint(stat,_src(),dict(ok=False,reason="target_ruled_out"),joint,p)["ok"]
    assert not trial.joint(stat,dict(_src(),in_pop=False),_context(),joint,p)["ok"]


def test_redistribution_once_and_steals_at_prior_rate():
    joint, p = nba8.load(), nmr1.load()["params"]
    c = _context(30,.6,.13)
    new = trial.joint("pra",_src(),c,joint,p)
    assert new["components"]["component_rates"]["pts"]["after"] == pytest.approx(
        nmr1.stat_forecast(c,p,"points")["model_mean"])
    new = trial.joint("stocks",_src(),c,joint,p)
    assert new["model_mean"] == pytest.approx(1.6*30/25)


def _controls(tmp_path, monkeypatch):
    # Native worker writes all eight real control shapes, including the forecast PMF.
    db = tmp_path / "shadow.db"
    monkeypatch.setenv("NBA_STATS8", "0")
    monkeypatch.setenv("NBA_STATS8_SHADOW","1")
    monkeypatch.setenv("RENDER_SERVICE_ID","test-service")
    monkeypatch.setattr(fwdrec,"_now",lambda:"2026-12-15T18:00:04Z")
    events = {EVENT: SimpleNamespace(start_utc=START)}
    u = dict(game_id=EVENT,player_id=PLAYER,team="SEA",opp="BOS",start_utc=START)
    sides = (SideQuote("over",True),SideQuote("under",True))
    offers = {}
    for k in nba8.MARKETS:
        offers[k] = SimpleNamespace(platform="underdog", variant="balanced", scope="full_game",
                                    stat=k,event_id=EVENT, player_id=PLAYER,offer_id="o:"+k,
                                    sides=sides,promotional=False,line=2.5,offered_sides=lambda:["over","under"])
    monkeypatch.setattr(forward,"_target_slate_by_market",
                        lambda *a,**kw:{m:[(m,o)] for m,o in offers.items()})
    logs = [dict(start=f"2026-11-{i:02d}T18:00:00Z",min=25,
                 pts=18,reb=5,ast=7,stl=1,blk=1,tov=3) for i in range(5,22)]
    monkeypatch.setattr(forward,"nba8_logs",lambda *a:(logs,"G"))
    write = forward._nba8_shadow(None,None,AT,{(EVENT,PLAYER):PLAYER},events,path=db)
    assert write["written"] == 8
    parent = SimpleNamespace(art=nmr1.load(),con=True,hcon=None,scon=None,log=None,forecast_at=AT,_ready=True,
                             _core={(EVENT,PLAYER):_context()})
    monkeypatch.setattr(store,"get",lambda _,rid:offers[rid])
    monkeypatch.setattr(store,"row_meta",lambda _,rid:dict(observed_at="2026-12-15T17:59:50Z",revision=2))
    return parent, [u], db, offers


def test_native_controls_are_separate_eligible_and_never_backdated(tmp_path,monkeypatch):
    parent, upcoming, db, _ = _controls(tmp_path,monkeypatch)
    monkeypatch.setenv("SPORTS_SHADOW_N8R1","0")
    assert not trial.run(parent,upcoming,path=db)
    monkeypatch.setenv("SPORTS_SHADOW_N8R1","1")
    result = trial.run(parent,upcoming,path=db)
    assert result["written"] == 8 and result["errors"] == 0, result
    duplicate = trial.run(parent,upcoming,path=db)
    assert duplicate["unchanged"] == 8
    assert evidence.response(tmp_path,"nba",{})[1]["status"] == "no_capture"
    status, page = evidence.response(tmp_path,"nba",{"basis":"history"})
    assert status == 200 and len(page["rows"]) == 8
    report = opportunity_report.evaluate([page],now=op.ts(START))
    assert all(g["pending"]==1 and not g["projection_review"] for g in report["groups"])
    assert all(row["row"]["control"]=="research" and row["row"]["version"].startswith("research:nba8-1:")
               for row in page["rows"])
    parent.forecast_at = "2026-12-15T18:01:00Z"
    assert trial.run(parent,upcoming,path=db)["written"] == 0
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT count(*) FROM shadow_forecasts").fetchone()[0] == 8
        assert con.execute("SELECT count(*) FROM fwd_pending WHERE cohort='n8r1'").fetchone()[0] == 8


def test_current_offers_do_not_repair_unrelated_prior_controls(tmp_path,monkeypatch):
    parent, upcoming, db, offers = _controls(tmp_path,monkeypatch)
    offers["ra"].line = 9
    offers["steals"].event_id = "another"
    offers["stocks"].promotional = True
    offers["blocks"].scope = "first_half"
    offers["pra"].sides = (SideQuote("over",True),SideQuote("under",False))
    future = "2026-12-15T18:03:00Z"
    monkeypatch.setattr(store,"row_meta",lambda _,rid:dict(observed_at=future if rid=="pa" else AT,revision=1))
    r = trial.run(parent,upcoming,path=db)
    assert r["written"] == 2 and r["mismatched"] == 5 and r["future_input"] == 1


def test_protocol_content_matches_export():
    from pathlib import Path
    doc = json.loads((Path(__file__).resolve().parents[2]/"gradecore"/"coverage_1214.json").read_text())
    assert op.digest(doc) == trial.PROTOCOL
    assert evidence.study("nba","history") == ("n8r1",doc["registered"],trial.PROTOCOL)
    assert set(doc["nba8"]["markets"]) == set(nba8.MARKETS)


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
