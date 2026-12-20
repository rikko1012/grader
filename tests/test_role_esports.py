from contextlib import closing
from datetime import datetime, timezone
import sqlite3
from types import SimpleNamespace

import pytest

import role_esports as m
import workspace_lol


NOW = datetime(2026, 12, 20, tzinfo=timezone.utc).timestamp()


def test_lol_role_averages_read_off_slate_ids(tmp_path):
    path = tmp_path / "lol.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
        CREATE TABLE meta(k,v);
        CREATE TABLE c_series(sid,first_game_utc,n_games,status,ff,nullified);
        CREATE TABLE c_games(gid,sid,game_n,remake,ff);
        CREATE TABLE c_player_games(gid,pid,sid,start_utc,game_n,role,kills,assists,deaths,cs);
        """)
        db.execute("INSERT INTO meta (k,v) VALUES('merged:old','\"b\"')")
        for i in range(1, 16):
            sid = f"s{i}"
            at = f"2026-12-{i:02d}T10:00:00Z" if i != 15 else "2024-01-01T10:00:00Z"
            db.execute("""INSERT INTO c_series(sid,first_game_utc,n_games,status,ff)
                          VALUES(?,?,?,?,?)""", (sid, at, 2, "scheduled" if i == 14 else "complete", int(i == 13)))
            for n in (1, 2):
                gid = f"{sid}-{n}"
                db.execute("INSERT INTO c_games(gid,sid,game_n,remake) VALUES(?,?,?,?)", (gid, sid, n, i == 12))
                for pid, role, k in [("a", "Bot", i), ("b", "Bot", 0), ("c", "Top", 100), ("old", "Bot", 99)]:
                    if pid == "b" and i != 1:
                        continue
                    db.execute("""INSERT INTO c_player_games(gid,pid,sid,start_utc,game_n,role,kills,assists,deaths)
                                  VALUES(?,?,?,?,?,?,?,?,?)""", (gid, pid, sid, at, n, role, k, 4, 2))
        db.commit()
    result = m.build(SimpleNamespace(LOL_CENTER=tmp_path), "lol", NOW)
    assert result["players"]["p" + workspace_lol._hash("old")] == "ADC"
    markets = result["cohorts"]["ADC"]["markets"]
    assert markets["kills|maps12"] == dict(avg=6.5, players=2, games=11)
    assert markets["kills|maps13"]["avg"] == 6.5  # a completed 2-0
    assert "kills|maps13_three" not in markets
    assert "fantasy_points|map1" not in markets  # CS missing
    assert m.market_key(dict(sport="lol", event={"best_of":5},
                             market=dict(stat="kills", period="maps13"))) == "kills|maps13_three"


def test_hltv_query_complete_maps_only_and_stat_roles(monkeypatch):
    import server
    import cs2_roles
    import role_display
    monkeypatch.setattr(cs2_roles, "card_role", lambda *a, **k: {"role":"Support"})
    monkeypatch.setattr(role_display, "cs2_label", lambda *a, **k: "IGL · " + a[-1]["role"])
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
        CREATE TABLE match_overview(matchid,date,forfeited_maps);
        CREATE TABLE scrape_queue(matchid,format,status,score1,score2);
        CREATE TABLE match_maps(matchid,mapid,mapstatsid,number);
        CREATE TABLE player_stats(playerid,matchid,mapid,teamid,sideid,k);
        CREATE TABLE matches(matchid,mapid,teamid,sideid,score);
        CREATE TABLE players(playerid,name);
        CREATE TABLE teams(teamid,name);
        CREATE TABLE map_headshots(playerid,mapstatsid,hs);
        CREATE TABLE map_rounds(mapstatsid);
        INSERT INTO players VALUES(1,'Nickname');
        INSERT INTO teams VALUES(3,'A');
        INSERT INTO match_overview VALUES(1,'2026-12-19',0);
        INSERT INTO scrape_queue VALUES(1,'bo3','done',2,0);
        INSERT INTO match_maps VALUES(1,4,21,1),(1,7,22,2);
        INSERT INTO matches VALUES(1,4,3,0,13),(1,4,2,0,9),(1,7,3,0,13),(1,7,2,0,10);
        INSERT INTO player_stats VALUES(1,1,4,3,0,15),(1,1,7,3,0,20);
        INSERT INTO map_headshots VALUES(1,21,8);
        """)
        def query():
            args = ("2025-12-20", "2026-12-20")
            old = m._roll("cs2", db.execute(m._CS2.replace("%s", "?"), args), float("inf"), srv=server)
            result = m._compact(db.execute(m._compact_sql().replace("%s", "?"), args), float("inf"), server)
            assert old == result
            return result
        players, cohorts = query()
        assert players == {"nickname":"IGL"}
        stats = cohorts["IGL"]["markets"]
        assert stats["kills|maps12"] == dict(avg=35, players=1, games=1)
        assert stats["hs|map1"]["avg"] == 8 and "hs|maps12" not in stats
        assert "kills|maps13" not in stats
        db.execute("INSERT INTO map_rounds VALUES(22)")
        assert "kills|maps12" not in query()[1]["IGL"]["markets"]
        db.execute("DELETE FROM map_rounds")
        for mid in range(2, 15):
            db.execute("INSERT INTO match_overview VALUES(?,'2026-12-19',0)", (mid,))
            db.execute("INSERT INTO scrape_queue VALUES(?,'bo1','done',1,0)", (mid,))
            db.execute("INSERT INTO match_maps VALUES(?,4,?,1)", (mid, 100+mid))
            db.execute("INSERT INTO matches VALUES(?,4,3,0,13),(?,4,2,0,9)", (mid, mid))
            db.execute("INSERT INTO player_stats VALUES(1,?,4,3,0,?)", (mid, mid))
            if mid % 2 == 0:
                db.execute("INSERT INTO map_headshots VALUES(1,?,?)", (100+mid, mid//2))
        data = query()[1]["IGL"]["markets"]
        assert data["kills|map1"]["avg"] == 9.5
        assert data["hs|map1"]["games"] == 8 and data["kills|maps12"]["avg"] == 35
        # Actual HLTV single-map queue rows store a map slug and round scores.
        db.execute("UPDATE scrape_queue SET format='d2',score1=13,score2=9 WHERE matchid=14")
        assert query()[1]["IGL"]["markets"] == data
        db.execute("UPDATE scrape_queue SET score1=12 WHERE matchid=14")
        assert query()[1]["IGL"]["markets"]["kills|map1"]["avg"] == 8.5
        db.execute("UPDATE scrape_queue SET format='mrg',score1=13,score2=9 WHERE matchid=1")
        assert "kills|maps12" not in query()[1]["IGL"]["markets"]
        # Older completed matches have no format or series scores. Each
        # finished map still has its number, score pair and player data.
        db.execute("UPDATE scrape_queue SET format=NULL,score1=NULL,score2=NULL WHERE matchid=1")
        assert query()[1]["IGL"]["markets"]["kills|maps12"]["avg"] == 35
        db.execute("UPDATE matches SET score=12 WHERE matchid=1 AND mapid=7 AND teamid=3")
        assert "kills|maps12" not in query()[1]["IGL"]["markets"]
        db.execute("UPDATE match_overview SET forfeited_maps=1")
        assert query() == ({}, {})


def test_dota_period_and_offered_scoring():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
        ATTACH DATABASE ':memory:' AS dota;
        CREATE TABLE dota.players(player_id,role);
        CREATE TABLE dota.game_players(player_id,map_id,kills,deaths,assists,last_hits);
        CREATE TABLE dota.games(series_id,map_id,number);
        CREATE TABLE dota.series(series_id,ended_at,status);
        INSERT INTO dota.players VALUES(17,2);
        INSERT INTO dota.series VALUES(2,100,'finished'),(3,101,'playing');
        INSERT INTO dota.games VALUES(2,31,1),(2,32,2),(3,33,1);
        INSERT INTO dota.game_players VALUES(17,31,5,2,9,200),(17,32,3,4,6,300),(17,33,100,10,5,200);
        """)
        players, groups = m._roll("dota", db.execute(m._DOTA.replace("%s", "?"), (50,110)), float("inf"))
    assert players == {"17":"Mid"}
    stats = groups["Mid"]["markets"]
    rec = dict(sport="dota",market=dict(stat="MAPS 1-2 Kills", period="Maps 1-2"), offer=dict(platform="underdog"))
    assert stats[m.market_key(rec)]["avg"] == 8
    rec["market"]["stat"] = "MAPS 1-2 Kills + Assists"
    assert stats[m.market_key(rec)]["avg"] == 23
    rec["market"]["stat"] = "MAPS 1-2 Fantasy Points"
    assert stats[m.market_key(rec)]["avg"] == 58
    rec["offer"]["platform"] = "prizepicks"
    assert m.market_key(rec) is None
    rec["market"]["stat"] = "MAP 1 Kills"
    assert m.market_key(rec) is None


def test_ambiguous_nicks_excluded_from_lookup_and_duplicate_maps_not_counted(monkeypatch):
    monkeypatch.setattr(m, "_role", lambda *a:"Entry")
    row = (1,"a","A",1,None,1,2,10,5,None,None,None)
    rows = [row, row, (2, "A", *row[2:])]
    players, groups = m._roll("cs2", rows, float("inf"))
    assert not players
    assert groups["Entry"]["markets"]["kills|map1"]["players"] == 1
    with pytest.raises(TimeoutError):
        m._roll("cs2", rows, 0)


@pytest.mark.parametrize("sport", ["cs2", "dota"])
def test_named_cursor_lifetime_and_timeout(monkeypatch, sport):
    import hltv
    import dota_history
    from unittest.mock import MagicMock
    con = MagicMock()
    tx = (con.raw if sport == "cs2" else con).__enter__.return_value
    setup, scan = MagicMock(), MagicMock()
    tx.cursor.side_effect = [setup, scan]
    monkeypatch.setattr(hltv, "_connect", lambda: con)
    monkeypatch.setenv("DOTA_READ_DSN", "fixture")
    monkeypatch.setattr(dota_history, "_connect_ro", lambda dsn: con)
    assert not m.build(None, sport, NOW)["players"]
    setup.__enter__.return_value.execute.assert_called_once_with("SET LOCAL statement_timeout = 20000")
    tx.cursor.assert_called_with(name="role_comparison", withhold=True)
    assert scan.__enter__.return_value.itersize == 2000
    scan.__exit__.assert_called_once()
    con.close.assert_called_once()
