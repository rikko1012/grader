"""Read-only, bounded forecast telemetry for the moneyline archive worker."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime

SAMPLE_ROWS = 64
RATE_ROWS = 4096


def quote_guard(sizes, thresholds):
    """Mirror moneyline.write_snapshots, including its strict inequalities."""
    live = sizes.get("live_mb")
    free = sizes.get("writer_disk_free_mb", sizes.get("disk_free_mb"))
    cap, floor = thresholds["cap_mb"], thresholds["disk_floor_mb"]
    blocked = []
    if live is not None and live > cap:
        blocked.append("live_cap")
    if free is not None and free < floor:
        blocked.append("disk_floor")
    return {
        "on": bool(blocked),
        "blocked_by": blocked,
        "cap_margin_mb": round(cap - live, 2) if live is not None else None,
        "disk_margin_mb": round(free - floor, 1) if free is not None else None,
        "applies_to_forecasts": False,
    }


def _identity(row):
    # Only publish a thumbprint of the immutable high-water key. A restored or
    # replaced store must not turn unrelated rows into a growth measurement.
    if row is None:
        return None
    return hashlib.sha256(json.dumps(tuple(row), separators=(",", ":")).encode()).hexdigest()


def _growth(con, previous, high, elapsed):
    old = previous.get("high_rowid")
    if old is None or old > high or not elapsed or elapsed < 1:
        return None
    if old:
        anchor = con.execute(
            "SELECT rowid,match_id,model_version,logged_ts FROM ml_forecasts WHERE rowid=?", (old,)
        ).fetchone()
        if anchor is None or _identity(anchor) != previous.get("key_sha256"):
            return None
    # A high rowid minus a low rowid need not be a row count (e.g. filtered restores).
    n = con.execute(
        "SELECT count(*) FROM (SELECT rowid FROM ml_forecasts WHERE rowid>? AND rowid<=? LIMIT ?)",
        (old, high, RATE_ROWS + 1),
    ).fetchone()[0]
    growth = {"from_rowid": old, "through_rowid": high, "elapsed_s": round(elapsed, 3)}
    if n > RATE_ROWS:
        return dict(growth, rows=None, rows_at_least=n, rows_per_hour=None)
    return dict(growth, rows=n, rows_per_hour=round(3600 * n / elapsed, 2))


def _canonical_sample(con, high):
    # Same byte representation as E5 and E6. It excludes page slack, indexes and WAL.
    import storage_ops

    total = n = 0
    before = con.getlimit(sqlite3.SQLITE_LIMIT_LENGTH)
    try:
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, min(before, storage_ops.ROWS_BYTES_MAX))
        for row in con.execute(
            "SELECT rowid,* FROM ml_forecasts WHERE rowid<=? ORDER BY rowid DESC LIMIT ?",
            (high, SAMPLE_ROWS),
        ):
            total += len(storage_ops.canonical(row))
            if total > storage_ops.ROWS_BYTES_MAX:
                raise ValueError("forecast sample exceeds one export page")
            n += 1
    finally:
        con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, before)
    return {"rows": n, "bytes": total, "mean_bytes": round(total / n, 1) if n else None}


def sample(con, previous, elapsed):
    """Sample the current rowid prefix. No forecast, name or log message goes into the response."""
    result = {"high_rowid": None, "last_logged_at": None, "growth": None, "canonical_sample": None}
    try:
        row = con.execute(
            "SELECT rowid,match_id,model_version,logged_ts FROM ml_forecasts ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        high = row[0] if row else 0
        result["high_rowid"] = high
        result["key_sha256"] = _identity(row)
        if row:
            try:
                t = datetime.fromisoformat(str(row[3]))
                if t.tzinfo is not None:
                    result["last_logged_at"] = t.astimezone(UTC).isoformat()
            except (ValueError, OverflowError):
                pass
        result["growth"] = _growth(con, previous or {}, high, elapsed)
        result["canonical_sample"] = _canonical_sample(con, high)
    except (ValueError, OverflowError, TypeError, sqlite3.Error, ImportError) as exc:
        result["measurement_error"] = type(exc).__name__
    return result
