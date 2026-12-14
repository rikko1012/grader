"""Replay already written predictions under exact pregame IDs. No inserts on read."""
from contextlib import closing
import hashlib
import json
import sqlite3
from types import SimpleNamespace

import pytest

from sports import opportunity_evidence as ev
from sports.model import opportunity_shadow as compare
from sports.tests.test_nfl_opportunity_evidence_1213 import seed, FID, MADE


def lookup(root, *, role='admin', more=None):
    q = dict(ids=FID)
    if more is None:
        more = dict(parallel="1")
    return ev.admin(SimpleNamespace(role=role,query=dict(q, **more)),root)


def setup(root, *, row=None, changes=None, against="sm-2", keep=True):
    seed(root, start="2026-11-22T21:00:00Z", with_display=False)
    with closing(sqlite3.connect(root/"canonical.db")) as db:
        f = json.loads(db.execute("SELECT payload FROM records WHERE kind='forecast'").fetchone()[0])
        f["sides_available"] = ["over","under"]
        db.execute("UPDATE records SET payload=? WHERE kind='forecast'", (json.dumps(f),))
        o = {k:f[k] for k in ("league","event_id","player_id","stat","scope","line")}
        o.update(observed_at=MADE,availability="open",promotional=False, known_at=MADE, platform="underdog",
                 sides=[dict(side="over",offered=True),dict(side="under",offered=True)])
        o.update(changes or {})
        db.execute("INSERT INTO records VALUES ('o','offer',0,?)",(json.dumps(o),))
        db.commit()
    if not keep:
        return
    version = compare.profiles()[against][0]
    sid = hashlib.sha256(json.dumps([against,version,"o",MADE]).encode()).hexdigest()[:24]
    data = dict(shadow_id=sid,model_version=against,artifact_sha=version,league="nfl",
                stat=f["stat"],event_id="event",player_id=f["player_id"],offer_record_id="o",
                platform="underdog",line=.5,forecast_at=MADE,event_start="2026-11-22T21:00:00+00:00",
                projection_mean=1.25,p_over=.6,p_under=.4,p_push=0,sides="over,under",factors_json="secret")
    data.update(row or {})
    with closing(sqlite3.connect(root/"model"/"shadow.db")) as db:
        db.execute("""CREATE TABLE shadow_forecasts (shadow_id TEXT PRIMARY KEY,model_version,artifact_sha,
            league, stat, event_id,player_id,offer_record_id,platform,line,forecast_at,event_start,
            projection_mean,p_over,p_under,p_push,sides,factors_json)""")
        db.execute("INSERT INTO shadow_forecasts VALUES ("+",".join("?"*len(data))+")",tuple(data.values()))
        db.commit()


def test_exact_prediction_only_and_disabled_by_request(tmp_path,monkeypatch):
    setup(tmp_path)
    calls = []
    original = ev.pe._ro
    def monitor(stack,p,end):
        calls.append(p.name)
        return original(stack,p,end)
    monkeypatch.setattr(ev.pe,"_ro",monitor)
    assert lookup(tmp_path,role="member")[0]==403
    assert lookup(tmp_path,more={"parallel":"bad"})[0]==400
    assert not calls
    baseline = lookup(tmp_path,more={})[1]
    assert "parallel" not in baseline["rows"][0] and "shadow.db" not in calls
    code, body = lookup(tmp_path)
    assert code==200 and calls.count("shadow.db")==1
    assert not body["release_allowed"] and "secret" not in json.dumps(body)
    row = body["rows"][0].pop("parallel")
    assert body == baseline
    assert row["state"]=="compared" and row["offered"]==["over","under"]
    models=row["models"]
    assert models["sm-2"]["state"]=="paired" and models["sm-2"]["over"]==.6
    assert models["nrm-1"]["state"]=="wrong_version"
    assert models["sn-1"]["state"]==models["sm-nfl-2"]["state"]=="other_market"
    monkeypatch.setenv("SPORTS_ROLE_COMPARE_1214","0")
    assert lookup(tmp_path)[0]==404 and lookup(tmp_path,more={})[0]==200


@pytest.mark.parametrize("wrong",[
    dict(line=1.5), dict(player_id="OTHER"), dict(stat="rush_yds"), dict(league="nba"),
    dict(model_version="sm-3"),dict(artifact_sha="1234"),dict(offer_record_id="wrong"),
    dict(event_id="old"),dict(platform="prizepicks"),dict(event_start="2026-11-22T21:00:01Z"),
    dict(forecast_at="2026-11-20T12:00:01Z"),dict(sides="under")
])
def test_never_merge_nearby_rows(tmp_path,wrong):
    setup(tmp_path,row=wrong)
    assert lookup(tmp_path)[1]["rows"][0]["parallel"]["models"]["sm-2"] == {"state":"identity_mismatch"}


@pytest.mark.parametrize("wrong",[
    dict(p_over=1.2,p_under=-.2),dict(p_under=None),dict(p_push=1,p_over=0,p_under=0),
    dict(p_over=.7),dict(projection_mean=float("inf"))
])
def test_invalid_masses(tmp_path,wrong):
    setup(tmp_path,row=wrong)
    assert lookup(tmp_path)[1]["rows"][0]["parallel"]["models"]["sm-2"]=={"state":"invalid_distribution"}


def test_absent_store(tmp_path):
    setup(tmp_path,keep=False)
    assert lookup(tmp_path)[1]["rows"][0]["parallel"]=={"state":"no_shadow_store"}
    assert not (tmp_path/"model"/"shadow.db").exists()


def test_no_later_clock_fallback(tmp_path):
    setup(tmp_path,row={"shadow_id":"other"})
    assert lookup(tmp_path)[1]["rows"][0]["parallel"]["models"]["sm-2"]=={"state":"no_exact_clock"}


@pytest.mark.parametrize("change, reason",[
    (dict(observed_at="2026-11-20T12:00:01Z"),"late_offer"),
    (dict(known_at="2026-11-20T12:00:01Z"),"late_offer"),
    (dict(sides=[dict(side="under",offered=None)]),"unverified_offer"),
    (dict(sides=[]),"unverified_offer"),(dict(line=9),"no_exact_offer")
])
def test_ineligible_receipt(tmp_path,change,reason):
    setup(tmp_path,changes=change)
    assert lookup(tmp_path)[1]["rows"][0]["parallel"]=={"state":reason}


def test_archived_prediction_never_becomes_a_price(tmp_path):
    setup(tmp_path)
    with closing(sqlite3.connect(tmp_path/"canonical.db")) as db:
        db.execute("DELETE FROM records WHERE kind='offer'")
        db.commit()
        result=lookup(tmp_path)[1]["rows"][0]
        assert result["offer_available"] is False
        assert result["parallel"]["state"]=="prediction_only"
        assert result["parallel"]["models"]["sm-2"]["platform"]=="underdog"
        doc=json.loads(db.execute("SELECT payload FROM records WHERE kind='forecast'").fetchone()[0])
        doc["sides_available"]=["under"]
        db.execute("UPDATE records SET payload=? WHERE kind='forecast'", (json.dumps(doc),))
        db.commit()
        assert lookup(tmp_path)[1]["rows"][0]["parallel"]=={"state":"missing_sides"}
