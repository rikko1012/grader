"""The member's CS2 opponent query must remain indexed, bounded and all-or-nothing."""
import sqlite3
import sys
from types import SimpleNamespace

import pytest

import research_focus as focus


@pytest.fixture
def archive(tmp_path, monkeypatch):
    path = tmp_path / "published #1.db"
    monkeypatch.setitem(sys.modules, "picklog", SimpleNamespace(DB=path))
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE picks(id INTEGER PRIMARY KEY, player_id INTEGER, player, team, opponent, match_slug,
                match_start, logged_at, book DEFAULT 'underdog', prop DEFAULT 'hs', scope TEXT DEFAULT '12',
                line, line_type DEFAULT 'standard', lambda, actual, status DEFAULT 'settled', test DEFAULT 2,
                on_board DEFAULT 1, result DEFAULT '{}', actual_maps DEFAULT '["de_dust2","de_nuke"]');
            CREATE INDEX picks_match ON picks(match_slug);
            INSERT INTO picks(id, player_id, match_slug) VALUES (1,32,'hltv-123');
        """)
    db.close()
    return path


def test_exact_market_and_players_before_read_cap(archive):
    with sqlite3.connect(archive) as db:
        db.executemany("INSERT INTO picks(player_id,match_slug,prop,scope) VALUES (?,'hltv-123',?,?)",
                       [(32,"kills","12"), (32,"hs","1"), (33,"hs","12")] * 1700)
        db.execute("INSERT INTO picks(player_id,match_slug,test,on_board) VALUES (32,'hltv-123',0,0)")
        db.execute("INSERT INTO picks(player_id,match_slug) VALUES (32,'hltv-124')")
    db.close()
    assert focus._picks({"123"}) == []
    rows = focus._picks({"123"}, market=("hs", "12"), player_ids={"32"})
    assert [p["id"] for p in rows] == [1]
    assert rows[0]["actual_maps"] == '["de_dust2","de_nuke"]'
    assert focus._picks({"123"}, market=("hs", "123"), player_ids={32}) == []
    assert focus._picks({"123"}, market=("kills", "2"), player_ids={32}) == []


def test_full_roster_query_uses_match_index_under_variable_limit(archive, monkeypatch):
    with sqlite3.connect(archive) as db:
        db.execute("INSERT INTO picks(player_id,match_slug) VALUES (751,'hltv-123')")
    db.close()
    seen = []
    connect = sqlite3.connect

    class Audit(sqlite3.Connection):
        def execute(self, sql, params=()):
            if sql.startswith("SELECT "):
                plan = super().execute("EXPLAIN QUERY PLAN " + sql, params)
                assert any("USING INDEX picks_match" in step[3] for step in plan)
                seen.append(len(params))
            return super().execute(sql, params)

    monkeypatch.setattr(focus.sqlite3, "connect", lambda *a, **kw: connect(*a, factory=Audit, **kw))
    rows = focus._picks(range(1,151), market=("hs", "12"), player_ids=range(1,751))
    assert [row["player_id"] for row in rows] == [32]
    rows = focus._picks(range(1,151), market=("hs", "12"), player_ids=range(1,752))
    assert {row["player_id"] for row in rows} == {32,751}
    assert seen == [902,152]


@pytest.mark.parametrize("elapsed,expected", [(.45, True), (.85, False)])
def test_bounded_cold_read_has_distinct_timeout(archive, monkeypatch, elapsed, expected):
    ticks = [0.]
    monkeypatch.setattr(focus, "time", SimpleNamespace(monotonic=lambda: ticks.pop() if ticks else elapsed))
    if expected:
        assert len(focus._picks([123], market=("hs", "12"), player_ids={32})) == 1
    else:
        with pytest.raises(sqlite3.OperationalError, match="CS2 picks archive timed out"):
            focus._picks([123], market=("hs", "12"), player_ids={32})


def test_interrupted_sqlite_read_is_not_an_empty_archive(archive, monkeypatch):
    connect = sqlite3.connect

    class Interrupt(sqlite3.Connection):
        def set_progress_handler(self, callback, interval):
            super().set_progress_handler(lambda: 1, 1)

    monkeypatch.setattr(focus.sqlite3, "connect", lambda *a, **kw: connect(*a, factory=Interrupt, **kw))
    with pytest.raises(sqlite3.OperationalError, match="CS2 picks archive timed out") as caught:
        focus._picks([123], market=("hs", "12"), player_ids={32})
    assert str(caught.value.__cause__) == "interrupted"
