"""ns-src-archive-1: lossless sealed-segment archive for the new-seven SOURCE stores (history.db, pregame.db).

Plan: sports/new_sports/ARCHIVE_PLAN_1211.md. The durability primitives are receipt_archive's (ns-archive-1, reviewed):
per-root OS file lock (_try_lock / _unlock), fail-closed file and directory fsync (_fsync_file / _fsync_dir), the
append-only archive_manifest table and its guards, row_hash, file_sha256, the read-only / immutable connections. Only the
store-specific parts (which rows, which tables, the readers) live here.

Stores (one per sport directory; the directory holding the DB is the archive ROOT, never the shared new_sports root):
  history   <dir>/history.db  table observations (rowid table, revision TEXT PRIMARY KEY), plus the rows of
            import_availability and import_availability_corrections of every archived revision (they travel together)
  pregame   <dir>/pregame.db  table facts (id INTEGER PRIMARY KEY = rowid)
Segments: <dir>/archive/source/<store>/<store>-<seq>-<rand>.sqlite. A segment is a small copy of the live store: the SAME
table and index DDL as the live DB (copied verbatim from sqlite_master), rows inserted with their ORIGINAL rowids. So
`SELECT rowid, *` and every reader's SQL text mean the same thing on a segment as on the live store.

Sealing rules (closed rows only; everything a live reader or writer needs stays hot):
  history   a (sport, player, event, scope) group is sealed WHOLE (every revision) only when
              - every revision's start  < now - HOT_DAYS (430 = forecast POPULATION_DAYS 400 + 30): no live forecast
                population window [T - 400 d, T) for T >= now - 30 d reaches it, and no live settlement reads it;
              - every revision's observed < now - QUIET_DAYS (30): the latest revision of the group is older than 30 d;
              - every revision with an import_availability row is STAMPED (imported_at != UNSTAMPED, the ns-import-2
                activation sentinel) and imported_at < now - QUIET_DAYS; no revision is staged in history_import_pending;
              - imported revisions additionally need an import_availability_corrections row, unless archive_imported=True
                (env SCOUT_NEW_SPORTS_SOURCE_ARCHIVE_IMPORTED=1): plan section 8, the owner decides the availability
                correction first, because correct_availability can only shift LIVE rows;
              - no revision is the table's max rowid (SQLite never reuses a rowid), and when the directory holds a
                collector upload cursor (handoff-cursor.json) no revision is at or above the cursor rowid.
  pregame   a fact version is sealed when it is not the max id and EITHER a later version of the same (sport, kind,
            object_id) has known_at < now - QUIET_DAYS (for every T >= now - 30 d, as_of(T) returns that later version or a
            newer one), OR it is the latest version and its known_at < now - FACT_OLD_DAYS (400).
  These floors only keep the read-through cheap (live forecasts never open a segment). EXACTNESS does not depend on them:
  every reader below reads live + segments, so ANY sealing rule gives identical results.

Read-through (exactness): every reader opens ONE read transaction on the live DB and takes the manifest from that same
snapshot. A rotation deletes its rows and inserts its manifest entry in one transaction, so each row is seen exactly once:
live, or in a segment that snapshot lists. Segments are opened read-only + immutable.
  view(path, store, where, params, start_from=None)   context manager -> a connection on which the caller's UNCHANGED SQL
        sees live + archived rows. `where` must be implied by the caller's own WHERE (it selects a superset). When no
        listed segment holds a matching row the caller's SQL runs on the live snapshot itself; otherwise on a private
        temporary database built from the live DDL with the matching live + archived rows and their availability rows,
        original rowids kept. Ranking (ROW_NUMBER ... ORDER BY observed DESC, rowid DESC) therefore runs over the union.
  Previous(con, path)       store.append's previous-revision lookup (dedupe + backdating check) inside its transaction
  FactPrevious(con, dir)    facts.append's previous-version lookup inside its transaction
  revision_row(con, path, revision)   import_history's `SELECT * FROM observations WHERE revision=?` over live + archive
  revision_at(path, rowid)  the upload cursor's `SELECT revision ... WHERE rowid=?` over live + archive

One rotation (bounded: SEGMENT_ROWS / SEGMENT_MAX_BYTES) - the same steps as receipt_archive.rotate, under the lock:
  recover -> candidates -> disk reserve -> seal (.tmp, fsync, rename, dir fsync; fail closed) -> read back every per-row
  hash (main + availability rows) -> manifest intent line durable -> ONE live transaction (re-hash live rows and their
  availability rows, groups unchanged, max rowid not included, append manifest entry, delete, scan cursor) -> 'committed'
  mirror line -> wal_checkpoint. Never VACUUM (rowids are load-bearing); freed pages are reused, capacity is live pages.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import time
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import receipt_archive as ra

VERSION = "ns-src-archive-1"
SUBDIR = ("archive", "source")
MIRROR = "manifest.jsonl"
LOCK = ".lock"
REQUEST = "rotation-requested"
VERIFY_STATE = "verify-cursor.json"
UNSTAMPED = "9999-12-31T23:59:59+00:00"            # import_history.UNSTAMPED (a test pins equality; no import cycle)
UPLOAD_CURSOR = "handoff-cursor.json"              # scripts/upload_sport_history.py (collector-side cursor)
HOT_DAYS = 430
QUIET_DAYS = 30
FACT_OLD_DAYS = 400
SEGMENT_ROWS = 50000
SEGMENT_MAX_BYTES = 64 * 1024 * 1024        # bounds the row-payload ESTIMATE; the sealed file measures ~1.75-1.8x it
                                           # (indexes + page slack: 116 MB history segments on the bench)
SCAN_ROWS = 50000
CHUNK = 500
RESERVE_BYTES = 2 * 1024 ** 3                      # import_history.RESERVE_BYTES: the same disk takes history imports
CAPS = {"history": 512 * 1024 ** 2, "pregame": 128 * 1024 ** 2}
ARCHIVE_AT = 0.80                                  # the job rotates a store whose live bytes reach 80% of its cap
MAX_SEGMENTS_PER_RUN = 4
ENV_FLAG = "SCOUT_NEW_SPORTS_SOURCE_ARCHIVE"
ONLY_ENV = "SCOUT_NEW_SPORTS_SOURCE_ARCHIVE_ONLY"      # staged rollout allow-list: "wnba:pregame,nhl:history" or "*"
IMPORTED_ENV = "SCOUT_NEW_SPORTS_SOURCE_ARCHIVE_IMPORTED"
FORCE_COPY = False                                 # tests only: build the union copy even when no segment matches

STORES = {
    "history": {"db": "history.db", "table": "observations",
                "aux": ("import_availability", "import_availability_corrections")},
    "pregame": {"db": "pregame.db", "table": "facts", "aux": ()},
}
GROUP = "sport=? AND player=? AND event=? AND scope=?"


class ArchiveCorrupt(ra.ArchiveCorrupt):
    """A manifest-listed source segment is missing, the wrong size, or does not hash to its manifest entry."""


def _step(name):
    """Test hook between rotation steps; no-op in production."""


def _clock():
    return datetime.now(timezone.utc)


def archive_dir(directory):
    return Path(directory).joinpath(*SUBDIR)


def _seg_path(directory, entry):
    return archive_dir(directory) / entry["file"]


# ---------------------------------------------------------------- verified segment opens (tamper detection on read)
#
# Every read of a listed segment returns rows only from bytes that hash to the manifest sha256 (ns-src-archive-1 review):
#   - Windows: the segment is opened with a deny-write / deny-delete share mode (_hold) BEFORE it is hashed and kept until
#     the connection closes, so the bytes hashed are the bytes SQLite reads (no writer, no rename-over, no delete can
#     succeed meanwhile). Every open re-hashes: Windows st_ctime is the CREATION time and every timestamp can be set back
#     (SetFileTime), so no stat fingerprint can prove the content unchanged.
#   - POSIX: a process-local cache keyed on (st_dev, st_ino, size, mtime_ns, ctime_ns) skips the re-hash. ctime is the
#     kernel's change time: any write, truncate, rename or chmod sets it to the current clock and no syscall sets it back
#     (utime/utimensat cannot). A key is cached only when the file's mtime and ctime are RACY_NS older than the moment the
#     hash started ("racy git" rule), so a change inside the same timestamp granule as the hash cannot reuse the key on
#     a filesystem whose timestamp granularity is under 2 s (ext4 / xfs / btrfs / tmpfs: ns; Render disks are ext4).
#     After every read the fingerprint is re-checked (_Segment.check): a write during the read moves ctime -> refused.
#   Residual (documented, ARCHIVE_PLAN_1211.md section 'Tamper detection'): a POSIX change made by setting the system clock
#   back to the exact old ctime nanosecond, by writing the raw block device, or on a network filesystem that serves cached
#   attributes. SCOUT_NEW_SPORTS_SOURCE_ARCHIVE_REHASH=1 disables the cache (re-hash on every open, every platform).
_VERIFIED = {}                              # POSIX only: (st_dev, st_ino, size, mtime_ns, ctime_ns, sha256) -> True
RACY_NS = 2 * 10 ** 9
REHASH_ENV = "SCOUT_NEW_SPORTS_SOURCE_ARCHIVE_REHASH"


def _cacheable():
    return os.name != "nt" and os.environ.get(REHASH_ENV) != "1"


def _fingerprint(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _hold(p, sid):
    """Windows: a read handle that denies write and delete sharing (FILE_SHARE_READ only) -> an fd, or None elsewhere."""
    if os.name != "nt":
        return None
    import _winapi
    import msvcrt
    try:
        h = _winapi.CreateFile(str(p), _winapi.GENERIC_READ, 0x00000001, _winapi.NULL, _winapi.OPEN_EXISTING, 0x80,
                               _winapi.NULL)
    except FileNotFoundError:
        raise ArchiveCorrupt(f"segment_missing:{sid}")
    except OSError as exc:                       # sharing violation: someone holds it open for writing
        raise ArchiveCorrupt(f"segment_busy:{sid}") from exc
    return msvcrt.open_osfhandle(h, os.O_RDONLY)


def _sha256_fd(fd):
    h = hashlib.sha256()
    os.lseek(fd, 0, os.SEEK_SET)
    while chunk := os.read(fd, 1024 * 1024):
        h.update(chunk)
    return h.hexdigest()


class _Segment:
    """A verified read-only + immutable connection to one listed segment. execute() delegates; check() must be called
    after the rows of a read are consumed and BEFORE they are used: it refuses if the file changed since verification."""

    def __init__(self, path, entry):
        self.path, self.sid, self.con, self.fd = path, entry["segment_id"], None, None
        try:
            self.fd = _hold(path, self.sid)
            try:
                st = os.stat(path)
            except OSError:
                raise ArchiveCorrupt(f"segment_missing:{self.sid}")
            if not stat.S_ISREG(st.st_mode) or st.st_size != entry["bytes"]:
                raise ArchiveCorrupt(f"segment_missing:{self.sid}")
            self.fp = _fingerprint(st)
            key = self.fp + (entry["sha256"],)
            if not (_cacheable() and key in _VERIFIED):
                started = time.time_ns()
                if self.fd is not None:
                    digest = _sha256_fd(self.fd)
                else:
                    digest = ra.file_sha256(path)
                if digest != entry["sha256"]:
                    raise ArchiveCorrupt(f"segment_sha256:{self.sid}")
                self.check()                                       # unchanged while it was hashed
                if _cacheable() and max(self.fp[3], self.fp[4]) < started - RACY_NS:   # (mtime, ctime) not racy
                    if len(_VERIFIED) > 4096:
                        _VERIFIED.clear()
                    _VERIFIED[key] = True
            self.con = ra._seg_ro(path)
        except BaseException:
            self.close()
            raise

    def execute(self, *a):
        return self.con.execute(*a)

    def check(self):
        try:
            now = _fingerprint(os.stat(self.path))
        except OSError:
            raise ArchiveCorrupt(f"segment_missing:{self.sid}")
        if now != self.fp:
            raise ArchiveCorrupt(f"segment_changed:{self.sid}")

    def close(self):
        if self.con is not None:
            self.con.close()
            self.con = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def _open_segment(directory, entry):
    """Open a listed segment only after its bytes hash to the manifest sha256 (see the block above). A missing, resized or
    altered (even same-size, same-timestamps) segment raises ArchiveCorrupt: a read fails closed, it never returns tampered
    rows. -> _Segment (execute / check / close)."""
    return _Segment(_seg_path(directory, entry), entry)


def _names(con, kind="table"):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type=?", (kind,))}


def _columns(con, table):
    return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]


def _entries(con, store):
    return ra.manifest(con, STORES[store]["table"])


def _chunks(seq, n=CHUNK):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _when(v):
    return ra._instant(v)


# ---------------------------------------------------------------- the per-root lock and the durable mirror

@contextmanager
def dir_lock(directory, wait_s=0.0):
    """Exclusive OS file lock on <dir>/archive/source/.lock (receipt_archive's msvcrt / fcntl primitive; released by the
    OS when a process dies). Spans recovery, sealing, the manifest and the delete. Raises ra.Locked after wait_s."""
    folder = archive_dir(directory)
    folder.mkdir(parents=True, exist_ok=True)
    f = open(folder / LOCK, "a+b")
    deadline = time.monotonic() + max(0.0, wait_s)
    try:
        while True:
            try:
                ra._try_lock(f)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise ra.Locked(str(folder))
                time.sleep(0.05)
        try:
            yield
        finally:
            ra._unlock(f)
    finally:
        f.close()


def _mirror_append(directory, lines):
    """Append JSON lines to archive/source/manifest.jsonl; file fsync then directory fsync (fail closed, the one narrow
    Windows directory case excepted). Raises OSError carrying .point on any durability failure."""
    folder = archive_dir(directory)
    folder.mkdir(parents=True, exist_ok=True)
    mirror = folder / MIRROR
    torn = False
    if mirror.exists() and mirror.stat().st_size:          # a write cut by ENOSPC / a kill left a line without '\n':
        with open(mirror, "rb") as f:                      # start a fresh line so the next entry stays parseable
            f.seek(-1, os.SEEK_END)
            torn = f.read(1) != b"\n"
    with open(mirror, "a", encoding="utf-8") as f:
        if torn:
            f.write("\n")
        for e in lines:
            f.write(json.dumps(e, sort_keys=True) + "\n")
    try:
        ra._fsync_file(mirror)
    except OSError as exc:
        exc.point = "manifest_file"
        raise
    try:
        return ra._fsync_dir(folder)
    except OSError as exc:
        exc.point = "manifest_dir"
        raise


def mirror_states(directory):
    mirror = archive_dir(directory) / MIRROR
    out = {}
    if mirror.exists():
        for line in mirror.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
                out[e["segment_id"]] = e.get("state", "committed")
            except (ValueError, KeyError):
                continue
    return out


# ---------------------------------------------------------------- read-through

def _relevant(con, store, start_from):
    """Manifest entries of `con`'s snapshot that can hold a row with start >= start_from (string order, as the SQL)."""
    out = _entries(con, store)
    if start_from is not None and store == "history":
        out = [e for e in out if e["key_range"]["start_hi"] >= start_from]
    return out


def _aux_rows(con, table, revisions):
    """(rowid, *columns) of `table` rows (import_availability / corrections) of the given revisions."""
    cols = ",".join(_columns(con, table))
    out = []
    for part in _chunks(list(revisions)):
        out += con.execute(f"SELECT rowid,{cols} FROM {table} WHERE revision IN ({','.join('?' * len(part))})",
                           part).fetchall()
    return out


def _ddl(con, tables):
    marks = ",".join("?" * len(tables))
    rows = con.execute(f"SELECT type,name,sql FROM sqlite_master WHERE tbl_name IN ({marks}) AND sql IS NOT NULL"
                       " AND type IN ('table','index') ORDER BY rowid", list(tables)).fetchall()
    return [r for r in rows if r[0] == "table"], [r for r in rows if r[0] == "index"]


def _insert(dst, table, columns, rows):
    sql = f"INSERT INTO {table}(rowid,{','.join(columns)}) VALUES({','.join('?' * (len(columns) + 1))})"
    dst.executemany(sql, rows)


def _rev_index(columns):
    return columns.index("revision") + 1 if "revision" in columns else None


@contextmanager
def history_snapshot(path):
    """Reuse a short, consistent WAL snapshot only when there are no sealed rows.

    Decide on the manifest inside the read transaction. A concurrent rotation can
    never hide rows. Any segmented store uses the verified per-player union.
    """
    if not FORCE_COPY:
        with closing(ra._ro(path)) as con:
            con.execute("PRAGMA busy_timeout=500")
            con.execute("BEGIN")
            if not _entries(con, "history") and con.execute("PRAGMA journal_mode").fetchone()[0] == "wal":
                yield con
                return
    yield None


@contextmanager
def view(path, store, where, params, *, start_from=None):
    """Yield a connection on which a reader's unchanged SQL sees the live + archived rows of `where` (see module doc).
    Rows are streamed (cursor -> executemany) into the disk-backed union; nothing is fetched whole into memory."""
    spec = STORES[store]
    path = Path(path)
    table = spec["table"]
    with closing(ra._ro(path)) as live:
        live.execute("BEGIN")
        hits = []
        try:
            for e in _relevant(live, store, start_from):
                s = _open_segment(path.parent, e)
                try:
                    hit = s.execute(f"SELECT 1 FROM {table} WHERE {where} LIMIT 1", params).fetchone() is not None
                    s.check()                         # a 'no match' answer is trusted only from verified bytes too
                except BaseException:
                    s.close()
                    raise
                if hit:
                    hits.append(s)                    # kept open (verified once) for the union copy
                else:
                    s.close()
            if not hits and not FORCE_COPY:
                yield live
                return
            u = _union(live, store, where, params, hits)
            try:
                for s in hits:                        # every archived row copied came from the verified bytes
                    s.check()
                    s.close()
                hits = []
                yield u
            finally:
                u.close()
        finally:
            for s in hits:
                s.close()
            if live.in_transaction:
                live.rollback()


def _union(live, store, where, params, hits):
    """A private temporary database (on disk, freed on close; 8 MB page cache) with the live DDL and the matching live +
    archived rows (from the verified, already-open segment connections `hits`) plus their availability rows, original
    rowids kept. Streamed."""
    spec = STORES[store]
    table = spec["table"]
    names = _names(live)
    tables = [table] + [a for a in spec["aux"] if a in names]
    creates, indexes = _ddl(live, tables)
    u = sqlite3.connect("")
    try:
        u.execute("PRAGMA cache_size=-8192")
        for _, _, sql in creates:
            u.execute(sql)
        cols = {t: _columns(live, t) for t in tables}

        def copy(src, src_names):
            _insert(u, table, cols[table], src.execute(
                f"SELECT rowid,{','.join(cols[table])} FROM {table} WHERE {where}", params))
            for a in tables[1:]:
                if a in src_names:
                    _insert(u, a, cols[a], src.execute(
                        f"SELECT rowid,{','.join(cols[a])} FROM {a} WHERE revision IN"
                        f" (SELECT revision FROM {table} WHERE {where})", params))
        copy(live, names)
        for s in hits:
            copy(s, _names(s))
        for _, _, sql in indexes:
            u.execute(sql)
        u.commit()
    except BaseException:
        u.close()
        raise
    return u


class _Lookup:
    """Top-1 lookup by `order` over the live store (the caller's connection and transaction) + the segments listed by that
    connection's snapshot. Segment connections are opened once per lookup object."""

    def __init__(self, con, directory, store, select, where, key_of):
        self.con, self.dir, self.store = con, Path(directory), store
        self.sql = f"SELECT {select} FROM {STORES[store]['table']} WHERE {where} ORDER BY {key_of} LIMIT 1"
        self.entries = _entries(con, store) if STORES[store]["table"] in _names(con) else []
        self._segs = None

    def segments(self):
        if self._segs is None:
            self._segs = []
            for e in self.entries:
                self._segs.append(_open_segment(self.dir, e))
        return self._segs

    def top(self, params):
        best = self.con.execute(self.sql, params).fetchone()
        for s in self.segments():
            r = s.execute(self.sql, params).fetchone()
            s.check()
            if r is not None and (best is None or (r[0], r[1]) > (best[0], best[1])):
                best = r
        return best

    def archived(self, revision):
        """True when `revision` is sealed in a listed segment (history only)."""
        for s in self.segments():
            r = s.execute(f"SELECT 1 FROM {STORES[self.store]['table']} WHERE revision=? LIMIT 1", (revision,)).fetchone()
            s.check()
            if r is not None:
                return True
        return False

    def close(self):
        for s in self._segs or ():
            s.close()
        self._segs = []

    def __del__(self):
        try:
            self.close()
        except Exception:                                   # noqa: BLE001 - interpreter shutdown
            pass


class Previous(_Lookup):
    """store.append's `SELECT payload,observed ... ORDER BY observed DESC,rowid DESC LIMIT 1` over live + archive.
    Call with (sport, player, event, scope) -> (payload, observed) or None."""

    def __init__(self, con, path):
        super().__init__(con, Path(path).parent, "history", "observed,rowid,payload", GROUP, "observed DESC,rowid DESC")

    def __call__(self, key):
        r = self.top(tuple(key))
        return (r[2], r[0]) if r else None


class FactPrevious(_Lookup):
    """facts.append's `SELECT digest,known_at ... ORDER BY known_at DESC,id DESC LIMIT 1` over live + archive.
    Call with (sport, kind, object_id) -> (digest, known_at) or None."""

    def __init__(self, con, directory):
        super().__init__(con, directory, "pregame", "known_at,id,digest", "sport=? AND kind=? AND object_id=?",
                         "known_at DESC,id DESC")

    def __call__(self, key):
        r = self.top(tuple(key))
        return (r[2], r[0]) if r else None


class Revisions:
    """import_history's `SELECT * FROM observations WHERE revision=?` over the live store (`con`, its transaction) and the
    segments listed in that snapshot (opened once per lookup). A re-import of an archived revision is then a no-op, never
    a second copy with a new availability."""

    def __init__(self, con, path=None):
        self.con = con
        if path is None:                                   # the live DB this connection opened
            path = next(r[2] for r in con.execute("PRAGMA database_list") if r[1] == "main")
        self.dir = Path(path).parent
        self.entries = _entries(con, "history") if "observations" in _names(con) else []
        self._segs = None

    def __call__(self, revision):
        row = self.con.execute("SELECT * FROM observations WHERE revision=?", (revision,)).fetchone()
        if row is not None or not self.entries:
            return row
        if self._segs is None:
            self._segs = []
            for e in self.entries:
                self._segs.append(_open_segment(self.dir, e))
        for s in self._segs:
            row = s.execute("SELECT * FROM observations WHERE revision=?", (revision,)).fetchone()
            s.check()
            if row is not None:
                return row
        return None

    def close(self):
        for s in self._segs or ():
            s.close()
        self._segs = []

    def __del__(self):
        try:
            self.close()
        except Exception:                                   # noqa: BLE001
            pass


def revision_row(con, path, revision):
    """One-off form of Revisions."""
    lookup = Revisions(con, path)
    try:
        return lookup(revision)
    finally:
        lookup.close()


def archived_revision_count(path):
    """Imported (import_availability) rows sealed in segments; correct_availability refuses while this is non-zero."""
    path = Path(path)
    if not path.exists():
        return 0
    with closing(ra._ro(path)) as con:
        return sum(e.get("aux_rows", {}).get("import_availability", 0) for e in _entries(con, "history"))


def revision_at(path, rowid):
    """The upload cursor check `SELECT revision FROM observations WHERE rowid=?`, live first then archived."""
    path = Path(path)
    with closing(ra._ro(path)) as con:
        con.execute("BEGIN")
        try:
            row = con.execute("SELECT revision FROM observations WHERE rowid=?", (rowid,)).fetchone()
            if row:
                return row[0]
            for e in _entries(con, "history"):
                if e["key_range"]["rowid_lo"] <= rowid <= e["key_range"]["rowid_hi"]:
                    with closing(_open_segment(path.parent, e)) as s:
                        row = s.execute("SELECT revision FROM observations WHERE rowid=?", (rowid,)).fetchone()
                        s.check()
                    if row:
                        return row[0]
        finally:
            con.rollback()
    return None


# ---------------------------------------------------------------- capacity

def live_bytes(con, path):
    """Live pages x page size + WAL, measured on the caller's connection (inside its write transaction)."""
    pages, free, size = (con.execute(f"PRAGMA {p}").fetchone()[0] for p in ("page_count", "freelist_count", "page_size"))
    wal = Path(str(path) + "-wal")
    return (pages - free) * size + (wal.stat().st_size if wal.exists() else 0)


def request(path):
    """A writer reached its cap: leave a marker so the archive job rotates this directory on its next run. Never raises."""
    try:
        folder = archive_dir(Path(path).parent)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / REQUEST).write_text(_clock().isoformat(), encoding="utf-8")
    except OSError:
        pass


# ---------------------------------------------------------------- selection

def _upload_ceiling(directory):
    """Rows at or above the collector upload cursor's rowid are never sealed (that cursor reads rowid > cursor and
    re-checks the revision AT the cursor). None when there is no cursor."""
    p = Path(directory) / UPLOAD_CURSOR
    if not p.exists():
        return None
    try:
        return int(json.loads(p.read_text()).get("rowid") or 0)
    except (ValueError, OSError, AttributeError):
        return 0                                           # unreadable cursor: seal nothing


def _history_candidates(con, directory, now, limit, archive_imported, after):
    cut_start = now - timedelta(days=HOT_DAYS)
    quiet = now - timedelta(days=QUIET_DAYS)
    top = con.execute("SELECT MAX(rowid) FROM observations").fetchone()[0]
    held = {"recent": 0, "unstamped": 0, "uncorrected_import": 0, "pending_import": 0, "upload_cursor": 0, "max_rowid": 0}
    if top is None:
        return [], 0, 0, [], held
    ceiling = _upload_ceiling(directory)
    names = _names(con)
    has_av, has_corr = "import_availability" in names, "import_availability_corrections" in names
    has_pending = "history_import_pending" in names
    # The availability tables are rowid tables too: their max-rowid row must stay live or the next import reuses that
    # rowid and the union / restore would hold two rows with one rowid (review fix).
    aux_top = _aux_tops(con, [a for a in STORES["history"]["aux"] if a in names])
    rows = con.execute("SELECT rowid,sport,player,event,scope,start,observed FROM observations WHERE rowid>?"
                       " ORDER BY rowid LIMIT ?", (after, SCAN_ROWS)).fetchall()
    picked, groups, est, seen = [], [], 0, set()
    for i, r in enumerate(rows):
        if len(picked) >= limit or est >= SEGMENT_MAX_BYTES:
            return sorted(picked), est, rows[i - 1][0], groups, held
        key = r[1:5]
        if key in seen:
            continue
        if _when(r[5]) >= cut_start or _when(r[6]) >= quiet:
            continue
        seen.add(key)
        g = con.execute("SELECT rowid,revision,start,observed,length(payload) FROM observations WHERE " + GROUP, key).fetchall()
        if any(_when(x[2]) >= cut_start or _when(x[3]) >= quiet for x in g):
            held["recent"] += 1
            continue
        if any(x[0] == top for x in g):
            held["max_rowid"] += 1
            continue
        if ceiling is not None and any(x[0] >= ceiling for x in g):
            held["upload_cursor"] += 1
            continue
        why = None
        for x in g:
            if any(con.execute(f"SELECT 1 FROM {a} WHERE revision=? AND rowid=?", (x[1], top_a)).fetchone()
                   for a, top_a in aux_top.items()):
                why = "max_rowid"
                break
            if has_av:
                av = con.execute("SELECT imported_at FROM import_availability WHERE revision=?", (x[1],)).fetchone()
                if av is not None:
                    if av[0] == UNSTAMPED:
                        why = "unstamped"
                        break
                    if _when(av[0]) >= quiet:
                        why = "recent"
                        break
                    if not archive_imported and not (has_corr and con.execute(
                            "SELECT 1 FROM import_availability_corrections WHERE revision=?", (x[1],)).fetchone()):
                        why = "uncorrected_import"
                        break
            if has_pending and con.execute("SELECT 1 FROM history_import_pending WHERE revision=? LIMIT 1",
                                           (x[1],)).fetchone():
                why = "pending_import"
                break
        if why:
            held[why] += 1
            continue
        picked += [x[0] for x in g]
        groups.append((key, sorted(x[0] for x in g)))
        est += sum(x[4] + 400 for x in g)
    return sorted(picked), est, (0 if len(rows) < SCAN_ROWS else rows[-1][0]), groups, held


def _aux_tops(con, tables):
    """{table: MAX(rowid)} of the non-empty availability tables."""
    out = {}
    for a in tables:
        top = con.execute(f"SELECT MAX(rowid) FROM {a}").fetchone()[0]
        if top is not None:
            out[a] = top
    return out


def _pregame_candidates(con, now, limit, after):
    quiet = (now - timedelta(days=QUIET_DAYS)).isoformat()
    old = (now - timedelta(days=FACT_OLD_DAYS)).isoformat()
    top = con.execute("SELECT MAX(rowid) FROM facts").fetchone()[0]
    held = {"in_force": 0, "max_rowid": 0}
    if top is None:
        return [], 0, 0, [], held
    rows = con.execute("SELECT rowid,sport,kind,object_id,known_at,length(payload) FROM facts WHERE rowid>?"
                       " ORDER BY rowid LIMIT ?", (after, SCAN_ROWS)).fetchall()
    picked, est = [], 0
    for i, r in enumerate(rows):
        if len(picked) >= limit or est >= SEGMENT_MAX_BYTES:
            return sorted(picked), est, rows[i - 1][0], [], held
        if r[0] == top:
            held["max_rowid"] += 1
            continue
        later = con.execute("SELECT MIN(known_at) FROM facts WHERE sport=? AND kind=? AND object_id=?"
                            " AND (known_at>? OR (known_at=? AND id>?))", (*r[1:4], r[4], r[4], r[0])).fetchone()[0]
        # superseded by a version already in force 30 days ago, or the latest version and over 400 days old
        if (later is not None and later < quiet) or (later is None and r[4] < old):
            picked.append(r[0])
            est += r[5] + 400
        else:
            held["in_force"] += 1
    return sorted(picked), est, (0 if len(rows) < SCAN_ROWS else rows[-1][0]), [], held


# ---------------------------------------------------------------- one rotation

def _discard(directory, store, seg_path):
    """Remove an UNCOMMITTED segment file. Re-reads the committed manifest (live DB, under the lock) immediately before the
    unlink and refuses - raising - if the segment is listed: a committed segment is never deleted."""
    path = Path(directory) / STORES[store]["db"]
    sid = Path(seg_path).name
    sid = sid[len(".tmp-"):] if sid.startswith(".tmp-") else sid
    sid = sid[:-len(".sqlite")] if sid.endswith(".sqlite") else sid
    if path.exists():
        with closing(sqlite3.connect(path, timeout=5)) as con:
            con.execute("PRAGMA busy_timeout=5000")
            if any(e["segment_id"] == sid for e in _entries(con, store)):
                raise ArchiveCorrupt(f"refused to delete committed segment {sid}")
    Path(seg_path).unlink(missing_ok=True)
    Path(str(seg_path) + "-journal").unlink(missing_ok=True)


def _live_rows(con, table, columns, rowids):
    cols = ",".join(columns)
    for part in _chunks(rowids):
        yield from con.execute(f"SELECT rowid,{cols} FROM {table} WHERE rowid IN ({','.join('?' * len(part))})"
                               " ORDER BY rowid", part)


def _aux_hashes(con, aux_tables, revisions):
    """{table: sorted [(rowid, row_hash)]} of the availability rows of `revisions` (in `con`)."""
    out = {}
    for a in aux_tables:
        rows = _aux_rows(con, a, revisions)
        out[a] = sorted((r[0], ra.row_hash(r)) for r in rows)
    return out


def rotate(directory, store, *, now=None, max_rows=SEGMENT_ROWS, reserve_bytes=RESERVE_BYTES, wait_s=0.0,
           archive_imported=False):
    """Seal, verify, then delete ONE bounded segment of `store` in `directory`, holding the directory lock. -> report
    (status: archived | nothing_to_archive | disk_reserve | durability_failed | segment_mismatch | live_changed | missing |
    locked)."""
    try:
        with dir_lock(directory, wait_s):
            return _rotate(Path(directory), store, now or _clock(), max_rows, reserve_bytes, archive_imported)
    except ra.Locked:
        return {"store": store, "status": "locked"}


def _seal(path, folder, store, table, spec, rowids):
    """Write the rows (+ their availability rows) to a .tmp segment from one read snapshot of the live store."""
    with closing(ra._ro(path)) as con:
        con.execute("BEGIN")
        names = _names(con)
        aux = [a for a in spec["aux"] if a in names]
        creates, indexes = _ddl(con, [table] + aux)
        columns = _columns(con, table)
        aux_cols = {a: _columns(con, a) for a in aux}
        n_seg = len(_entries(con, store)) + 1
        seg_id = f"{store}-{n_seg:06d}-{uuid.uuid4().hex[:8]}"
        tmp, final = folder / f".tmp-{seg_id}.sqlite", folder / f"{seg_id}.sqlite"
        hashes, revisions = [], []
        rng = {}
        ri = _rev_index(columns)
        tcols = [c for c in ("start", "observed", "known_at", "sport") if c in columns]
        with closing(sqlite3.connect(tmp)) as seg:
            seg.execute("PRAGMA journal_mode=DELETE")
            for _, _, sql in creates:
                seg.execute(sql)
            buf = []
            for row in _live_rows(con, table, columns, rowids):
                buf.append(row)
                if len(buf) >= CHUNK:
                    _insert(seg, table, columns, buf)
                    buf = []
                hashes.append(ra.row_hash(row))
                if ri:
                    revisions.append(row[ri])
                for c in tcols:
                    v = row[columns.index(c) + 1]
                    lo, hi = rng.get(c, (v, v))
                    rng[c] = (min(lo, v), max(hi, v))
            _insert(seg, table, columns, buf)
            aux_h = {}
            for a in aux:
                arows = _aux_rows(con, a, revisions)
                _insert(seg, a, aux_cols[a], arows)
                aux_h[a] = sorted((r[0], ra.row_hash(r)) for r in arows)
            for _, _, sql in indexes:
                seg.execute(sql)
            seg.commit()
        con.rollback()
    return seg_id, tmp, final, n_seg, columns, aux, aux_cols, hashes, revisions, rng, aux_h


def _rotate(directory, store, now, max_rows, reserve_bytes, archive_imported):
    spec = STORES[store]
    path = directory / spec["db"]
    table = spec["table"]
    if not path.exists():
        return {"store": store, "status": "missing"}
    rec = _recover(directory)
    if rec["missing"]:
        return {"store": store, "status": "segment_missing", "missing": rec["missing"]}
    with closing(sqlite3.connect(path, timeout=5)) as con:
        con.execute("PRAGMA busy_timeout=5000")
        after = ra._scan(con, store)
        con.commit()
        con.execute("BEGIN")
        try:
            if store == "history":
                rowids, est, next_scan, groups, held = _history_candidates(con, directory, now, max_rows,
                                                                          archive_imported, after)
            else:
                rowids, est, next_scan, groups, held = _pregame_candidates(con, now, max_rows, after)
        finally:
            con.rollback()
    _step("candidates")
    if not rowids:
        with closing(sqlite3.connect(path, timeout=5)) as con, con:
            con.execute(ra.SCAN_DDL)
            con.execute("INSERT OR REPLACE INTO archive_scan VALUES(?,?)", (store, int(next_scan)))
        return {"store": store, "status": "nothing_to_archive", "held": held, "scan_from": after, "scan_next": next_scan}
    folder = archive_dir(directory) / store
    folder.mkdir(parents=True, exist_ok=True)
    need = 2 * (2 * est) + reserve_bytes            # segment measured up to 1.75x the payload estimate (page slack)
    free = shutil.disk_usage(folder).free
    if free < need:
        return {"store": store, "status": "disk_reserve", "free_bytes": free, "need_bytes": need}
    _step("reserve_ok")
    try:
        sealed = _seal(path, folder, store, table, spec, rowids)
    except (OSError, sqlite3.Error) as exc:                # ENOSPC / EIO / SQLITE_FULL while writing the .tmp segment
        for p in folder.glob(".tmp-*"):
            _discard(directory, store, p)
        return {"store": store, "status": "durability_failed", "point": "segment_write",
                "errno": getattr(exc, "errno", None), "error": type(exc).__name__}
    (seg_id, tmp, final, n_seg, columns, aux, aux_cols, hashes, revisions, rng, aux_h) = sealed
    if len(hashes) != len(rowids):
        _discard(directory, store, tmp)
        return {"store": store, "status": "live_changed"}
    durability = {}
    try:                                                  # fail closed: nothing below runs on an unsynced segment
        point = "segment_file"
        ra._fsync_file(tmp)
        _step("segment_written")
        point = "segment_rename"
        os.replace(tmp, final)
        point = "segment_dir"
        durability["segment_dir"] = ra._fsync_dir(folder)
    except OSError as exc:
        _discard(directory, store, tmp)
        _discard(directory, store, final)
        return {"store": store, "status": "durability_failed", "point": point, "errno": exc.errno}
    _step("segment_renamed")
    digest = ra.file_sha256(final)
    with closing(ra._seg_ro(final)) as seg:
        back = [ra.row_hash(r) for r in seg.execute(f"SELECT rowid,{','.join(columns)} FROM {table} ORDER BY rowid")]
        back_aux = {a: sorted((r[0], ra.row_hash(r)) for r in
                              seg.execute(f"SELECT rowid,{','.join(aux_cols[a])} FROM {a}")) for a in aux}
    if back != hashes or back_aux != aux_h:
        _discard(directory, store, final)
        return {"store": store, "status": "segment_mismatch", "segment_id": seg_id}
    _step("segment_verified")
    key_range = {"rowid_lo": rowids[0], "rowid_hi": rowids[-1]}
    for c, (lo, hi) in rng.items():
        key_range[c + "_lo"], key_range[c + "_hi"] = lo, hi
    entry = {"version": VERSION, "segment_id": seg_id, "store": store, "table": table,
             "file": f"{store}/{seg_id}.sqlite", "rows": len(hashes), "key_range": key_range, "sha256": digest,
             "bytes": final.stat().st_size, "rows_sha256": hashlib.sha256("".join(hashes).encode()).hexdigest(),
             "aux_rows": {a: len(h) for a, h in aux_h.items()},
             "aux_sha256": {a: hashlib.sha256("".join(x for _, x in h).encode()).hexdigest() for a, h in aux_h.items()},
             "columns": columns, "aux_columns": aux_cols, "created_at": now.astimezone(timezone.utc).isoformat(),
             "rules": {"hot_days": HOT_DAYS, "quiet_days": QUIET_DAYS, "fact_old_days": FACT_OLD_DAYS,
                       "archive_imported": bool(archive_imported)}}
    try:
        durability["manifest_dir"] = _mirror_append(directory, [{**entry, "state": "intent"}])
    except OSError as exc:
        _discard(directory, store, final)
        return {"store": store, "status": "durability_failed", "point": getattr(exc, "point", "manifest_file"),
                "errno": exc.errno}
    _step("manifest_durable")
    with closing(sqlite3.connect(path, timeout=5)) as con:
        con.execute("PRAGMA busy_timeout=5000")
        con.execute("BEGIN IMMEDIATE")
        try:
            con.execute(ra.MANIFEST_DDL)
            for g in ra.MANIFEST_GUARDS:
                con.execute(g)
            again = [ra.row_hash(r) for r in _live_rows(con, table, columns, rowids)]
            top = con.execute(f"SELECT MAX(rowid) FROM {table}").fetchone()[0]
            aux_top = _aux_tops(con, aux)
            unchanged = (again == hashes and top not in rowids and len(_entries(con, store)) == n_seg - 1
                         and _aux_hashes(con, aux, revisions) == aux_h
                         and all(aux_top[a] not in {r for r, _ in aux_h[a]} for a in aux_top)
                         and all(sorted(x for (x,) in con.execute(f"SELECT rowid FROM {table} WHERE {GROUP}", k)) == ids
                                 for k, ids in groups))
            if not unchanged:
                con.rollback()
                _discard(directory, store, final)
                return {"store": store, "status": "live_changed"}
            con.execute("INSERT INTO archive_manifest VALUES(?,?,?,?,?,?)",
                        (seg_id, table, rowids[0], rowids[-1], len(hashes), json.dumps(entry, sort_keys=True)))
            _step("manifest_inserted")
            tabs = [table] + aux
            trig = con.execute(f"SELECT name,sql FROM sqlite_master WHERE type='trigger' AND tbl_name IN"
                               f" ({','.join('?' * len(tabs))})", tabs).fetchall()
            trig = [t for t in trig if "DELETE" in t[1].upper()]
            for name, _ in trig:
                con.execute(f"DROP TRIGGER {name}")
            for a in aux:
                ids = [r for r, _ in aux_h[a]]
                for part in _chunks(ids):
                    con.execute(f"DELETE FROM {a} WHERE rowid IN ({','.join('?' * len(part))})", part)
            deleted = 0
            for part in _chunks(rowids):
                deleted += con.execute(f"DELETE FROM {table} WHERE rowid IN ({','.join('?' * len(part))})",
                                       part).rowcount
            for _, sql in trig:
                con.execute(sql)
            if deleted != len(rowids):
                raise RuntimeError("archive delete count differs")
            _step("rows_deleted")
            con.execute(ra.SCAN_DDL)
            con.execute("INSERT OR REPLACE INTO archive_scan VALUES(?,?)", (store, int(next_scan)))
            con.commit()
        except sqlite3.Error as exc:                       # SQLITE_FULL / IOERR in the live transaction: rolled back
            if con.in_transaction:
                con.rollback()
            failed = exc
        except BaseException:
            if con.in_transaction:
                con.rollback()
            raise
        else:
            failed = None
    if failed is not None:
        try:
            _discard(directory, store, final)              # refuses (raises) if the manifest lists it = it committed
        except ArchiveCorrupt:
            failed = None
        if failed is not None:
            return {"store": store, "status": "durability_failed", "point": "live_commit",
                    "error": type(failed).__name__, "detail": str(failed)[:200]}
    _step("committed")
    try:
        _mirror_append(directory, [{"segment_id": seg_id, "state": "committed"}])
    except OSError:                                        # the live manifest is authoritative; recover() re-mirrors
        durability["mirror_committed"] = "deferred"
    _step("mirrored")
    try:
        with closing(sqlite3.connect(path, timeout=1)) as con:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error:
        pass
    return {"store": store, "status": "archived", "segment_id": seg_id, "rows": len(hashes),
            "aux_rows": entry["aux_rows"], "segment_bytes": entry["bytes"], "durability": durability, "held": held}


# ---------------------------------------------------------------- recovery and verification

def recover(directory, wait_s=0.0):
    """Finish / undo an interrupted rotation under the directory lock (same rules as receipt_archive.recover)."""
    try:
        with dir_lock(directory, wait_s):
            return _recover(Path(directory))
    except ra.Locked:
        return {"status": "locked", "removed_tmp": 0, "removed_orphans": 0, "mirrored": 0, "missing": []}


def _recover(directory):
    out = {"removed_tmp": 0, "removed_orphans": 0, "mirrored": 0, "missing": []}
    committed = {}
    for store, spec in STORES.items():
        folder = archive_dir(directory) / store
        path = directory / spec["db"]
        if not path.exists():
            if folder.exists() and any(folder.glob("*.sqlite")):
                out["missing"].append(f"live_store_missing:{store}")
            continue
        with closing(sqlite3.connect(path, timeout=5)) as con:       # read-write: a hot journal is rolled back first
            con.execute("PRAGMA busy_timeout=5000")
            listed = {e["segment_id"]: e for e in _entries(con, store)}
        committed.update(listed)
        if not folder.exists():
            continue
        for p in folder.glob(".tmp-*"):
            if p.name.endswith("-journal"):
                p.unlink(missing_ok=True)
                continue
            _discard(directory, store, p)
            out["removed_tmp"] += 1
        for p in folder.glob("*.sqlite"):
            if p.stem not in listed:
                _discard(directory, store, p)
                out["removed_orphans"] += 1
        for sid, e in listed.items():
            p = _seg_path(directory, e)
            if not p.is_file() or p.stat().st_size != e["bytes"]:
                out["missing"].append(sid)
    if archive_dir(directory).exists() and (committed or (archive_dir(directory) / MIRROR).exists()):
        states = mirror_states(directory)
        add = [{**e, "state": "committed"} for sid, e in committed.items() if states.get(sid) != "committed"]
        add += [{"segment_id": sid, "state": "abandoned"} for sid, st in states.items()
                if st == "intent" and sid not in committed]
        if add:
            _mirror_append(directory, add)
        out["mirrored"] = len(add)
    return out


def segments(directory, store=None):
    out = []
    for name, spec in STORES.items():
        p = Path(directory) / spec["db"]
        if (store is None or store == name) and p.exists():
            with closing(ra._ro(p)) as con:
                out += _entries(con, name)
    return out


def verify(directory, store=None, segment_id=None):
    """Re-hash segments against their manifest entries (file sha256, row count, rows_sha256, availability rows)."""
    problems = []
    for e in segments(directory, store):
        if segment_id and e["segment_id"] != segment_id:
            continue
        p = _seg_path(directory, e)
        if not p.is_file():
            problems.append(f"segment_missing:{e['segment_id']}")
            continue
        if ra.file_sha256(p) != e["sha256"]:
            problems.append(f"segment_sha256:{e['segment_id']}")
            continue
        with closing(ra._seg_ro(p)) as s:
            hs = [ra.row_hash(r) for r in s.execute(f"SELECT rowid,{','.join(e['columns'])} FROM {e['table']} ORDER BY rowid")]
            aux_ok = all(
                hashlib.sha256("".join(x for _, x in sorted((r[0], ra.row_hash(r)) for r in s.execute(
                    f"SELECT rowid,{','.join(e['aux_columns'][a])} FROM {a}"))).encode()).hexdigest() == h
                for a, h in e.get("aux_sha256", {}).items())
        if len(hs) != e["rows"] or hashlib.sha256("".join(hs).encode()).hexdigest() != e["rows_sha256"] or not aux_ok:
            problems.append(f"segment_rows:{e['segment_id']}")
    return problems


def restore(directory, store, target):
    """Rebuild one full DB (live + every segment, original rowids) at `target` - the restore rehearsal (plan section 9)."""
    spec = STORES[store]
    path = Path(directory) / spec["db"]
    target = Path(target)
    with closing(ra._ro(path)) as live, closing(sqlite3.connect(target)) as out:
        live.execute("BEGIN")
        names = _names(live)
        tables = [spec["table"]] + [a for a in spec["aux"] if a in names]
        creates, indexes = _ddl(live, tables)
        for _, _, sql in creates:
            out.execute(sql)
        cols = {t: _columns(live, t) for t in tables}
        for t in tables:
            _insert(out, t, cols[t], live.execute(f"SELECT rowid,{','.join(cols[t])} FROM {t}"))
        for e in _entries(live, store):
            with closing(_open_segment(directory, e)) as s:
                for t in tables:
                    if t in _names(s):
                        _insert(out, t, cols[t], s.execute(f"SELECT rowid,{','.join(cols[t])} FROM {t}"))
                s.check()
        for _, _, sql in indexes:
            out.execute(sql)
        out.commit()
        live.rollback()
    return target


# ---------------------------------------------------------------- the scheduler job (default OFF)

def _live_size(path):
    return ra.live_bytes(path) if Path(path).exists() else 0


# Job outcomes (automatic-maintenance-1211): a refusal never looks like success. Per store and per run:
#   rotated      - at least one segment sealed, verified and committed (exit 0)
#   nothing_due  - below ARCHIVE_AT x cap and no writer request (exit 0)
#   refused      - due or attempted but not done: disk_reserve, locked (lock busy), durability_failed, segment_mismatch,
#                  live_changed, segment_missing, storage_corrupt (verify / recovery), nothing_eligible (due, but every
#                  row is held by a sealing rule) - exit 3 (storage_corrupt 2); 'refusals' names each one.
ROTATED, NOTHING_DUE, REFUSED = "rotated", "nothing_due", "refused"
REFUSAL_STATUSES = frozenset({"disk_reserve", "locked", "durability_failed", "segment_mismatch", "live_changed",
                              "segment_missing", "missing"})


def _outcome(parts):
    return REFUSED if REFUSED in parts else (ROTATED if ROTATED in parts else NOTHING_DUE)


def maintain(directory, *, now=None, caps=None, archive_imported=False, deadline=None, max_segments=MAX_SEGMENTS_PER_RUN,
             reserve_bytes=RESERVE_BYTES, stores=None):
    """One directory: recover; rotate each store while its live bytes are at or above ARCHIVE_AT x cap (or a writer
    requested rotation), at most max_segments per store; verify one segment round-robin. -> report with 'outcome'
    (rotated / nothing_due / refused) and 'refusals' [{store, reason}]."""
    directory = Path(directory)
    caps = caps or CAPS
    rep = {"recover": recover(directory)}
    if rep["recover"].get("status") == "locked":
        return {**rep, "status": "locked", "outcome": REFUSED, "refusals": [{"store": None, "reason": "locked"}]}
    if rep["recover"]["missing"]:
        return {**rep, "status": "storage_corrupt", "detail": rep["recover"]["missing"], "outcome": REFUSED,
                "refusals": [{"store": None, "reason": "storage_corrupt"}]}
    refusals, parts = [], []
    marker = archive_dir(directory) / REQUEST
    requested = marker.exists()
    status = "ok"
    for store, spec in STORES.items():
        path = directory / spec["db"]
        if not path.exists() or (stores is not None and store not in stores):
            continue
        out = rep[store] = {"live_bytes_before": _live_size(path), "cap_bytes": caps[store], "rotations": []}
        # A refusal is judged on the store's OWN size: the request marker is per directory, so the other store may be
        # under its threshold with nothing eligible - that is nothing_due, not a refusal (a writer at its cap is >= 80%).
        due = out["live_bytes_before"] >= ARCHIVE_AT * caps[store]
        for _ in range(max_segments):
            if deadline is not None and time.monotonic() >= deadline:
                out["stopped"] = "budget"
                break
            if not requested and _live_size(path) < ARCHIVE_AT * caps[store]:
                break
            r = rotate(directory, store, now=now, archive_imported=archive_imported, reserve_bytes=reserve_bytes)
            out["rotations"].append({k: v for k, v in r.items() if k != "durability"})
            if r["status"] != "archived":
                break
        out["live_bytes_after"] = _live_size(path)
        if out["live_bytes_after"] >= ARCHIVE_AT * caps[store]:
            out["capacity"] = "archive_required"                 # nothing more is eligible: reported, never deleted
            status = "archive_required"
        last = out["rotations"][-1]["status"] if out["rotations"] else None
        archived = any(r["status"] == "archived" for r in out["rotations"])
        if last in REFUSAL_STATUSES:
            out["outcome"] = REFUSED
            refusals.append({"store": store, "reason": last})
        elif archived:
            out["outcome"] = ROTATED
        elif due and (last == "nothing_to_archive" or out.get("stopped") == "budget"):
            out["outcome"] = REFUSED
            refusals.append({"store": store, "reason": "nothing_eligible" if last else "budget"})
        else:
            out["outcome"] = NOTHING_DUE
        parts.append(out["outcome"])
    if requested:
        marker.unlink(missing_ok=True)
    segs = segments(directory)
    if segs:
        state = archive_dir(directory) / VERIFY_STATE
        try:
            i = int(json.loads(state.read_text()).get("next", 0)) % len(segs)
        except (OSError, ValueError, AttributeError):
            i = 0
        problems = verify(directory, segment_id=segs[i]["segment_id"])
        tmp = state.with_suffix(".tmp")
        try:                                              # round-robin position only: a failed write re-verifies the
            tmp.write_text(json.dumps({"next": i + 1}), encoding="utf-8")      # same segment next run, nothing else
            os.replace(tmp, state)
        except OSError:
            tmp.unlink(missing_ok=True)
            rep["verify_cursor"] = "not_saved"
        rep["verified"] = {"segment_id": segs[i]["segment_id"], "problems": problems}
        if problems:
            status = "storage_corrupt"
            refusals.append({"store": None, "reason": "storage_corrupt"})
            parts.append(REFUSED)
    rep["segments"] = len(segs)
    rep["status"] = status
    rep["outcome"] = _outcome(parts)
    rep["refusals"] = refusals
    return rep


def run(root, *, env=None, now=None, budget_s=240.0, caps=None):
    env = os.environ if env is None else env
    if env.get(ENV_FLAG) != "1":
        return {"status": "disabled", "flag": ENV_FLAG}
    only = allow_list(env.get(ONLY_ENV))
    if not only:
        return {"status": "disabled", "flag": ENV_FLAG, "reason": f"{ONLY_ENV} is empty (staged rollout: name each"
                                                                    " <sport dir>:<store>, or '*')"}
    root = Path(root)
    deadline = time.monotonic() + budget_s
    imported = env.get(IMPORTED_ENV) == "1"
    report = {"version": VERSION, "archive_imported": imported, "allow": sorted(only), "sports": {}}
    worst = "ok"
    parts, refusals = [], []
    dirs = sorted({p.parent for pat in ("*/history.db", "*/pregame.db", "*/*/pregame.db") for p in root.glob(pat)})
    for d in dirs:
        rel = d.relative_to(root).as_posix()
        stores = {s for s in STORES if "*" in only or f"{rel}:{s}" in only or f"{rel}:*" in only}
        if not stores:
            continue                                     # not in the rollout: never locked, recovered or touched
        r = maintain(d, now=now, caps=caps, archive_imported=imported, deadline=deadline, stores=stores)
        report["sports"][rel] = r
        if r["status"] == "storage_corrupt" or (r["status"] != "ok" and worst == "ok"):
            worst = r["status"]
        parts.append(r["outcome"])
        refusals += [{"dir": rel, **x} for x in r["refusals"]]
    report["status"] = worst
    report["outcome"] = _outcome(parts)
    report["refusals"] = refusals
    return report


def allow_list(value):
    """SCOUT_NEW_SPORTS_SOURCE_ARCHIVE_ONLY -> set of '<sport dir>:<store>' ('<dir>:*' = both stores, '*' = all). Empty or
    unset -> empty set: the job rotates NOTHING until the rollout names a store (ARCHIVE_PLAN_1211.md, staged rollout)."""
    out = set()
    for part in (value or "").split(","):
        part = part.strip()
        if part == "*":
            out.add("*")
        elif ":" in part:
            rel, store = part.rsplit(":", 1)
            if rel and (store in STORES or store == "*"):
                out.add(f"{rel}:{store}")
    return out


def exit_code(report):
    """0 = rotated / nothing_due / disabled; 2 = storage_corrupt; 3 = any other refusal (never a silent success)."""
    if report.get("status") == "storage_corrupt":
        return 2
    return 3 if report.get("outcome") == REFUSED else 0


def _rowsum(con, table, columns):
    """Order-independent digest of a table's rows: sum of int(row_hash) mod 2**256 over (rowid, *columns). Streaming."""
    total = 0
    for r in con.execute(f"SELECT rowid,{','.join(columns)} FROM {table}"):
        total = (total + int(ra.row_hash(r), 16)) % (1 << 256)
    return total


def counts(directory, *, check=True, digest=False):
    """READ-ONLY (no lock, no recover, no write; live DB mode=ro, segments immutable): per store and table the hot rows,
    the archived rows the manifest lists, the rows actually in the segments, and verify() problems. The rollout check:
    hot + archived == the count before rotation, per table (ARCHIVE_PLAN_1211.md)."""
    directory = Path(directory)
    out = {}
    for store, spec in STORES.items():
        path = directory / spec["db"]
        if not path.exists():
            continue
        with closing(ra._ro(path)) as con:
            con.execute("BEGIN")
            names = _names(con)
            tables = [spec["table"]] + [a for a in spec["aux"] if a in names]
            hot = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
            cols = {t: _columns(con, t) for t in tables}
            sums = {t: _rowsum(con, t, cols[t]) for t in tables} if digest else {}
            entries = _entries(con, store)
            con.rollback()
        listed = {t: 0 for t in tables}
        inseg = {t: 0 for t in tables}
        for e in entries:
            listed[spec["table"]] += e["rows"]
            for a, n in e.get("aux_rows", {}).items():
                listed[a] = listed.get(a, 0) + n
            if check or digest:
                with closing(_open_segment(directory, e)) as sg:
                    for t in tables:
                        if t in _names(sg):
                            inseg[t] += sg.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                            if digest:
                                sums[t] = (sums[t] + _rowsum(sg, t, cols[t])) % (1 << 256)
                    sg.check()
        out[store] = {"segments": len(entries), "hot": hot, "archived_manifest": listed,
                      **({"archived_in_segments": inseg, "verify_problems": verify(directory, store)} if check else {}),
                      "total": {t: hot[t] + listed.get(t, 0) for t in tables},
                      **({"rows_digest": {t: f"{sums[t]:064x}" for t in tables}} if digest else {})}
    return out


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="ns-src-archive-1 source-store rotation (default OFF)")
    parser.add_argument("--root", type=Path, default=None)
    parser.add_argument("--report", action="store_true",
                        help="READ-ONLY counts + verify for every sport directory (no rotation, no recovery, no writes)")
    parser.add_argument("--digest", action="store_true",
                        help="with --report: an order-independent digest of every row (hot + archived), per table")
    parser.add_argument("--only", default=None, help="with --report: one sport directory, e.g. wnba")
    args = parser.parse_args(argv)
    if args.root is None:
        from ..config import DATA_DIR
        args.root = Path(DATA_DIR) / "new_sports"
    if args.report:
        dirs = sorted({p.parent for pat in ("*/history.db", "*/pregame.db", "*/*/pregame.db") for p in args.root.glob(pat)})
        rep = {d.relative_to(args.root).as_posix(): counts(d, digest=args.digest) for d in dirs
               if args.only is None or d.relative_to(args.root).as_posix() == args.only}
        print(json.dumps(rep, sort_keys=True, default=str))
        bad = any(v.get("verify_problems") for r in rep.values() for v in r.values())
        return 2 if bad else 0
    out = run(args.root)
    print(json.dumps(out, sort_keys=True, default=str))
    return exit_code(out)


if __name__ == "__main__":
    raise SystemExit(main())
