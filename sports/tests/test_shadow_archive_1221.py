"""180-day shadow rotation: true SQLite backup, lossless replay, restart and rollback protection."""
from contextlib import closing
from types import SimpleNamespace
import sqlite3

import pytest

from sports import worker
from sports.model import nflv2, nrm1, shadow, shadow_archive as cold, sn1
from sports.tests.test_shadow_dedupe_1209 import _hcon, _norm, _record_runs

NOW = "2026-02-02T12:00:00Z"


@pytest.fixture
def room(monkeypatch, tmp_path):
    monkeypatch.setattr(cold.config, "DATA_DIR", tmp_path / "live")
    monkeypatch.setattr(worker, "data_usage", lambda: (10, 4, "model/shadow.db"))
    monkeypatch.setattr(worker, "store_cap_mb", lambda largest_mb: (10000, 20000))
    monkeypatch.setattr(cold.shutil, "disk_usage", lambda path: SimpleNamespace(free=20 * 10**9))


def _insert(con, sid, at="2023-01-01T00:00:00Z"):
    con.execute("INSERT INTO shadow_forecasts(shadow_id,forecast_at,pmf_json) VALUES (?,?,?)",
                (sid, at, "[0.3,0.7]"))


def _counts(con):
    return tuple(con.execute("SELECT count(*) FROM " + t).fetchone()[0]
                 for t in ("shadow_forecasts", "shadow_cold_v1"))


@pytest.mark.usefixtures("room")
@pytest.mark.parametrize("model,read", [("sn-1", sn1._rows), ("nrm-1", nrm1._rows), ("sm-nfl-2", nflv2.book_rows)])
def test_replay_after_backup_restore_and_rowid_reuse(tmp_path, monkeypatch, model, read):
    src, backup, restored = (tmp_path / f"{p}.db" for p in ("src", "backup", "restored"))
    _record_runs(src, model)
    with closing(shadow.db(src)) as con:
        con.execute("UPDATE shadow_forecasts SET forecast_at='2023-'||substr(forecast_at,6)")
        con.commit()
        before = con.execute("SELECT * FROM shadow_forecasts ORDER BY shadow_id").fetchall()
        # Recompute the expected output after dating the synthetic fixture to the past.
        with closing(_hcon()) as h:
            expected = _norm(read(h, src))
        monkeypatch.setattr(cold, "MAX_ROWS", 3)
        assert cold.rotate(con, NOW, 180) == {"state": "behind", "rotated": 3}
        assert _counts(con) == (5, 3)
        assert not con.in_transaction
    with closing(shadow.db(src)) as con:
        # Legacy rollback: even a blanket DELETE cannot discard unarchived history.
        con.execute("DELETE FROM shadow_forecasts WHERE forecast_at < datetime('now', '-180 days')")
        con.commit()
        assert _counts(con) == (5, 3)
        assert cold.rotate(con, NOW, 180)["rotated"] == 3
        assert cold.rotate(con, NOW, 180) == {"state": "current", "rotated": 2}
        assert cold.rotate(con, NOW, 180)["rotated"] == 0
        assert _counts(con) == (0, 8)
        with pytest.raises(sqlite3.IntegrityError, match="already retired"):
            con.execute("INSERT OR IGNORE INTO shadow_forecasts(shadow_id) VALUES (?)", (before[0][0],))
        con.rollback()
        _insert(con, "new", NOW)  # reuses rowid 1
        con.commit()
        assert con.execute("SELECT rowid FROM shadow_forecasts").fetchone()[0] == 1
        with closing(sqlite3.connect(backup)) as dest:
            con.backup(dest)
    assert cold.restore_copy(backup, restored) == 8
    with pytest.raises(FileExistsError):
        cold.restore_copy(backup, restored)
    with closing(sqlite3.connect(restored)) as con:
        assert con.execute("SELECT * FROM shadow_forecasts WHERE shadow_id!='new' ORDER BY shadow_id").fetchall() == before
        assert con.execute("SELECT rowid FROM shadow_forecasts WHERE shadow_id='new'").fetchone() == (1,)
    with closing(_hcon()) as h:
        assert expected and expected == _norm(read(h, restored))
    with closing(sqlite3.connect(src)) as con:
        assert _counts(con) == (1, 8)


@pytest.mark.usefixtures("room")
def test_corruption_fails_closed_at_rotation_and_restore(tmp_path, monkeypatch):
    path = tmp_path / "shadow.db"
    with closing(shadow.db(path)) as con:
        _insert(con, "a")
        _insert(con, "b")
        con.execute("""CREATE TRIGGER bad AFTER INSERT ON shadow_cold_v1 WHEN NEW.shadow_id='b'
                       BEGIN UPDATE shadow_cold_v1 SET digest=x'00' WHERE shadow_id='b'; END""")
        con.commit()
        with pytest.raises(ValueError):
            cold.rotate(con, NOW, 180)
        assert _counts(con) == (2, 0) and not con.in_transaction
        con.execute("DROP TRIGGER bad")
        assert cold.rotate(con, NOW, 180)["rotated"] == 2
        con.execute("UPDATE shadow_cold_v1 SET source_rowid=99 WHERE shadow_id='b'")
        con.commit()
    with pytest.raises(ValueError, match="identity"):
        cold.restore_copy(path, tmp_path / "broken.db")
    assert not (tmp_path / "broken.db").exists()


def test_disk_guards_clock_and_unrecognized_schema_leave_originals(tmp_path, monkeypatch):
    path = tmp_path / "s.db"
    with closing(shadow.db(path)) as con:
        _insert(con, "old")
        con.commit()
        monkeypatch.setattr(worker, "data_usage", lambda: (20, 10, "model/shadow.db"))
        assert cold.rotate(con, "2023-02-01T00:00:00Z", 180)["rotated"] == 0
        for cap, free in ((1, 99999), (99999, None), (99999, worker.DISK_FREE_FLOOR_MB + 10)):
            monkeypatch.setattr(worker, "store_cap_mb", lambda largest_mb: (cap, free))
            assert cold.rotate(con, NOW, 180)["state"] == "insufficient_room"
        assert _counts(con) == (1, 0)
        con.execute("ALTER TABLE shadow_forecasts ADD COLUMN unknown TEXT")
    monkeypatch.setattr(cold, "_room", lambda: True)
    monkeypatch.setattr(shadow, "load", lambda _: {"markets": {}})
    rec = shadow.Recorder("nfl", None, NOW, path=path)
    assert _counts(rec.con) == (1, 0) and not rec.con.in_transaction
    assert rec.close()["retention"] == {"state": "error", "error": "ValueError", "rotated": 0}
