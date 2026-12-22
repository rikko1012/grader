"""storage-diet-1221: the long texts of model/shadow.db, stored once, compressed, in the SAME file.

Only three kinds of text are touched - the PMF of a shadow forecast (shadow_forecasts.pmf_json), the base sm-1 PMF beside
it (sn1_inputs / nrm1_inputs.sm1_pmf_json) and the sm-nfl-2 feature row (shadow_inputs.row_json). Each distinct text goes
into shadow_blobs_v1 (zlib, append-only, keyed by the sha256 of the exact text) and the column keeps the reference
'blob:sha256:<hex>'. EVERY ROW STAYS WHERE IT IS with its rowid, ids, line, chances, sides and factors, so settlement, its
cursors and signatures, the scorecards, the count reports and the unchanged-row check read exactly what they read before.
The one reader of a moved text (sn1._rows) goes through resolve(). A text leaves its column only after its stored copy was
read back, decompressed and compared with the original, in the same transaction.

Whole-row rotation (shadow_archive, 180 days) is unchanged; its window cannot come down safely, because shadow.settle
applies corrected settlements to stored rows of any age and the sn-1 / nrm-1 / sm-nfl-2 held-out scores start at the
model's first row.

Runs in settle-post after the scorecards (never in the forward job), one bounded slice per run, resumed by a rowid cursor.
SPORTS_SHADOW_PAYLOAD=0 stops it (nothing more is moved; what is moved stays readable). SPORTS_SHADOW_PAYLOAD_DAYS: how long
a row keeps its texts in place (default 3). shadow_archive.restore_copy gives a research copy with every text back in place.
Freed pages are reused by the file; it does not shrink without a VACUUM (never run here)."""
from __future__ import annotations

from contextlib import closing
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import time
import zlib

from .. import config

PREFIX = "blob:sha256:"
MIN_CHARS = 256                         # a shorter text would save next to nothing over its 76-character reference
MAX_CHARS = 1024 * 1024                 # a longer one is never touched
BATCH_ROWS = 256
BATCH_CHARS = 2 * 1024 * 1024           # raw text per transaction: bounds the write-lock hold
BUSY_S = 2.0                            # as the other shadow.db writers: a busy file skips the slice
FREE_MB = 5000 + 512                    # the ingestion free-disk floor + room for the WAL
INPUTS = {"sm-nfl-2": ("shadow_inputs", "row_json"), "sn-1": ("sn1_inputs", "sm1_pmf_json"),
          "nrm-1": ("nrm1_inputs", "sm1_pmf_json")}
MAIN = ("shadow_forecasts", "pmf_json")


def enabled():
    return os.environ.get("SPORTS_SHADOW_PAYLOAD", "1").strip().lower() in ("1", "true", "yes", "on")


def keep_days():
    try:
        return min(3650.0, max(1.0, float(os.environ.get("SPORTS_SHADOW_PAYLOAD_DAYS") or 3)))
    except ValueError:
        return 3.0


def install(con):
    con.execute("""CREATE TABLE IF NOT EXISTS shadow_blobs_v1 (id INTEGER PRIMARY KEY, sha BLOB NOT NULL UNIQUE,
        raw_bytes INTEGER NOT NULL, payload BLOB NOT NULL)""")
    con.execute("CREATE TABLE IF NOT EXISTS shadow_blobs_meta (k TEXT PRIMARY KEY, v INTEGER NOT NULL)")
    for op in ("UPDATE", "DELETE"):
        con.execute(f"""CREATE TRIGGER IF NOT EXISTS shadow_blobs_v1_no_{op.lower()} BEFORE {op} ON shadow_blobs_v1
            BEGIN SELECT RAISE(ABORT, 'shadow blobs are append-only'); END""")
    # REPLACE can bypass a DELETE trigger when recursive_triggers is off (SQLite's default)
    con.execute("""CREATE TRIGGER IF NOT EXISTS shadow_blobs_v1_no_replace BEFORE INSERT ON shadow_blobs_v1
        WHEN EXISTS (SELECT 1 FROM shadow_blobs_v1 WHERE sha = NEW.sha OR id = NEW.id)
        BEGIN SELECT RAISE(ABORT, 'shadow blobs are append-only'); END""")


def _open(sha, size, payload):
    dec = zlib.decompressobj()
    raw = dec.decompress(payload, size + 1)
    if not dec.eof or dec.unused_data or len(raw) != size or hashlib.sha256(raw).digest() != sha:
        raise ValueError("invalid shadow blob")
    return raw.decode("utf-8")


def resolve(con, text):
    """The original text of a column value: itself, or the verified text its reference names. Never a silent None."""
    if not isinstance(text, str) or not text.startswith(PREFIX):
        return text
    row = con.execute("SELECT sha, raw_bytes, payload FROM shadow_blobs_v1 WHERE sha = ?",
                      (bytes.fromhex(text[len(PREFIX):]),)).fetchone()
    if row is None:
        raise ValueError("missing shadow blob")
    return _open(*row)


def _movable(text):
    return isinstance(text, str) and MIN_CHARS <= len(text) <= MAX_CHARS and text[0] in "[{"


def _read(con, cursor, cutoff, inputs):
    """One batch from the cursor on, read outside any write lock. -> (texts, new cursor, reached the hot rows)."""
    out, size, at = [], 0, cursor
    with closing(con.execute("SELECT rowid, shadow_id, model_version, forecast_at, pmf_json FROM shadow_forecasts "
                             "WHERE rowid > ? ORDER BY rowid LIMIT ?", (cursor, BATCH_ROWS))) as cur:
        n = 0
        for rid, sid, version, made, pmf in cur:
            if made is not None and made >= cutoff:
                return out, at, True
            if size >= BATCH_CHARS:
                return out, at, False
            n += 1
            at = rid
            found = [(*MAIN, sid, pmf)]
            if version in inputs:
                table, col = inputs[version]
                r = con.execute(f"SELECT {col} FROM {table} WHERE shadow_id = ?", (sid,)).fetchone()
                found.append((table, col, sid, r[0] if r else None))
            for table, col, key, text in found:
                if _movable(text):
                    out.append((table, col, key, text))
                    size += len(text)
    return out, at, n < BATCH_ROWS


def _move(con, items, cursor):
    """One transaction: store each distinct text, read it back, then swap the columns. Any mismatch rolls all of it back."""
    packed = {}
    for *_, text in items:
        raw = text.encode("utf-8")
        sha = hashlib.sha256(raw).digest()
        if sha not in packed:
            packed[sha] = (len(raw), text, zlib.compress(raw, 6))
    t0 = time.monotonic()
    with con:
        con.execute("BEGIN IMMEDIATE")
        new = 0
        for sha, (size, text, z) in packed.items():
            if not con.execute("SELECT 1 FROM shadow_blobs_v1 WHERE sha = ?", (sha,)).fetchone():
                con.execute("INSERT INTO shadow_blobs_v1 (sha, raw_bytes, payload) VALUES (?,?,?)", (sha, size, z))
                new += len(z)
            if resolve(con, PREFIX + sha.hex()) != text:
                raise ValueError("shadow blob readback mismatch")
        chars = 0
        for table, col, key, text in items:
            ref = PREFIX + hashlib.sha256(text.encode("utf-8")).hexdigest()
            # still exactly the text that was read and stored
            if con.execute(f"UPDATE {table} SET {col} = ? WHERE shadow_id = ? AND {col} = ?",
                           (ref, key, text)).rowcount != 1:
                raise ValueError("shadow row changed while its text was stored")
            chars += len(text)
        for k, v in (("texts", len(items)), ("raw_bytes", chars), ("stored_bytes", new)):
            con.execute("INSERT INTO shadow_blobs_meta VALUES (?, ?) ON CONFLICT (k) DO UPDATE SET v = v + excluded.v", (k, v))
        con.execute("INSERT OR REPLACE INTO shadow_blobs_meta VALUES ('cursor', ?)", (cursor,))
    return chars, new, time.monotonic() - t0


def run(path=None, budget_s=30.0, now=None):
    """One bounded slice. Never raises: a busy, full or unreadable file leaves every row as it is and says so."""
    if not enabled():
        return {"state": "off"}
    p = Path(path) if path else config.DATA_DIR / "model" / "shadow.db"
    if not p.exists():
        return {"state": "no_file"}
    end = time.monotonic() + budget_s
    out = {"state": "behind", "texts": 0, "raw_mb": 0.0, "stored_mb": 0.0, "lock_s_max": 0.0}
    try:
        if shutil.disk_usage(p.parent).free < FREE_MB * 10**6:
            return {"state": "insufficient_room"}
        with closing(sqlite3.connect(p, timeout=BUSY_S)) as con:
            con.execute("PRAGMA cache_size = -8192")
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if MAIN[0] not in tables:
                return {"state": "no_table"}
            with con:
                install(con)
            inputs = {v: tc for v, tc in INPUTS.items() if tc[0] in tables}
            # never relative to a future clock (as shadow_archive.rotate); the format of forecast_at
            delta = f"-{keep_days() * 86400:.0f} seconds"
            fmt = "%Y-%m-%dT%H:%M:%SZ"
            cutoff = con.execute("SELECT min(strftime(?, 'now', ?), strftime(?, ?, ?))",
                                 (fmt, delta, fmt, now or "now", delta)).fetchone()[0]
            cursor = (con.execute("SELECT v FROM shadow_blobs_meta WHERE k = 'cursor'").fetchone() or (0,))[0]
            top = con.execute("SELECT max(rowid) FROM shadow_forecasts").fetchone()[0] or 0
            if cursor > top:                            # rowids were reused after a rotation emptied the tail
                cursor = 0
            while time.monotonic() < end:
                items, at, done = _read(con, cursor, cutoff, inputs)
                if items or at != cursor:
                    chars, new, held = _move(con, items, at)
                    out["texts"] += len(items)
                    out["raw_mb"] += chars / 1e6
                    out["stored_mb"] += new / 1e6
                    out["lock_s_max"] = max(out["lock_s_max"], held)
                    cursor = at
                if done:
                    out["state"] = "current"
                    break
            out["rows_left_upper"] = max(0, top - cursor)
            out["free_mb"] = round(con.execute("PRAGMA freelist_count").fetchone()[0]
                                   * con.execute("PRAGMA page_size").fetchone()[0] / 1e6, 1)
    except (sqlite3.Error, OSError, ValueError, zlib.error) as exc:
        out.update(state="error", error=f"{type(exc).__name__}: {str(exc)[:120]}")
    return {k: round(v, 3) if isinstance(v, float) else v for k, v in out.items()}


def raw_bytes(con):
    """Text bytes ever moved out of the columns: the extra room a full restore needs."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'shadow_blobs_meta'").fetchone():
        return 0
    return (con.execute("SELECT v FROM shadow_blobs_meta WHERE k = 'raw_bytes'").fetchone() or (0,))[0]


def restore(con):
    """OFFLINE COPIES ONLY (shadow_archive.restore_copy): every text back in its column. -> texts restored."""
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    n = 0
    for table, col in (MAIN, *INPUTS.values()):
        if table not in tables:
            continue
        last = 0
        while True:
            rows = con.execute(f"SELECT rowid, {col} FROM {table} WHERE rowid > ? AND {col} LIKE '{PREFIX}%' "
                               "ORDER BY rowid LIMIT 256", (last,)).fetchall()
            if not rows:
                break
            con.executemany(f"UPDATE {table} SET {col} = ? WHERE rowid = ?", [(resolve(con, t), r) for r, t in rows])
            n, last = n + len(rows), rows[-1][0]
    return n
