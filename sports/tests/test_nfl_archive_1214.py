"""Replay the archive as written by sports.pregame_news. No changes to live recommendations."""
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace

import pregame_news
import pytest
from sports import opportunity_evidence as ev
from sports import pregame_news as job

PLAYER = "nfl:player:espn:321"
GAME = "401873111"
START = "2026-11-22T18:00:00Z"
READ = "2026-11-22T16:46:02Z"
AFTER = "2026-11-22T16:46:03Z"
QUERY = dict(players="321,444", game=GAME, start=START)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    path = tmp_path / "pregame_news.db"
    monkeypatch.setenv("SPORTS_NEWS_DB", str(path))
    monkeypatch.setenv("SPORTS_ROLE_REPLAY_1213", "1")
    monkeypatch.setenv("SPORTS_ROLE_CLOCK_1214", "1")
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        db.executescript(pregame_news.SCHEMA)
        yield db


def append(db, kind, payload, event=GAME, at=READ, start=START, pid=PLAYER, scope=None):
    scope = scope or (f"event:nfl:{event}" if event else "league:nfl")
    db.execute("""INSERT INTO news(sport,league,subject,kind,scope,event,observed_at,start_at,content_hash,payload,version)
        VALUES ('sports','nfl',?,?,?,?,?,?,'hash',?,'pgn-1')""",
        (pid, kind, scope, event, at, start, json.dumps(payload)))
    db.commit()


def status(root, role="admin", **query):
    result = ev.admin(SimpleNamespace(role=role, query=dict(QUERY, **query)), root)
    assert "private" not in json.dumps(result)
    return result


def test_game_key_as_written_by_collector_and_clock(db):
    injuries, lineup = job.parse_summary({
        "injuries": [{"team": {"abbreviation": "CHI"}, "injuries": [
            {"athlete": {"id": "321"}, "status": "Out", "details": {"detail": "private"}}]}],
        "rosters": [{"team": {"abbreviation": "CHI"}, "roster": [
            {"athlete": {"id": "321"}, "active": False, "reason": "private"}]}]
    }, "nfl")
    append(db, "game_injury", injuries["321"])
    append(db, "lineup", lineup["321"])
    append(db, "game_injury", {"absent": True}, at=AFTER)
    append(db, "lineup", {"active": True}, event="401873112")
    d = ev._news(db, PLAYER, "nfl:espn:" + GAME, READ)
    assert d == ev._news(db, PLAYER, GAME, READ)
    assert "private" not in json.dumps(d)
    states = {v["kind"]: v for v in d["evidence"]}
    assert states["lineup"]["active"] is False and states["game_injury"]["status"] == "Out"
    assert [v["kind"] for v in ev._news(db, PLAYER, "nfl:espn:" + GAME, AFTER)["evidence"]] == ["lineup"]
    assert ev._news(db, PLAYER, "nba:espn:" + GAME, READ)["state"] == "no_observation"


def test_owner_clock_no_implicit_healthy_no_later_leak(db, tmp_path):
    append(db, "injury", {"espn_date":"2026-11-22T11:00Z", "status":"Questionable", "detail":"private"},
           event="", at="2026-11-12T13:00:00Z", start=None)
    append(db, "game_injury", {"status":"Out", "team":"CHI", "detail":"private"})
    append(db, "lineup", {"active":False})
    append(db, "injury", {"absent":True}, event="", at=AFTER, start=None)
    append(db, "lineup", {"active":True}, at=START)
    append(db, "lineup", {"active":True}, event="401873112")
    append(db, "depth", {"team":"CHI", "depth":0, "role":"RB1"}, event="", start=None, scope="team:nfl:CHI")
    code, doc = status(tmp_path)
    assert code == 200 and doc["release_allowed"] is False
    p, unknown = doc["rows"]
    assert p["subject"] == PLAYER and unknown["state"] == "no_observation"
    assert unknown["changes"] == []
    a = p["changes"]
    assert len(a)==5 and a[0]["reported_at"] == "2026-11-22T11:00Z"
    assert [r["at"] for r in a] == sorted(r["at"] for r in a)
    assert a[-1]["removed"] and a[-1]["at"] == AFTER
    assert all(r["at"] < START for r in a)
    assert next(r for r in a if r["kind"]=="lineup")["active"] is False
    assert next(r for r in a if r["kind"]=="depth")["depth"] == 0
    assert json.dumps(doc).count("private") == 0


def test_conflicting_fixture_and_malformed_news_not_silently_ignored(db, tmp_path):
    append(db, "lineup", {"active":True}, start="2026-11-21T18:00:00Z")
    append(db, "injury", {"status":"Out","detail":"private"*999},event="",start=None,pid="nfl:player:espn:444")
    p,q = status(tmp_path)[1]["rows"]
    assert p["state"] == "schedule_mismatch" and not p["changes"]
    assert q["state"] == "incomplete" and not q["changes"]


def test_params_owner_bounds_and_offline(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORTS_NEWS_DB",str(tmp_path / "missing.db"))
    assert status(tmp_path, "member")[0] == 403
    assert status(tmp_path)[0] == 503 and not list(tmp_path.iterdir())
    for kw in [dict(game="bad"),dict(game="nfl:espn:"+GAME),dict(players="3,3"),dict(players=""),
               dict(players=",".join(map(str,range(1,35)))),dict(players="21,"),
               dict(players=None),dict(start=START[:-1]),dict(start="3000-01-01T00:00:00Z"),
               dict(start="2026-02-30T00:00:00Z"),dict(ids="f"),dict(extra="a")]:
        assert status(tmp_path,**kw)[0] == 400
    monkeypatch.setenv("SPORTS_ROLE_CLOCK_1214", "0")
    assert status(tmp_path)[0] == 404
    monkeypatch.setenv("SPORTS_ROLE_REPLAY_1213","0")
    assert status(tmp_path)[0] == 404


def test_pre_window_state_tie_order_and_separate_confirmation_clock(db, tmp_path):
    append(db, "injury", {"status":"Active"}, event="", at="2026-11-10T00:00:00Z", start=None)
    append(db, "injury", {"status":"Questionable"}, event="", at="2026-11-13T00:00:00Z", start=None)
    append(db, "injury", {"absent":True}, event="", start=None)
    append(db, "injury", {"status":"Out", "espn_date":"2026-11-22T16:15Z"}, event="", start=None)
    values = status(tmp_path)[1]["rows"][0]["changes"]
    assert [v.get("status") for v in values] == ["Questionable",None,"Out"]
    assert values[-1]["at"] == READ and values[-1]["reported_at"] != READ
    assert values[-2]["removed"]


def test_overflow_refuses_partial_timeline(db,tmp_path):
    for _ in range(49):
        append(db,"lineup",{"active":True})
    v=status(tmp_path)[1]["rows"][0]
    assert (v["state"],v["changes"]) == ("truncated",[])


def test_rescheduled_forecast_excludes_old_game_details(db):
    append(db,"game_injury",{"status":"Out"},start="2026-11-22T21:00:00Z")
    d=ev._news(db,PLAYER,"nfl:espn:"+GAME,READ,START)
    assert d["state"]=="schedule_mismatch" and "evidence" not in d
