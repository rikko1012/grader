"""An operator must be able to recover an export without running another fit."""
from contextlib import closing
import hashlib
import json
import sqlite3

import pytest

from forecast_feedback import quality
from sports.model import quality_backstop as back, shown

NOW = 1797192000
z = back._time


def make(paths, league="nba", n=3, *, missing=None):
    t = NOW - 10800
    snaps = []
    with closing(sqlite3.connect(paths["learning"])) as learn, closing(
            sqlite3.connect(paths["inputs"])) as inp, closing(sqlite3.connect(paths["store"])) as main:
        learn.execute("""CREATE TABLE IF NOT EXISTS scorecard(forecast_id TEXT,league TEXT,stat TEXT,
        event_id TEXT,platform TEXT,line REAL,side TEXT,p_over REAL,p_under REAL,p_push REAL,status TEXT,
        outcome TEXT,value REAL,forecast_at TEXT,settled_at TEXT,model_version TEXT,superseded INTEGER)""")
        inp.execute("""CREATE TABLE IF NOT EXISTS inputs(forecast_id TEXT PRIMARY KEY,league TEXT,
        model_version TEXT,offer_record_id TEXT,row_json TEXT,pmf_lo INTEGER,pmf_json TEXT,artifact_sha TEXT,
        forecast_at TEXT)""")
        main.execute("CREATE TABLE IF NOT EXISTS records(record_id TEXT PRIMARY KEY,kind TEXT,payload TEXT,late INTEGER)")
        stat = "points" if league == "nba" else "rec"
        for i in range(n):
            one = f"{league}-{i//2}"
            fid = f"{league}-f-{i}"
            stamp = z(t-400+i%2)
            rid = f"offer:prizepicks:{one}:r{i%2}:1f"
            # Deliberately disagree on the two revisions. The selection must not prefer a hit.
            row = (fid,league,stat,"eve","prizepicks",1.5,"over",.7,.3,0,"win" if i%2 == 0 else "loss",
                   "over" if i%2 == 0 else "under", 2 if i%2 == 0 else 1,stamp,z(t+950),"sm-1",0)
            learn.execute("INSERT INTO scorecard VALUES (" + ",".join("?"*17) + ")",row)
            r = json.dumps(dict(player_id="ds1:23",start_utc=z(t)))
            inp.execute("INSERT INTO inputs VALUES(?,?,?,?,?,?,?,?,?)",(fid,league,"sm-1",rid,r,1,"[0.3,0.7]","abc",stamp))
            offer = dict(league=league,stat=stat,event_id="eve",player_id="espn:987",line=1.5,
                         platform="prizepicks",scope="full_game",variant="standard",offer_id=one)
            if missing == "scope" and i==1:
                del offer["scope"]
            main.execute("INSERT INTO records VALUES(?,?,?,?)",(rid,"offer",json.dumps(offer),0))
            if missing == "snap" and i==1:
                continue
            snaps.append(dict(forecast_id=fid, record_id=rid, league=league,stat=stat,platform="prizepicks",line=1.5,
                              shown_at=z(t-300),side="over",grade="B",basis="excl_push",chance=.6,
                              offered=[True, True], versions={"sm":"1"}))
        for con in (learn, inp, main):
            con.commit()
    shown.record_as_shown(snaps,z(t-300))


@pytest.fixture
def paths(tmp_path,monkeypatch):
    root = tmp_path/"reports with # and space"
    root.mkdir()
    monkeypatch.setattr(shown,"path",lambda:root/"shown.db")
    monkeypatch.setenv("SCOUT_QUALITY_1213","1")
    monkeypatch.setenv("SPORTS_DAILY_BACKFILL_1213","1")
    return {k:root/(k+".db")for k in ("learning","inputs","store")}


def test_recovery_keeps_latest_and_skips_both_on_repeat(paths):
    for sport in ("nfl","nba"):
        make(paths,sport)
    def hashes():
        return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (*paths.values(),shown.path())}
    old = hashes()
    status = back.recover(paths, at=NOW)
    for s in ("nba","nfl"):
        assert status[s]["state"] == "ready"
        d = quality.read(paths["learning"].parent,s,now=NOW)
        assert d["provenance"]["counts"]["revisions"] == 3
        assert d["seen"] == 2 and d["rejected"] == 0
        assert d["status_counts"] == {"win":1, "loss":1}
        assert d["groups"][0]["scope"] == "full_game"
    assert back.recover(paths,at=NOW+60) == {"nba":{"state":"current"},"nfl":{"state":"current"}}
    assert hashes() == old


@pytest.mark.parametrize("missing",["snap","scope"])
def test_never_resurrect_earlier_hit(paths,missing):
    make(paths, "nfl", missing=missing)
    back.recover(paths,at=NOW)
    report = quality.read(paths["learning"].parent,"nfl",now=NOW)
    assert report["rejected"] == 1 and report["seen"] == 2
    assert report["status_counts"] == {"win":1}


def test_do_not_replace_good_file_on_timeout_or_read_error(paths):
    make(paths)
    back.recover(paths,at=NOW)
    file = quality._file(paths["learning"].parent,"nba")
    prior = file.read_bytes()
    assert back.recover(paths,at=NOW+86400,budget=0)["nba"]["state"]=="deferred"
    assert back.recover(dict(paths,store=paths["store"].with_suffix(".absent")),at=NOW+86400)["nba"]["state"]=="error"
    assert file.read_bytes()==prior


def test_no_forced_recalibration_rollback_and_held_reports(paths,monkeypatch):
    seen=[]
    monkeypatch.setattr(back,"recover",lambda p:seen.append(p))
    ok = dict(ran=False,why="already ran for game-day 2026-12-13")
    for nope in (dict(ran=True),dict(ran=False,why="missing"),dict(ran=False,why="before 10:00 UTC")):
        back.skipped(nope,paths,True)
    back.skipped(ok,paths,False)
    monkeypatch.setenv("SPORTS_DAILY_BACKFILL_1213","0")
    back.skipped(ok,paths,True)
    assert not seen
    monkeypatch.setenv("SPORTS_DAILY_BACKFILL_1213","1")
    back.skipped(ok,paths,True)
    assert seen==[paths]


def test_exact_batch_boundary_and_superseded_corrections(paths):
    make(paths, n=514)
    with closing(sqlite3.connect(paths["learning"])) as learn:
        learn.execute("UPDATE scorecard SET superseded=1 WHERE rowid=514")
        learn.execute("UPDATE scorecard SET status='void', outcome=NULL, value=NULL WHERE rowid=2")
        learn.execute("UPDATE scorecard SET status='unresolved', outcome=NULL, value=NULL WHERE rowid=4")
        learn.execute("UPDATE scorecard SET status='win' WHERE rowid=6")
        learn.commit()
    result = back.recover(paths, at=NOW)["nba"]
    assert result["counts"]["revisions"] == 513 and result["counts"]["last_revision"] == 257
    assert result["counts"]["outcome_mismatch"] == 1
    report = quality.read(paths["learning"].parent, "nba", now=NOW)
    assert report["status_counts"] == {"loss": 253, "win": 1, "pending": 1, "void": 1}


def test_no_placeholder_when_all_receipts_missing(paths):
    make(paths, n=2, missing="snap")
    # Even a permanent absence of the table is not a clean sample of zero.
    assert back.recover(paths, at=NOW)["nba"]["state"] == "error"
    assert quality.read(paths["learning"].parent, "nba", now=NOW)["state"] == "missing"
