"""Legacy CS2 market observations must respect a revised baseline start."""
from contextlib import closing
import sqlite3
from types import SimpleNamespace

import moneyline
import player_research_cs2 as cs


def _log(path):
    day = "2026-12-11T"
    with closing(sqlite3.connect(path)) as con, con:
        con.executescript(moneyline._SCHEMA)

        def add(mid, model, at, price, start="12:00Z"):
            con.execute("""INSERT INTO ml_forecasts
                           (match_id,model_version,logged_ts,platform,prob_a,team_a,team_b,start,available)
                           VALUES (?,?,?,'kalshi',?,'Alpha','Bravo',?,?)""",
                        (f"hltv:{mid}", model, day + at, price, day + start, int(price is not None)))

        baseline = moneyline.MODEL_VERSION
        add(1, baseline, "09:00Z", .42)
        add(1, "ml-sides-2", "09:00Z", .36)
        add(1, baseline, "10:00Z", .75)  # exactly at the revised start
        add(1, "ml-sides-2", "10:10Z", .87)
        add(1, baseline, "10:30Z", None, "12:00+02:00")
        add(1, "ml-candidate-1", "10:40Z", .91, "08:00Z")
        add(2, "ml-sides-2", "11:00Z", .64)  # no baseline, own start still applies
        add(2, "ml-sides-2", "12:00Z", .86)
        add(3, baseline, "10:30Z", .71)
        add(3, baseline, "10:45Z", None, "10:00Z")
        add(4, baseline, "11:15Z", .59)
        add(4, baseline, "11:30Z", None, "bad")


def test_earlier_unavailable_baseline_bounds_both_policies(tmp_path, monkeypatch):
    db = tmp_path / "history.db"
    _log(db)
    monkeypatch.setattr(moneyline, "db_path", lambda: db)
    games = {mid: {"date": "2026-12-11", "teams": (7, 9), "names": ("Alpha", "Bravo"), "best_of": 3}
             for mid in (1, 2, 3, 4)}
    rows = cs._moneyline_rows(db, tuple(games))
    assert [(mid, model, p) for mid, model, *_, p in rows] == [
        (1, "ml-baseline-1", .42), (1, "ml-sides-2", .36),
        (2, "ml-sides-2", .64), (4, "ml-baseline-1", .59),
    ]
    assert cs._moneyline(games, tuple(games)) == {
        (1, 7): 36, (1, 9): 64, (2, 7): 64, (2, 9): 36, (4, 7): 59, (4, 9): 41,
    }


def test_forecast_reads_keep_indexed_match_and_model_lookups(tmp_path, monkeypatch):
    db = tmp_path / "history.db"
    _log(db)
    reads = []
    connect = cs.sqlite_ro.ro_connect

    def traced(*args, **kwargs):
        con = connect(*args, **kwargs)
        con.set_trace_callback(reads.append)
        return con

    monkeypatch.setattr(cs.sqlite_ro, "ro_connect", traced)
    assert cs._moneyline_rows(db, (1,))
    queries = [q for q in reads if "ml_forecasts" in q]
    assert queries
    with closing(connect(db)) as con:
        for sql in queries:
            plan = " ".join(row[-1] for row in con.execute("EXPLAIN QUERY PLAN " + sql))
            assert "SEARCH ml_forecasts" in plan and "match_id=?" in plan and "model_version=?" in plan
            assert "SCAN ml_forecasts" not in plan and "TEMP B-TREE" not in plan


def test_slow_cutoff_does_not_extend_budget_or_return_partial_rows(tmp_path, monkeypatch):
    db = tmp_path / "history.db"
    _log(db)
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(cs, "time", SimpleNamespace(monotonic=lambda: clock.now))
    connect = cs.sqlite_ro.ro_connect
    reads = []

    def trace(sql):
        if "hltv:2" in sql:
            reads.append(sql)
            clock.now = .201

    def slow(*args, **kwargs):
        con = connect(*args, **kwargs)
        con.set_trace_callback(trace)
        return con

    monkeypatch.setattr(cs.sqlite_ro, "ro_connect", slow)
    assert cs._moneyline_rows(db, (1, 2)) == []
    assert len(reads) == 1
