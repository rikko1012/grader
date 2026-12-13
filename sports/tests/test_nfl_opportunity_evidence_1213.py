"""PG-05B historical evidence must fail closed even without a retained quote."""
from contextlib import closing
import hashlib
import json
import sqlite3
from types import SimpleNamespace

import pytest

from sports import opportunity_evidence as ev
from sports.model import shown
import pregame_news


FID = "fc-" + "a"*24
OTHER = "fc-" + "b"*24
MADE = "2026-11-20T12:00:00Z"
EARLY = "2026-11-20T11:55:00Z"
LATE = "2026-11-20T12:00:01Z"


@pytest.fixture(autouse=True)
def isolated_archive(tmp_path,monkeypatch):
    monkeypatch.setenv("SPORTS_NEWS_DB", str(tmp_path/"pregame_news.db"))


def read(folder, ids=FID, *, role="admin"):
    return ev.admin(SimpleNamespace(role=role, query={"ids":ids}), folder)


def seed(folder, tamper=None, start="2026-11-22T21:00:00Z", with_display=True):
    m = folder/"model"
    m.mkdir()
    x = dict(position="QB", l3_snap=0, l6_targets=None, start_utc=start, player_id="gsis-31",
             arbitrary="do-not-return", team="ABC")
    version = "ds-1:"+hashlib.sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()[:16]
    if tamper:
        x.update(tamper)
    f = dict(forecast_id=FID, league="nfl", model_version="sm-1", scope="full_game",
             event_id="event", player_id="nfl:player:espn:33", stat="rush_att", line=.5,
             forecast_at=MADE, data_version=version, artifact_version="sm-1:aa", offer_snapshot_ids=["o"])
    with closing(sqlite3.connect(folder/"canonical.db")) as db:
        db.execute("CREATE TABLE records (record_id TEXT PRIMARY KEY,kind TEXT,late INTEGER,payload TEXT)")
        db.execute("INSERT INTO records VALUES (?,'forecast',0,?)", (FID,json.dumps(f)))
        db.commit()
    with closing(sqlite3.connect(m/"forecasts.db")) as db:
        db.execute("""CREATE TABLE inputs (forecast_id TEXT PRIMARY KEY, model_version TEXT,
                     league TEXT,market TEXT,forecast_at TEXT,offer_record_id TEXT,artifact_sha TEXT,
                     row_json TEXT, pmf_lo INTEGER, pmf_json TEXT)""")
        db.execute("INSERT INTO inputs VALUES (?,'sm-1','nfl','rush_att',?,'o','aa',?,0,'[0.99,0.01]')",
                   (FID, MADE, json.dumps(x)))
        db.commit()
    if with_display:
        with closing(sqlite3.connect(m/"shown.db")) as db:
            db.execute(shown.AS_SCHEMA)
            db.execute("""INSERT INTO shown_as (forecast_id,record_id,platform,league,stat,line,kind,source,
                          side,grade,chance,basis,p_push,shown_at,written_at)
                          VALUES (?,'o','underdog','nfl','rush_att',0.5,'first','board',
                          'under','A',.99,'excl_push',0,?,?)""", (FID, LATE, LATE))
            db.commit()


def test_news_cuts_off_at_forecast_and_does_not_dump_vendor_data(tmp_path):
    seed(tmp_path)
    with closing(sqlite3.connect(tmp_path/"pregame_news.db")) as db:
        db.executescript(pregame_news.SCHEMA)
        for kind, at, data in (("depth", EARLY, dict(team="ABC", depth=2, name="do-not-return")),
                                ("depth", LATE, dict(team="ABC", depth=1)),
                                ("injury", EARLY, dict(status="Q")),
                                ("injury", MADE, dict(absent=True))):
            db.execute("""INSERT INTO news(sport,league,subject,kind,scope,observed_at,content_hash,payload,version)
                        VALUES ('sports','nfl','nfl:player:espn:33',?,'ABC',?,'hash',?,'1')""",
                       (kind,at,json.dumps(data)))
        db.commit()
    code, doc = read(tmp_path, FID+","+OTHER)
    assert code == 200 and doc["release_allowed"] is False
    assert "do-not-return" not in json.dumps(doc)
    a,b = doc["rows"]
    assert a["forecast_id"] == FID and a["state"] == "verified_input"
    assert a["features"]["l3_snap"] == 0 and "l6_targets" not in a["features"]
    assert a["support"]["under"] == .99 and not a["offer_available"]
    assert a["news"]["evidence"] == [dict(kind="depth", at=EARLY, depth=2, team="ABC")]
    assert a["display_first"]["chance"] == .99
    assert b == {"forecast_id":OTHER, "state":"forecast_offline"}


def test_no_report_never_means_no_injury(tmp_path):
    seed(tmp_path, with_display=False)
    d = read(tmp_path)[1]["rows"][0]
    assert d["news"] == {"state":"archive_missing"} and d["display_first"] is None


@pytest.mark.parametrize("kw,state", [
    ({"tamper":{"l3_snap":1}}, "unverified_features"),
    ({"start":MADE}, "not_pregame"),
])
def test_tamper_and_clock(tmp_path,kw,state):
    seed(tmp_path,**kw)
    result = read(tmp_path)[1]["rows"][0]
    assert result["state"] == state and "features" not in result


def test_admin_and_size_guards(tmp_path,monkeypatch):
    assert read(tmp_path,role="member")[0] == 403
    for ids in (None,"",FID+",",FID+","+FID,FID.upper(),"x",",".join(f"fc-{i:024x}" for i in range(17))):
        assert read(tmp_path,ids)[0] == 400
    assert read(tmp_path)[0] == 503 and not any(tmp_path.iterdir())
    monkeypatch.setenv("SPORTS_ROLE_REPLAY_1213","0")
    assert read(tmp_path)[0] == 404
