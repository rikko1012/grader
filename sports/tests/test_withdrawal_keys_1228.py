"""Early exclusion of exact listed IDs in the two covering withdrawal reads."""
from contextlib import closing
import sqlite3

import pytest

from sports import adapters, store, worker
from sports.tests.test_store_slow_1109 import NOW, _o, _t, _varied_store


SWITCH = "SPORTS_WITHDRAWAL_KEYS_1228"


class Reads:
    """Count table payloads delivered by SQLite, before any Python filtering."""
    def __init__(self, con, error=None):
        self.con, self.error = con, error
        self.statements = []
        self.fetched = []

    def execute(self, sql, args):
        self.statements.append((sql, args))
        if self.error and "json_each" in sql:
            raise sqlite3.OperationalError(self.error)
        return self.stream(self.con.execute(sql, args))

    def stream(self, rows):
        for row in rows:
            self.fetched.append(row["source_key"])
            yield row


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv(SWITCH, "1")
    with closing(store.connect(tmp_path / "canonical.db")) as con:
        yield con


def test_exact_order_with_late_revisions_duplicates_cold_keys_and_other_feeds(db, monkeypatch):
    _varied_store(db)
    strings = ["0001", "1", "1.0", "Case", "case", "É", "E\u0301", "emoji-🏒", 'q"\\?', "a') OR 1 --"]
    store.put_many(db, [_o("prizepicks", k, -1) for k in strings])
    before = db.total_changes
    for league in ("nba", "nfl"):
        for venue in ("prizepicks", "underdog", "kalshi"):
            full = worker._board_offers(db, league, venue, NOW)
            ids = [row.offer_id for _, row in full]
            for seen in (set(), set(ids[::2]), set(ids), {"absent"}, set(strings[1::2])):
                with monkeypatch.context() as old:
                    old.setenv(SWITCH, "0")
                    expected = worker._board_offers(db, league, venue, NOW, seen)
                read = Reads(db)
                assert worker._board_offers(read, league, venue, NOW, seen) == expected
                assert read.fetched == [item.offer_id for _, item in expected]
                assert len(read.statements) == 1
    assert db.total_changes == before and not db.in_transaction


def test_unique_list_is_uncorrelated_and_payloads_are_skipped_before_sorting(db, monkeypatch):
    keys = [f"pp-{i:05d}" for i in range(1200)]
    store.put_many(db, [_o("prizepicks", k, -20) for k in keys])
    seen = set(keys[10:])
    def run(flag):
        monkeypatch.setenv(SWITCH, flag)
        reader, steps = Reads(db), []
        db.set_progress_handler(lambda: steps.append(1), 100)
        try:
            result = worker._board_offers(reader, "nba", "prizepicks", NOW, seen)
        finally:
            db.set_progress_handler(None, 0)
        return result, reader, len(steps)
    prior, old, before = run("0")
    current, fresh, after = run("1")
    assert prior == current and len(old.fetched) == 1200 and fresh.fetched == keys[:10]
    assert after < before
    (sql, args), = fresh.statements
    assert keys[-1] not in sql and len(args) == 6
    plan = " | ".join(r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql, args))
    assert plan.count("COVERING INDEX records_offer_seen") == 2, plan
    assert "CORRELATED" not in plan and "SCAN records" not in plan, plan
    assert plan.count("SCAN json_each") == 1 and "LIST SUBQUERY" in plan, plan


@pytest.mark.parametrize("seen", [{"a", None}, {"a", 3}, {"a", "x\x00y"}, {"a", "x"*257}, ["a"]])
def test_non_text_or_oversize_lists_keep_python_filter(db, seen):
    store.put_many(db, [_o("prizepicks", k, -2) for k in ("a", "b")])
    reader = Reads(db)
    result = worker._board_offers(reader, "nba", "prizepicks", NOW, seen)
    assert [o.offer_id for _, o in result] == ["b"]
    assert "json_each" not in reader.statements[0][0]


def test_only_missing_json_support_retries_without_list(db):
    store.put_many(db, [_o("underdog", k, -2) for k in ("a", "b")])
    reader = Reads(db, "no such table: json_each")
    result = worker._board_offers(reader, "nba", "underdog", NOW, {"a"})
    assert [o.offer_id for _, o in result] == ["b"]
    assert len(reader.statements) == 2 and "json_each" not in reader.statements[-1][0]
    locked = Reads(db, "database is locked")
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        worker._board_offers(locked, "nba", "underdog", NOW, {"a"})
    assert len(locked.statements) == 1


def test_store_changed_unchanged_removed_and_incomplete_board_are_identical(db, tmp_path, monkeypatch):
    rows = [_o("prizepicks", k, -20) for k in ("changed", "kept", "removed")]
    store.put_many(db, rows)
    batch = adapters.Batch()
    batch.add(_o("prizepicks", "changed", 1, line=22.5))
    batch.add(_o("prizepicks", "kept", 1))
    batch.add(_o("prizepicks", "added", 1))
    with closing(store.connect(tmp_path / "reference.db")) as ref:
        db.backup(ref)
        for ok in (False, True):
            with monkeypatch.context() as old:
                old.setenv(SWITCH, "0")
                expected = worker._store_offers(ref, "prizepicks", "nba", batch, _t(1), ok)
            result = worker._store_offers(db, "prizepicks", "nba", batch, _t(1), ok)
            assert result == expected and result["removed"] == int(ok)
            sql = """SELECT record_id,source_key,content_hash,revision,late,known_at,last_seen_at,seen_count,payload
                     FROM records WHERE kind='offer' ORDER BY rid"""
            assert db.execute(sql).fetchall() == ref.execute(sql).fetchall()
