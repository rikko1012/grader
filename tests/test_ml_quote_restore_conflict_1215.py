"""A quote restore must not count a row that disagrees with the original."""

import sqlite3
from contextlib import closing

import pytest

import ml_store
import moneyline

INSERT = "INSERT INTO ml_quotes(rowid,platform,market_id,outcome_id,received_ts,ask) VALUES (?,?,?,?,?,?)"
AT = "2026-10-01T10:00:00.000000Z"


def add(path, rows):
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript(moneyline._SCHEMA)
        conn.executemany(INSERT, rows)


def read(path):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT rowid,* FROM ml_quotes ORDER BY rowid").fetchall()


@pytest.mark.parametrize("bad_id,ask", [(219, .56), (450, .45), (219, None)])
def test_copy_never_skips_a_different_quote_or_identity(tmp_path, bad_id, ask):
    src, dst = tmp_path / "in.db", tmp_path / "out.db"
    add(src, [(51, "x", "on", "a", AT, .5), (219, "x", "on", "b", AT, .45)])
    add(dst, [(bad_id, "x", "on", "b", AT, ask)])
    before = read(dst)
    with pytest.raises(sqlite3.IntegrityError):
        ml_store.restore_db(dst, db=src)
    assert read(dst) == before


def test_duplicate_against_a_matching_sparse_quote_is_an_exact_replay(tmp_path):
    src, dst = tmp_path / "in.db", tmp_path / "out.db"
    add(src, [(51, "x", "on", "a", AT, .5), (219, "x", "on", "b", AT, .45)])
    assert ml_store.restore_db(dst, db=src) == 2
    assert ml_store.restore_db(dst, db=src) == 2
    assert read(dst) == read(src)
