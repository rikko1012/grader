"""ns-archive-1: lossless sealed-segment archive for the shadow runner's OWN stores (never Codex's facts / history stores).

Stores (sports/new_sports/shadow.py):
  forecasts    forecast-receipts.db   table forecasts     append-only (trigger forecasts_no_delete)
  settlements  settlement-receipts.db table receipts      append-only (trigger receipts_no_delete)
  ledger       shadow-ledger.db       table settle_queue  operational queue (cursors / capture_attempts never archived)

What may leave the live store (closed rows only, older than an age floor; everything else stays hot):
  forecasts    rowid <= the settlement feed cursor (already enqueued) AND its settlement-queue identity is decided (the
               live queue row has decided=1, or the queue row itself is archived, which only happens decided) AND start
               older than FORECAST_DAYS.
  settlements  settled_at older than SETTLEMENT_DAYS AND (decided status, or superseded by a later receipt of the same
               offered side). The latest PENDING receipt of a side is never archived.
  ledger       settle_queue rows with decided=1 and start older than QUEUE_DAYS. Their late-correction rechecks continue
               through the runner's round-robin archive sweep (shadow.SWEEP_PER_RUN per run, archived_queue_page), not
               the 7-day backoff. Pending rows are never archived.
  The highest rowid of every table always stays live, so SQLite never reuses a rowid (the settlement feed cursor and
  settle_queue.forecast_rowid rely on rowids). The live stores are never VACUUMed (VACUUM may renumber rowids); freed
  pages are reused, and capacity is measured on live pages (live_bytes).

One rotation (bounded: SEGMENT_ROWS rows / SEGMENT_MAX_BYTES, rows streamed in chunks):
  1. candidates      read-only selection of closed rowids (scan cursor per store, wraps)
  2. reserve         refuse ('disk_reserve') unless free >= 2 x estimated segment + RESERVE_BYTES; nothing written
  3. seal            rows (original rowid kept as _rowid, every column verbatim) written to archive/.../.tmp-<id>.sqlite
                     (rollback journal, no WAL), closed, FILE fsync, renamed to <id>.sqlite, DIRECTORY fsync
  4. verify          sha256 of the file; read back (immutable, read-only): row count and every per-row hash equal the
                     hashes of the live rows. Any difference -> the segment file is deleted, nothing else changes.
  5. intent          the entry is appended to archive/shadow-receipts/manifest.jsonl as state 'intent'; file fsync, directory
                     fsync. Durability is FAIL CLOSED: any fsync error at 3 or 5 removes the segment and returns
                     'durability_failed' before step 6 (the one exception: Windows cannot open a directory at all -
                     os.open EACCES - which is recorded 'unsupported_windows_directory'; every other error raises).
  6. delete          ONE live transaction: re-hash the live rows (unchanged and present), append the manifest entry
                     (archive_manifest, append-only by trigger, the AUTHORITY), drop the no-delete trigger, DELETE the rows,
                     re-create the trigger from its stored SQL verbatim, COMMIT. Rows and entry change together or not at all.
  7. confirm         a 'committed' line is appended to the jsonl mirror (recovery adds it if this step never ran).
Steps 1-7 and recover() hold an exclusive per-root OS file lock (archive/shadow-receipts/.lock; msvcrt / fcntl, released by
the OS when a process dies); a second process skips with status 'locked' (or waits wait_s). Segment ids carry a random
suffix, so an abandoned attempt's id is never reused.
Recovery (recover(), every run before anything else, under the lock): .tmp files removed; a sealed segment with no manifest
entry in the live DB is an interrupted rotation (its rows were never deleted) and is removed; the jsonl mirror gains a
'committed' line for every DB entry it has not confirmed and an 'abandoned' line for every intent that never committed; a
manifest entry whose file is missing or the wrong size is reported 'segment_missing' (never repaired silently).

Read-through: every reader opens ONE read transaction on the live DB and takes the manifest from that same snapshot, so a
row is seen exactly once - either live (rotation not committed) or in a segment listed by that snapshot's manifest.
  forecast_receipts(path)            every forecast receipt payload (+id), live and archived, in rowid order (the input of
                                     gradecore.new_sports_protocol.select_captures)
  forecast_payload(path, rowid)      one receipt payload by rowid (the settlement queue's lookup)
  settlement_history(path, key)      every receipt of one offered side, oldest first (settle.history_of)
  latest_archived_receipt(con, key)  the archived receipt with the highest seq of one side (settle.record's previous)
  queue_row(path, qkey)              one settlement-queue row by identity
Forecasts are unchanged by archiving: no forecast input is read from these stores, and forecast.py is not edited.
"""
import errno
import hashlib
import heapq
import json
import os
import shutil
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path

VERSION = "ns-archive-1"
ARCHIVE_DIR = ("archive", "shadow-receipts")
MIRROR = "manifest.jsonl"
LOCK = ".lock"
SEGMENT_ROWS = 20000
SEGMENT_MAX_BYTES = 64 * 1024 * 1024
SCAN_ROWS = 50000
# A forecast payload can exceed 15 KB. Reading 50k JSON documents before
# checking the 14-day retention cutoff can exhaust a whole worker cycle.
FORECAST_SCAN_ROWS = 1500
CHUNK = 500
RESERVE_BYTES = 512 * 1024 * 1024
FORECAST_DAYS = 14
SETTLEMENT_DAYS = 14
QUEUE_DAYS = 60
DECIDED = ("win", "loss", "push", "void")

STORES = {
    "forecasts": {"db": "forecast-receipts.db", "table": "forecasts", "trigger": "forecasts_no_delete",
                  "indexes": [("id",)], "time": "start"},
    "settlements": {"db": "settlement-receipts.db", "table": "receipts", "trigger": "receipts_no_delete",
                    "indexes": [("id",), ("offer_key", "seq")], "time": "settled_at"},
    "ledger": {"db": "shadow-ledger.db", "table": "settle_queue", "trigger": None,
               "indexes": [("qkey",)], "time": "start"},
}
MANIFEST_DDL = ("CREATE TABLE IF NOT EXISTS archive_manifest(segment_id TEXT PRIMARY KEY, tbl TEXT NOT NULL,"
                " rowid_lo INTEGER NOT NULL, rowid_hi INTEGER NOT NULL, n_rows INTEGER NOT NULL, entry TEXT NOT NULL)")
MANIFEST_GUARDS = (
    "CREATE TRIGGER IF NOT EXISTS archive_manifest_no_update BEFORE UPDATE ON archive_manifest"
    " BEGIN SELECT RAISE(ABORT, 'the archive manifest is append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS archive_manifest_no_delete BEFORE DELETE ON archive_manifest"
    " BEGIN SELECT RAISE(ABORT, 'the archive manifest is append-only'); END")
SCAN_DDL = "CREATE TABLE IF NOT EXISTS archive_scan(name TEXT PRIMARY KEY, rowid INTEGER NOT NULL)"


class ArchiveCorrupt(Exception):
    """A manifest-listed segment is missing, the wrong size, or does not hash to its manifest entry."""


def _step(name):
    """Test hook between rotation steps; no-op in production."""


def _clock():
    return datetime.now(timezone.utc)


def _instant(v):
    t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("timezone required")
    return t.astimezone(timezone.utc)


def archive_dir(root):
    return Path(root).joinpath(*ARCHIVE_DIR)


def live_bytes(path, *, connection=None):
    """Bytes the live store actually holds: (page_count - freelist_count) x page_size + WAL. Rows deleted by a rotation
    free pages that SQLite reuses, so this (not the file size, which never shrinks without VACUUM) is the capacity."""
    path = Path(path)
    if not path.exists():
        return 0
    wal = Path(str(path) + "-wal")
    # The capture loop owns both connections for this phase. Reuse them for
    # current page counts without opening two additional databases per offer.
    handle = (nullcontext(connection) if connection is not None else
              closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)))
    with handle as con:
        pages, free, size = (con.execute(f"PRAGMA {p}").fetchone()[0] for p in ("page_count", "freelist_count", "page_size"))
    return (pages - free) * size + (wal.stat().st_size if wal.exists() else 0)


def row_hash(row):
    """sha256 of one row as stored: [rowid, *columns] canonical JSON (types preserved: int / float / str / None)."""
    return hashlib.sha256(json.dumps(list(row), separators=(",", ":"), ensure_ascii=False, allow_nan=False)
                          .encode("utf-8")).hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _ro(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def _seg_ro(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro&immutable=1", uri=True)


def _names(con, kind="table"):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type=?", (kind,))}


def manifest(con, table=None):
    """Committed manifest entries visible in `con`'s snapshot (oldest first)."""
    if "archive_manifest" not in _names(con):
        return []
    q = "SELECT entry FROM archive_manifest" + (" WHERE tbl=?" if table else "") + " ORDER BY rowid"
    return [json.loads(e) for (e,) in con.execute(q, (table,) if table else ())]


def _columns(con, table):
    return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]


def _seg_path(root, entry):
    return archive_dir(root) / entry["file"]


def _open_segment(root, entry):
    p = _seg_path(root, entry)
    if not p.is_file() or p.stat().st_size != entry["bytes"]:
        raise ArchiveCorrupt(f"segment_missing:{entry['segment_id']}")
    return _seg_ro(p)


# ---------------------------------------------------------------- read-through

def _root_of(path):
    return Path(path).parent


def _iter_table(path, table, columns, order="rowid"):
    """(rowid, *columns) of live + archived rows, merged in rowid order, from one live read snapshot."""
    path = Path(path)
    if not path.exists():
        return
    cols = ",".join(columns)
    with closing(_ro(path)) as con:
        con.execute("BEGIN")
        entries = manifest(con, table)
        live = con.execute(f"SELECT rowid,{cols} FROM {table} ORDER BY rowid")
        segs = []
        try:
            for e in entries:
                s = _open_segment(_root_of(path), e)
                segs.append(s)
            streams = [live] + [s.execute(f"SELECT _rowid,{cols} FROM seg_rows ORDER BY _rowid") for s in segs]
            yield from heapq.merge(*streams, key=lambda r: r[0])
        finally:
            for s in segs:
                s.close()
            con.rollback()


def forecast_receipts(path):
    """Every forecast receipt (payload + id), live and archived, oldest rowid first."""
    for _, rid, payload in _iter_table(path, "forecasts", ["id", "payload"]):
        yield {**json.loads(payload), "id": rid}


def _lookup(con, root, table, cols, where, params, rowid=None):
    """Rows matching `where` in the segments listed by `con`'s snapshot (optionally only those whose range holds rowid)."""
    out = []
    for e in manifest(con, table):
        if rowid is not None and not e["key_range"]["rowid_lo"] <= rowid <= e["key_range"]["rowid_hi"]:
            continue
        with closing(_open_segment(root, e)) as s:
            out.extend(s.execute(f"SELECT {cols} FROM seg_rows WHERE {where}", params).fetchall())
    return out


def forecast_payload(path, rowid, con=None):
    """The payload of forecast receipt `rowid`, live first then archived; None when it exists nowhere."""
    path = Path(path)
    if con is None:
        if not path.exists():
            return None
        with closing(_ro(path)) as c:
            c.execute("BEGIN")
            try:
                return forecast_payload(path, rowid, c)
            finally:
                c.rollback()
    row = con.execute("SELECT payload FROM forecasts WHERE rowid=?", (rowid,)).fetchone()
    if row:
        return row[0]
    found = _lookup(con, _root_of(path), "forecasts", "payload", "_rowid=?", (rowid,), rowid=rowid)
    return found[0][0] if found else None


def settlement_history(path, key):
    """Every settlement receipt of one offered side, live and archived, oldest seq first ({**payload, 'id'})."""
    path = Path(path)
    if not path.exists():
        return []
    with closing(_ro(path)) as con:
        con.execute("BEGIN")
        try:
            rows = con.execute("SELECT seq,id,payload FROM receipts WHERE offer_key=?", (key,)).fetchall()
            rows += _lookup(con, _root_of(path), "receipts", "seq,id,payload", "offer_key=?", (key,))
        finally:
            con.rollback()
    return [{**json.loads(p), "id": i} for _, i, p in sorted(rows)]


def latest_archived_receipt(con, path, key):
    """(id, seq, status, payload) of the highest-seq ARCHIVED receipt of one side, in `con`'s snapshot; None if none."""
    best = None
    for row in _lookup(con, _root_of(path), "receipts", "id,seq,status,payload", "offer_key=?", (key,)):
        if best is None or row[1] > best[1]:
            best = row
    return best


def queue_row(path, qkey):
    """The settlement-queue row of one identity (dict), live first then archived; None when it exists nowhere."""
    path = Path(path)
    if not path.exists():
        return None
    cols = ["qkey", "forecast_rowid", "start", "next_due", "attempts", "decided"]
    with closing(_ro(path)) as con:
        con.execute("BEGIN")
        try:
            row = con.execute(f"SELECT {','.join(cols)} FROM settle_queue WHERE qkey=?", (qkey,)).fetchone()
            if row is None:
                found = _lookup(con, _root_of(path), "settle_queue", ",".join(cols), "qkey=?", (qkey,))
                row = found[0] if found else None
        finally:
            con.rollback()
    return dict(zip(cols, row)) if row else None


def archived_queue_page(path, seg_index, after, limit):
    """For the runner's archive sweep: -> (n_segments, archived_rows_total, [(_rowid, qkey, forecast_rowid)]) of the
    settle_queue segment number seg_index (manifest order), rows after `after`, at most `limit`; [] past its end."""
    path = Path(path)
    if not path.exists():
        return 0, 0, []
    with closing(_ro(path)) as con:
        con.execute("BEGIN")
        try:
            entries = manifest(con, "settle_queue")
            total = sum(e["rows"] for e in entries)
            if seg_index >= len(entries):
                return len(entries), total, []
            with closing(_open_segment(_root_of(path), entries[seg_index])) as s:
                rows = s.execute("SELECT _rowid, qkey, forecast_rowid FROM seg_rows WHERE _rowid>? ORDER BY _rowid LIMIT ?",
                                 (after, limit)).fetchall()
        finally:
            con.rollback()
    return len(entries), total, rows


# ---------------------------------------------------------------- selection

def _scan(con, name):
    con.execute(SCAN_DDL)
    row = con.execute("SELECT rowid FROM archive_scan WHERE name=?", (name,)).fetchone()
    return row[0] if row else 0


def _candidates(root, store, now, limit):
    """-> (rowids, est_bytes, next_scan). Read-only except the scan table's creation. Examines at most SCAN_ROWS rows after
    the store's scan cursor; next_scan is where the next rotation continues (0 = wrap to the start)."""
    spec = STORES[store]
    path = Path(root) / spec["db"]
    table = spec["table"]
    with closing(sqlite3.connect(path, timeout=5)) as con:
        con.execute("PRAGMA busy_timeout=5000")
        after = _scan(con, store)
        con.commit()
        top = con.execute(f"SELECT MAX(rowid) FROM {table}").fetchone()[0]
        if top is None:
            return [], 0, 0
        if store == "forecasts":
            from .shadow import LEDGER, queue_key
            ledger = Path(root) / LEDGER
            if not ledger.exists():
                return [], 0, 0
            cutoff = now - timedelta(days=FORECAST_DAYS)
            with closing(_ro(ledger)) as led:
                cur = led.execute("SELECT value FROM cursors WHERE name='settle_rowid'").fetchone()
                fed = int(cur[0]) if cur else 0
                scan = min(SCAN_ROWS, FORECAST_SCAN_ROWS)
                rows = con.execute("SELECT rowid, sport, platform, offer_id, event_id, player_id, stat, scope, line, start,"
                                   " json_extract(payload, '$.quote.sides'), length(payload) FROM forecasts"
                                   " WHERE rowid>? AND rowid<? AND rowid<=? ORDER BY rowid LIMIT ?",
                                   (after, top, fed, scan)).fetchall()

                def closed(r):
                    if _instant(r[9]) >= cutoff:
                        return False
                    k = queue_key(*r[1:9], json.loads(r[10]) if r[10] else ())
                    q = led.execute("SELECT decided FROM settle_queue WHERE qkey=?", (k,)).fetchone()
                    if q is not None:
                        return q[0] == 1                 # pending settlement stays hot
                    led.execute("BEGIN")
                    try:                                 # the queue row itself archived (only ever decided)
                        archived = _lookup(led, Path(root), "settle_queue", "decided", "qkey=?", (k,))
                    finally:
                        led.rollback()
                    return bool(archived) and archived[0][0] == 1
                return _pick(rows, closed, lambda r: r[11] + 512, limit, len(rows) < scan)
        if store == "settlements":
            cutoff = now - timedelta(days=SETTLEMENT_DAYS)
            rows = con.execute("SELECT rowid, status, settled_at, length(payload),"
                               " EXISTS(SELECT 1 FROM receipts b WHERE b.offer_key=a.offer_key AND b.seq>a.seq)"
                               " FROM receipts a WHERE rowid>? AND rowid<? ORDER BY rowid LIMIT ?",
                               (after, top, SCAN_ROWS)).fetchall()
            # decided, or a pending receipt superseded by a later one; the latest pending receipt of a side stays hot
            return _pick(rows, lambda r: _instant(r[2]) < cutoff and (r[1] in DECIDED or bool(r[4])),
                         lambda r: r[3] + 512, limit, len(rows) < SCAN_ROWS)
        cutoff = now - timedelta(days=QUEUE_DAYS)
        rows = con.execute("SELECT rowid, start, decided, length(qkey) FROM settle_queue WHERE rowid>? AND rowid<?"
                           " ORDER BY rowid LIMIT ?", (after, top, SCAN_ROWS)).fetchall()
        return _pick(rows, lambda r: r[2] == 1 and _instant(r[1]) < cutoff, lambda r: r[3] + 256, limit,
                     len(rows) < SCAN_ROWS)


def _pick(rows, closed, size, limit, reached_end):
    picked, est = [], 0
    for i, r in enumerate(rows):
        if len(picked) >= limit or est >= SEGMENT_MAX_BYTES:
            return picked, est, rows[i - 1][0]             # stopped early: continue after the last examined row
        if closed(r):
            picked.append(r[0])
            est += size(r)
    return picked, est, (0 if reached_end else (rows[-1][0] if rows else 0))


def _set_scan(path, store, value):
    with closing(sqlite3.connect(path, timeout=5)) as con, con:
        con.execute(SCAN_DDL)
        con.execute("INSERT OR REPLACE INTO archive_scan VALUES(?,?)", (store, int(value)))


# ---------------------------------------------------------------- durability (fail closed) and the per-root lock

class Locked(Exception):
    """Another process holds this root's archive lock."""


def _fsync_file(path):
    """fsync a regular file. ANY failure raises: nothing may be deleted on the strength of an unsynced copy. (Opened
    read-write: Windows refuses fsync on a read-only descriptor with EBADF.)"""
    fd = os.open(str(path), os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_dir(path):
    """fsync a directory (makes a create / rename durable). Linux / POSIX: open + fsync, any failure raises. The ONE
    exception: Windows cannot open a directory at all (os.open -> PermissionError EACCES), so there is no directory sync
    to perform -> 'unsupported_windows_directory'. Any other error, on any platform, raises."""
    try:
        fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except PermissionError as exc:
        if os.name == "nt" and exc.errno == errno.EACCES and Path(path).is_dir():
            return "unsupported_windows_directory"
        raise
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return "ok"


def _try_lock(f):
    if os.name == "nt":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(f):
    if os.name == "nt":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


@contextmanager
def root_lock(root, wait_s=0.0):
    """Exclusive OS file lock (msvcrt / fcntl) on <root>/archive/shadow-receipts/.lock, spanning recovery, sealing, the
    manifest and the delete. Released by the OS if the process dies (no stale lock). Raises Locked after wait_s."""
    folder = archive_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    f = open(folder / LOCK, "a+b")
    deadline = time.monotonic() + max(0.0, wait_s)
    try:
        while True:
            try:
                _try_lock(f)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise Locked(str(folder))
                time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(f)
    finally:
        f.close()


# ---------------------------------------------------------------- one rotation

def _discard(root, store, seg_path):
    """Remove an UNCOMMITTED segment file. Re-reads the committed manifest (live DB, under the lock) immediately before
    the unlink and refuses - raising - if the segment is listed: a committed segment is never deleted."""
    spec = STORES[store]
    path = Path(root) / spec["db"]
    sid = Path(seg_path).name
    sid = sid[len(".tmp-"):] if sid.startswith(".tmp-") else sid
    sid = sid[:-len(".sqlite")] if sid.endswith(".sqlite") else sid
    if path.exists():
        with closing(sqlite3.connect(path, timeout=5)) as con:
            con.execute("PRAGMA busy_timeout=5000")
            if any(e["segment_id"] == sid for e in manifest(con, spec["table"])):
                raise ArchiveCorrupt(f"refused to delete committed segment {sid}")
    Path(seg_path).unlink(missing_ok=True)
    Path(str(seg_path) + "-journal").unlink(missing_ok=True)

def _chunks(seq, n=CHUNK):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _live_rows(con, table, columns, rowids):
    cols = ",".join(columns)
    for part in _chunks(rowids):
        marks = ",".join("?" * len(part))
        yield from con.execute(f"SELECT rowid,{cols} FROM {table} WHERE rowid IN ({marks}) ORDER BY rowid", part)


def _write_segment(seg, con, table, spec, columns, rowids, est):
    """Write one uncommitted segment, leaving the original row and index contract intact."""
    if (table == "forecasts" and columns[-1] == "payload" and len(rowids) >= 96
            and os.getenv("NS_PACK_FORECAST_ARCHIVE_1221", "1") == "1"):
        from . import receipt_packing
        read = lambda ids: _live_rows(con, table, columns, ids)                  # noqa: E731
        packed = None
        if os.getenv("NS_PACK_FORECAST_SHARED_1222", "1") == "1":                # storage-room-1222: every repeated part once
            packed = receipt_packing.attempt_shared(seg, read, columns, rowids, spec, row_hash)
        if packed is None:
            packed = receipt_packing.attempt(seg, read, columns, rowids, spec, est, row_hash)
        if packed is not None:
            return packed
    hashes, tlo, thi = [], None, None
    ti = columns.index(spec["time"]) + 1
    seg.execute(f"CREATE TABLE seg_rows(_rowid INTEGER PRIMARY KEY, {', '.join(columns)})")
    for row in _live_rows(con, table, columns, rowids):
        seg.execute(f"INSERT INTO seg_rows VALUES({','.join('?' * (len(columns) + 1))})", row)
        hashes.append(row_hash(row))
        tlo = row[ti] if tlo is None or row[ti] < tlo else tlo
        thi = row[ti] if thi is None or row[ti] > thi else thi
    for i, cols in enumerate(spec["indexes"]):
        seg.execute(f"CREATE INDEX rows_i{i} ON seg_rows({', '.join(cols)})")
    return hashes, tlo, thi


def rotate(root, store, *, now=None, max_rows=SEGMENT_ROWS, reserve_bytes=RESERVE_BYTES, wait_s=0.0):
    """Seal, verify, then delete ONE bounded segment of closed rows of `store`, holding the root lock. -> report dict
    (status: archived | nothing_to_archive | disk_reserve | durability_failed | segment_mismatch | live_changed |
    missing | locked)."""
    try:
        with root_lock(root, wait_s):
            return _rotate(Path(root), store, now or _clock(), max_rows, reserve_bytes)
    except Locked:
        return {"store": store, "status": "locked"}


def _rotate(root, store, now, max_rows, reserve_bytes):
    spec = STORES[store]
    path = root / spec["db"]
    table = spec["table"]
    if not path.exists():
        return {"store": store, "status": "missing"}
    _recover(root)
    rowids, est, next_scan = _candidates(root, store, now, max_rows)
    _step("candidates")
    if not rowids:
        _set_scan(path, store, next_scan)
        return {"store": store, "status": "nothing_to_archive"}
    folder = archive_dir(root) / store
    folder.mkdir(parents=True, exist_ok=True)
    need = 2 * est + reserve_bytes
    free = shutil.disk_usage(folder).free
    if free < need:
        return {"store": store, "status": "disk_reserve", "free_bytes": free, "need_bytes": need}
    _step("reserve_ok")
    with closing(_ro(path)) as con:
        con.execute("BEGIN")
        entries = manifest(con, table)
        columns = _columns(con, table)
        n_seg = len(entries) + 1
        seg_id = f"{store}-{n_seg:06d}-{uuid.uuid4().hex[:8]}"      # unique even if an attempt is abandoned
        tmp, final = folder / f".tmp-{seg_id}.sqlite", folder / f"{seg_id}.sqlite"
        with closing(sqlite3.connect(tmp)) as seg:
            seg.execute("PRAGMA journal_mode=DELETE")
            hashes, tlo, thi = _write_segment(seg, con, table, spec, columns, rowids, est)
            seg.commit()
        con.rollback()
    if len(hashes) != len(rowids):
        _discard(root, store, tmp)
        return {"store": store, "status": "live_changed"}
    durability = {}
    try:                                                  # fail closed: nothing below runs on an unsynced segment
        point = "segment_file"
        _fsync_file(tmp)
        _step("segment_written")
        os.replace(tmp, final)
        point = "segment_dir"
        durability["segment_dir"] = _fsync_dir(folder)
    except OSError as exc:
        _discard(root, store, tmp)
        _discard(root, store, final)
        return {"store": store, "status": "durability_failed", "point": point, "errno": exc.errno}
    _step("segment_renamed")
    # read back: count + every per-row hash must equal what the live rows hashed to
    digest = file_sha256(final)
    with closing(_seg_ro(final)) as seg:
        back = [row_hash(r) for r in seg.execute(f"SELECT _rowid,{','.join(columns)} FROM seg_rows ORDER BY _rowid")]
    if back != hashes:
        _discard(root, store, final)
        return {"store": store, "status": "segment_mismatch", "segment_id": seg_id}
    _step("segment_verified")
    entry = {"version": VERSION, "segment_id": seg_id, "store": store, "table": table, "file": f"{store}/{seg_id}.sqlite",
             "rows": len(hashes), "key_range": {"rowid_lo": rowids[0], "rowid_hi": rowids[-1],
                                                spec["time"] + "_lo": tlo, spec["time"] + "_hi": thi},
             "sha256": digest, "bytes": final.stat().st_size,
             "rows_sha256": hashlib.sha256("".join(hashes).encode()).hexdigest(),
             "columns": columns, "created_at": now.astimezone(timezone.utc).isoformat()}
    try:                                                  # the manifest intent line must be durable BEFORE any delete
        durability["manifest_dir"] = _mirror_append(root, [{**entry, "state": "intent"}])
    except OSError as exc:
        _discard(root, store, final)
        return {"store": store, "status": "durability_failed", "point": getattr(exc, "point", "manifest_file"),
                "errno": exc.errno}
    _step("manifest_durable")
    with closing(sqlite3.connect(path, timeout=5)) as con:
        con.execute("PRAGMA busy_timeout=5000")
        con.execute("BEGIN IMMEDIATE")
        try:
            con.execute(MANIFEST_DDL)
            for g in MANIFEST_GUARDS:
                con.execute(g)
            again = [row_hash(r) for r in _live_rows(con, table, columns, rowids)]
            top = con.execute(f"SELECT MAX(rowid) FROM {table}").fetchone()[0]
            if again != hashes or top in rowids or len(manifest(con, table)) != n_seg - 1:
                con.rollback()
                _discard(root, store, final)
                return {"store": store, "status": "live_changed"}
            con.execute("INSERT INTO archive_manifest VALUES(?,?,?,?,?,?)",
                        (seg_id, table, rowids[0], rowids[-1], len(hashes), json.dumps(entry, sort_keys=True)))
            _step("manifest_inserted")
            trig = None
            if spec["trigger"]:
                trig = con.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?",
                                   (spec["trigger"],)).fetchone()
                if trig:
                    con.execute(f"DROP TRIGGER {spec['trigger']}")
            deleted = 0
            for part in _chunks(rowids):
                deleted += con.execute(f"DELETE FROM {table} WHERE rowid IN ({','.join('?' * len(part))})", part).rowcount
            if trig:
                con.execute(trig[0])                        # re-created verbatim
            if deleted != len(rowids):
                raise RuntimeError("archive delete count differs")
            _step("rows_deleted")
            con.execute(SCAN_DDL)
            con.execute("INSERT OR REPLACE INTO archive_scan VALUES(?,?)", (store, next_scan))
            con.commit()
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
    _step("committed")
    _mirror_append(root, [{"segment_id": seg_id, "state": "committed"}])     # the DB entry is authoritative already
    _step("mirrored")
    try:
        with closing(sqlite3.connect(path, timeout=1)) as con:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error:
        pass                                              # a busy checkpoint is retried by SQLite later; no data at stake
    return {"store": store, "status": "archived", "segment_id": seg_id, "rows": len(hashes),
            "segment_bytes": entry["bytes"], "durability": durability}


# ---------------------------------------------------------------- the manifest mirror, recovery

def _mirror_append(root, lines):
    """Append JSON lines to archive/shadow-receipts/manifest.jsonl and make them durable (file fsync, then directory
    fsync with the narrow Windows case). Raises OSError (with .point) on any durability failure."""
    folder = archive_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    mirror = folder / MIRROR
    with open(mirror, "a", encoding="utf-8") as f:
        for e in lines:
            f.write(json.dumps(e, sort_keys=True) + "\n")
    try:
        _fsync_file(mirror)
    except OSError as exc:
        exc.point = "manifest_file"
        raise
    try:
        return _fsync_dir(folder)
    except OSError as exc:
        exc.point = "manifest_dir"
        raise


def mirror_states(root):
    """{segment_id: last state} from manifest.jsonl (intent / committed / abandoned)."""
    mirror = archive_dir(root) / MIRROR
    out = {}
    if mirror.exists():
        for line in mirror.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
                out[e["segment_id"]] = e.get("state", "committed")
            except (ValueError, KeyError):
                continue
    return out


def _reconcile_mirror(root, committed):
    """committed: {segment_id: entry} from the live DBs (the authority). Appends 'committed' for every DB entry the mirror
    has not confirmed and 'abandoned' for every intent that never committed. Never rewrites a line."""
    states = mirror_states(root)
    add = [{**e, "state": "committed"} for sid, e in committed.items() if states.get(sid) != "committed"]
    add += [{"segment_id": sid, "state": "abandoned"} for sid, st in states.items()
            if st == "intent" and sid not in committed]
    if add:
        _mirror_append(root, add)
    return len(add)


def recover(root, wait_s=0.0):
    """Finish / undo an interrupted rotation under the root lock.
    -> {'removed_tmp', 'removed_orphans', 'mirrored', 'missing'} (+ status 'locked' when another process holds it)."""
    try:
        with root_lock(root, wait_s):
            return _recover(Path(root))
    except Locked:
        return {"status": "locked", "removed_tmp": 0, "removed_orphans": 0, "mirrored": 0, "missing": []}


def _recover(root):
    out = {"removed_tmp": 0, "removed_orphans": 0, "mirrored": 0, "missing": []}
    committed = {}
    for store, spec in STORES.items():
        folder = archive_dir(root) / store
        path = root / spec["db"]
        if not path.exists():
            if folder.exists() and any(folder.glob("*.sqlite")):
                out["missing"] += [f"live_store_missing:{store}"]   # no live DB to prove a segment orphaned
            continue
        # read-write open: a rollback-journal store (the ledger) left with a hot journal by a killed rotation is rolled
        # back here before anything is read
        with closing(sqlite3.connect(path, timeout=5)) as con:
            con.execute("PRAGMA busy_timeout=5000")
            listed = {e["segment_id"]: e for e in manifest(con, spec["table"])}
        committed.update(listed)
        if not folder.exists():
            continue
        for p in folder.glob(".tmp-*"):
            _discard(root, store, p)
            out["removed_tmp"] += 1
        for p in folder.glob("*.sqlite"):
            if p.stem not in listed:                  # sealed but never committed (we hold the lock): rows still live
                _discard(root, store, p)              # re-checks the committed manifest right before the unlink
                out["removed_orphans"] += 1
        for sid, e in listed.items():
            p = _seg_path(root, e)
            if not p.is_file() or p.stat().st_size != e["bytes"]:
                out["missing"].append(sid)
    if archive_dir(root).exists() and (committed or (archive_dir(root) / MIRROR).exists()):
        out["mirrored"] = _reconcile_mirror(root, committed)
    return out


def verify(root, store=None, segment_id=None):
    """Re-hash segments against the manifest (file sha256, row count, rows_sha256). -> list of problems."""
    root = Path(root)
    problems = []
    for name, spec in STORES.items():
        if store and name != store:
            continue
        path = root / spec["db"]
        if not path.exists():
            continue
        with closing(_ro(path)) as con:
            entries = manifest(con, spec["table"])
        for e in entries:
            if segment_id and e["segment_id"] != segment_id:
                continue
            p = _seg_path(root, e)
            if not p.is_file():
                problems.append(f"segment_missing:{e['segment_id']}")
                continue
            if file_sha256(p) != e["sha256"]:
                problems.append(f"segment_sha256:{e['segment_id']}")
                continue
            with closing(_seg_ro(p)) as s:
                hs = [row_hash(r) for r in s.execute(f"SELECT _rowid,{','.join(e['columns'])} FROM seg_rows ORDER BY _rowid")]
            if len(hs) != e["rows"] or hashlib.sha256("".join(hs).encode()).hexdigest() != e["rows_sha256"]:
                problems.append(f"segment_rows:{e['segment_id']}")
    return problems


def segments(root):
    """All committed manifest entries of the three stores."""
    out = []
    for spec in STORES.values():
        p = Path(root) / spec["db"]
        if p.exists():
            with closing(_ro(p)) as con:
                out += manifest(con, spec["table"])
    return out
