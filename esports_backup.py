"""esports_backup.py - free, verified backups of the LoL data center and the Dota forecast journals (esgaps-1211).

Before this, lol.db (~1.4 GB) and the Dota journals lived only on the Render /data disk. No paid storage and no plan change:
the grader takes a consistent snapshot on its own disk, serves it in bounded sha-checked chunks behind the admin token, and a
local puller (C:/Users/tikic/cs2_scout_ops/storage/backup_pull.py) writes verified copies to C: and D:, then releases the
snapshot. Nothing here touches a grade, a forecast, a settlement or the source files.

Endpoints (under /admin/storage/: server.py refuses a missing / wrong token with 403 before any work; POSTs take the
X-Admin-Token header only):
  POST /admin/storage/backup_snapshot  {"name": <target>}   starts ONE background snapshot (202); 429 while one runs, 404 for an
                                                            unknown / missing target, 507 when free disk would fall under FREE_MARGIN
  GET  /admin/storage/backup_status                         targets with sizes + the job (state, bytes, sha256, page size/count,
                                                            per-table row counts, quick_check, restarts, took_s, and the
                                                            sha256 of every CHUNK-byte piece)
  GET  /admin/storage/backup_range?id=&offset=&length=      raw bytes of the READY snapshot (<= RANGE_MAX, never gzipped) +
                                                            X-Sha256 / X-Offset / X-Length / X-File-Size; 409 wrong id / not ready
  POST /admin/storage/backup_release   {"id": <id>}         deletes the snapshot (it also expires SNAP_TTL_S after it was ready)

Targets are a fixed allowlist of names; no path is ever taken from a request:
  lol/lol.db, lol/line_usual.db                                     the LoL data center (same folder as server.LOL_CENTER)
  dota/lines.db, aliases.db, forecasts.db, forecasts_c2.db, fantasy.db   the Dota forecast journals (dota_capture.journal_dir())
  dota/dota_pp_lines.jsonl                                          the grader's own append-only PrizePicks Dota line history

start-1223 (ESPORTS_BACKUP_PACKED, default on; "0" = the plain copy described below): the snapshot is written straight into compressed
pieces, so the disk never holds a second full copy (lol.db is 1.4 GB, and that copy plus FREE_MARGIN would have stopped fitting in the
middle of January 2027). What the puller reads is unchanged: the same routes, the raw bytes, the sha256 of the raw file and of each raw
piece. The work runs in a small child process at the lowest priority (_pack): it pins one point in time with a read transaction, exactly
as below, and then reads the pages of that moment itself: from the write-ahead log for pages whose newest committed copy is still there,
else from the database file (_Pages says why neither can change meanwhile). One piece is in memory at a time. quick_check and the row
counts are read by SQLite in the same read transaction; then every piece is read back from disk, unpacked and compared with its sha256;
the puller checks the whole file again (integrity_check, row counts). The copy that was ready before stays, and stays readable, until
the new one has passed. It stops, and removes what it wrote, as soon as free disk would fall under FREE_MARGIN.

How a plain SQLite snapshot stays consistent without blocking anyone: a read-only connection opens ONE read transaction on the
source (all targets are WAL: writers keep committing, nothing waits on us) and SQLite's online backup API copies that same
point in time in STEP_PAGES steps (the held read transaction means a commit by the worker never restarts the copy), paced to
RATE_MB_S with a SNAP_MAX_S budget (over it: aborted, partial file removed). The copy is then checked on its own file
(quick_check, row counts) and hashed. No write lock is ever taken on a source. A held reader stops WAL checkpoints from
passing its mark for the copy's duration only (the WAL may grow for those seconds; nothing is lost). Memory: SQLite's page
caches (a few MB) plus one RANGE_MAX chunk per range call; ranges are single-flight. The jsonl journal is copied up to its
last complete line. Snapshot files live in DATA_DIR/backup_snap (not .cache), one at a time; leftovers from a restart are
removed on first use."""
import hashlib
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import threading
import time
import uuid
import zlib
from datetime import datetime, timezone
from pathlib import Path

VERSION = "eb-2"
MIB = 1024 * 1024
RANGE_MAX = 8 * MIB
CHUNK = RANGE_MAX                    # the piece size of the job's chunk sha list (a multiple of MIB)
STEP_PAGES = 1024                    # pages per backup step (4 MiB at the usual 4 KiB page)
RATE_MB_S = float(os.environ.get("ESPORTS_BACKUP_MB_S") or 60)     # copy pace (disk shared with member requests)
SNAP_MAX_S = 1800.0                  # one snapshot's whole budget (copy + checks + hash)
SNAP_TTL_S = 3 * 3600                # a ready snapshot is deleted this long after it was made
FREE_MARGIN = 2 * 1024 * MIB         # free disk that must remain AFTER the snapshot is written
SNAP_SUB = "backup_snap"
RATIOS = "packed_sizes.json"         # {target: stored bytes / raw bytes of its last packed snapshot} (storage_runway reads it)
LEAST_RATIO = 0.05                   # the first packed snapshot of a target starts when this much would fit; it stops at FREE_MARGIN
LEVEL = 3                            # zlib level: about 60 MB/s on one processor
LOL_FILES = ("lol.db", "line_usual.db")
DOTA_DBS = ("lines.db", "aliases.db", "forecasts.db", "forecasts_c2.db", "fantasy.db")
DOTA_JSONL = "dota_pp_lines.jsonl"

_LOCK = threading.Lock()
_RANGE_LOCK = threading.Lock()
_JOB = {}
_LAST = {}                           # the ready snapshot before the running one: kept until that one is verified
_STATE = {"swept": False}
STATS = {"snapshots": 0, "failed": 0, "ranges": 0, "busy": 0, "expired": 0, "released": 0}


class _Budget(Exception):
    pass


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def data_dir():
    from bo3 import DATA_DIR
    return Path(os.environ.get("CS2_DATA_DIR") or DATA_DIR)


def snap_dir():
    return data_dir() / SNAP_SUB


def _lol_db():
    from bo3 import DATA_DIR                             # server.LOL_CENTER = DATA_DIR/lol/center (lol.center.store.db_path rule;
    return Path(os.environ.get("LOL_CENTER_DB") or Path(DATA_DIR) / "lol" / "center" / "lol.db")   # no lol import here)


def targets():
    """{name: (path, kind)} - the whole allowlist."""
    import dota_capture
    import dota_pp_direct
    lol = _lol_db()
    out = {f"lol/{n}": (lol if n == "lol.db" else lol.parent / n, "sqlite") for n in LOL_FILES}
    jd = dota_capture.journal_dir()
    out.update({f"dota/{n}": (jd / n, "sqlite") for n in DOTA_DBS})
    out[f"dota/{DOTA_JSONL}"] = (Path(dota_pp_direct.LINES), "jsonl")
    return out


def target_path(name):
    t = targets().get(name) if isinstance(name, str) else None
    return t[0] if t else None


def _size(p):
    try:
        return p.stat().st_size
    except OSError:
        return 0


def _public(job):
    return {k: v for k, v in job.items() if k not in ("path", "finished_ts", "ends")} if job else None


def snapshot_path():
    with _LOCK:
        return Path(_JOB["path"]) if _JOB.get("path") else None


def _unlink(p):
    for q in (p, Path(str(p) + ".part")):
        try:
            q.unlink()
        except OSError:
            pass


def _sweep_leftovers():
    """Snapshot files a previous process left (a restart mid-pull): ours only (*.snap / *.snap.part in SNAP_SUB)."""
    if _STATE["swept"]:
        return
    _STATE["swept"] = True
    d = snap_dir()
    if d.is_dir():
        for p in list(d.glob("*.snap")) + list(d.glob("*.snap.part")):
            try:
                p.unlink()
            except OSError:
                pass


def reset():
    """Tests: forget the job and remove its file."""
    with _LOCK:
        for job in (_JOB, _LAST):
            if job.get("path"):
                _unlink(Path(job["path"]))
            job.clear()
        _STATE["swept"] = False


def expire(now=None):
    now = time.time() if now is None else now
    with _LOCK:
        if _JOB.get("state") == "ready" and now - (_JOB.get("finished_ts") or now) > SNAP_TTL_S:
            _unlink(Path(_JOB["path"]))
            _JOB["state"] = "expired"
            STATS["expired"] += 1
        if _LAST and now - _LAST["finished_ts"] > SNAP_TTL_S:
            _unlink(Path(_LAST["path"]))
            _LAST.clear()
            STATS["expired"] += 1


def status():
    expire()
    with _LOCK:
        _sweep_leftovers()
        job, last = _public(dict(_JOB)), dict(_LAST)
    tl = []
    for name, (p, kind) in sorted(targets().items()):
        tl.append({"name": name, "kind": kind, "exists": p.exists(), "bytes": _size(p),
                   "wal_bytes": _size(Path(str(p) + "-wal")) if kind == "sqlite" else 0})
    d = snap_dir()
    try:
        free = shutil.disk_usage(d if d.exists() else data_dir()).free
    except OSError:
        free = None
    return {"version": VERSION, "targets": tl, "job": job, "free_bytes": free, "free_margin_bytes": FREE_MARGIN,
            "range_max": RANGE_MAX, "rate_mb_s": RATE_MB_S, "ttl_s": SNAP_TTL_S, "stats": dict(STATS),
            "packed": packed_on(), "previous": {k: last.get(k) for k in ("id", "name", "bytes", "stored_bytes", "finished_at")} if last else None}


def start(body):
    name = body.get("name") if isinstance(body, dict) else None
    t = targets().get(name) if isinstance(name, str) else None
    if t is None:
        return 404, {"error": "unknown backup target"}
    src, kind = t
    if not src.is_file():
        return 404, {"error": f"{name} missing"}
    expire()
    with _LOCK:
        _sweep_leftovers()
        if _JOB.get("state") == "running":
            STATS["busy"] += 1
            return 429, {"error": "a snapshot is already running", "id": _JOB.get("id"), "name": _JOB.get("name")}
        packed = packed_on()
        if packed and _JOB.get("state") == "ready":      # stays until the new one is verified (_run)
            if _LAST:
                _unlink(Path(_LAST["path"]))
            _LAST.clear()
            _LAST.update(_JOB)
        elif _JOB.get("path"):                           # one snapshot on disk at a time
            _unlink(Path(_JOB["path"]))
        need = _size(src) + (_size(Path(str(src) + "-wal")) if kind == "sqlite" else 0)
        d = snap_dir()
        d.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(d).free
        room = int(need * (min(1.0, (ratio(name) or LEAST_RATIO / 1.1) * 1.1) if packed else 1.0))
        if _LAST and free - room < FREE_MARGIN:          # an unreleased older copy never costs tonight's backup
            _unlink(Path(_LAST["path"]))
            _LAST.clear()
            free = shutil.disk_usage(d).free
        if free - room < FREE_MARGIN:
            _JOB.clear()
            return 507, {"error": "not enough free disk for a snapshot", "free_bytes": free, "need_bytes": room,
                         "free_margin_bytes": FREE_MARGIN}
        jid = uuid.uuid4().hex[:16]
        path = d / f"{name.replace('/', '__')}.{jid}.snap"
        _JOB.clear()
        _JOB.update(id=jid, name=name, kind=kind, state="running", started_at=_now_iso(), path=str(path),
                    source_bytes=need, version=VERSION)
    try:
        threading.Thread(target=_run, args=(jid, src, kind, path), daemon=True, name="esports-backup").start()
    except Exception as e:
        with _LOCK:
            _JOB.update(state="failed", error=f"{type(e).__name__}: {str(e)[:160]}")
        return 503, {"error": "could not start the snapshot"}
    return 202, _public(dict(_JOB))


def packed_on():
    return os.environ.get("ESPORTS_BACKUP_PACKED", "1").strip().lower() not in ("0", "false", "off", "no")


def ratio(name):
    """Stored / raw size of this target's last packed snapshot, None before the first one."""
    try:
        r = json.loads((snap_dir() / RATIOS).read_text(encoding="utf-8")).get(name)
        return float(r) if r and 0 < float(r) <= 1.1 else None
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def _keep_ratio(name, r):
    p = snap_dir() / RATIOS
    try:
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        doc[name] = round(r, 4)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


class _Pages:
    """The database pages of one point in time, in file order. con: a connection inside a read transaction (BEGIN + one SELECT is done
    here). Opening and closing the files by hand drops this process's own SQLite locks on them, so this runs in the child process only,
    and close() comes after the connection is closed.

    A WAL database at a moment = the database file with the newest committed log frame of each page laid over it. The read transaction's
    moment is the log's frame count M in the shared index (-shm), read before and after the transaction begins: equal = nobody committed
    in between, else it begins again. Two cases, and in both nothing we read can change while the transaction is open:
      - every frame up to M is already in the database file (nBackfill >= M): SQLite lets no checkpoint write newer frames into the file
        while a reader of this moment is there, so the file alone is that moment (the log may start over; it is not read);
      - otherwise the reader holds a mark in the log: the log is not started over, frames up to M stay, and a checkpoint copies nothing
        newer than M, so a page without a frame up to M is untouched in the file."""

    def __init__(self, con, src):
        self.files, src = [], str(src)
        self.ps = con.execute("PRAGMA page_size").fetchone()[0]
        self.db = self._open(src)
        self.frames, self.wal = {}, None
        if con.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
            con.execute("BEGIN")
            con.execute("SELECT count(*) FROM sqlite_master").fetchone()       # the shared lock: no writer changes the file
            self.db.seek(28)
            self.n = struct.unpack(">I", self.db.read(4))[0] or os.fstat(self.db.fileno()).st_size // self.ps
            return
        con.execute("SELECT count(*) FROM sqlite_master").fetchone()           # the index exists from here on
        shm = self._open(src + "-shm")
        for _ in range(400):
            before = self._index(shm)
            con.execute("BEGIN")
            con.execute("SELECT count(*) FROM sqlite_master").fetchone()
            now = self._index(shm)
            if before and now and before[:48] == now[:48]:
                break
            con.execute("ROLLBACK")
            time.sleep(.01)
        else:
            raise OSError("no quiet moment between two commits")
        last, self.n = struct.unpack("=II", now[16:24])
        self.n = self.n or os.fstat(self.db.fileno()).st_size // self.ps       # a log that never held a frame names no size
        copied = struct.unpack("=I", now[96:100])[0]
        if copied < last:
            self.wal = self._open(src + "-wal")
            self.wal.seek(8)
            if struct.unpack(">I", self.wal.read(4))[0] != self.ps:
                raise OSError("the log has another page size")
            for i in range(last):
                at = 32 + i * (24 + self.ps)
                self.wal.seek(at)
                h = self.wal.read(24)
                if len(h) != 24 or h[8:16] != now[32:40]:
                    raise OSError("the log is not the one of this moment")
                self.frames[struct.unpack(">I", h[:4])[0]] = at + 24

    def _open(self, p):
        f = open(p, "rb", buffering=0)
        self.files.append(f)
        return f

    @staticmethod
    def _index(shm):
        """The first 120 bytes of the shared index (the bytes after them are its locks), None while a writer is changing it."""
        shm.seek(0)
        b = shm.read(120)
        return b if len(b) == 120 and b[:48] == b[48:96] and b[12] == 1 else None

    def _get(self, f, at, n):
        f.seek(at)
        out = bytearray()
        while len(out) < n:
            b = f.read(n - len(out))
            if not b:
                raise OSError("the database file is shorter than its page count")
            out += b
        return out

    def read(self, first, count):
        """Pages first .. first+count-1 (1-based) as one bytearray."""
        ps, out, p, end = self.ps, bytearray(), first, first + count
        lock_page = 0x40000000 // ps + 1                 # never holds data; SQLite's own backup leaves it empty too
        while p < end:
            if p in self.frames:
                out += self._get(self.wal, self.frames[p], ps)
                p += 1
            elif p == lock_page:
                out += bytes(ps)
                p += 1
            else:
                q = p + 1
                while q < end and q not in self.frames and q != lock_page:
                    q += 1
                out += self._get(self.db, (p - 1) * ps, (q - p) * ps)
                p = q
        return out

    def close(self):
        for f in self.files:
            f.close()


def _pack(kind, src, part, budget_s, rate, margin, piece=CHUNK):
    """In the child process. Writes the snapshot of src as zlib pieces of `piece` raw bytes into part. -> the job's fields."""
    deadline, t0 = time.monotonic() + budget_s, time.monotonic()
    whole, shas, ends, raw = hashlib.sha256(), [], [], 0

    def late():
        if time.monotonic() > deadline:
            raise _Budget("snapshot time budget exceeded")

    def put(out, data):
        nonlocal raw
        late()
        if shutil.disk_usage(os.path.dirname(part)).free - len(data) < margin:
            raise OSError("not enough free disk for a snapshot")
        whole.update(data)
        shas.append(hashlib.sha256(data).hexdigest())
        z = zlib.compress(data, LEVEL)
        out.write(z)
        ends.append((ends[-1] if ends else 0) + len(z))
        raw += len(data)
        ahead = raw / (rate * MIB) - (time.monotonic() - t0) if rate > 0 else 0
        if ahead > 0:
            time.sleep(min(ahead, max(0.0, deadline - time.monotonic())))

    late()
    info, con, pages = {"restarts": 0}, None, None
    try:
        with open(part, "wb") as out:
            if kind == "sqlite":
                con = sqlite3.connect(_ro_uri(src), uri=True, timeout=10, isolation_level=None)
                pages = _Pages(con, src)
                step = piece // pages.ps
                for first in range(1, pages.n + 1, step):
                    put(out, pages.read(first, min(step, pages.n + 1 - first)))
                info.update(page_size=pages.ps, page_count=pages.n, wal_pages=len(pages.frames))
                con.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
                try:
                    info["quick_check"] = con.execute("PRAGMA quick_check").fetchone()[0]
                    names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                                                       "ORDER BY name")]
                    info["tables"] = {t: con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in names}
                except sqlite3.OperationalError:
                    late()
                    raise
            else:
                lines = 0
                with open(src, "rb") as f:
                    end = _last_line_end(f)
                    f.seek(0)
                    while raw < end:
                        b = f.read(min(piece, end - raw))
                        if not b:
                            raise OSError("file shrank while it was copied")
                        lines += b.count(b"\n")
                        put(out, b)
                info["tables"] = {"lines": lines}
            out.flush()
            os.fsync(out.fileno())
    finally:
        if con is not None:
            con.close()                                  # ends the read transaction; the files by hand only after it
        if pages is not None:
            pages.close()
    again, at = hashlib.sha256(), 0
    with open(part, "rb") as f:                          # what is on disk gives the same bytes back
        for want, end in zip(shas, ends):
            late()
            data = zlib.decompress(f.read(end - at))
            if hashlib.sha256(data).hexdigest() != want:
                raise OSError("a piece did not read back as it was written")
            again.update(data)
            at = end
        if f.read(1) or again.digest() != whole.digest():
            raise OSError("the snapshot did not read back as it was written")
    return {**info, "sha256": whole.hexdigest(), "bytes": raw, "stored_bytes": at, "chunk_bytes": piece, "chunks": shas, "ends": ends}


def _snap_packed(src, kind, part, deadline):
    """Run _pack in a child process: its memory leaves with it, and its open files never touch this process's SQLite locks."""
    left = max(0.0, deadline - time.monotonic())
    p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--pack", kind, str(src), str(part), str(left), str(RATE_MB_S), str(FREE_MARGIN)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        out, _ = p.communicate(timeout=left + 60)
    except subprocess.TimeoutExpired:
        raise _Budget("snapshot time budget exceeded") from None
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    try:
        doc = json.loads(out)
    except ValueError:
        raise OSError(f"the snapshot process ended with {p.returncode}") from None
    if "error" in doc:
        raise (_Budget if doc.get("budget") else OSError)(doc["error"])
    return doc


def _unpacked(job, off, length):
    """Raw bytes [off, off+length) of a packed snapshot: only the pieces they lie in are read, one at a time."""
    out, piece, ends = bytearray(), job["chunk_bytes"], job["ends"]
    with open(job["path"], "rb") as f:
        while length > 0:
            i, skip = divmod(off, piece)
            start_ = ends[i - 1] if i else 0
            f.seek(start_)
            data = zlib.decompress(f.read(ends[i] - start_))
            if hashlib.sha256(data).hexdigest() != job["chunks"][i]:
                raise OSError("piece changed on disk")
            data = data if skip == 0 and length >= len(data) else data[skip:skip + length]
            if not data:
                raise OSError("snapshot is shorter than it should be")
            off += len(data)
            length -= len(data)
            if not out and length == 0:
                return data
            out += data
    return bytes(out)


def _pace(t0, done):
    """Sleep so the copy stays at or under RATE_MB_S (the disk is shared with member requests)."""
    if RATE_MB_S > 0:
        ahead = done / (RATE_MB_S * MIB) - (time.monotonic() - t0)
        if ahead > 0:
            time.sleep(min(ahead, 1.0))


def _ro_uri(p, immutable=False):
    return Path(p).resolve().as_uri() + ("?mode=ro&immutable=1" if immutable else "?mode=ro")


def _snap_sqlite(src, part, deadline):
    info = {"restarts": 0}
    src_con = sqlite3.connect(_ro_uri(src), uri=True, timeout=10, isolation_level=None, check_same_thread=False)
    try:
        ps = src_con.execute("PRAGMA page_size").fetchone()[0]
        src_con.execute("BEGIN")
        src_con.execute("SELECT count(*) FROM sqlite_master").fetchone()   # pins ONE point in time for the whole copy
        dst = sqlite3.connect(str(part), check_same_thread=False)
        last, t0 = [None], time.monotonic()

        def progress(status, remaining, total):
            if last[0] is not None and remaining > last[0]:
                info["restarts"] += 1
            last[0] = remaining
            info["page_count"] = total
            if time.monotonic() > deadline:
                raise _Budget("snapshot time budget exceeded")
            _pace(t0, (total - remaining) * ps)
        try:
            src_con.backup(dst, pages=STEP_PAGES, progress=progress)
        finally:
            dst.close()
    finally:
        try:
            src_con.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        src_con.close()
    info["page_size"] = ps
    con = sqlite3.connect(_ro_uri(part, immutable=True), uri=True, check_same_thread=False)
    try:
        con.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
        try:
            info["quick_check"] = con.execute("PRAGMA quick_check").fetchone()[0]
            names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                                               "ORDER BY name")]
            info["tables"] = {t: con.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in names}
        except sqlite3.OperationalError as e:
            if time.monotonic() > deadline:
                raise _Budget("snapshot time budget exceeded") from e
            raise
        info["page_count"] = con.execute("PRAGMA page_count").fetchone()[0]
    finally:
        con.close()
    return info


def _last_line_end(f):
    pos = os.fstat(f.fileno()).st_size
    while pos > 0:                                       # the last newline (looked for from the end, 64 KiB at a time)
        n = min(64 * 1024, pos)
        f.seek(pos - n)
        i = f.read(n).rfind(b"\n")
        if i >= 0:
            return pos - n + i + 1
        pos -= n
    return 0


def _snap_jsonl(src, part, deadline):
    """Bytes [0, the end of the last complete line) - the file is append-only, so that prefix cannot change under us."""
    t0 = time.monotonic()
    with open(src, "rb") as f:
        end = _last_line_end(f)
        f.seek(0)
        lines, done = 0, 0
        with open(part, "wb") as out:
            while done < end:
                if time.monotonic() > deadline:
                    raise _Budget("snapshot time budget exceeded")
                b = f.read(min(MIB, end - done))
                if not b:
                    raise OSError("file shrank while it was copied")
                out.write(b)
                lines += b.count(b"\n")
                done += len(b)
                _pace(t0, done)
            out.flush()
            os.fsync(out.fileno())
    return {"tables": {"lines": lines}}


def _sha_file(p, deadline):
    """(sha256, bytes, [sha256 of each CHUNK-byte piece]) - the piece list lets the puller reuse unchanged pieces of its previous
    verified copy instead of downloading them again (less transfer; every reused piece is still checked against this list)."""
    h, n, t0, pieces, ph = hashlib.sha256(), 0, time.monotonic(), [], hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            if time.monotonic() > deadline:
                raise _Budget("snapshot time budget exceeded")
            b = f.read(MIB)
            if not b:
                break
            h.update(b)
            ph.update(b)
            n += len(b)
            if n % CHUNK == 0:
                pieces.append(ph.hexdigest())
                ph = hashlib.sha256()
            _pace(t0, n)
    if n % CHUNK:
        pieces.append(ph.hexdigest())
    return h.hexdigest(), n, pieces


def _run(jid, src, kind, path):
    t0 = time.time()
    deadline = time.monotonic() + SNAP_MAX_S
    part = Path(str(path) + ".part")
    try:
        _unlink(path)
        if packed_on():
            info = _snap_packed(src, kind, part, deadline)
            os.replace(part, path)
            sha, n, pieces = info["sha256"], info["bytes"], info["chunks"]
        else:
            info = (_snap_sqlite if kind == "sqlite" else _snap_jsonl)(src, part, deadline)
            os.replace(part, path)
            sha, n, pieces = _sha_file(path, deadline)
        with _LOCK:
            if _JOB.get("id") != jid:                    # released / replaced meanwhile
                _unlink(path)
                return
            _JOB.update(info, state="ready", sha256=sha, bytes=n, chunk_bytes=CHUNK, chunks=pieces, finished_at=_now_iso(), finished_ts=time.time(),
                        took_s=round(time.time() - t0, 2))
            STATS["snapshots"] += 1
            if _LAST:                                    # the new one is verified: the one before it goes
                _unlink(Path(_LAST["path"]))
                _LAST.clear()
            if info.get("stored_bytes") and n:
                _keep_ratio(_JOB["name"], info["stored_bytes"] / n)
        try:
            tm = threading.Timer(SNAP_TTL_S + 5, expire)
            tm.daemon = True
            tm.start()
        except Exception:
            pass
    except Exception as e:
        _unlink(path)
        with _LOCK:
            STATS["failed"] += 1
            if _JOB.get("id") == jid:
                _JOB.update(state="failed", error=f"{type(e).__name__}: {str(e)[:200]}", finished_at=_now_iso(),
                            took_s=round(time.time() - t0, 2))


def _int(q, k):
    v = q.get(k)
    v = v[0] if isinstance(v, list) else v
    return int(v)


def read_range(q):
    q = q or {}
    jid = q.get("id")
    jid = jid[0] if isinstance(jid, list) else jid
    try:
        off, length = _int(q, "offset"), _int(q, "length")
    except (TypeError, ValueError):
        return 400, {"error": "offset and length must be integers"}
    if off < 0 or length < 1:
        return 400, {"error": "offset >= 0 and length >= 1"}
    expire()
    with _LOCK:
        _sweep_leftovers()
        job = dict(_LAST if _LAST and _LAST.get("id") == jid else _JOB)
    if not job or job.get("id") != jid or job.get("state") != "ready":
        return 409, {"error": "no ready snapshot with this id", "state": job.get("state") if job else None}
    total = job["bytes"]
    if off >= total and not (off == 0 and total == 0):
        return 416, {"error": "offset past the end", "bytes": total}
    length = min(length, RANGE_MAX, total - off)
    if not _RANGE_LOCK.acquire(blocking=False):
        STATS["busy"] += 1
        return 429, {"error": "another range read is running"}
    try:
        if job.get("ends") is not None:
            data = _unpacked(job, off, length) if length else b""
        else:
            with open(job["path"], "rb") as f:
                f.seek(off)
                data = f.read(length)
    except (OSError, zlib.error) as e:
        return 409, {"error": f"snapshot unreadable ({type(e).__name__})"}
    finally:
        _RANGE_LOCK.release()
    STATS["ranges"] += 1
    return 200, data, {"X-Sha256": hashlib.sha256(data).hexdigest(), "X-Offset": str(off), "X-Length": str(len(data)),
                       "X-File-Size": str(total), "X-Snapshot": jid, "Content-Encoding": "identity"}


def release(body):
    jid = body.get("id") if isinstance(body, dict) else None
    with _LOCK:
        _sweep_leftovers()
        if _LAST and _LAST.get("id") == jid:
            _unlink(Path(_LAST["path"]))
            _LAST.clear()
            STATS["released"] += 1
            return 200, _public(dict(_JOB))
        if not _JOB or _JOB.get("id") != jid:
            return 409, {"error": "no snapshot with this id"}
        if _JOB.get("state") == "running":
            return 409, {"error": "the snapshot is still running"}
        _unlink(Path(_JOB["path"]))
        if _JOB.get("state") == "ready":
            _JOB["state"] = "released"
            STATS["released"] += 1
        return 200, _public(dict(_JOB))


# ---------------------------------------------------------------- HTTP glue (server.py calls these after the admin check)

POST_ROUTES = ("/admin/storage/backup_snapshot", "/admin/storage/backup_release")


def handle_get(h, path, q):
    if path == "/admin/storage/backup_status":
        return h.send(200, status())
    if path == "/admin/storage/backup_range":
        code, body, hdr = (read_range(q) + ({},))[:3]
        if isinstance(body, bytes):
            return h.send(code, body, "application/octet-stream", hdr)
        return h.send(code, body, "application/json", hdr)
    return h.send(404, {"error": "unknown backup route"})


def handle_post(h, path, body):
    if path == "/admin/storage/backup_snapshot":
        return h.send(*start(body))
    if path == "/admin/storage/backup_release":
        return h.send(*release(body))
    return h.send(404, {"error": "unknown backup route"})


def unpack_to(path):
    """Write the ready snapshot's raw bytes to a file (tests, a restore on the server)."""
    with _LOCK:
        job = dict(_JOB)
    with open(path, "wb") as f:
        for off in range(0, job["bytes"], CHUNK):
            n = min(CHUNK, job["bytes"] - off)
            if job.get("ends") is not None:
                f.write(_unpacked(job, off, n))
            else:
                with open(job["path"], "rb") as s:
                    s.seek(off)
                    f.write(s.read(n))


def _peak_mb():
    """The most memory this process ever held (Linux), None elsewhere."""
    try:
        with open("/proc/self/status", encoding="ascii") as f:
            return next(round(int(ln.split()[1]) / 1024, 1) for ln in f if ln.startswith("VmHWM:"))
    except (OSError, StopIteration, ValueError):
        return None


def _child(argv):
    kind, src, part, left, rate, margin = argv
    try:
        os.nice(19)
    except (AttributeError, OSError):
        pass
    try:
        doc = _pack(kind, src, part, float(left), float(rate), int(margin))
        doc["peak_mb"] = _peak_mb()
    except Exception as e:                               # noqa: BLE001 - told to the parent, which removes the file
        doc = {"error": f"{type(e).__name__}: {str(e)[:200]}" if not isinstance(e, _Budget) else str(e), "budget": isinstance(e, _Budget)}
    sys.stdout.write(json.dumps(doc))


if __name__ == "__main__" and sys.argv[1:2] == ["--pack"]:
    _child(sys.argv[2:])
