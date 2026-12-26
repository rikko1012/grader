"""Execute the complete coverage SELECT on a small offline archive."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

import cs2_hs_coverage as watch

NOW = datetime(2026,12,26,8,tzinfo=timezone.utc)


@pytest.fixture
def db():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.create_function("mod", 2, lambda a,b: None if a is None else a % b)
        conn.executescript("""
            CREATE TABLE match_overview(matchid INTEGER PRIMARY KEY,date,source,forfeited_maps);
            CREATE INDEX match_day ON match_overview(date);
            CREATE TABLE scrape_queue(matchid,status,updated_at,format,score1,score2);
            CREATE TABLE scraper_state(key TEXT PRIMARY KEY,value);
            CREATE TABLE mapstats_pages(mapstatsid,matchid,kind,parser_version);
            CREATE TABLE mapstats_page_status(mapstatsid,kind,not_before);
            CREATE TABLE raw_pages(matchid,earliest_known_at,fetched_at);
            CREATE TABLE matches(matchid,mapid,teamid,score,sideid);
            CREATE TABLE match_maps(matchid,number,mapid,mapstatsid);
            CREATE TABLE maps(mapid,name);
            CREATE TABLE map_rounds(mapstatsid);
            CREATE TABLE player_stats(matchid,mapid,sideid,playerid,teamid,k,d);
            CREATE TABLE map_player_stats(matchid,mapstatsid,sideid,playerid,teamid,k,hs);
            CREATE TABLE map_headshots(matchid,mapstatsid,playerid,k,hs);
            CREATE TABLE feed_map_hs(matchid,number,mapid,playerid,teamid,k,hs,source);
            INSERT INTO match_overview VALUES(1,'2026-12-26','hltv',0);
            INSERT INTO scrape_queue VALUES(1,'done','2026-12-26T05:08:00+00:00','d2',13,11);
            INSERT INTO raw_pages VALUES(1,NULL,'2026-12-26T05:09:00+00:00');
            INSERT INTO matches VALUES(1,4,5,13,0),(1,4,6,11,0);
            INSERT INTO maps VALUES(4,'Dust 2');
            INSERT INTO match_maps VALUES(1,1,4,247019);
        """)
        conn.executemany("INSERT INTO player_stats VALUES(1,4,0,?,?,?,10)",
                         [(i, 5 if i<=5 else 6, 15+i) for i in range(1,11)])
        conn.execute("INSERT INTO map_headshots SELECT 1,247019,playerid,k,7 FROM player_stats")
        yield conn


def rows(db, now=NOW):
    args = watch.parameters(now)
    sql = watch.SQL % {key: ":" + key for key in args}
    sql = sql.replace("json_agg(json_build_array(", "json_group_array(json_array(")
    cur = db.execute(sql, args)
    data = [dict(zip((c[0] for c in cur.description),r)) for r in cur.fetchall()]
    for row in data:
        if row["seen"]:
            row["seen"] = datetime.fromisoformat(row["seen"])
    return data


def inspect(db):
    return watch.summarize(rows(db),NOW)


def partner(db, source="cs2observer"):
    db.execute("INSERT INTO feed_map_hs SELECT 1,1,4,playerid,teamid,k,7,? FROM player_stats",(source,))


def test_primary_coverage_without_auxiliary_pages_or_propositions(db):
    db.execute("INSERT INTO scraper_state VALUES('hs-api:247019','{}')")
    got = inspect(db)
    assert got["counts"]["api_marked"] == 1 and "10 primary rows" in got["note"]
    assert got["level"]=="good" and got["counts"]["primary"]==10 and got["counts"]["covered"]==1
    db.execute("UPDATE map_headshots SET hs=0 WHERE playerid=1")
    assert inspect(db)["level"]=="good"


@pytest.mark.parametrize("source", ["cs2observer","cito"])
@pytest.mark.parametrize("n", [0, 1, 9])
def test_exact_partner_covers_only_confirmed_holes(db, source, n):
    partner(db,source)
    db.execute("DELETE FROM map_headshots WHERE playerid>?",(n,))
    got=inspect(db)
    assert got["level"]=="good" and got["waiting"]==0
    assert got["counts"][source]==10-n and got["counts"]["primary"]==n


@pytest.mark.parametrize("sql", [
    "DELETE FROM feed_map_hs WHERE playerid=4",
    "UPDATE feed_map_hs SET playerid=12 WHERE playerid=5",
    "UPDATE feed_map_hs SET mapid=8",
    "UPDATE feed_map_hs SET number=2",
    "UPDATE feed_map_hs SET matchid=2",
    "UPDATE feed_map_hs SET source='other'",
    "UPDATE feed_map_hs SET source='cito' WHERE playerid=7",
    "UPDATE feed_map_hs SET k=40 WHERE playerid=8",
    "UPDATE feed_map_hs SET teamid=3 WHERE playerid=3",
    "UPDATE feed_map_hs SET hs=30 WHERE playerid=9",
    "UPDATE feed_map_hs SET hs=4 WHERE playerid=1",
    "INSERT INTO map_player_stats VALUES(1,247019,0,9,6,24,5)",
])
def test_partner_must_still_pass_the_actual_settlement_predicate(db, sql):
    db.execute("DELETE FROM map_headshots WHERE playerid=9")
    partner(db)
    db.execute(sql)
    got=inspect(db)
    assert got["level"]=="wrong" and got["due"]==1
    assert got["counts"]["partial"]==got["counts"]["missing_players"]==1


@pytest.mark.parametrize("sql,why", [
    ("DELETE FROM map_headshots","absent"),
    ("DELETE FROM map_headshots WHERE playerid=5","partial"),
    ("UPDATE map_headshots SET matchid=55 WHERE playerid=8","conflict"),
    ("UPDATE map_headshots SET k=777 WHERE playerid=8","conflict"),
    ("UPDATE map_headshots SET hs=-1 WHERE playerid=8","conflict"),
    ("INSERT INTO map_player_stats VALUES(1,247019,0,2,5,17,3)","conflict"),
    ("DELETE FROM player_stats WHERE playerid=3","roster"),
    ("DELETE FROM player_stats","roster"),
    ("UPDATE player_stats SET playerid=4 WHERE playerid=3","roster"),
    ("UPDATE player_stats SET teamid=6 WHERE playerid=3","roster"),
    ("UPDATE player_stats SET d=NULL WHERE playerid=3","roster"),
    ("DELETE FROM match_maps","unlinked"),
    ("UPDATE scrape_queue SET format='bo3',score1=2,score2=0","unlinked"),
    ("DELETE FROM match_maps; DELETE FROM matches","no_maps"),
    ("UPDATE match_maps SET number=3","ambiguous"),
    ("INSERT INTO match_maps VALUES(1,2,4,247020)","ambiguous"),
    ("UPDATE matches SET score=12 WHERE teamid=6","scores"),
    ("INSERT INTO map_rounds VALUES(247019)","rounds"),
])
def test_detect_one_map_even_when_no_offer_is_waiting(db,sql,why):
    db.executescript(sql)
    got=inspect(db)
    assert got["level"]=="wrong" and got["counts"][why]==1 and got["waiting"]==1


@pytest.mark.parametrize("age,level",[(0,"good"),(899,"good"),(900,"look"),(3599,"look"),(3600,"wrong")])
def test_time_runs_from_first_evidence_of_completion(db,age,level):
    db.execute("DELETE FROM map_headshots")
    db.execute("UPDATE raw_pages SET earliest_known_at=?,fetched_at=?",
               ((NOW-timedelta(seconds=age)).isoformat(), NOW.isoformat()))
    got=inspect(db)
    assert got["level"]==level and got["oldest_s"]==age and got["waiting"]==1


@pytest.mark.parametrize("sql", [
    "UPDATE match_overview SET date='2026-12-23'",
    "UPDATE match_overview SET date='2026-12-27'",
    "UPDATE match_overview SET source='cito'",
    "UPDATE match_overview SET forfeited_maps=1",
    "UPDATE scrape_queue SET status='pending'",
])
def test_out_of_scope_matches_do_not_raise_alarms(db,sql):
    db.execute("DELETE FROM map_headshots")
    db.execute(sql)
    assert inspect(db)["waiting"]==0


def test_missing_age_and_overflow_are_never_silent_success(db,monkeypatch):
    db.execute("DELETE FROM map_headshots")
    db.execute("DELETE FROM raw_pages")
    db.execute("UPDATE scrape_queue SET updated_at=NULL")
    assert inspect(db)["level"] == "unknown"
    monkeypatch.setattr(watch, "MAX_MATCHES",1)
    db.executemany("INSERT INTO match_overview VALUES(?,'2026-12-26','hltv',0)", [(2,), (3,)])
    report=inspect(db)
    assert report["level"]=="unknown" and report["truncated"] and report["matches"]==2


def test_one_bounded_read_and_no_db_failure_claims_success():
    class Connection:
        description=[]
        def __init__(self):
            self.calls=0
        def cursor(self):
            return self
        def __enter__(self):
            return self
        def __exit__(self,*_):
            pass
        def execute(self,sql,args):
            self.calls+=1
            assert sql==watch.SQL and "LIMIT %(bound)s" in sql
            assert args==dict(first="2026-12-24",last="2026-12-26",bound=501)
            raise TimeoutError("private address")
    con=Connection()
    report=watch.read(con,NOW)
    assert con.calls==1 and report["level"]=="unknown" and "private" not in repr(report)


def receipt(db):
    roster = [[i,5 if i<=5 else 6,15+i] for i in range(1,11)]
    packed = "".join(f"{p[2]:02}07" for p in roster)
    signature = 0
    for pid, _, kills in roster:
        for x in (pid,kills,7):
            signature = (signature*31+x) % 1000000007
    data = [1,4,1,roster,packed,signature]
    db.execute("INSERT INTO scraper_state VALUES('verified-hs:247019',?)",(json.dumps(data),))
    return data


def test_exact_receipt_and_api_overlap_is_one_verified_map(db):
    data = receipt(db)
    db.execute("INSERT INTO scraper_state VALUES('hs-api:247019','{}')")
    got = inspect(db)
    a = got["archive"]
    assert a["counts"]["receipt"]==1 and a["counts"]["api_only"]==0
    assert a["counts"]["official_missing"]==0 and a["counts"]["overview_missing"]==1
    for private in ("247019",str(data[4]),str(data[5]),"receipt_rows","matchid","playerid"):
        assert private not in json.dumps(got)


@pytest.mark.parametrize("index, value", [(0,2),(1,9),(2,3),(3,[]),(4,"9900"*10),(5,1)])
def test_receipt_rechecks_map_player_kill_and_checksum(db,index,value):
    data = receipt(db)
    data[index] = value
    db.execute("UPDATE scraper_state SET value=?",(json.dumps(data),))
    got = inspect(db)
    assert got["level"]=="good" and got["archive"]["level"]=="wrong"
    assert got["archive"]["counts"]["receipt_conflicts"]==1


def test_invalid_receipt_does_not_block_the_other_checks(db):
    db.execute("INSERT INTO scraper_state VALUES('verified-hs:247019','not-json')")
    assert inspect(db)["archive"]["counts"]["receipt_conflicts"]==1


def test_full_matched_page_wins_over_duplicate_markers(db):
    receipt(db)
    db.execute("INSERT INTO scraper_state VALUES('hs-api:247019','{}')")
    db.execute("INSERT INTO mapstats_pages VALUES(247019,1,'overview',2),(247019,1,'economy',1)")
    db.execute("INSERT INTO map_player_stats SELECT 1,247019,0,playerid,teamid,k,7 FROM player_stats")
    got=inspect(db)["archive"]
    assert got["level"]=="good" and got["counts"]["overview"]==1
    assert got["counts"]["receipt"]==got["counts"]["api_only"]==0
    db.execute("DELETE FROM map_player_stats WHERE playerid=4")
    assert inspect(db)["archive"]["counts"]["overview_missing"]==1


@pytest.mark.parametrize("gate", ["global","page"])
def test_verified_alternate_never_masks_official_absence_or_bypasses_a_pause(db,gate):
    db.execute("DELETE FROM map_headshots")
    partner(db)
    until = (NOW+timedelta(hours=1)).isoformat()
    if gate=="global":
        db.execute("INSERT INTO scraper_state VALUES('refused:overview',?)",(json.dumps(dict(until=until)),))
    else:
        db.execute("INSERT INTO mapstats_page_status VALUES(247019,'overview',?)",(until,))
    sample = rows(db)
    got=watch.summarize(sample,NOW)
    assert got["level"]=="good" and got["counts"]["cs2observer"]==10
    assert got["archive"]["counts"]["partner_only"]==1
    assert got["archive"]["counts"]["official_paused"]==1
    assert got["archive"]["counts"].get("economy_paused",0)==int(gate=="global")
    assert got["archive"]["level"]=="look" and got["archive"]["earliest_retry"]==until
    after = watch.summarize(sample,NOW+timedelta(hours=1))["archive"]
    assert after["counts"]["official_waiting"]==1
    late = watch.summarize(sample,NOW+timedelta(hours=4))["archive"]
    assert late["counts"]["official_late"]==1 and late["level"]=="wrong"


def test_malformed_backoff_is_unknown_and_never_a_denial_or_an_overdue_map(db):
    db.execute("INSERT INTO scraper_state VALUES('refused:overview','broken')")
    result = inspect(db)
    assert result["level"]=="good" and result["archive"]["level"]=="unknown"
    assert result["archive"]["counts"]["official_late"]==0


def test_ordinary_api_import_is_not_official_id_or_receipt_evidence(db):
    db.execute("INSERT INTO scraper_state VALUES('hs-api:247019','{}')")
    result = inspect(db)
    assert result["level"]=="good" and result["archive"]["counts"]["api_only"]==1
    assert result["archive"]["counts"]["official_missing"]==1
