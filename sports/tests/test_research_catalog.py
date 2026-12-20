"""The research importer consumes completed games without reading a board or private data."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import time

import pytest

from sports import research_catalog as reader
from sports.new_sports import history, store


AT = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(reader.config, "DATA_DIR", tmp_path)


def build(sport):
    return reader.build(sport, AT.timestamp(), time.monotonic() + 8)


def path(sport):
    return reader.config.DATA_DIR / "new_sports" / sport / "history.db"


def frame(sport, pid, days, stats, *, seen=None, team="AAA", opp="BBB", **ctx):
    start = AT - timedelta(days=days)
    seen = seen or start + timedelta(hours=3)
    return history._row(sport, reader.expansion._SOURCES[sport], days, pid, f"Player {pid}", team,
                        opp, start.isoformat(), seen.isoformat(), stats, completed=True, **ctx)


@pytest.mark.parametrize("sport,stat,position,boxes", [
    ("nba", "points", "G", {"points": 20, "minutes": 31}),
    ("nfl", "rec_yds", "WR", {"receiving.receivingYards": 20, "receiving.receptions": 2}),
])
def test_game_boxes_require_valid_team_played_final_and_asof_scope(tmp_path, sport, stat, position, boxes):
    fn = tmp_path / "games.db"
    with closing(sqlite3.connect(fn)) as con, con:
        con.executescript(reader.role_league.store.SCHEMA.format(REAL="REAL", ID="INTEGER PRIMARY KEY"))
        for day in range(1, 24):
            start = int(AT.timestamp()) - (day if day != 21 else 121) * 86400
            oid = str(10 + day % 4)
            con.execute("""INSERT INTO sports_game_games
                (league,event_id,start,home_id,away_id,home_abbr,away_abbr,completed,season_type,state,
                 box_source,ended_at,fetched_at) VALUES(?,?,?,'1',?,'WSH',?,?,2,'post','full',?,?)""",
                        (sport, day, reader.listed.iso(start), oid, "T" + oid, int(day != 22),
                         reader.listed.iso(start + 300), reader.listed.iso(start + (3000000 if day == 23 else 400))))
            for pid in ("5", "6", "7"):
                con.execute("""INSERT INTO sports_game_players
                    (league,event_id,athlete_id,player,team_id,opp_id,position,stats,played)
                    VALUES(?,?,?,'Player','1',?,?,?,?)""",
                            (sport, day, pid, oid if pid != "6" else "bad", position, json.dumps(boxes), int(pid != "7")))
    before = fn.read_bytes()
    doc = build(sport)
    assert doc["players"] == [[f"{sport}:player:espn:5", f"{sport}playerespn5", "Player", "WAS", position,
                               "", int(AT.timestamp()) - 86400, 20, f"{sport}:team:espn:1"]]
    rows = [row for row in doc["defense"] if row[1] == stat and row[8] == position]
    assert len(rows) == 4 and all(row[2:8] == [20, 5, 5, 20, 1, 4] for row in rows)
    assert not any("|" in stat for stat in doc["labels"])
    assert fn.read_bytes() == before


@pytest.mark.parametrize("sport", ["wnba", "cbb"])
def test_expansion_latest_guard_and_dnp_drop_prior_box(sport):
    db = path(sport)
    live = {"min": 10, "pts": 0, "reb": 2}
    store.append(db, [frame(sport, 8, 2, live, position="G"), frame(sport, 9, 3, live, position="F"),
                      frame(sport, 10, 4, live, position="F"), frame(sport, 11, 5, {"min": 0, "pts": 2}),
                      frame(sport, 12, 121, live), frame(sport, 13, 3, live, seen=AT + timedelta(hours=1))])
    store.append(db, [frame(sport, 9, 3, {}, seen=AT, did_not_play=True, participation="did_not_play",
                           participation_source="boxscore.players.statistics.athletes.didNotPlay")])
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("CREATE TABLE import_availability (revision TEXT PRIMARY KEY, imported_at TEXT)")
        con.execute("INSERT INTO import_availability SELECT revision,? FROM observations WHERE player LIKE '%:10'",
                    ((AT + timedelta(days=1)).isoformat(),))
    doc = build(sport)
    assert len(doc["players"]) == 1
    assert doc["players"][0][:5] == [sport + ":espn:8"] * 2 + ["Player 8", "AAA", "G"]
    assert set(doc["labels"]) == {"points", "rebounds", "pr"}
    assert not doc["defense"]


def test_missing_and_known_stats_are_separate_across_opponents():
    db = path("cfb")
    store.append(db, [frame("cfb", 1, day, {"pass_att": day, "pass_yds": 0}, position="QB",
                            opp=f"DEF{day % 4}", opponent_id=100 + day % 4) for day in range(1, 21)])
    doc = build("cfb")
    rows = [r for r in doc["defense"] if r[1] == "pass_yds" and r[8] == "QB"]
    assert len(rows) == 4 and all(r[2:6] == [0, 5, 5, 0] for r in rows)
    assert all(r[10] == "10" + r[0][-1] for r in rows)
    assert "pass_rush_yds" not in doc["labels"]


@pytest.mark.parametrize("sport", ["nhl", "mlb"])
def test_only_official_team_labels_and_confirmed_starters(sport):
    db = path(sport)
    folder = db.parent / "rosters"
    folder.mkdir(parents=True)
    for tid in (1, 2):
        data = {"observed_at": AT.isoformat(), "team": {"id": tid, "aliases": [f"T{tid}"]}}
        (folder / f"{tid}.json").write_text(json.dumps(data))
    if sport == "nhl":
        stats, pos, starter, stat = {"minutes": 56, "saves": 32, "hits": 1}, "G", "goalie_started", "saves"
    else:
        stats, pos, starter, stat = {"plate_appearances": 0, "hits": 0, "batters_faced": 17,
                                     "pitcher_outs": 12}, "P", "pitcher_started", "pitcher_outs"
    store.append(db, [frame(sport, 1, i, stats, team=1, opp=2, position=pos, **{starter: flag})
                      for i, flag in enumerate((None, False, True), 1)])
    doc = build(sport)
    assert doc["players"][0][3] == "T1" and doc["players"][0][7] == 1
    assert set(doc["labels"]) == {stat}
    (folder / "2.json").write_text("{}")
    assert build(sport)["labels"] == {}


@pytest.mark.parametrize("sport", ["cod", "valorant"])
def test_verified_map_identity_and_cod_title(sport):
    db = path(sport)
    if sport == "cod":
        folder = db.parent / "upcoming"
        folder.mkdir(parents=True)
        event = dict(sport=sport, id="cod:breakingpoint:1", observed_at=AT.isoformat(),
                     teams=[dict(id=t, aliases=[f"T{t}"]) for t in (1, 2)])
        (folder / "1.json").write_text(json.dumps({"event": event}))
    rows = [frame(sport, 5, day, {"kills": pos, "damage": 101, "headshots": 0}, title_id=3 if sport == "cod" else None,
                  scope=f"map{pos}", map_position=pos, map_id=pos if day == 1 else 100,
                  team=1 if sport == "cod" else "X", opp=2 if sport == "cod" else "Y")
            for day in (1, 2) for pos in (1, 2)]
    store.append(db, rows + [frame(sport, 5, 3, {"kills": 10}, scope="maps1_2")])
    doc = build(sport)
    assert doc["unit"] == "map" and doc["players"][0][7] == 2
    assert doc["players"][0][5] == ("Title 3" if sport == "cod" else "")
    assert set(doc["labels"]) == {"kills", "damage" if sport == "cod" else "headshots"}


def test_budget_missing_and_archive_fail_closed_without_opening_segments(tmp_path, monkeypatch):
    assert build("unknown") is None and build("nba") is None
    assert not (tmp_path / "games.db").exists()
    db = path("wnba")
    store.append(db, [frame("wnba", 1, 2, {"pts": 12, "min": 30})])
    assert reader.build("wnba", AT.timestamp(), 0) is None
    monkeypatch.setattr(reader.source_archive, "_relevant", lambda *args: [object()])
    monkeypatch.setattr(reader.source_archive, "_open_segment", lambda *args: pytest.fail("opened segment"))
    assert build("wnba") is None


def _competition(monkeypatch, tmp_path, sport, comp, matches, records):
    from sports import store as canonical
    base = tmp_path / "sports-data"
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(base))
    root = base / sport / comp
    root.mkdir(parents=True)
    (root / "matches.json").write_text(json.dumps({m["event_id"]: m for m in matches}))
    path = root / "canonical.db"
    with closing(canonical.connect(path)) as db:
        result = canonical.put_many(db, records)
        assert result["inserted"] >= len(matches)
    return path


def test_tennis_singles_require_complete_ordinary_final_sets_by_tour(tmp_path, monkeypatch):
    from sports.expansion import parse_scoreboard
    from sports.tests.test_expansion_history import scoreboard
    inputs, records = [], []
    for i in range(1, 22):
        body = scoreboard()
        body["events"][0]["id"] = str(i)
        match = body["events"][0]["competitions"][0]
        rival = str(2 + i % 4)
        match["competitors"][1]["id"] = rival
        match["competitors"][1]["athlete"]["displayName"] = f"Rival {rival}"
        feed = parse_scoreboard(body, "atp", "2026-11-17T14:00:00Z")
        inputs.extend(feed.matches)
        records.extend(feed.records)
    inputs[-1]["set_scores"]["atp:player:espn:1"] = [3, 1]
    _competition(monkeypatch, tmp_path, "tennis", "atp", inputs, records)
    doc = build("tennis")
    target = next(p for p in doc["players"] if p[0] == "atp:player:espn:1")
    assert target[5] == "atp" and target[7] == 20
    assert set(doc["labels"]) == {"games_played", "games_won", "sets_won", "sets_played", "tie_breakers_played"}
    rows = [r for r in doc["defense"] if r[1] == "games_won" and r[0].startswith("Rival")]
    assert len(rows) == 4 and all(row[2:5] == [12, 5, 5] for row in rows)


def test_soccer_exact_match_and_played_regulation_only(tmp_path, monkeypatch):
    from sports.contracts import Event, StatObservation
    matches, records = [], []
    start, stamp = "2026-12-02T12:00:00Z", "2026-12-02T16:00:00Z"
    pid, tid = "soccer:player:espn:5", "soccer:team:espn:1"
    for i in range(1, 22):
        eid = f"soccer:espn:eng.1:{i}:{i}"
        oid = f"soccer:team:espn:{2 + i % 4}"
        matches.append(dict(event_id=eid, competition="eng.1", start=start, status="final",
                            participants=[dict(id=tid, name="Home"), dict(id=oid, name=f"Rival {i % 4}")],
                            players=[dict(id=pid, name="Player", team_id=tid),
                                     dict(id="soccer:player:espn:6", name="Unused", team_id=tid)]))
        records.append(Event(eid, "soccer", 2026, "unknown", tid, oid, start, "espn", status="final",
                             observed_at=stamp, known_at=stamp))
        scope, extra = ("regulation", "no") if i < 21 else ("full_game", "yes")
        records.append(StatObservation(eid, "soccer", pid, "player", scope, extra, "shots", "count", 3,
                                       "played", "espn", str(i), True, stamp, stamp))
    fn = _competition(monkeypatch, tmp_path, "soccer", "eng.1", matches, records)
    doc = build("soccer")
    assert doc["scope"] == "regulation" and len(doc["players"]) == 1
    assert doc["players"][0][7] == 20
    assert len(doc["defense"]) == 4 and all(r[1:5] == ["shots", 3, 5, 5] for r in doc["defense"])
    with closing(sqlite3.connect(fn)) as con, con:
        con.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('archived_kinds','stat,context')")
    doc = build("soccer")
    assert not doc["defense"] and doc["players"][0][7] == 20


def test_catalog_freshness_accepts_same_clock_tick_and_rejects_future_and_expired(tmp_path, monkeypatch):
    from sports import research_publish as publish
    file = tmp_path / "nba.json"
    file.write_bytes(b"{}")
    tick = file.stat().st_mtime_ns
    for elapsed, expected in ((0, True), (-1, False), (999999999, True), (1000000000, False)):
        monkeypatch.setattr(publish.time, "time_ns", lambda: tick + elapsed)
        assert publish._fresh(file, 1) is expected


def test_idle_import_diagnostics_show_memory_time_and_import_skips_without_touching_previous_file(monkeypatch):
    from sports import research_publish as publish
    from sports.new_sports import handoff
    monkeypatch.setattr(publish, "SPORTS", ("wnba",))
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_SNAPSHOT", "1")
    monkeypatch.setenv("SCOUT_NEW_SPORTS_IMPORT", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_ROLE_AVERAGES", "0")
    monkeypatch.setattr(publish, "_rss_mb", lambda: 29)
    now = datetime.now(timezone.utc)
    row = history._row("wnba", "espn", 3, 7, "Athlete", "HOME", "AWAY",
                       (now - timedelta(days=2)).isoformat(), (now - timedelta(days=1)).isoformat(),
                       {"pts": 8, "reb": 1, "ast": 2, "min": 23}, position="F", completed=True)
    store.append(path("wnba"), [row])
    handoff.main()
    file = publish.folder() / "wnba.json"
    previous = file.stat().st_mtime_ns, file.read_bytes()
    journal = handoff.root() / "last-drain.json"
    old = json.loads(journal.read_bytes())
    assert old["research"]["attempts"] == {"wnba": "published"}
    assert old["research"]["published_at"] == {"wnba": int(file.stat().st_mtime)}
    monkeypatch.setattr(publish.role_publish, "REFRESH", 0)
    memory = iter([32, 38, 81])
    monkeypatch.setattr(publish, "_rss_mb", lambda: next(memory))
    handoff.main()  # pressure while accumulating the next catalog
    last = json.loads(journal.read_bytes())
    assert last["last_pass"] == old["last_pass"] == dict(errors=0, applied=0, added=0)
    assert last["research"]["published_at"] == old["research"]["published_at"]
    assert last["research"]["attempts"] == {"wnba": "skipped_memory"}
    for busy, age, skip in ((1, 0, "skipped_import"), (0, 24, "skipped_time")):
        result = dict(applied=busy, errors=0, added=0)
        handoff._research(result, time.monotonic() - age)
        assert result["research"]["state"] == skip and result["research"]["attempts"] == {}
    assert previous == (file.stat().st_mtime_ns, file.read_bytes())
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    handoff.main()
    assert "research" not in json.loads(journal.read_bytes())


def test_idle_publication_keeps_known_good_catalog_on_failure_and_honors_switch(monkeypatch):
    from types import SimpleNamespace
    from sports import research_publish
    monkeypatch.setattr(research_publish, "SPORTS", ("wnba",))
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_WNBA", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    now = datetime.now(timezone.utc)
    row = history._row("wnba", "espn", 3, 7, "Athlete", "HOME", "AWAY",
                       (now - timedelta(days=2)).isoformat(), (now - timedelta(days=1)).isoformat(),
                       {"pts": 8, "reb": 1, "ast": 2, "min": 23}, position="F", completed=True)
    store.append(path("wnba"), [row])
    req = SimpleNamespace(query={"sport": "wnba"})
    assert research_publish.run(8) == {"wnba": "published"}
    status, result = research_publish.snapshot(req)
    assert status == 200 and json.loads(result)["labels"]["pra"] == "Pts+Rebs+Asts"
    monkeypatch.setattr(research_publish.role_publish, "REFRESH", 0)
    monkeypatch.setattr(reader, "build", lambda *args: None)
    assert research_publish.run(8) == {"wnba": "pending"}
    assert research_publish.snapshot(req) == (200, result)
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert research_publish.run(8) == {} and research_publish.snapshot(req)[0] == 404
