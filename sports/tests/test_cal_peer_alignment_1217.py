"""Verify the lower-memory daily market join against the previous selection rules."""
from contextlib import closing
import sqlite3

import pytest

from sports.model import cal
from sports.tests.test_grades_daily_mem_1211 import build, old_rows_from_learning


class CountingInputs:
    def __init__(self, db):
        self.db, self.keys = db, []

    def execute(self, statement, args):
        if "WHERE forecast_id = ?" in statement:
            self.keys.append(args[0])
        return self.db.execute(statement, args)


@pytest.mark.parametrize("legacy", [False, True])
def test_league_selection_skips_unrelated_inputs_but_keeps_legacy_collisions(tmp_path, legacy):
    root = build(tmp_path / "model", keys=120, mkts=3, days=2, seed=1217)
    with closing(sqlite3.connect(root / "learning.db")) as db, closing(
            sqlite3.connect(root / "forecasts.db")) as inputs:
        if legacy:
            # Loading both leagues is required if an event namespace is missing.
            db.execute("UPDATE scorecard SET event_id='legacy' WHERE model_version='sm-1'")
        expected = old_rows_from_learning(db, inputs)
        foreign = {r[0] for r in db.execute("SELECT forecast_id FROM scorecard WHERE league='nfl'")}
        traced = CountingInputs(inputs)
        actual = cal.rows_from_learning(db, traced, league="nba")
        assert actual == [r for r in expected if r["league"] == "nba"]
        assert actual and traced.keys
        assert bool(foreign.intersection(traced.keys)) is legacy


def test_market_lookup_obeys_offer_time_order_last_correction_and_null_policy():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE inputs(forecast_id,model_version,offer_record_id,forecast_at)")
        db.execute("CREATE TABLE scorecard(forecast_id,model_version,p_over,p_under,superseded)")
        db.executemany("INSERT INTO inputs VALUES (?,?,?,?)", [
            ("a", "mkt-1", "offer", "first"),
            ("b", "mkt-2", "offer", "first"),
            ("c", "mc-1", "offer", "first"),
            ("d", "mc-1", "offer", "second"),
            ("e", "mkt-2", "offer", "second"),
            ("f", "mi-1", "offer", "second"),
        ])
        db.executemany("INSERT INTO scorecard VALUES (?,?,?,?,?)", [
            ("a", "mkt-1", .1, .9, 0), ("b", "mkt-2", .6, .2, 0), ("a", "mkt-1", .5, .3, 0),
            ("a", "mkt-1", .2, .8, 1), ("b", "mkt-2", None, .3, 0), ("c", "mc-1", .1, .9, 0),
            ("d", "mc-1", .4, .6, 0), ("e", "mkt-2", .9, .1, 0), ("e", "mkt-2", .0, .0, 0),
            ("f", "mi-1", .7, .3, 0),
        ])
        keys = [("offer","second"), ("offer","none"), None, ("offer","first"), ("offer","second")]
        expected = cal._sig((cal._logit(.5 / .8) + cal._logit(.6 / .8)) / 2)
        for factory in (None, sqlite3.Row):
            db.row_factory = factory
            sql = []
            db.set_trace_callback(sql.append)
            prices = cal.aligned_market_chances(db, db, iter(keys))
            assert prices == [(.4, 1), None, None, (expected, 2), (.4, 1)]
            assert sum("FROM scorecard" in s for s in sql) == 1
            assert cal.aligned_market_chances(db, None, iter(keys)) == [None] * len(keys)
            assert cal.aligned_market_chances(db, db, []) == []


def test_input_batch_limits_its_snapshot_and_releases_it_on_failure():
    with closing(sqlite3.connect(":memory:")) as con:
        log = []
        con.set_trace_callback(log.append)
        with cal.input_batch(con) as reader:
            with cal.input_batch(reader) as nested:
                assert reader is nested
                for i in range(1025):
                    assert nested.execute("SELECT ?", (i,)).fetchone() == (i,)
                assert con.in_transaction
                with pytest.raises(ValueError, match="read only"):
                    reader.execute("CREATE TABLE nope (x)")
        assert log.count("BEGIN") == log.count("ROLLBACK") == 3
        assert not con.in_transaction and con.total_changes == 0
        with pytest.raises(sqlite3.OperationalError):
            with cal.input_batch(con) as reader:
                reader.execute("SELECT * FROM missing")
        assert not con.in_transaction


def test_input_batch_never_rolls_back_a_callers_transaction():
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("CREATE TABLE edits (x)")
        con.execute("INSERT INTO edits VALUES (1)")
        with cal.input_batch(con) as reader:
            assert reader is con
            assert reader.execute("SELECT x FROM edits").fetchone() == (1,)
        assert con.in_transaction
        con.commit()
        with cal.input_batch(con) as reader:
            assert reader.execute("SELECT x FROM edits").fetchone() == (1,)
            reader.close_batch()
            con.execute("INSERT INTO edits VALUES (2)")
        assert con.in_transaction
        assert con.execute("SELECT COUNT(*) FROM edits").fetchone() == (2,)
