"""speed-storage-1217: lol.db's write-ahead log is cut back with every row kept, and never by force."""
import sqlite3

import pytest

from lol.center import store, worker


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "lol.db"
    monkeypatch.setenv("LOL_CENTER_DB", str(path))
    monkeypatch.setenv("LOL_WAL_LIMIT_MB", "1")
    monkeypatch.setattr(worker, "_WAL", {"next": 0.0})
    con = store.connect()
    con.executemany("INSERT INTO meta VALUES (?, ?)", ((f"k{i}", "x" * 4000) for i in range(1500)))
    con.commit()
    yield path, con
    con.close()


def rows(path):
    con = sqlite3.connect(path)
    try:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return con.execute("SELECT k, v FROM meta ORDER BY k").fetchall()
    finally:
        con.close()


def test_the_log_is_cut_and_every_row_stays(db):
    path, con = db
    wal = path.with_name("lol.db-wal")
    before = rows(path)
    assert wal.stat().st_size > 1048576 and len(before) == 1500
    out = worker.trim_wal(now=1000.0)
    assert out["busy"] is False and out["before_mb"] > 1 and out["after_mb"] == 0 and wal.stat().st_size == 0
    assert rows(path) == before
    con.execute("INSERT INTO meta VALUES ('later', '1')")                          # the open writer carries on
    con.commit()
    assert len(rows(path)) == 1501


def test_a_reader_is_never_cut_off(db, monkeypatch):
    path, con = db
    monkeypatch.setattr(worker, "WAL_WAIT_S", 0.05)
    reader = sqlite3.connect(path)
    reader.execute("BEGIN")
    assert reader.execute("SELECT count(*) FROM meta").fetchone()[0] == 1500
    con.execute("INSERT INTO meta VALUES ('during', '1')")
    con.commit()
    assert worker.trim_wal(now=1000.0)["busy"] is True
    assert reader.execute("SELECT count(*) FROM meta").fetchone()[0] == 1500         # its snapshot is intact
    reader.close()
    assert worker.trim_wal(now=1001.0) is None                                       # not before the next window
    assert worker.trim_wal(now=1000.0 + worker.WAL_EVERY_S)["busy"] is False
    assert len(rows(path)) == 1501


def test_off_switch_and_small_logs_do_nothing(db, monkeypatch):
    path, _ = db
    size = path.with_name("lol.db-wal").stat().st_size
    for limit in ("0", "500"):
        monkeypatch.setenv("LOL_WAL_LIMIT_MB", limit)
        monkeypatch.setattr(worker, "_WAL", {"next": 0.0})
        assert worker.trim_wal(now=1000.0) is None
    assert path.with_name("lol.db-wal").stat().st_size == size
