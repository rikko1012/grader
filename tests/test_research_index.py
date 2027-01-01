"""Local contracts for the upgrade importer. No provider credentials or live feeds required."""
import builtins
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from offer_contracts import research
import research_index as ri
from tests.workspace_other_fixture import lol_schema


AT = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
NOW = AT.timestamp()


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(ri, "_LOADED", {})
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")


def _create_hltv(db):
    db.executescript("""
    CREATE TABLE match_overview(matchid,date,forfeited_maps,source);
    CREATE TABLE scrape_queue(matchid,format,status,score1,score2);
    CREATE TABLE match_maps(matchid,mapid,mapstatsid,number);
    CREATE TABLE player_stats(playerid,matchid,mapid,teamid,sideid,k,d);
    CREATE TABLE matches(matchid,mapid,teamid,sideid,score);
    CREATE TABLE players(playerid,name);
    CREATE TABLE teams(teamid,name);
    CREATE TABLE map_player_stats(playerid,mapstatsid,sideid,a,hs);
    CREATE TABLE map_headshots(playerid,mapstatsid,hs);
    CREATE TABLE map_rounds(mapstatsid);
    INSERT INTO teams VALUES(3,'Blue'),(4,'Red');
    INSERT INTO match_overview VALUES(1,'2026-12-19',0,'hltv');
    INSERT INTO scrape_queue VALUES(1,'bo5','done',3,2);
    INSERT INTO match_maps VALUES(1,6,115,5);
    INSERT INTO matches VALUES(1,6,3,0,13),(1,6,4,0,9);
    """)
    for pid in range(1, 11):
        db.execute("INSERT INTO players VALUES(?,?)", (pid, f"Player-{pid}"))
        db.execute("INSERT INTO player_stats VALUES(?,1,6,?,0,15,11)", (pid, 3 if pid <= 5 else 4))
        db.execute("INSERT INTO map_player_stats VALUES(?,115,0,4,NULL)", (pid,))
        db.execute("INSERT INTO map_headshots VALUES(?,115,6)", (pid,))


def cs(db):
    query = ri._cs_sql().replace("%s", "?")
    cat = research.Catalog("cs2", NOW, "HLTV")
    ri._collect(db.execute(query, ("2026-08-22", "2026-12-20")), cat, float("inf"))
    return cat.finish()


def test_cs2_query_real_column_order_and_hltv_only_no_dota_import(monkeypatch):
    original = builtins.__import__

    def safe(name, *args, **kwargs):
        if name.startswith(("dota", "workspace_dota", "workspace_api", "workspace_lol", "role_esports")):
            pytest.fail("cross-worker import")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", safe)
    with closing(sqlite3.connect(":memory:")) as db:
        _create_hltv(db)
        doc = cs(db)
        assert doc["unit"] == "map" and len(doc["players"]) == 10
        assert doc["players"][0][:4] == ["1", "player1", "Player-1", "Blue"]
        assert set(doc["labels"]) == {"kills", "deaths", "headshots", "assists"}
        db.execute("UPDATE map_headshots SET hs=0 WHERE playerid=1")
        assert set(cs(db)["labels"]) == {"kills", "deaths", "assists"}
        db.execute("UPDATE match_overview SET source='different'")
        assert not cs(db)["players"]
        db.execute("UPDATE match_overview SET source='hltv'")
        db.execute("INSERT INTO map_rounds VALUES(115)")
        assert not cs(db)["players"]
        db.execute("DELETE FROM map_rounds")
        db.execute("UPDATE matches SET score=10 WHERE teamid=3")
        assert not cs(db)["players"]
        db.execute("UPDATE matches SET score=13 WHERE teamid=3")
        db.execute("DELETE FROM player_stats WHERE playerid=8")
        assert not cs(db)["players"]


def test_cs2_background_owns_dedicated_reader_and_closes_on_failure(monkeypatch):
    import hltv
    raw = MagicMock()
    raw.__enter__.return_value = raw
    cursor = raw.cursor.return_value.__enter__.return_value
    cursor.__iter__.return_value = []
    monkeypatch.setattr(hltv, "_connect", lambda: pytest.fail("took member pool slot"))
    monkeypatch.setattr(hltv, "_raw_connect", lambda: raw)
    monkeypatch.setattr(hltv, "dsn", lambda: "test-only")
    assert not ri.esports(None, "cs2", NOW)["players"]
    assert raw.close.call_count == 1 and cursor.itersize == 1000
    sql = [x.args[0] for x in cursor.execute.call_args_list]
    assert any("statement_timeout" in s for s in sql) and any("lock_timeout" in s for s in sql)
    assert sql[-1].endswith("LIMIT " + str(ri.MAX_APPEARANCES+1))
    monkeypatch.setattr(ri, "_collect", lambda *a: (_ for _ in ()).throw(TimeoutError("deadline")))
    with pytest.raises(TimeoutError):
        ri.esports(None, "cs2", NOW)
    assert raw.close.call_count == 2


def test_league_worker_schema_merges_and_private_identifiers(tmp_path):
    import workspace_lol
    srv = SimpleNamespace(LOL_CENTER=tmp_path)
    start = (AT - timedelta(hours=4)).isoformat()
    with closing(sqlite3.connect(tmp_path / "lol.db")) as db:
        db.executescript(lol_schema())
        db.execute("INSERT INTO meta VALUES('merged:pid-1','\"previous\"'),('merged:previous','\"merged\"')")
        db.execute("""INSERT INTO c_series(sid,best_of,status,team1,team2,team1_name,team2_name,first_game_utc,n_games)
                      VALUES ('match',1,'complete','source-A','source-B','Team One','Team Two',?,1)""", (start,))
        db.execute("INSERT INTO c_games(gid,sid,game_n,start_utc) VALUES('game','match',1,?)", (start,))
        for n in range(1, 11):
            team, opp = ("source-A", "source-B") if n <= 5 else ("source-B", "source-A")
            db.execute("""INSERT INTO c_player_games(gid,pid,tid,opp_tid,sid,game_n,start_utc,kills,assists,deaths,
                            cs,role,name_shown) VALUES('game',?,?,?,'match',1,?,4,10,2,203,'Bot',?)""",
                       (f"pid-{n}", team, opp, start, f"Name {n}"))
        db.commit()
        doc = ri.esports(srv, "lol", NOW)
        public_id = "p" + workspace_lol._hash("merged")
        assert len(doc["players"]) == 10
        assert doc["players"][0][:5] == [public_id, public_id, "Name 1", "Team One", "ADC"]
        assert all(source not in json.dumps(doc) for source in ("source-A", "source-B", "pid-1", "previous"))
        db.execute("INSERT INTO meta VALUES('merged:source-A','\"old-team\"'),('merged:old-team','\"team-A\"')")
        db.commit()
        merged = ri.esports(srv, "lol", NOW)
        assert merged["players"][0][8] == "t" + workspace_lol._hash("team-A")
        assert not any(raw in json.dumps(merged) for raw in ("old-team", "team-A", "source-A"))
        db.execute("INSERT INTO meta VALUES('merged:source-B','\"team-A\"')")
        db.commit()
        assert not ri.esports(srv, "lol", NOW)["players"]
        db.execute("DELETE FROM meta WHERE k='merged:source-B'")
        db.execute("INSERT INTO meta VALUES('merged:merged','\"pid-1\"')")
        db.commit()
        assert not ri.esports(srv, "lol", NOW)["players"]
        db.execute("DELETE FROM meta")
        db.execute("UPDATE c_games SET remake=1")
        db.commit()
        assert not ri.esports(srv, "lol", NOW)["players"]


def test_dota_uses_match_team_and_played_role_only():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
        ATTACH DATABASE ':memory:' AS dota;
        CREATE TABLE dota.players(player_id,nickname,role);
        CREATE TABLE dota.game_players(player_id,map_id,kills,deaths,assists,last_hits,nickname,role,team_id);
        CREATE TABLE dota.games(series_id,map_id,number);
        CREATE TABLE dota.series(series_id,ended_at,status,team1_id,team1_name,team2_id,team2_name);
        INSERT INTO dota.series VALUES(2,'2026-12-19T16:00:00Z','finished',4,'A',6,'B');
        INSERT INTO dota.games VALUES(2,10,3);
        """)
        for n in range(1, 11):
            db.execute("INSERT INTO dota.players VALUES(?,?,1)", (n, f"New {n}"))
            db.execute("INSERT INTO dota.game_players VALUES(?,10,2,5,7,203,?,2,?)",
                       (n, f"Game {n}", 4 if n <= 5 else 6))

        def query():
            cat = research.Catalog("dota", NOW, "DLTV")
            ri._collect(db.execute(ri._DOTA.replace("%s", "?"), ("2026-12-01", "2026-12-20")), cat, float("inf"))
            return cat.finish()
        assert query()["players"][0][:5] == ["1", "", "Game 1", "A", "Mid"]
        db.execute("UPDATE dota.series SET status='playing'")
        assert not query()["players"]


def test_duplicate_and_noncontiguous_team_games_ties_and_position_minimum():
    c = research.Catalog("nba", NOW, "ESPN")
    for player in (1, 2):
        for i, value in enumerate((20, 30, 30, 15)):
            for g in range(5):
                row = (f"{i}-{player}", f"Player {i}/{player}", "Other", f"Team{i}", "G", f"{g}-{i}", NOW-100-g)
                c.add(*row, {"points": value})
                c.add(*row, {"points": 70})
    c.add("early", "Old", "X", "Y", "", "old", NOW - 121*86400, {"points": 70})
    c.add("later", "Future", "X", "Y", "", "future", NOW, {"points": 40})
    doc = c.finish()
    assert len(doc["players"]) == 8 and all(row[7] == 5 for row in doc["players"])
    for role in ("", "G"):
        rows = [r for r in doc["defense"] if r[8] == role]
        assert [r[6] for r in rows] == [1, 1, 3, 4]
        assert [r[2] for r in rows] == [30, 30, 20, 15]
        assert all(r[3:6] == [10, 5, 23.75] for r in rows)
    assert json.loads(research.pack(doc)) == doc


def test_byte_count_deadlines_and_open_reader_limits(monkeypatch):
    c = research.Catalog("lol", NOW, "LoL")
    for i in range(600):
        c.add(str(i), f"Player {i}", "Club", "Opponent", "Top", "m", NOW-1, {"kills": 0})
    doc = c.finish()
    data = research.pack(doc)
    assert json.loads(data) == doc
    assert "private" not in json.loads(research.pack(dict(doc, private="discard")))
    with pytest.raises(OverflowError):
        research.pack(doc, max_bytes=len(data)-1)
    with pytest.raises(TimeoutError):
        research.pack(doc, deadline=0)
    with pytest.raises(ValueError):
        research.pack(dict(doc, players=[["invalid"]]))
    monkeypatch.setattr(research, "MAX_TEAM_SAMPLES", 1)
    with pytest.raises(OverflowError):
        c.add("n", "Player", "Club", "Opponent", "Top", "n", NOW-1, {"kills": 2})
    monkeypatch.setattr(ri, "MAX_APPEARANCES", 20)
    with pytest.raises(OverflowError):
        ri._collect(((1,) * 13 for _ in range(100)), c, float("inf"))
    with pytest.raises(TimeoutError):
        ri._collect([(1,) * 13], c, 0)


def test_snapshot_last_good_refresh_stale_and_aggregate_cache_budget(monkeypatch):
    now = int(time.time())
    def fresh(_srv, sport, at):
        c = research.Catalog(sport, now, "Source")
        c.add("1", "Player", "A", "B", "", "e", now-1, {"kills": 2})
        return c.finish()
    monkeypatch.setattr(ri, "esports", fresh)
    assert ri.refresh(None, "cs2") and not ri.refresh(None, "unknown")
    original = ri.snapshot("cs2", now)
    assert json.loads(original)["players"]
    assert not json.loads(ri.snapshot("cs2", now+ri._MAX_AGE))["players"]
    with monkeypatch.context() as m:
        m.setattr(ri, "esports", lambda *a: dict(fresh(*a), at=now-90))
        assert not ri.refresh(None, "cs2") and ri.snapshot("cs2", now) == original
        m.setattr(ri, "_MAX_BYTES", 10)
        with pytest.raises(OverflowError):
            ri.refresh(None, "cs2")
    assert ri.snapshot("cs2", now) == original
    with ri._REFRESH:
        assert not ri.refresh(None, "dota")
        assert ri.snapshot("cs2", now) == original
    monkeypatch.setattr(ri, "_CACHE_BYTES", len(original)+12)
    assert ri.refresh(None, "dota") and sum(len(b) for _, b in ri._LOADED.values()) <= ri._CACHE_BYTES
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert not ri.refresh(None, "dota") and not json.loads(ri.snapshot("dota", now))["players"]


def test_community_latest_distinct_members_only_and_no_identifiers():
    from workspace_store import RECEIPTS_DDL
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(RECEIPTS_DDL)
        @contextmanager
        def reader(wait):
            yield db
        fx = SimpleNamespace(reader=reader)
        def add(member, side="over", scratch=0, sport="nba", days=0, start=1):
            stamp = (AT - timedelta(days=days)).isoformat()
            kickoff = (AT + timedelta(hours=start)).isoformat()
            db.execute("""INSERT INTO receipts(receipt_id,member,slip_id,leg_no,tracked_at,sport,platform,row_id,
              offer_rev,side,line,line_type,forecast_id,match_slug,match_key,nick,prop,scope,start_utc,scratch,payload,settle_key)
              VALUES(?,?,'private',1,?,?,'underdog','public-row','rev',?,5.5,'standard','id','slug','event','name',
                     'stat','period',?,?,'sensitive','ok')""",
                       (str(db.total_changes), "secret-"+str(member), stamp, sport, side, kickoff, scratch))
        for i in range(9):
            add(i)
        add(0, "under")
        add(15, scratch=1)
        add(16, days=2)
        add(17, start=-1)
        add(18, sport="nfl")
        assert not ri.community(fx, ("nba",), NOW)["rows"]
        add(9)
        doc = ri.community(fx, ("nba",), NOW)
        assert doc["rows"] == [["nba", "underdog", "public-row", 5.5, "event", "standard", 9, 1]]
        assert all(v not in json.dumps(doc) for v in ("secret-", "private", "sensitive"))
        with ri._WORK:
            with pytest.raises(TimeoutError):
                ri.community(fx, ("nba",), NOW)


def test_ordinary_service_uses_independent_backoff_and_sanitized_payload(monkeypatch):
    import workspace_sports as sports
    now = int(time.time())
    catalog = research.Catalog("nba", now, "ESPN")
    catalog.add("player", "Player", "A", "B", "F", "g", now-100, {"points": 4})
    entry = dict(catalog.finish(), private="hidden")
    seen = []
    def answer(_srv, path, q, *, timeout):
        seen.append((path, q, timeout))
        assert sports._hold(path, q) is not sports._BREAK
        assert sports._hold(path, q) is not sports._hold("/api/sports/board", {"league": "nba"})
        other = "nfl" if q["sport"] == "nba" else "nba"
        assert sports._hold(path, q) is not sports._hold(path, {"sport": other})
        return entry, None
    monkeypatch.setattr(sports, "call", answer)
    assert ri.refresh(None, "nba")
    for _ in range(700):
        assert ri.snapshot("nba", now) == research.pack(catalog.finish())
    assert seen == [("/api/sports/research-catalog", {"sport": "nba"}, 8)]
    entry.update(sport="nfl", source={"private": True})
    with pytest.raises(ValueError):
        ri.refresh(None, "nfl")
    assert json.loads(ri.snapshot("nfl", now))["players"] == []


def _kept(sport="nba", at=None):
    return json.dumps({"sport": sport, "at": NOW - 3600 if at is None else at, "players": [["p"]], "defense": [], "labels": {}}, separators=(",", ":")).encode()


def test_a_restart_shows_the_last_index_at_once(monkeypatch, tmp_path):
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    ri._save("nba", _kept())
    ri._save("nfl", _kept("nfl", NOW - 25 * 3600))                       # over a day old: not shown
    ri._save("soccer", b"{broken")
    ri._save("cs2", _kept("dota"))                                       # another sport's answer under this name
    monkeypatch.setattr(ri, "_LOADED", {})                               # the new process
    monkeypatch.setattr(ri, "_KEPT", None)
    assert ri.snapshot("nba", NOW) == _kept()
    assert all(json.loads(ri.snapshot(sp, NOW))["at"] is None for sp in ("nfl", "soccer", "cs2", "nhl"))
    assert not list(tmp_path.rglob("*.tmp"))


def test_the_saved_index_is_read_from_the_real_wire_format(monkeypatch, tmp_path):
    """_restore reads only the head of pack()'s own bytes: a change of their order must fail here, not on the live site"""
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    blob = research.pack({"sport": "nba", "at": NOW - 60, "source": "ESPN", "days": 120, "unit": "game", "labels": {}, "min_games": research.MIN_GAMES,
                          "min_teams": research.MIN_TEAMS, "players": [], "defense": []})
    ri._save("nba", blob)
    monkeypatch.setattr(ri, "_KEPT", None)
    assert ri.snapshot("nba", NOW) == blob
    monkeypatch.setattr(ri, "_FORMAT", "2")                              # numbers made differently: the earlier file is not shown
    monkeypatch.setattr(ri, "_KEPT", None)
    monkeypatch.setattr(ri, "_LOADED", {})
    assert json.loads(ri.snapshot("nba", NOW))["at"] is None


def test_a_newer_build_wins_over_the_saved_index_and_the_switch_keeps_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("CS2_DATA_DIR", str(tmp_path))
    ri._save("nba", _kept())
    monkeypatch.setattr(ri, "_KEPT", None)
    monkeypatch.setattr(ri, "_LOADED", {"nba": (NOW, _kept(at=NOW))})
    assert ri.snapshot("nba", NOW) == _kept(at=NOW)
    monkeypatch.setenv("SCOUT_RESEARCH_KEEP", "0")
    monkeypatch.setattr(ri, "_LOADED", {})
    monkeypatch.setattr(ri, "_KEPT", None)
    ri._save("mlb", _kept("mlb"))
    assert json.loads(ri.snapshot("nba", NOW))["at"] is None and not list(tmp_path.rglob("mlb*"))


def test_a_soccer_index_names_its_competitions_here(monkeypatch):
    """The sports service sends the code of a competition; the page prints the name this service knows."""
    import workspace_sports as sports
    now = int(time.time())
    row = ["Club", "shots", 2.0, 9, 6, 2.0, 1, 4, "", "eng.1", "soccer:team:espn:1"]
    doc = dict(sport="soccer", at=now, source="ESPN", days=120, unit="game", scope="regulation", labels={"shots": "Shots"}, min_games=5,
               min_teams=4, players=[["P", "P1", "Club", "Other", "", "eng.1", now - 90, 1, 1]], defense=[row, row[:9] + ["zzz.9", row[10]]])
    monkeypatch.setattr(ri, "_LOADED", {})
    monkeypatch.setattr(ri, "_save", lambda *a: None)
    monkeypatch.setattr(sports, "call", lambda *a, **k: (doc, None))
    assert ri.refresh(None, "soccer")
    assert json.loads(ri.snapshot("soccer", now))["labels"] == {"shots": "Shots", "eng.1": "Premier League"}
