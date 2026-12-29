"""Reuse league reports only during one point-in-time player-context build."""
from collections import Counter
from contextlib import closing
import json
import sqlite3
from types import SimpleNamespace

import pytest

from sports import config, player_context as context
from sports.games import collect, factors, store
from sports.tests.test_line_correctness_games import at, gdb, mkt, prop  # noqa: F401
from sports.tests.test_sports_games import nba_game, nfl_game  # noqa: F401


def markets(league, event, home, away, chances=(.6, .4)):
    return [dict(mkt(bid - .01), league=league, event_id=event, period="game", market="winner",
                 team_id=team, ask=bid + .01, provider_market_id=f"{league}-{event}-{team}")
            for team, bid in zip((home, away), chances)]


def board(gdb, league, fixture):
    game = fixture["game"]
    store.save_game(gdb, fixture)
    collect.derive_game(gdb, config.league(league), game, fixture["plays"], fixture["players"])
    store.save_snapshot(gdb, league, "league", "powerindex", "espn",
                        [{"team_id": str(i), "rating": i} for i in range(1, 40)], now=at(0))
    injuries = [{"athlete_id": str(190000 + i), "team_id": str(i % 30), "status": "Out"} for i in range(300)]
    store.save_snapshot(gdb, league, "league", "injuries", "espn", injuries, now=at(0))
    store.save_snapshot(gdb, league, "1", "pickcenter", "espn", [{"spread": 2.5, "total": 210}], now=at(0))
    store.save_snapshot(gdb, league, "1", "weather", "nws", {"indoor": False, "wind_mph": 8}, now=at(0))
    store.save_market_lines(gdb, markets(league, "1", game["home_id"], game["away_id"]), now=at(0))
    stats = (["rebounds", "points", "assists", "threes", "pra", "pr", "pa", "ra", "steals", "blocks"]
             if league == "nba" else ["rec", "rec_yds", "pass_yds", "rush_yds"])
    return {f"{league}:player:espn:{p['athlete_id']}": {
        "team_id": p["team_id"], "opp_id": p["opp_id"], "home": bool(p["home"]),
        "event_id": f"{league}:espn:1", "start_utc": "2026-10-25T17:00:00Z", "stats": stats,
        "not_out": ["190001"] if i % 2 else []}
        for i, p in enumerate(fixture["players"]) if p.get("played") == 1}


@pytest.mark.parametrize("league", ["nba", "nfl"])
def test_report_sharing_keeps_every_player_stat_byte_identical(gdb, request, league, monkeypatch, tmp_path):
    wanted = board(gdb, league, request.getfixturevalue(league + "_game"))
    assert len(wanted) >= 20
    first = next(iter(wanted))
    store.save_prop_lines(gdb, [dict(prop(), athlete_id=context._tail(first), league=league,
                                    market=wanted[first]["stats"][0])], now=at(0))
    monkeypatch.setattr(context, "_games_db", lambda: store.connect(tmp_path / "games.db", dsn=""))
    counts = Counter()

    def traced(fn):
        def load(*args):
            counts[fn.__name__] += 1
            return fn(*args)
        return load

    for name in ("_snapshot", "_implied_lines", "_dk"):
        monkeypatch.setattr(factors, name, traced(getattr(factors, name)))

    def build():
        rows, summary = context.build(league, config.league(league)["family"], store.iso(at(60)), wanted)
        assert summary["computed"] == sum(len(v["stats"]) for v in wanted.values())
        return json.dumps(rows, separators=(",", ":"))

    with monkeypatch.context() as m:
        m.setattr(context, "_ReportReads", lambda: None)
        unshared = build()
        baseline = counts.copy()
    assert baseline["_snapshot"] >= 600
    assert baseline["_implied_lines"] == baseline["_dk"] >= 200
    for _ in range(2):
        counts.clear()
        assert build() == unshared
        assert counts == {"_snapshot": 3 if league == "nba" else 4, "_implied_lines": 1, "_dk": baseline["_dk"]}


def test_report_time_database_and_uncommitted_changes_are_isolated(gdb, tmp_path):
    read = context._ReportReads()

    def report(db, minute=60):
        return read(db, factors._snapshot, "nba", "1", "pickcenter", at(minute))[0]

    def put(db, minute, spread):
        store.save_snapshot(db, "nba", "1", "pickcenter", "espn", [{"spread": spread}], now=at(minute))

    assert report(gdb) is None
    put(gdb, 1, -3)
    assert report(gdb) == [{"spread": -3}]
    with closing(store.connect(tmp_path / "games.db", dsn="")) as other:
        put(other, 5, -8)
        assert report(gdb) == [{"spread": -8}]
        assert report(gdb, 3) == [{"spread": -3}]
        assert report(gdb, 0) is None
    gdb.execute("UPDATE sports_game_snapshots SET data='[]'")
    assert report(gdb) == []
    gdb.rollback()
    assert report(gdb) == [{"spread": -8}]
    with closing(store.connect(tmp_path / "second.db", dsn="")) as other:
        assert report(other) is None
    assert report(gdb) == [{"spread": -8}]


def test_team_order_event_and_market_revision_remain_independent(gdb):
    read = context._ReportReads()

    def chance(h="H", a="A", event="1", minute=60):
        return read(gdb, factors._implied_lines, "nba", event, h, a, at(minute))["home_win"]

    store.save_market_lines(gdb, markets("nba", "1", "H", "A"), now=at(1))
    store.save_market_lines(gdb, markets("nba", "2", "H", "A", (.3, .7)), now=at(1))
    assert (chance(), chance("A", "H"), chance(event="2")) == pytest.approx((.6, .4, .3))
    store.save_market_lines(gdb, markets("nba", "1", "H", "A", (.8, .2)), now=at(10))
    assert (chance(), chance(minute=5)) == pytest.approx((.8, .6))


def test_injury_report_keeps_missing_distinct_from_empty_and_applies_player_exclusions(gdb):
    data = SimpleNamespace(context_read=context._ReportReads())

    def outs(team):
        return factors._injuries(gdb, "nba", team, at(60), data)

    def put(minute, entries):
        store.save_snapshot(gdb, "nba", "league", "injuries", "espn", entries, now=at(minute))

    bad = {"team_id": "1", "athlete_id": "None", "status": "Out"}
    assert outs("1") is None
    put(1, [bad])
    assert outs("1") is None
    put(2, [])
    assert outs("1") == []
    a, b = (dict(bad, athlete_id=value) for value in ("12", "13"))
    put(3, [a, bad, b, dict(a, athlete_id="14", status="Active"), dict(a, team_id="2")])
    assert factors._not_listed(outs("1"), ["12"]) == [b]
    assert factors._not_listed(outs("1"), ["13"]) == [a]
    assert outs("2") == [dict(a, team_id="2")] and outs("3") == []
    assert outs("1") == [a, b]


def test_writer_committing_between_stats_is_visible_in_the_same_build(gdb, nba_game, monkeypatch, tmp_path):
    wanted = board(gdb, "nba", nba_game)
    key = next(iter(wanted))
    player = dict(wanted[key], stats=["points", "rebounds"])
    original = factors.compute
    ratings = []

    def compute(*a, **kw):
        result = original(*a, **kw)
        ratings.append(result["factors"]["team_rating"])
        if len(ratings) == 1:
            store.save_snapshot(gdb, "nba", "league", "powerindex", "espn",
                                [{"team_id": player["team_id"], "rating": 100}], now=at(30))
        return result

    monkeypatch.setattr(context, "_games_db", lambda: store.connect(tmp_path / "games.db", dsn=""))
    monkeypatch.setattr(factors, "compute", compute)
    _, summary = context.build("nba", "basketball", store.iso(at(60)), {key: player})
    assert summary["computed"] == 2 and ratings == [int(player["team_id"]), 100]


def test_unavailable_revision_or_failed_read_never_reuses_data(gdb):
    read = context._ReportReads()
    calls = []

    def query(db, key):
        calls.append(key)
        return len(calls)

    assert read(gdb, query, "x") == read(gdb, query, "x") == 1
    gdb.con.set_authorizer(lambda op, *args: sqlite3.SQLITE_DENY if op == sqlite3.SQLITE_PRAGMA else sqlite3.SQLITE_OK)
    try:
        assert read(gdb, query, "x") == 2 and read(gdb, query, "x") == 3
    finally:
        gdb.con.set_authorizer(None)
    assert read(gdb, query, "x") == 4
    other = SimpleNamespace(con=object())
    assert read(other, query, "x") == 5 and read(other, query, "x") == 6
    for i in range(100):
        read(gdb, query, str(i))
    assert len(read.rows) <= 64
    assert read(gdb, query, "0") == 107

    def fail(db, key):
        raise ValueError("unreadable")

    with pytest.raises(ValueError):
        read(gdb, fail, "bad")
    assert (fail, "bad") not in read.rows
