"""Only local disposable Sports stores. No requests to any data provider."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from sports import listed, player_research_context as panels, player_research_lineups as xi
from sports import research_catalog, research_publish
from sports.contracts import ContextSnapshot
from sports.games import store


AT = datetime(2026, 12, 20, 13, tzinfo=timezone.utc)
KICK = AT + timedelta(minutes=75)
NBA_PID = "nba:player:espn:14"
NFL_PID = "nfl:player:espn:14"


def test_history_budget_prefers_soonest_ordinary_markets_and_their_injury_context(monkeypatch):
    from sports import player_research_boxes as boxes
    events = {i: (None, SimpleNamespace(start_utc=(AT+timedelta(hours=i)).isoformat()), None)
              for i in (-1, 1, 2)}
    players = ["started", "other", "late", "early"]
    injuries = {"unrelated": {}, "mate": {}}
    markets = {pid: {"event_id": when, "player_id": pid, "quotes": [1] if pid != "other" else [],
                     "primary": True} for pid, when in zip(players, (-1, 1, 2, 1))}
    rosters = {"early": "A", "mate": "A", "unrelated": "Z"}
    before = deepcopy((markets, players, injuries))
    monkeypatch.setattr(boxes, "MAX_PLAYERS", 3)
    assert boxes.priority("nba", players, injuries, events, markets, AT, rosters) == ["early", "mate", "late"]
    assert boxes.priority("nfl", players, injuries, events, markets, AT, rosters) == ["early", "late", "other"]
    assert before == (markets, players, injuries)


def test_healthy_nba_teammates_need_same_game_team_minutes_and_unambiguous_name():
    from sports import player_research_boxes as boxes
    injured = [{"player_id": "absent", "player": "Injury list"}]
    roster = ["p", "played", "old", "ambiguous", "duplicate", "missing"]
    players = {k: SimpleNamespace(name=n) for k, n in zip(roster, ("Self", "Active", "Traded", "Duo", "DUO"))}
    named = boxes.named_teammates("p", injured, roster, players)
    assert [peer["player"] for peer in named] == ["Injury list", "Traded", "Active"]
    rows = {("absent", 2): dict(team="A", played=0, min=0), ("played", 2): dict(team="A", played=1, min=2),
            ("old", 2): dict(team="B", played=1, min=9), ("played", 1): dict(team="A", played=0, min=0)}
    assert boxes._teammates(rows, "p", 2, "A", named) == {
        "with_teammates": ["Active"], "without_teammates": ["Injury list"]}


def test_snapshot_protects_live_board_under_memory_pressure_or_sidecar_failure(monkeypatch):
    from sports import player_research_boxes as boxes, snapshots
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    calls = []
    monkeypatch.setattr(boxes, "read", lambda *a: calls.append("box") or {1: 2})
    monkeypatch.setattr(panels, "read", lambda *a: calls.append("context") or {3: 4})
    def load(*sizes):
        rss = iter(sizes)
        monkeypatch.setattr(snapshots, "_rss_mb", lambda: next(rss))
        calls.clear()
        return snapshots._research_inputs("nba", [NBA_PID], [], {}, AT)
    assert load(231) == ({}, {}) and not calls
    assert load(202, 261) == ({}, {}) and calls == ["box"]
    assert load(201, 222) == ({1: 2}, {3: 4}) and calls == ["box", "context"]
    def failed(*args):
        raise OSError("optional history missing")
    monkeypatch.setattr(boxes, "read", failed)
    assert load(101) == ({}, {}) and not calls
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert load() == ({}, {}) and not calls


@pytest.fixture
def games(tmp_path, monkeypatch):
    monkeypatch.setattr(panels.config, "DATA_DIR", tmp_path)
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    with closing(sqlite3.connect(tmp_path / "games.db")) as db:
        db.executescript(store.SCHEMA.format(REAL="REAL", ID="INTEGER PRIMARY KEY"))
        db.execute("ALTER TABLE sports_game_snapshots ADD COLUMN late INTEGER NOT NULL DEFAULT 0")
        yield db


def _basketball(db):
    for i in range(24):
        at = AT - timedelta(days=1+i)
        start = listed.iso(at.timestamp())
        oid = str(2+i%4)
        db.execute("""INSERT INTO sports_game_games (league,event_id,start,home_id,away_id,home_abbr,away_abbr,
            completed,state,season_type,box_source,ended_at,fetched_at,pbp_source,participants,n_plays)
            VALUES('nba',?,?,'1',?,'ABC',?,1,'post',2,'full',?,?,'full',?,400)""",
                   (i, start, oid, "TM" + oid, start, start, int(i != 23)))
        db.execute("""INSERT INTO sports_game_players (league,event_id,athlete_id,player,team_id,opp_id,position,stats,played)
            VALUES('nba',?,'14','Player','1',?,'G',?,1)""", (i, oid, json.dumps({"minutes": 36, "points": 16})))
        stats = {"rim_fga": 5, "rim_fgm": int(oid)-2, "corner3_fga": 7,  # missing made -> no conversion
                 "short_mid_fga": 1, "short_mid_fgm": 2, "spotup_fga": 3, "private": "omit"}
        if i == 0:
            stats["assisted_fgm"] = 2
        db.execute("""INSERT INTO sports_game_derived VALUES('nba',?,'player','14',?,?,?)""",
                   (i, "1" if i != 22 else "2", json.dumps(stats), "derive-1" if i != 21 else "old"))
    db.commit()


def test_zones_use_valid_appearances_and_a_separate_private_file(games, monkeypatch, tmp_path):
    _basketball(games)
    monkeypatch.setattr(research_publish, "SPORTS", ("nba",))
    monkeypatch.setattr(research_publish.time, "time", AT.timestamp)
    before = (tmp_path / "games.db").read_bytes()
    assert research_publish.run(9) == {"nba": "published"}
    assert before == (tmp_path / "games.db").read_bytes()
    folder = research_publish.folder()
    assert b"rim" not in (folder / "nba.json").read_bytes()
    assert json.loads((folder / "nba.json").read_bytes()) == research_catalog.build(
        "nba", AT.timestamp(), time.monotonic() + 5)
    index = panels.read("nba", {}, AT.isoformat())
    assert index and "private" not in json.dumps(index)
    next_ev = {"event_id": "nba:espn:100", "start_utc": KICK.isoformat(),
               "opponent": {"team_id": "nba:team:espn:2", "abbr": "TM2"}}
    detail = panels.block("nba", NBA_PID, next_ev, index)["research_context"]
    assert detail["opponent"] == "TM2"
    got = detail["shooting"]
    assert got["games"] == 21 and got["days"] == 120
    assert got["zones"] == [{"name": "At rim", "made": 30, "attempts": 105, "opp_attempts": 30,
                             "opp_allowed_pct": 0, "opp_rank": 1, "teams": 4}]
    assert got["tracking"] == [{"label": "Plain jump shot attempts", "value": 3, "n": 21},
                               {"label": "Assisted makes", "value": 2, "n": 1}]
    assert not panels.block("nba", "nba:player:prov:14", next_ev, index)
    assert not panels.read("nba", {}, (AT+timedelta(hours=25)).isoformat())
    assert not panels.read("nba", {}, (AT-timedelta(seconds=1)).isoformat())
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert not panels.read("nba", {}, AT.isoformat())


def _key(eid):
    return "nfl:espn:" + str(eid)


def _events(*ids):
    return {_key(i): ("", SimpleNamespace(event_id=_key(i), start_utc=KICK.isoformat())) for i in ids}


def _weather(db, event, data, hours=1, late=0, source="nws"):
    d = str(event) + str(hours)
    row = db.execute("""INSERT INTO sports_game_snapshots (league,event_id,kind,source,observed_at,digest,data,late)
        VALUES('nfl',?,'weather',?,?,?,?,?)""",
                     (event, source, listed.iso((AT - timedelta(hours=hours)).timestamp()), d, json.dumps(data), late))
    return row.lastrowid, d


def test_kickoff_forecast_matches_utc_hour_fresh_checked_stamp_and_exact_game(games, tmp_path):
    forecast = {"forecast_for": "2026-12-20T09:00:00-05:00", "indoor": False, "temp_f": 0, "wind_mph": 9,
                "precip_pct": 0, "short": "Clear", "venue": "Park", "private": "hidden"}
    _weather(games, 101, forecast)
    _weather(games, 101, dict(forecast, temp_f=17), late=1)
    _weather(games, 101, dict(forecast, temp_f=18), hours=-1)
    _weather(games, 102, dict(forecast, forecast_for=AT.isoformat()))
    _weather(games, 103, forecast, hours=7)
    _weather(games, 104, dict(forecast, temp_f=800, wind_mph=-1, precip_pct=101))
    _weather(games, 105, forecast, source="not_nws")
    rid, digest = _weather(games, 106, {"indoor": True, "temp_f": 60}, hours=9)
    games.execute("""INSERT INTO sports_game_line_state (key,tbl,last_id,digest,last_seen_at)
        VALUES('snap:nfl:106:weather:nws','sports_game_snapshots',?,?,?)""",
                  (rid, digest, listed.iso(AT.timestamp())))
    _weather(games, 107, forecast)
    games.execute("""INSERT INTO sports_game_games (league,event_id,start,fetched_at,completed)
        VALUES('nfl','107',?,?,0)""", (AT.isoformat(), AT.isoformat()))
    games.commit()
    before = (tmp_path / "games.db").read_bytes()
    index = panels.read("nfl", _events(*range(101, 110)), AT.isoformat())
    assert before == (tmp_path / "games.db").read_bytes()
    assert set(index) == {_key(101), _key(106)}
    assert index[_key(106)] == {"indoor": True, "as_of": listed.iso(AT.timestamp())}
    event = {"event_id": _key(101), "start_utc": KICK.isoformat()}
    w = panels.block("nfl", NFL_PID, event, index)["research_context"]["weather"]
    assert w["temperature_f"] == 0 and w["precipitation_pct"] == 0 and w["wind_mph"] == 9
    assert w["sky"] == "Clear" and w["venue"] == "Park" and "private" not in w
    assert not panels.block("nfl", NFL_PID, dict(event, event_id=_key(1010)), index)


def test_missing_stores_never_created(tmp_path, monkeypatch):
    monkeypatch.setattr(panels.config, "DATA_DIR", tmp_path)
    assert not panels.read("nfl", _events(10), AT.isoformat())
    assert not panels.read("nba", {}, AT.isoformat())
    assert not list(tmp_path.iterdir())


def _fixture():
    event = "soccer:espn:eng.1:99:99"
    teams, athletes, facts = [], [], []
    for t in ("A", "B"):
        teams.append({"id": t, "name": "Team " + t})
        for i in range(15):
            pid = t + str(i)
            athletes.append({"id": pid, "team_id": t, "name": "Player " + pid})
            for k in ("role", "starter"):
                facts.append(ContextSnapshot("soccer", k, pid, event, "source_listed",
                    "yes" if i < 11 or k == "role" else "no",
                    detail="Forward" if k == "role" else None, observed_at=AT.isoformat(), known_at=AT.isoformat()))
    return {"event_id": event, "start": KICK.isoformat(), "players": athletes, "participants": teams}, facts


def test_both_official_lineups_fit_after_all_existing_rows_or_are_omitted(monkeypatch):
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    game, facts = _fixture()
    eid = game["event_id"]
    roster = xi.roster(game, facts, AT.isoformat())
    assert [sum(p[2] for p in side) for _, side in roster["xi"]] == [11, 11]
    assert "Forward" in str(roster) and eid not in str(roster)
    assert not xi.roster(game, facts, (AT-timedelta(seconds=5)).isoformat())
    assert not xi.roster(game, [], AT.isoformat())
    assert not xi.roster(game, facts[0::2], AT.isoformat())  # roles alone
    side = xi.roster(game, facts[2:], AT.isoformat())["xi"]
    assert len(side) == 1 and side[0][0] == "Team B"
    p = {"identity": {"event_id": eid}, "event": {"event_id": eid, "start": KICK.isoformat()}}
    doc = {"players": {"a": p}, "events": {eid: [{"label": "Market"}]}, "at": AT.isoformat(),
           "line_usual": {"a": {"value": 10}}}
    original = deepcopy(doc)
    for limits in ((1000, 350000), (4000000, 50)):
        xi.append(doc, doc["players"], {eid: roster}, {}, *limits)
        assert doc == original
    xi.append(doc, doc["players"], {eid: roster}, {}, 4000000, 350000)
    assert doc["events"][eid] == [original["events"][eid][0], roster]
    assert doc["line_usual"] == original["line_usual"] and doc["players"] == original["players"]
    carry = deepcopy(original)
    xi.append(carry, carry["players"], {}, doc["events"], 4000000, 350000)
    assert carry == doc
    xi.append(original, original["players"], {eid: None}, doc["events"], 4000000, 350000)
    assert len(original["events"][eid]) == 1  # explicit invalidation supersedes old rows
