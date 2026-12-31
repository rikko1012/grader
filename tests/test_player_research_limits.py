"""Regression checks for service access, warm lookups, query plans and resource isolation."""
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace

import pytest

import membudget
import player_research_cs2 as cs
import player_research_lol as lol
import research_index
from tests.workspace_other_fixture import lol_schema


def test_aggregate_and_individual_lol_queries_use_bounded_index_ranges():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(lol_schema())
        def plan(sql):
            return "\n".join(r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql, [None]*sql.count("?")))
        aggregate = plan(research_index._LOL)
        assert "cg_time" in aggregate and "SCAN p " not in aggregate and "SCAN g " not in aggregate
        assert "cpg_pid" in plan(lol._QUERY)
        # This feed has no per-game odds index. The tail must stay a backwards,
        # row-limited primary key walk, never a full sort of the historical table.
        assert "TEMP B-TREE" not in plan(lol._PRICES) and "LIMIT 1500" in lol._PRICES


def test_lol_tuple_keys_dont_bypass_body_budget():
    seen = {}
    def shared(k, compute, **kw):
        assert kw == {"ttl": 300, "wait": 1}
        if k not in seen:
            seen[k] = compute()
        return seen[k]
    body = {(f"round {i}", "team", 1): {1: {"map": "a"*512}} for i in range(180)}
    srv = SimpleNamespace(shared=shared)
    assert lol._shared(srv, ("sample",), lambda: body) == body
    assert lol._shared(srv, ("sample",), lambda: pytest.fail("cache miss")) == body
    [[_, pairs]] = seen.values()
    assert membudget.json_cost(pairs) > 300_000
    assert len(json.dumps(pairs)) > 90_000


def test_hltv_research_cache_independent_ttl_capacity_and_pool_priority(monkeypatch):
    clock = [100]
    monkeypatch.setattr(cs, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    mem = membudget.BudgetLRU("local_research", 1, max_items=2)
    monkeypatch.setattr(cs, "_MEM", mem)
    calls = []
    def read():
        calls.append(1)
        return [len(calls)]
    assert cs._cached(("games", 1), 2, read) == [1]
    assert cs._cached(("games", 1), 2, read) == [1]
    clock[0] += 2
    assert cs._cached(("games", 1), 2, read) == [2]
    cs._cached(("games", 2), 2, read)
    cs._cached(("games", 3), 2, read)
    assert mem.get(("games", 1)) is None
    monkeypatch.setattr(cs.hltv._CONNS, "stats", lambda: {"open": 16, "max": 16, "idle": 3})
    monkeypatch.setattr(cs.source, "resolve_team", lambda _: pytest.fail("no room for a research lookup"))
    r = {"event": {"id": "hltv:123"}, "player": {"id": 4, "name": "P", "team": "A"}}
    assert cs._load(r, None) == ({}, (), ())
    monkeypatch.setattr(cs.hltv._CONNS, "stats", lambda: {"open": 12, "max": 16, "idle": 0})
    assert cs._available(clock[0] + .01) and not cs._available(clock[0])


def test_slow_archive_never_trips_the_player_board_slip_or_other_league(monkeypatch):
    import workspace_sports as ws
    path = "/api/sports/archive"
    q = {"league": "nba", "event": "nba:espn:2", "stat": "points"}
    first, other = ws._hold(path, q), ws._hold(path, {"league": "nfl"})
    holds = [ws._BREAK, other, ws._hold("/api/sports/board", q), ws._hold("/api/sports/history", q)]
    assert all(first is not h for h in holds)
    for hold in [first, *holds]:
        monkeypatch.setitem(hold, "until", 0.)
    monkeypatch.setattr(ws, "_token", lambda _: ("offline", "https://example.invalid"))
    def fail(*a):
        raise TimeoutError
    monkeypatch.setattr(ws, "_open_routed", fail)
    with pytest.raises(ws.Down):
        ws._service(None, path, q, None, 1)
    other_prop = {**q, "player": "nba:player:made:2"}
    assert first["until"] == 0 and ws._waiting(path, q) and not ws._waiting(path, other_prop)        # speed-02: that prop alone
    with pytest.raises(ws.Down):
        ws._service(None, path, other_prop, None, 1)
    assert first["until"] > 0 and all(h["until"] == 0 for h in holds)                                # two in a row: the league
    ws.reset()


def test_background_readers_share_one_nonblocking_slot_and_defer_to_members(monkeypatch):
    import sys
    from research_capacity import archive_slot
    monkeypatch.setattr(cs.hltv._CONNS, "stats", lambda: {"open": 2, "max": 16, "idle": 1})
    calls = []
    def read(srv, sport, now):
        calls.append(sport)
        if sport == "lol":
            return {}
        with archive_slot() as second:
            assert not second
        raise TimeoutError
    monkeypatch.setattr(research_index, "_read_esports", read)
    monkeypatch.setitem(sys.modules, "research_cs2", SimpleNamespace(_LEAGUE={"running": False}))
    with archive_slot() as first:
        assert first
        for sport in ("cs2", "dota"):
            with pytest.raises(research_index._Deferred):
                research_index.esports(None, sport, 0)
        assert research_index.esports(None, "lol", 0) == {}
    with pytest.raises(TimeoutError):
        research_index.esports(None, "cs2", 0)
    with archive_slot() as released:
        assert released
    sys.modules["research_cs2"]._LEAGUE["running"] = True
    with pytest.raises(research_index._Deferred):
        research_index.esports(None, "cs2", 0)
    sys.modules["research_cs2"]._LEAGUE["running"] = False
    monkeypatch.setattr(cs.hltv._CONNS, "stats", lambda: {"open": 14, "max": 16, "idle": 1})
    with pytest.raises(research_index._Deferred):
        research_index.esports(None, "dota", 0)
    assert calls == ["lol", "cs2"]


def test_busy_directory_keeps_prior_good_snapshot_and_retries_next_minute(monkeypatch):
    import workspace_api
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setattr(workspace_api, "read_sports", lambda: ["cs2"])
    monkeypatch.setattr(research_index, "_LOADED", {"cs2": (0, b"good")})
    monkeypatch.setattr(research_index, "_STATUS", {})
    clock, attempts = [0], []
    def refresh(*args):
        attempts.append(clock[0])
        if len(attempts) == 1:
            raise research_index._Deferred
        return True
    def step(n):
        clock[0] += n
        assert research_index.snapshot("cs2", clock[0]) == b"good"
        if clock[0] > 230:
            monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setattr(research_index, "time", SimpleNamespace(sleep=step, monotonic=lambda: clock[0]))
    monkeypatch.setattr(research_index, "refresh", refresh)
    research_index.run(None)
    assert attempts == [90, 153]


def test_off_sports_worker_avoids_optional_lookups(monkeypatch):
    import workspace_api
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    for name in ("SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED", "SCOUT_DOTA_ENABLED", "SPORTS_UI", "SPORTS_API"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(workspace_api, "read_sports", lambda: ("cs2", "dota", "nba", "soccer", "tennis"))
    visited = []
    monkeypatch.setattr(research_index, "refresh", lambda srv, sport: visited.append(sport) or True)
    def step(t):
        if t == 60:
            monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    monkeypatch.setattr(research_index, "time", SimpleNamespace(sleep=step, monotonic=lambda: 0))
    research_index.run(None)
    assert visited == ["cs2"]


@pytest.mark.parametrize("sport,flag", [
    ("cfb", "SCOUT_NEWSPORT_MEMBER_CFB"), ("soccer", "SCOUT_SOCCER_ENABLED"), ("tennis", "SCOUT_TENNIS_ENABLED")])
def test_direct_sports_service_blocks_hidden_catalog_even_if_file_exists(tmp_path, monkeypatch, sport, flag):
    from sports import research_publish, web
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setattr(research_publish, "folder", lambda: tmp_path)
    data = json.dumps({"sport": sport, "players": [], "defense": []}).encode()
    (tmp_path / (sport + ".json")).write_bytes(data)
    route = "/api/sports/research-catalog"
    def status(role, method="GET", which=sport):
        return web.dispatch(web.Request(route, {"sport": which}, role=role, method=method))[:2]
    monkeypatch.setenv(flag, "1")
    assert status(None)[0] == 401
    assert status(web.MEMBER, "POST")[0] == 405
    assert status(web.MEMBER) == (200, data)
    assert status(web.MEMBER, which="../" + sport)[0] == 404
    monkeypatch.setenv(flag, "0")
    assert status(web.MEMBER)[0] == 404
    monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "0")
    assert status(web.MEMBER)[0] == 404
