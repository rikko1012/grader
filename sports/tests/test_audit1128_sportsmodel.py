"""Audit 2026-11-28 (sportsmodel): reproducers for the NBA/NFL model-input defects fixed behind default-OFF switches.

SPORTS_FIX_POS_ORDER   - upcoming-row position = most recent listing (the old query had no ORDER BY)
SPORTS_FIX_CRAWL_RETRY - an NBA crawl item that used up its attempts is retried daily instead of never
Off = the original behaviour, asserted here as well."""
from __future__ import annotations

import sqlite3

import pytest

from sports import net
from sports.model import datasets, forward


# ------------------------------------------------------------------------------------------- SPORTS_FIX_POS_ORDER
def _pos_db(tbl, league):
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute(f"CREATE TABLE {tbl} (game_id TEXT, player_id TEXT, position TEXT)")
    con.execute("CREATE TABLE games (league TEXT, game_id TEXT, start_utc TEXT)")
    con.executemany("INSERT INTO games VALUES (?,?,?)", [(league, "g_new", "2026-11-20T18:00:00Z"),
                                                          (league, "g_old", "2026-09-10T18:00:00Z")])
    # the newest game is inserted FIRST and an older listing LAST (nfl_build re-inserts zero-participation snap rows
    # after the season's stat rows), so rowid order != game order
    con.executemany(f"INSERT INTO {tbl} VALUES (?,?,?)", [("g_new", "p1", "QB" if league == "nfl" else "C"),
                                                          ("g_old", "p1", "TE" if league == "nfl" else "G")])
    return con


@pytest.mark.parametrize("league,tbl,old,new", [("nfl", "nfl_pg", "TE", "QB"), ("nba", "nba_pg", "G", "C")])
def test_upcoming_position_is_the_most_recent_listing_under_the_flag(monkeypatch, league, tbl, old, new):
    monkeypatch.delenv("SCOUT_NFL_TWO_WAY", raising=False)
    con = _pos_db(tbl, league)
    monkeypatch.delenv("SPORTS_FIX_POS_ORDER", raising=False)
    assert forward.upcoming_positions(con, league) == {"p1": old}       # off: whatever row SQLite returns last
    monkeypatch.setenv("SPORTS_FIX_POS_ORDER", "1")
    assert forward.upcoming_positions(con, league) == {"p1": new}       # on: the player's latest game decides


# ----------------------------------------------------------------------------------------- SPORTS_FIX_CRAWL_RETRY
def _crawl_db(tmp_path):
    con = datasets.connect(tmp_path / "h.db")
    con.executemany("INSERT INTO crawl (league, item, state, attempts, error, updated_at) VALUES ('nba',?,?,?,?,?)",
                    [("event:1", "failed", 4, "HttpError: HTTP 503", "2026-01-01T00:00:00Z"),     # exhausted, old
                     ("event:2", "failed", 4, "HttpError: HTTP 503", datasets.now_utc())])        # exhausted, fresh
    con.commit()
    return con


def _state(con, item):
    return tuple(con.execute("SELECT state, attempts FROM crawl WHERE item = ?", (item,)).fetchone())


def test_exhausted_crawl_item_is_retried_daily_under_the_flag(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(datasets, "_nba_event", lambda con, eid, at: calls.append(eid) or True)
    con = _crawl_db(tmp_path)
    try:
        monkeypatch.delenv("SPORTS_FIX_CRAWL_RETRY", raising=False)
        out = datasets.nba_crawl(con, budget_s=30)
        assert calls == [] and out["events"] == 0                       # off: an exhausted item is never read again
        assert _state(con, "event:1") == ("failed", 4)
        monkeypatch.setenv("SPORTS_FIX_CRAWL_RETRY", "1")
        out = datasets.nba_crawl(con, budget_s=30)
        assert calls == ["1"] and out["events"] == 1                    # on: the old failure is recovered ...
        assert _state(con, "event:1")[0] == "done"
        assert _state(con, "event:2") == ("failed", 4)                  # ... a fresh one waits CRAWL_RETRY_AFTER_H
    finally:
        con.close()


def test_retried_item_that_fails_again_is_tried_once_per_run(tmp_path, monkeypatch):
    calls = []

    def boom(con, eid, at):
        calls.append(eid)
        raise net.HttpError(503, "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary")
    monkeypatch.setattr(datasets, "_nba_event", boom)
    monkeypatch.setenv("SPORTS_FIX_CRAWL_RETRY", "1")
    con = _crawl_db(tmp_path)
    try:
        out = datasets.nba_crawl(con, budget_s=30)
        assert calls == ["1"] and out["failed"] == 1                    # no loop inside one run
        assert _state(con, "event:1") == ("failed", 5)
    finally:
        con.close()
