"""Offline selection equivalence and I/O budget for the moneyline quote archive."""

import hashlib
import sqlite3
from datetime import timedelta

import pytest

import ml_eval
import ml_store
import moneyline
from tests import test_ml_store as fixture

store = fixture.store


@pytest.mark.parametrize(
    "context,count,digest",
    [
        ("0", 5422, "3a2d5165e8ab0a3a81c16b070a7b0e46168fa81e77318c306326c4cbfd209188"),
        ("1", 262, "b7d3a463e800d403056c3f75905638b5df6262db5cc8c010f0be65b2dbf1e782"),
    ],
)
def test_same_exact_selection_with_only_one_quote_read(monkeypatch, context, count, digest):
    # Frozen on e704657ac, including tied asks, unlinked quotes and reschedules.
    monkeypatch.setenv("ML_COLD_CONTEXT", context)
    con = sqlite3.connect(":memory:")
    try:
        con.executescript(moneyline._SCHEMA)
        assert fixture.history(con) == 25730
        now = (fixture.NOW + timedelta(days=17)).timestamp()
        trace = []
        con.set_trace_callback(trace.append)
        rows = sorted(ml_store._keep_rowids(con, now, before=ml_store.retain_from(now)))
        assert len(rows) == count and hashlib.sha256(str(rows).encode("ascii")).hexdigest() == digest
        assert sum("FROM ml_quotes" in q for q in trace) == 1
        forecasts = [q for q in trace if "FROM ml_forecasts" in q]
        assert len(forecasts) == 1
        plan = con.execute("EXPLAIN QUERY PLAN " + forecasts[0]).fetchall()
        assert not any("INDEX" in x[3] or "TEMP B-TREE" in x[3] for x in plan)
    finally:
        con.close()


def test_sequential_forecast_read_matches_sqlite_extrema():
    con = sqlite3.connect(":memory:")
    try:
        con.executescript(moneyline._SCHEMA)
        # Preserve the readers' order: SQL extrema of stored TEXT, then parse.
        values = [
            [None, None],
            ["2026-10-03 14:00:00+09:00", "2026-10-03T13:59:00-04:00", None],
            ["invalid", "1990-02-03T09:08:00Z", "2009-01-01"],
            ["9", "10", "2026-12-31", "9"],
            ["2026-06-01", b"1666666666", None],
            ["1888888888", "2000-01-01", "0000", "2025-01-01"],
        ]
        con.executemany(
            "INSERT INTO ml_forecasts(match_id,model_version,logged_ts,start) VALUES(?, 'test', ?, ?)",
            [(str(i), str(j), raw) for i, starts in enumerate(values) for j, raw in enumerate(starts)],
        )
        expected = {
            m: (ml_eval._ts(lo), ml_eval._ts(hi))
            for m, lo, hi in con.execute(
                "SELECT match_id, MIN(start), MAX(start) FROM ml_forecasts GROUP BY match_id"
            )
        }
        got = ml_store._forecast_bounds(con, ml_eval._ts)
        assert {m: got.get(m, (None, None)) for m in expected} == expected
    finally:
        con.close()


def test_bounded_temp_batches_do_not_block_a_separate_writer(store, monkeypatch):
    # The ordinary fixture schema is created once. A second connection below
    # writes through the normal append route while the TEMP list is populated.
    connect = moneyline._connect
    db = moneyline.db_path()
    con = connect()
    triggers = "SELECT name,sql FROM sqlite_master WHERE type='trigger' ORDER BY name"
    try:
        before = con.execute(triggers).fetchall()
        con.executemany(
            "INSERT INTO ml_quotes(platform,market_id,outcome_id,received_ts,match_id,start) "
            "VALUES('fixture',?,'A','2026-09-01','same','2027-01-01')",
            [(str(i),) for i in range(1279)],
        )
        con.commit()
    finally:
        con.close()
    batches = []

    def trace(sql):
        if not sql.startswith("INSERT INTO temp.ml_keep"):
            return
        batches.append(sql)
        if len(batches) == 1:
            other = sqlite3.connect(db, timeout=0.01)
            try:
                other.execute(
                    "INSERT INTO ml_forecasts(match_id,model_version,logged_ts,start) VALUES('same','v','now','2027-01-01')"
                )
                other.commit()
            finally:
                other.close()

    def traced():
        con = connect()
        con.set_trace_callback(trace)
        return con

    monkeypatch.setattr(moneyline, "_connect", traced)
    result = ml_store.archive_pass(fixture.NOW)
    assert result["error"] is None and result["kept_old_rows"] == 1279 and result["rows"] == 0
    with sqlite3.connect(db) as check:
        assert check.execute(triggers).fetchall() == before
        assert check.execute("SELECT COUNT(*) FROM ml_forecasts").fetchone()[0] == 1
        assert check.execute("SELECT COUNT(*) FROM ml_quotes").fetchone()[0] == 1279
    assert len(batches) == 3
