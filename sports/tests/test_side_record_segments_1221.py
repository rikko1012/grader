"""Receipt IDs stay ordered even as the number of sealed segments grows."""

from contextlib import closing
import json
import sqlite3

import pytest

from sports.new_sports import forecast, receipt_archive as arc, side_record as sr
from sports.tests.test_side_record_1215 import case  # noqa: F401


def _live(root, f, ids):
    path = root / forecast.DB_NAME
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS forecasts(id TEXT PRIMARY KEY,payload TEXT)")
        db.execute(arc.MANIFEST_DDL)
        db.executemany(
            "INSERT INTO forecasts(rowid,id,payload) VALUES(?,?,?)",
            [(n, f"id-{n}", json.dumps(f)) for n in ids],
        )
    return path


def _segment(path, f, name, ids, *, view=False):
    """Small sealed fixture. A packed archive exposes _rowid through a view."""
    file = f"forecasts/{name}.sqlite"
    p = arc.archive_dir(path.parent) / file
    p.parent.mkdir(parents=True, exist_ok=True)
    table = "backing" if view else "seg_rows"
    with closing(sqlite3.connect(p)) as db, db:
        db.execute(f"CREATE TABLE {table}(_rowid INTEGER PRIMARY KEY,id TEXT,payload TEXT)")
        db.executemany(
            f"INSERT INTO {table} VALUES(?,?,?)",
            [(n, f"id-{n}", json.dumps(f)) for n in ids],
        )
        if view:
            db.execute("CREATE VIEW seg_rows AS SELECT _rowid,id,payload FROM backing")
    entry = dict(
        segment_id=name, file=file, bytes=p.stat().st_size,
        key_range=dict(rowid_lo=min(ids), rowid_hi=max(ids)),
    )
    with closing(sqlite3.connect(path)) as live, live:
        live.execute(
            "INSERT INTO archive_manifest VALUES(?,?,?,?,?,?)",
            (name, "forecasts", min(ids), max(ids), len(ids), json.dumps(entry)),
        )
    return p


def _cursor(db):
    return db.execute("SELECT n,rid FROM cursor_v1").fetchone()


def _assert_index(db, ids):
    assert _cursor(db) == (max(ids), f"id-{max(ids)}")
    assert {r[0] for r in db.execute("SELECT rid FROM selected_v1")} == {f"id-{n}" for n in ids}


def test_restart_and_rotation_across_overlapping_segments(tmp_path, case, monkeypatch):
    f, _, now = case
    path = _live(tmp_path, f, [128, 169, 170])
    for i in reversed(range(1, 43)):
        _segment(path, f, str(i), [n for n in range(i, 169, 42) if n != 128], view=i % 2)

    original = arc._open_segment
    opened = []

    def one_at_a_time(*args):
        if opened:
            with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                opened[-1].execute("SELECT 1")
        opened.append(original(*args))
        return opened[-1]

    monkeypatch.setattr(arc, "_open_segment", one_at_a_time)
    # Time runs out after the first checkpoint. The cursor and the selected
    # receipts must be durable together, including the final hot row.
    with closing(sqlite3.connect(tmp_path / sr.INDEX)) as db:
        def check():
            if _cursor(db):
                raise TimeoutError

        with pytest.raises(TimeoutError):
            sr._update_index(db, path, check, now)
        _assert_index(db, range(1, 129))
    with closing(sqlite3.connect(path)) as live, live:
        live.execute("DELETE FROM forecasts WHERE rowid IN (128,169)")
    _segment(path, f, "rotated", [128, 169], view=True)
    with closing(sqlite3.connect(tmp_path / sr.INDEX)) as db:
        sr._update_index(db, path, lambda: None, now)
        _assert_index(db, range(1, 171))
        # Once the cursor is hot and the history is behind it, no segment
        # should be opened to process a new live receipt.
        monkeypatch.setattr(arc, "_open_segment", lambda *_: pytest.fail("reopened history"))
        _live(tmp_path, f, [171])
        sr._update_index(db, path, lambda: None, now)
        _assert_index(db, range(1, 172))


def test_archived_cursor_sparse_holes_and_restored_source(tmp_path, case):
    f, _, now = case
    n = 10**10
    path = _live(tmp_path, f, [1, 2])
    with closing(sqlite3.connect(":memory:")) as db:
        sr._update_index(db, path, lambda: None, now)
        with closing(sqlite3.connect(path)) as live, live:
            live.execute("DELETE FROM forecasts")
        _segment(path, f, "sparse", [1, 2, n], view=True)
        _live(tmp_path, f, [n + 1])
        checks = iter(range(24))
        sr._update_index(db, path, lambda: next(checks), now)
        _assert_index(db, [1, 2, n, n + 1])
        # Restoring a different database invalidates the cursor, so old ID
        # 1 must disappear and the new archive must be replayed from zero.
        restored = tmp_path / "restored"
        restored.mkdir()
        path = _live(restored, f, [n + 1])
        _segment(path, f, "restored", [2, n])
        with closing(sqlite3.connect(path)) as live, live:
            live.execute("UPDATE forecasts SET id='restored'")
        sr._update_index(db, path, lambda: None, now)
        assert _cursor(db) == (n + 1, "restored")
        assert {r[0] for r in db.execute("SELECT rid FROM selected_v1")} == {"id-2", f"id-{n}", "restored"}


def test_excluded_receipts_advance_cursor_without_creating_records(tmp_path, case, monkeypatch):
    f, _, now = case
    old = dict(f, sport="unsupported")
    path = _live(tmp_path, old, [130])
    _segment(path, old, "empty", range(1, 130))
    with closing(sqlite3.connect(":memory:")) as db:
        sr._update_index(db, path, lambda: None, now)
        assert _cursor(db) == (130, "id-130")
        assert db.execute("SELECT COUNT(*) FROM selected_v1").fetchone() == (0,)
        monkeypatch.setattr(arc, "_open_segment", lambda *_: pytest.fail("reopened history"))
        _live(tmp_path, f, [131])
        sr._update_index(db, path, lambda: None, now)
        _assert_index(db, [131])


def test_duplicate_at_window_boundary_never_commits(tmp_path, case):
    f, _, now = case
    path = _live(tmp_path, f, range(1, 129))
    _segment(path, f, "duplicate", [128])
    with closing(sqlite3.connect(":memory:")) as db:
        with pytest.raises(ValueError, match="receipt order"):
            sr._update_index(db, path, lambda: None, now)
        assert not _cursor(db)


def test_missing_active_segment_cannot_advance_past_gap(tmp_path, case):
    f, _, now = case
    path = _live(tmp_path, f, [1, 3])
    segment = _segment(path, f, "missing", [2])
    segment.rename(segment.with_suffix(".unavailable"))
    with closing(sqlite3.connect(":memory:")) as db:
        with pytest.raises(arc.ArchiveCorrupt):
            sr._update_index(db, path, lambda: None, now)
        assert not _cursor(db)
