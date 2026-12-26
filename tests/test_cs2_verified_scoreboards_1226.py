"""Offline replay of one official map plus one recovered map. Scores and map
IDs mirror 2401263. Player identifiers and individual stats are synthetic."""
from datetime import date
import json
import re
import sqlite3
import threading
from types import SimpleNamespace

import pytest

import cs2_late_scores as late
import hltv


MID = 2401263
DAY = "2026-12-26"


class Cursor:
    """Only adapt psycopg parameters. All result checks execute in SQL."""
    def __init__(self, db):
        self.db = db
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql, args):
        self.statements.append(sql)
        if isinstance(args,dict):
            # These fixtures have one resolved player. The only array result
            # is map order, with no forfeited maps in either series.
            assert args["ids"] == [1]
            sql = sql.replace("= ANY(%(ids)s)", "= :pid")
            sql = re.sub(r"%\((\w+)\)s",r":\1",sql)
            sql = re.sub(r"array_agg\((\w+\.\w+) ORDER BY \w+\.\w+\)",r"json_group_array(\1)",sql)
            args = dict(args,pid=1)
        else:
            sql = sql.replace("%s", "?")
        self.cur = self.db.execute(sql, args)

    def fetchall(self):
        rows = self.cur.fetchall()
        if self.cur.description[1][0] == "date":
            rows = [(r[0], date.fromisoformat(r[1]), *r[2:]) for r in rows]
        if len(self.cur.description) == 16:
            rows = [(*r[:14], json.loads(r[14]), r[15]) for r in rows]
        return rows


@pytest.fixture
def cur():
    db = sqlite3.connect(":memory:")
    db.create_function("mod", 2, lambda a,b: None if a is None else a % b)
    db.executescript("""
        CREATE TABLE match_overview(matchid,date,source,forfeited_maps);
        CREATE TABLE matches(matchid,mapid,sideid,teamid,score);
        CREATE TABLE player_stats(matchid,mapid,sideid,playerid,teamid,k,d,rating,adr,kast);
        CREATE TABLE maps(mapid,name);
        CREATE TABLE match_maps(matchid,number,mapid,mapstatsid);
        CREATE TABLE map_headshots(matchid,mapstatsid,playerid,k,hs);
        CREATE TABLE map_player_stats(matchid,mapstatsid,sideid,playerid,teamid,k,hs);
        CREATE TABLE feed_map_hs(matchid,number,mapid,playerid,teamid,k,hs,source);
        CREATE TABLE map_rounds(mapstatsid);
        INSERT INTO match_overview VALUES(2401263,'2026-12-26','hltv',0);
        INSERT INTO maps VALUES(9,'Cache'),(4,'Dust 2');
        INSERT INTO match_maps VALUES(2401263,1,9,247018),(2401263,2,4,247019);
        INSERT INTO matches VALUES(2401263,9,0,5,13),(2401263,9,0,6,7),
                                  (2401263,4,0,5,13),(2401263,4,0,6,11);
    """)
    for pid in range(1, 11):
        team = 5 if pid <= 5 else 6
        for mapid in (9, 4):
            db.execute("INSERT INTO player_stats VALUES(2401263,?,0,?,?,?,15,1,70,60)", (mapid, pid, team, 14+pid))
        db.execute("INSERT INTO map_headshots VALUES(2401263,247018,?,?,7)", (pid, 14+pid))
        db.execute("INSERT INTO feed_map_hs VALUES(2401263,2,4,?,?,?,9,'cs2observer')", (pid, team, 14+pid))
    yield Cursor(db)
    db.close()


def games():
    return [dict(hltv_match=MID, match_id=f"hltv-{MID}", number=i, kills=15, headshots=hs,
                 opponent_id=6, opponent="B", team="A", date=DAY, map=name, source="hltv", rounds=24)
            for i, name, hs in [(1, "de_cache", 7), (2, "de_dust2", None)]]


@pytest.mark.parametrize("source", ["cs2observer", "cito"])
def test_settlement_reports_source_without_mutating_shared_rows(cur, monkeypatch, source):
    cur.db.execute("UPDATE feed_map_hs SET source=?", (source,))
    rows = games()
    assert late.fill(cur, [1], rows)[1] == dict(rows[1], headshots=9, headshot_source=source)
    monkeypatch.setattr(hltv, "_series_rows", lambda *_: rows)
    proof = {}
    original = dict(found=True, maps=["de_cache","de_dust2"], kills=30, headshots=None)
    assert late.pair(cur,[1],MID,original,proof) == 16
    assert proof == {"headshot_sources":["hltv",source], "per_map":[[15,7],[15,9]]}
    assert rows == games()


@pytest.mark.parametrize("statement", [
    "DELETE FROM feed_map_hs WHERE playerid=10",
    "UPDATE feed_map_hs SET playerid=11 WHERE playerid=10",
    "UPDATE feed_map_hs SET source='other'",
    "UPDATE feed_map_hs SET source='cito' WHERE playerid=10",
    "UPDATE feed_map_hs SET k=99 WHERE playerid=2",
    "UPDATE feed_map_hs SET teamid=6 WHERE playerid=2",
    "UPDATE feed_map_hs SET mapid=9",
    "UPDATE feed_map_hs SET number=3",
    "UPDATE feed_map_hs SET matchid=1",
    "UPDATE feed_map_hs SET hs=0",
    "UPDATE feed_map_hs SET hs=99 WHERE playerid=3",
    "UPDATE match_overview SET source='cito'",
    "UPDATE match_overview SET forfeited_maps=1",
    "UPDATE match_maps SET mapstatsid=NULL WHERE number=2",
    "INSERT INTO match_maps VALUES(2401263,3,4,247016)",
    "DELETE FROM player_stats WHERE playerid=5 AND mapid=4",
    "UPDATE player_stats SET k=55 WHERE playerid=5",
    "UPDATE player_stats SET d=NULL WHERE playerid=5",
    "UPDATE player_stats SET teamid=5 WHERE playerid=10; UPDATE feed_map_hs SET teamid=5 WHERE playerid=10",
    "INSERT INTO player_stats VALUES(2401263,4,0,12,5,12,12,1,60,65)",
    "INSERT INTO map_rounds VALUES(247019)",
    "UPDATE matches SET score=12 WHERE teamid=6 AND mapid=4",
    "UPDATE matches SET score=14 WHERE teamid=5 AND mapid=4; UPDATE matches SET score=12 WHERE teamid=6 AND mapid=4",
    "INSERT INTO matches VALUES(2401263,4,0,7,11)",
    "INSERT INTO map_headshots VALUES(2401263,247019,2,16,10)",
    "INSERT INTO map_headshots VALUES(2401263,247019,1,15,10)",
    "INSERT INTO map_player_stats VALUES(2401263,247019,0,2,5,16,10)",
])
def test_reject_incomplete_conflicting_or_unverified_scoreboards(cur, statement):
    cur.db.executescript(statement)
    rows = games()
    assert late.fill(cur,[1],rows) == rows


def test_existing_primary_and_full_round_history(cur):
    cur.db.executemany("INSERT INTO map_rounds VALUES(247019)", [()] * 24)
    cur.db.execute("INSERT INTO map_headshots VALUES(2401263,247019,2,16,9)")
    cur.db.execute("INSERT INTO map_player_stats VALUES(2401263,247019,0,2,5,16,9)")
    cur.db.execute("UPDATE feed_map_hs SET hs=0 WHERE playerid=1")
    assert late.fill(cur,[1],games())[1]["headshots"] == 0
    cur.db.execute("INSERT INTO map_headshots VALUES(2401263,247019,1,15,0)")
    assert late.fill(cur,[1],games()) == games()  # stale cache, do not override official rows


@pytest.mark.parametrize("source", ["cs2observer", "cito"])
def test_v3_history_never_substitutes_a_late_settlement_feed(cur,monkeypatch,source):
    """Actual member SQL, board hits and v3 scrub, before and after a primary result."""
    import hltv_maps
    import two_map_history
    import v3_hltv
    import workspace_api as api

    db=cur.db
    db.execute("UPDATE feed_map_hs SET source=?",(source,))
    db.executescript("""
        ALTER TABLE match_overview ADD COLUMN lan;
        UPDATE match_overview SET lan=1;
        CREATE TABLE teams(teamid,name);
        INSERT INTO teams VALUES(5,'A'),(6,'B');
        CREATE TABLE scrape_queue(matchid,format);
        CREATE TABLE map_vetoes(matchid,step,action,mapid);
        INSERT INTO scrape_queue VALUES(2401263,'bo3'),(2401260,'bo3');
        INSERT INTO matches VALUES(2401263,0,0,5,2),(2401263,0,0,6,0);
        INSERT INTO match_overview VALUES(2401260,'2026-12-25','hltv',0,0);
        INSERT INTO match_maps VALUES(2401260,1,9,247003),(2401260,2,4,247004);
        INSERT INTO matches SELECT 2401260,mapid,sideid,teamid,score FROM matches WHERE matchid=2401263;
        INSERT INTO player_stats SELECT 2401260,mapid,sideid,playerid,teamid,k,d,rating,adr,kast
                                 FROM player_stats WHERE matchid=2401263;
        INSERT INTO map_headshots SELECT 2401260,247003,playerid,k,4 FROM player_stats WHERE matchid=2401260 AND mapid=9;
        INSERT INTO map_headshots SELECT 2401260,247004,playerid,k,6 FROM player_stats WHERE matchid=2401260 AND mapid=4;
    """)
    direct = hltv._series_rows(cur,[1],"2026-01-01")
    assert [r["env"] for r in direct]==["lan","lan","online","online"]
    proof={}
    total=dict(found=True, maps=["de_cache","de_dust2"], kills=30, headshots=None)
    assert late.pair(cur,[1],MID,total,proof)==16
    assert proof["headshot_sources"]==["hltv",source]
    assert direct[1]["headshots"] is None
    monkeypatch.setattr(hltv,"_connect",lambda:SimpleNamespace(cursor=lambda:cur,close=lambda:None))
    monkeypatch.setattr(hltv,"_player_ids",lambda *_:[1])
    monkeypatch.setattr(hltv,"recent_series",lambda *_:hltv._series_rows(cur,[1],"2026-01-01"))
    monkeypatch.setattr(api.workspace_h2h,"board_enabled",lambda:False)
    monkeypatch.setattr(api,"_hits_kick",lambda *_:None)
    srv=SimpleNamespace(hltv=hltv,shared=lambda key,fn,ttl:fn())
    x=dict(id="a",nick="One",team="A",opponent="B",scope="12",prop="hs",line=15.5,
           l10_n=10,l10_over=2,l10_push=0)

    def observe():
        monkeypatch.setattr(api,"_HITS_DOC",dict(body=None,lock=threading.Lock(),at=0,ttl=60))
        hit=json.loads(api._hits_doc(srv,{"index":{("underdog","a"):x}}))["rows"]["underdog|a"]
        history=api._history(srv,x,full=True)
        doc={"record":{"sport":"cs2","offer":{"line":15.5}},"history":{"hltv_series":history["ser"]}}
        public=v3_hltv.scrub(doc)
        assert hit["l10"]==public["history"]["tally"]
        _, maps=hltv_maps._load("One","A","2026-01-01")
        _, pairs=two_map_history._load("One","A","2026-01-01")
        series,_=two_map_history.series_of(pairs)
        return ([g["value"] for g in public["history"]["series"]], hltv_maps.totals(maps)["hs_maps"],
                series[0]["maps"][1]["hs"])

    assert observe()==([10],3,None)
    # A later independently read primary board is authoritative even when the
    # old backup remains in place and differs from the new result.
    db.execute("""INSERT INTO map_headshots SELECT 2401263,247019,playerid,k,11
                  FROM player_stats WHERE matchid=2401263 AND mapid=4""")
    assert observe()==([18,10],4,11)
    assert x["l10_over"]==2 and direct[1]["headshots"] is None
