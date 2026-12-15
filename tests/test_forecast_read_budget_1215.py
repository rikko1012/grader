"""A cursor export reads its page plus narrow index records, never the full blob table."""

import sqlite3
from contextlib import closing

import pytest

import picklog
from tests.test_eval_pipeline import _fill, db  # noqa: F401


@pytest.mark.parametrize(
    "table,reader,method,index",
    [
        ("forecasts", "_db", "forecasts_page", "forecasts_pick"),
        ("picks", "_read_db", "picks_page", "picks_match"),
    ],
)
@pytest.mark.usefixtures("db")
def test_bound_totals_without_recounting_wide_rows(monkeypatch, table, reader, method, index):
    _fill(100)
    with closing(picklog._db()) as con, con:
        con.executemany("INSERT INTO picks(id,match_slug) VALUES (?,?)", [(i, "same") for i in range(1, 101)])
        con.execute(f"DELETE FROM {table} WHERE id IN (7,23,31)")
    real = getattr(picklog, reader)
    seen = []

    def traced():
        c = real()
        c.set_trace_callback(seen.append)
        return c

    monkeypatch.setattr(picklog, reader, traced)
    page = getattr(picklog, method)(after_id=80, cutoff_id=94, limit=2)
    assert page["next_after"] == 82 and page["total_in_cutoff"] == 91
    (statement,) = [q for q in seen if f"COUNT(*) FROM {table}" in q]
    with closing(sqlite3.connect(picklog.DB)) as c:
        plan = c.execute("EXPLAIN QUERY PLAN " + statement).fetchall()
    assert any("COVERING INDEX " + index in str(row) for row in plan), plan


@pytest.mark.usefixtures("db")
@pytest.mark.parametrize("index", ["picks_match", "forecasts_pick"])
def test_no_or_partial_index_still_counts_all_rows(index):
    _fill(8)
    with closing(picklog._db()) as c, c:
        c.executemany("INSERT INTO picks(id,match_slug) VALUES (?,?)", [(i, "same") for i in range(1, 9)])
        c.execute("DROP INDEX " + index)
        if index == "picks_match":
            c.execute("CREATE INDEX picks_match ON picks(match_slug) WHERE id>4")
    assert picklog.forecasts_page(limit=3)["total_in_cutoff"] == 8
    assert picklog.picks_page(limit=3)["total_in_cutoff"] == 8
