"""Private prospective workload export, result corrections and reporting."""
import copy
import json
import sqlite3
from types import SimpleNamespace

import pytest

from forecast_feedback import opportunity as op, workload_evidence as api
from scripts.opportunity_report import evaluate
from sports.model import fwdrec

T = op.ts(op.REGISTERED) + 3600
NOW = T + 5000


@pytest.fixture(autouse=True)
def source(monkeypatch):
    monkeypatch.setenv("RENDER_SERVICE_ID", "fixture-render-service")


def _row(i=0, abstain=False, sport="cs2", model="cm-2"):
    return op.prediction(sport=sport, event=f"event{i}", player=f"player{i}",
                         stat="kills", period="maps1_2", platform="prizepicks",
                         offer=f"p{i}", revision="v1", line=18.5,
                         base=20, model=model, variant="new-1", baseline_at=op.iso(T-10),
                         known=op.iso(T-5), start=op.iso(T+1000), ref=i+1,
                         result=op.skip("missing_maps") if abstain else op.estimate(22),
                         quote=("standard", ["over","under"], op.iso(T-15)))


def _page(path, sport="cs2", **kwargs):
    status, data = api.response(path, sport, kwargs)
    assert status == 200, data
    return data


def _batch(path, *, wrong=False):
    # A real fr-1 schema. Two rows cross a page boundary.
    records = []
    with sqlite3.connect(path/"shadow.db") as c:
        c.executescript(fwdrec.schema("rvs2"))
        for i in range(2):
            r = dict(_row(i, model="sm-1"), sport="nfl", issued=op.iso(T),
                     environment="production", stat="rush_att", period="full_game", baseline_forecast_id=f"f{i}",
                     raw_baseline_over=.90, raw_candidate_over=.57)
            r.pop("ref")
            records.append(r)
            c.execute("INSERT INTO rvs2_rows(row_id,batch_id,seq,row_json) VALUES (?,?,?,?)",
                      (f"id{i}", "b", i, json.dumps(r)))
            v = {k:r[k] for k in op.IDENTITY + ("protocol","line","version","candidate_version","issued",
                                                   "baseline_forecast_id")}
            v.update(timing_unresolved=False, scheduled_start_changed=False, scheduled_start=r["start"],
                     actual_start=dict(not_started_seen_at=op.iso(T+500)), available=op.iso(T+1800),
                     actual=18, status="played", sealed=op.iso(T+2))
            if wrong:
                v["revision"] = "v2"
            c.execute("INSERT INTO fwd_results VALUES(?,?,?,?,?,?,?,?)",
                      ("rvs2", f"id{i}", r["event"], r["stat"], op.iso(T+1900),"played",0,json.dumps(v)))
        dg = op.digest(dict(registered=op.REGISTERED, sealed=op.iso(T+2), forecasts=records))
        c.execute("INSERT INTO rvs2_seals(batch_id,registered,sealed,digest,n) VALUES (?,?,?,?,?)",
                  ("b",op.REGISTERED,op.iso(T+2),dg,2))


def test_snapshot_pins_pairs_results_and_keeps_abstentions(tmp_path, monkeypatch):
    monkeypatch.setattr(api,"LIMIT",1)
    op.write(tmp_path, [_row(),_row(1,True)], clock=lambda:T)
    op.write(tmp_path, outcomes=[op.resolution("cs2",i,22,op.iso(T+1200)) for i in (1,2)],
             clock=lambda:T+1400)
    a = _page(tmp_path)
    # Same instant and page key collisions, a new observation, and two corrections.
    op.write(tmp_path,[dict(_row(2), start=op.iso(T+4000))],
             [op.resolution("cs2",i,20,op.iso(T+1600)) for i in (1,2)],
             clock=lambda:T+1700, budget=2)
    b = _page(tmp_path, cursor=a["next"])
    assert not b["next"] and a["next"]
    report = evaluate([a,b],now=NOW)
    g, = report["groups"]
    assert g["mae"] == {"line":3.5,"candidate":1.0,"baseline":2.0}
    assert g["unavailable"] == {"missing_maps":1} and g["changed_played"] == 1
    assert g["timing_unconfirmed"] == 2 and not g["projection_review"]
    assert not g["probability_review"] and not g["automatic_release"]
    assert api.response(tmp_path,"dota",{"cursor":a["next"]})[0] == 400
    assert api.response(tmp_path,"cs2",{"cursor":"partial?"})[0] == 400
    monkeypatch.setattr(api,"LIMIT",48)
    fresh = _page(tmp_path)
    assert len(fresh["rows"]) == 3
    updated, = evaluate([fresh],now=NOW)["groups"]
    assert updated["pending"] == 1 and updated["mae"]["baseline"] == 0
    with pytest.raises(ValueError,match="incomplete"):
        evaluate([a],now=NOW)


def test_underdog_balanced_is_normal_only_when_two_sided_and_not_a_promo():
    o = SimpleNamespace(line=4.5, platform="underdog", variant="balanced",
                        sides=[SimpleNamespace(side=s,offered=True) for s in ["over","under"]])
    assert not fwdrec._quote(o)["_offer_flags"]
    o.sides[1].offered = False
    assert fwdrec._quote(o)["_offer_flags"] == ["one_sided_offer"]
    o.sides[1].offered = True
    o.promotional = True
    assert fwdrec._quote(o)["_offer_flags"] == ["nonstandard_offer"]
    o.promotional, o.variant = False, "alternate"
    assert fwdrec._quote(o)["_offer_flags"] == ["nonstandard_offer"]


def test_native_batch_integrity_mixed_versions_and_raw_chances(tmp_path,monkeypatch):
    _batch(tmp_path)
    monkeypatch.setattr(api,"LIMIT",1)
    a = _page(tmp_path,"nfl")
    b = _page(tmp_path,"nfl",cursor=a["next"])
    g, = evaluate([a,b],now=NOW)["groups"]
    assert g["played"] == 2 and g["timing_unconfirmed"] == 0
    assert g["raw_decisive_diagnostics"]["baseline"]["extreme_85"]["hit"] == 0
    assert not g["probability_review"] and g["actual_entry_roi"] is None
    bad = copy.deepcopy(b)
    bad["rows"][0]["row"]["candidate_version"] = "v2"
    with pytest.raises(ValueError,match="changed batch"):
        evaluate([a,bad],now=NOW)
    with pytest.raises(ValueError,match="incomplete batch"):
        evaluate([b],now=NOW)


def test_incorrect_result_revision_rejected(tmp_path):
    _batch(tmp_path,wrong=True)
    with pytest.raises(ValueError,match="unmatched result"):
        evaluate([_page(tmp_path,"nfl")],now=NOW)


def test_pages_are_private_fixed_source_and_read_only(tmp_path):
    req = SimpleNamespace(query={"sport":"cfb","basis":"history"}, role="member")
    assert api.sports(req,tmp_path)[0] == 403
    req.role = "admin"
    assert api.sports(req,tmp_path)[1]["status"] == "no_capture"
    assert list(tmp_path.iterdir()) == []
    folder = tmp_path/"new_sports"/"cfb"
    folder.mkdir(parents=True)
    op.write(folder,[_row(sport="cfb",model="research:history-p1")],clock=lambda:T)
    status, page = api.sports(req,tmp_path)
    assert status == 200 and page["status"] == "ok"
    g, = evaluate([page],now=NOW)["groups"]
    assert "Independent history control only" in g["projection_holds"]
    req.query = {"sport":"cfb"}
    assert api.sports(req,tmp_path)[1]["status"] == "no_capture"
    for sport in ["cs2","../../","lol","dota",""]:
        req.query = {"sport":sport}
        assert api.sports(req,tmp_path)[0] == 400
    assert api.response(tmp_path,"nba",{"basis":"history"})[1]["status"] == "no_capture"
    assert api.response(tmp_path,"nba",{"basis":"unregistered"})[0] == 400
    assert api.response(tmp_path,"cs2",{"basis":"history"})[0] == 400


def test_changed_record_rejected_even_at_valid_cursor(tmp_path):
    op.write(tmp_path, [_row()], clock=lambda:T)
    with sqlite3.connect(tmp_path/op.FILE) as db:
        for trigger, in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='pairs'").fetchall():
            db.execute("DROP TRIGGER "+trigger)
        db.execute("UPDATE pairs SET receipt='corrupt'")
    assert api.response(tmp_path,"cs2",{})[0] == 409


def test_local_receipts_are_never_production_evidence(tmp_path, monkeypatch):
    monkeypatch.delenv("RENDER_SERVICE_ID")
    op.write(tmp_path, [_row()], clock=lambda:T)
    res = evaluate([_page(tmp_path)], now=NOW)
    assert not res["groups"] and res["excluded"] == {"non_production": 1}


def test_void_and_skipped_do_not_turn_into_losses(tmp_path):
    op.write(tmp_path, [_row(),_row(1)], clock=lambda:T)
    op.write(tmp_path, outcomes=[op.resolution("cs2",1,None,op.iso(T+1200),void=True),
                                 op.resolution("cs2",2,None,op.iso(T+1200),pending=True)],
             clock=lambda:T+1400)
    g, = evaluate([_page(tmp_path)],now=NOW)["groups"]
    assert (g["played"],g["voids"],g["pending"]) == (0,1,1)
    assert g["mae"]["candidate"] is None
