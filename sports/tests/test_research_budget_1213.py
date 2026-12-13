"""A fresh league never strands the other's final boxes or borrows time twice."""

import json
import time
from types import SimpleNamespace

import pytest

from sports import listed, listed_research as lr
from sports.tests.test_listing_continuity_1213 import base, line, send, UD, NOW


def football(root, at, stat="rush_yds"):
    listed.write(root, "nfl", UD, dict(v=1, league="nfl", book=UD, at=at, rows=[line(stat)]))


def instrument(monkeypatch):
    elapsed = [0.]
    monkeypatch.setattr(lr, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))
    calls = []

    def worker(db, sport, rows, now, deadline, **kw):
        calls.append((sport, elapsed[0], deadline))
        cost = 5. if sport == "nba" else 5.5
        if elapsed[0]+cost > deadline:
            elapsed[0] = deadline
            raise TimeoutError("no partial results")
        elapsed[0] += cost
        return {lr.binding(sport, rows[0]): ["77", [], None]}

    monkeypatch.setattr(lr, "compute", worker)
    monkeypatch.setenv("SPORTS_RESEARCH_SHARE_1213", "1")
    return calls


def test_pending_nba_borrows_only_unused_nfl_time(base, monkeypatch):
    root, _ = base
    calls = instrument(monkeypatch)
    send(root, UD, NOW, [line("points")])
    football(root, NOW)
    assert lr.run(root, NOW) == {"nba": "TimeoutError", "nfl": 1}
    assert calls[0][2] == pytest.approx(4.29)
    assert calls[1][1] == calls[0][2] and calls[1][2] <= 11
    assert not (root / "listed-nba-stats.json").exists()
    fresh = (root / "listed-nfl-stats.json").read_bytes()
    calls = instrument(monkeypatch)
    assert lr.run(root, NOW+1) == {"nfl": "current", "nba": 1}
    assert calls == [("nba", 0., 11.)]
    assert fresh == (root / "listed-nfl-stats.json").read_bytes()
    note = json.loads((root/"period-research.json").read_text())
    assert note["leagues"]["nba"]["budget"] == 11
    assert "budget" not in note["leagues"]["nfl"]


def test_changed_nfl_keys_keep_reserved_time_and_last_full_nba_file(base, monkeypatch):
    root, _ = base
    send(root, UD, NOW, [line("points")])
    calls = instrument(monkeypatch)
    assert lr.run(root, NOW) == {"nba": 1}
    original = (root / "listed-nba-stats.json").read_bytes()
    football(root, NOW+1)
    send(root, UD, NOW+1, [line("assists")])
    calls = instrument(monkeypatch)
    assert lr.run(root, NOW+1) == {"nba": "TimeoutError", "nfl": 1}
    assert (root / "listed-nba-stats.json").read_bytes() == original
    assert calls[-1][0] == "nfl" and calls[-1][2] <= 11
    football(root, NOW+2, "rec_yds")
    instrument(monkeypatch)
    assert lr.run(root, NOW+2) == {"nba": "TimeoutError", "nfl": 1}


def test_failed_preparation_is_local_and_rollback_respects_old_budget(base, monkeypatch):
    root, _ = base
    football(root, NOW)
    send(root, UD, NOW, [line("points")])
    from sports import research_keys
    extend = research_keys.extend

    def fail_nfl(path, league, *args):
        if league == "nfl":
            raise ValueError("bad listing")
        return extend(path, league, *args)
    monkeypatch.setattr(research_keys, "extend", fail_nfl)
    instrument(monkeypatch)
    monkeypatch.setenv("SPORTS_RESEARCH_SHARE_1213", "0")
    assert lr.run(root, NOW) == {"nba": "TimeoutError", "nfl": "ValueError"}
    calls = instrument(monkeypatch)
    assert lr.run(root, NOW) == {"nfl": "ValueError", "nba": 1}
    assert calls == [("nba", 0., 11.)]


def test_player_index_is_complete_independent_of_name_and_optional(base, monkeypatch):
    _, db = base
    with db:
        db.execute("UPDATE sports_game_players SET player_key='prior',player='Old Name' WHERE event_id='2'")
        db.execute("UPDATE sports_game_players SET athlete_id='88' WHERE event_id='8'")
        db.execute("UPDATE sports_game_players SET player='Other Name',player_key='other' WHERE event_id='8'")
    def scan(flag):
        monkeypatch.setenv("SPORTS_RESEARCH_SHARE_1213", flag)
        queries = []
        db.set_trace_callback(queries.append)
        result = lr.compute(db, "nba", [line("points")], NOW, time.monotonic()+3)
        db.set_trace_callback(None)
        return result, sum("FROM sports_game_players p WHERE" in q for q in queries)
    direct, reads = scan("0")
    fast, fewer = scan("1")
    assert fast == direct and [x[2] for x in next(iter(fast.values()))[1]] == [0,1,2]
    assert fewer == reads - 1
    monkeypatch.setattr(lr, "PARTICIPANT_LIMIT", 1)
    assert scan("1") == (direct, reads)


def test_roster_changed_before_game_list_forces_fresh_read(base, monkeypatch):
    from contextlib import closing
    import sqlite3
    root, db = base
    monkeypatch.setenv("SPORTS_RESEARCH_SHARE_1213", "1")
    with db:
        db.execute("UPDATE sports_game_players SET athlete_id='88',player='Other',player_key='other' WHERE event_id='1'")
    orig = lr.identities
    def revised(*a, **kw):
        result = orig(*a, **kw)
        with closing(sqlite3.connect(root.parent/"games.db")) as other, other:
            other.execute("UPDATE sports_game_players SET athlete_id='77',player='One Player' WHERE event_id='1'")
        return result
    monkeypatch.setattr(lr, "identities", revised)
    result = lr.compute(db,"nba",[line("points")],NOW,time.monotonic()+4)
    assert [x[2] for x in next(iter(result.values()))[1]] == [0,1,2]
