"""Lossless rotation at the existing shadow retention boundary, in the SAME SQLite backup.

Every index and reader of active forecasts keeps its current table. Inputs, confirmed IDs, scores, corrections
and settle cursors are never moved. A rollback binary still reads hot forecasts and cannot purge unarchived ones.
The cold table keeps original rowids as provenance only: SQLite may reuse a retired rowid. shadow_id is the key.

Offline research restore: call restore_copy(snapshot, destination) on a closed SQLite online-backup snapshot
outside the service data folder. Keep its returned research database separate from the running worker.
The copy includes the original companion tables. No automatic VACUUM, remote upload, or archive expiry.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import zlib

from .. import config
from . import shadow_payload

MAX_ROWS = 1024
MAX_BYTES = 2 * 1024 * 1024
MAX_RECORD = 128 * 1024
# Allow space for touched index pages, WAL and checkpoint, including reserve growth if this becomes the largest DB.
HEADROOM_MB = 256
COLUMNS = ("shadow_id model_version artifact_sha league stat event_id player_id offer_record_id platform line "
           "forecast_at event_start projection_mean p_over p_under p_push sides chosen_side p_side band factors_json "
           "pmf_lo pmf_json sm1_p_side").split()


def install(con):
    con.execute("""CREATE TABLE IF NOT EXISTS shadow_cold_v1 (
        shadow_id TEXT PRIMARY KEY, source_rowid INTEGER NOT NULL, digest BLOB NOT NULL, raw_bytes INTEGER NOT NULL, payload BLOB NOT NULL
        ) WITHOUT ROWID""")
    # Independent durable totals. One receipt per committed batch; never infer an expected count from
    # whichever compressed rows survived. SUM is offline only, no live scan as the archive grows.
    con.execute("""CREATE TABLE IF NOT EXISTS shadow_cold_batches_v1 (
        batch INTEGER PRIMARY KEY, moved INTEGER NOT NULL CHECK(moved>0), raw_bytes INTEGER NOT NULL CHECK(raw_bytes>0)
        )""")
    for table, key in (("shadow_cold_v1", "shadow_id"), ("shadow_cold_batches_v1", "batch")):
        for operation in ("update", "delete"):
            con.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{operation} BEFORE {operation} ON {table}
                BEGIN SELECT RAISE(ABORT, 'shadow archive is append-only'); END""")
        # REPLACE can bypass DELETE triggers when recursive_triggers=OFF, SQLite's default.
        con.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_no_replace BEFORE INSERT ON {table}
            WHEN EXISTS (SELECT 1 FROM {table} WHERE {key}=NEW.{key})
            BEGIN SELECT RAISE(ABORT, 'shadow archive is append-only'); END""")
    # Older binaries used a blanket DELETE. No row can retire until its matching cold copy exists.
    con.execute("""CREATE TRIGGER IF NOT EXISTS shadow_require_copy BEFORE DELETE ON shadow_forecasts
        WHEN NOT EXISTS (SELECT 1 FROM shadow_cold_v1 WHERE shadow_id=OLD.shadow_id AND source_rowid=OLD.rowid)
        BEGIN SELECT RAISE(IGNORE); END""")
    con.execute("""CREATE TRIGGER IF NOT EXISTS shadow_unique_across_tiers BEFORE INSERT ON shadow_forecasts
        WHEN EXISTS (SELECT 1 FROM shadow_cold_v1 WHERE shadow_id=NEW.shadow_id)
        BEGIN SELECT RAISE(ABORT, 'shadow_id already retired'); END""")


def _room():
    from .. import worker
    used, largest, _ = worker.data_usage()
    cap, free = worker.store_cap_mb(largest_mb=largest)
    factor = worker.REWRITE_FACTOR
    need = HEADROOM_MB * (1 + factor)
    return (free is not None and cap - used >= need and
            free - worker.DISK_FREE_FLOOR_MB - largest * factor >= need)


def _verify(sid, original, digest, size, compressed):
    dec = zlib.decompressobj()
    raw = dec.decompress(compressed, MAX_RECORD + 1)
    if (not dec.eof or dec.unused_data or len(raw) != size or size > MAX_RECORD or hashlib.sha256(raw).digest() != digest):
        raise ValueError("invalid shadow archive digest or size")
    values = json.loads(raw)
    if len(values) != len(COLUMNS) + 1 or values[:2] != [original, sid]:
        raise ValueError("invalid shadow archive identity")
    return values


def _schema(con):
    if [x[1] for x in con.execute("PRAGMA table_info(shadow_forecasts)")] != COLUMNS:
        raise ValueError("unknown shadow schema")


def rotate(con, at, days):
    """Called on a fresh recorder connection. No data-directory walk or write lock unless old rows exist."""
    if con.in_transaction:
        raise ValueError("retention requires an idle connection")
    # Never expire relative to a simulated future clock or during a replay of an older period.
    delta = f"-{days} days"
    cutoff = con.execute("SELECT min(datetime('now', ?),datetime(?, ?))", (delta, at, delta)).fetchone()[0]
    if not cutoff:
        raise ValueError("invalid retention clock")
    query = " FROM shadow_forecasts INDEXED BY shadow_forecast_at WHERE forecast_at < ? ORDER BY forecast_at"
    if not con.execute("SELECT 1" + query + " LIMIT 1", (cutoff,)).fetchone():
        return {"state": "current", "rotated": 0}
    if not _room():
        return {"state": "insufficient_room", "rotated": 0}
    with con:
        con.execute("BEGIN IMMEDIATE")
        _schema(con)
        rows, total, oversized = [], 0, 0
        prev = con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_RECORD)
        try:
            # Walk the covering index first. An oversized row must not abort the whole result cursor,
            # erase itself or starve ordinary rows later in this same bounded window.
            with closing(con.execute("SELECT rowid" + query + " LIMIT ?", (cutoff, MAX_ROWS))) as cur:
                for (rid,) in cur:
                    try:
                        row = con.execute("SELECT rowid,* FROM shadow_forecasts WHERE rowid=?", (rid,)).fetchone()
                    except sqlite3.DataError as exc:
                        if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_TOOBIG:
                            raise
                        oversized += 1
                        continue
                    raw = json.dumps(list(row), separators=(",", ":"), allow_nan=False).encode()
                    if not row[1]:
                        raise ValueError("invalid shadow forecast")
                    if len(raw) > MAX_RECORD:
                        oversized += 1
                        continue
                    if total + len(raw) > MAX_BYTES:
                        break
                    total += len(raw)
                    rows.append((row[1], row[0], hashlib.sha256(raw).digest(), len(raw), zlib.compress(raw, 1)))
            con.executemany("INSERT INTO shadow_cold_v1 VALUES (?,?,?,?,?)", rows)
            for sid, rid, digest, _, _ in rows:
                saved = con.execute("SELECT * FROM shadow_cold_v1 WHERE shadow_id=?", (sid,)).fetchone()
                source = con.execute("SELECT rowid,* FROM shadow_forecasts WHERE rowid=?", (rid,)).fetchone()
                if not saved or saved[2] != digest or not source or _verify(*saved) != list(source):
                    raise ValueError("shadow archive readback mismatch")
            retired = con.executemany("DELETE FROM shadow_forecasts WHERE shadow_id=? AND rowid=?",
                                     [(sid, rid) for sid, rid, _, _, _ in rows])
            if retired.rowcount != len(rows):
                raise ValueError("shadow archive retirement mismatch")
            if rows:
                batch = con.execute("INSERT INTO shadow_cold_batches_v1 (moved,raw_bytes) VALUES (?,?)",
                                    (len(rows), total))
                receipt = con.execute("SELECT moved,raw_bytes FROM shadow_cold_batches_v1 WHERE batch=?",
                                      (batch.lastrowid,)).fetchone()
                if batch.rowcount != 1 or not receipt or tuple(receipt) != (len(rows), total):
                    raise ValueError("unverified shadow archive receipt")
        finally:
            con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, prev)
        more = bool(con.execute("SELECT 1" + query + " LIMIT 1", (cutoff,)).fetchone())
    if oversized:
        return {"state": "behind" if rows else "blocked", "rotated": len(rows),
                "reason": "oversized_record", "oversized_in_window": oversized}
    return {"state": "behind" if more else "current", "rotated": len(rows)}


def restore_copy(snapshot, destination):
    """Offline only, from a closed backup into a new research file. Never replace the source or a working database."""
    src, dst = Path(snapshot).resolve(), Path(destination).resolve()
    if any(p.is_relative_to(config.DATA_DIR.resolve()) for p in (src, dst)):
        raise ValueError("restore outside the live data directory")
    with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as source:
        _schema(source)
        n, size = source.execute("SELECT count(*),coalesce(sum(raw_bytes),0) FROM shadow_cold_v1").fetchone()
        batches, high, expected, expected_size = source.execute(
            "SELECT count(*),coalesce(max(batch),0),coalesce(sum(moved),0),coalesce(sum(raw_bytes),0) "
            "FROM shadow_cold_batches_v1").fetchone()
        if batches != high or (n, size) != (expected, expected_size):
            raise ValueError("shadow archive batch totals mismatch")
        if shutil.disk_usage(dst.parent).free < 2 * src.stat().st_size + 4 * (size + n * 1024) + 2 * shadow_payload.raw_bytes(source) + 5000 * 10**6:
            raise ValueError("insufficient restore space")
        if dst.exists():
            raise FileExistsError(dst)
        # Stage in the destination directory, so a failed verification cannot expose a partial recovery.
        with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
            staged = Path(tmp) / "recovered.db"
            with closing(sqlite3.connect(staged)) as copy:
                source.backup(copy)
                with copy:
                    copy.execute("BEGIN IMMEDIATE")
                    copy.execute("DROP TRIGGER shadow_unique_across_tiers")
                    # Retain active rowids. Restore historical IDs by shadow_id; source_rowid stays in cold metadata.
                    sql = "INSERT INTO shadow_forecasts VALUES (" + ",".join("?" for _ in COLUMNS) + ")"
                    restored = 0
                    # Enforce a bound before SQLite materializes the compressed payload in Python.
                    # Allow room for an incompressible record, a copy of its ID and the SQLite header.
                    previous = copy.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 3 * MAX_RECORD)
                    try:
                        with closing(copy.execute("SELECT * FROM shadow_cold_v1")) as cursor:
                            for saved in cursor:
                                copy.execute(sql, _verify(*saved)[1:])
                                restored += 1
                    except sqlite3.DataError as exc:
                        if getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_TOOBIG:
                            raise
                        raise ValueError("oversized shadow archive payload") from exc
                    finally:
                        copy.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, previous)
                    if restored != expected:
                        raise ValueError("incomplete shadow restore")
                    shadow_payload.restore(copy)         # texts moved to shadow_blobs_v1 back in their columns
                if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("damaged shadow backup")
                if copy.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                    raise ValueError("incomplete shadow checkpoint")
            dst.hardlink_to(staged)  # atomic publication; never replace a file that appeared during the restore
    return restored
