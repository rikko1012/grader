#!/usr/bin/env python3
"""
cold_archive.py - zero-loss trim of role_snapshots.jsonl (storage-1128b, 2026-11-29). Nothing here touches a grade, a
projection, a stake, picks.db, a saved forecast or a settlement.

Why: /data is at 94.8 % with ~0.8 day to the 400 MB floor and no paid resize. role_snapshots.jsonl (132 MB, one ~2.6 MB
line per UTC day since 2026-10-09, +2.7 MB/day) is COLLECTION ONLY (roles.py: "never read by grading"). Its readers:
  roles._last_snapshot()   the LAST line only (restart fallback for slip-builder roles until HLTV answers)
  roles._snapshot()        the LAST line only (once-a-day dedupe), then appends one line for a new UTC day
  /admin/role_snapshots    every day (admin research for factor tests, FACTOR_AUDIT.md) - archived days are listed
                           there from this manifest with the two off-box copies
So every line but the last few is cold. roles.py is a hash-frozen model file (tests/test_workspace_api.py) and is NOT
changed: the trim works around its unlocked writer (below).

Procedure (the storage-1123 discipline, applied to this file):
  1. download: E1 file_digest (name=role_snapshots.jsonl, keep_tail=K) + E2 file_range chunks (sha256 per chunk, inode
     pinned) into TWO local folders (C: exports + D:), re-hashed from disk (download_verify.py roles), restore dry run.
  2. trim:  POST /admin/storage/role_trim {archived_bytes, sha256, lines, inode, dry_run} - dry run unless dry_run is
     exactly false. Refuses (409) on any hash / line count / inode / size / boundary mismatch.
  3. restore: restore_comparison.py from either folder (+ --live-tail) rebuilds the exact full file.

The cut (one function, _cut):
  - the prefix [0,N) is re-hashed from an open handle and must equal the downloaded sha256 + line count, end at a newline,
    and leave at least MIN_KEEP_LINES complete lines live (the last line - what roles reads - is never cut);
  - WRITER QUIET: roles._snapshot appends only when the file's last line is not today's (UTC) and it holds no lock, so
    the cut runs only when the last line's "day" is today, its "at" is >= QUIET_S old, and the next UTC midnight is
    >= MIDNIGHT_GUARD_S away - the writer then has nothing to append until tomorrow;
  - free disk >= tail + TRIM_FREE_MARGIN; the tail is copied to <file>.trim.tmp from the same handle, fsynced, re-read
    and checked; the manifest line is appended + fsynced; the old file's size is checked unchanged; os.replace; dir
    fsync; BACKSTOP: the old handle (still open) is re-checked after the swap - bytes a writer appended to the old inode
    meanwhile are appended to the new file and recorded ("late" line). Nothing is ever lost.
  - crash before os.replace: original file intact, the stale .tmp is removed by the next call; a manifest entry whose
    new_inode is not the live file's and whose prefix is still in the live file is voided by reconcile() (restore skips
    void entries); a live file that matches neither is refused (manual check), never guessed.
  - idempotent: a trim body whose sha256 equals an applied entry's answers 200 already_applied, nothing changes.
Bounded: one call at a time (storage_ops _MAINT_LOCK + _IO_LOCK, a second gets 429), reads 1 MiB at a time.
"""
import hashlib
import json
import os
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import storage_ops as so

VERSION = "cold-1"
NAME = "role_snapshots.jsonl"
ARCHIVE_SUB = "role_archive"
MANIFEST_NAME = "manifest.jsonl"
QUIET_S = 300                       # the last line must be at least this old
MIDNIGHT_GUARD_S = 900              # and the next UTC midnight at least this far away
MIN_KEEP_LINES = 2                  # complete lines that always stay live (roles reads the last one)
TRIM_FREE_MARGIN = 64 * so.MIB
COPIES = "two local copies verified before the trim: C:/Users/tikic/cs2_scout/exports/ + D:/scout_storage_archive/"
STATS = {"trims": 0, "refused": 0, "voided": 0, "late_bytes": 0, "already_applied": 0}


def live_path():
    import roles
    return Path(roles.SNAP)


def archive_dir():
    return live_path().parent / ARCHIVE_SUB


def manifest_path():
    return archive_dir() / MANIFEST_NAME


def _clock():
    return datetime.now(timezone.utc)


def read_manifest():
    out, bad = [], []
    try:
        with open(manifest_path(), "rb") as f:
            for i, ln in enumerate(f):
                if not ln.strip():
                    continue
                try:
                    e = json.loads(ln)
                    assert isinstance(e, dict) and isinstance(e.get("seq"), int)
                    out.append(e)
                except Exception:
                    bad.append({"line": i + 1, "bytes": len(ln)})
    except FileNotFoundError:
        pass
    return out, bad


def applied_entries(entries=None):
    entries = read_manifest()[0] if entries is None else entries
    void = {e.get("voids") for e in entries if e.get("kind") == "void"}
    return [e for e in entries if e.get("kind") == "manual_trim" and e["seq"] not in void]


def _append_manifest(entry):
    archive_dir().mkdir(parents=True, exist_ok=True)
    with open(manifest_path(), "ab") as f:
        f.write((json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    so._fsync_dir(archive_dir())


def _sha_range(f, off, n):
    h = hashlib.sha256()
    f.seek(off)
    left = n
    while left:
        b = f.read(min(so.CHUNK, left))
        if not b:
            return None
        h.update(b)
        left -= len(b)
    return h.hexdigest()


def _tmp():
    p = live_path()
    return p.with_name(p.name + ".trim.tmp")


def _remove_stale_tmp():
    t = _tmp()
    if t.exists():
        t.unlink()
        return 1
    return 0


def _step(name):
    """Crash-test hook (tests raise here). No-op in production."""
    return None


def reconcile():
    """Applied entries after voiding a cut whose swap never happened. Raises Refused for a live file that matches neither."""
    entries, bad = read_manifest()
    if bad:
        raise so.Refused(409, "manifest has unreadable lines - manual check", unreadable=bad)
    app = applied_entries(entries)
    if not app:
        return app
    last = app[-1]
    p = live_path()
    try:
        f = open(p, "rb")
    except FileNotFoundError:
        raise so.Refused(409, "live file missing after a cut - manual check")
    with f:
        st = os.fstat(f.fileno())
        tb = int(last.get("tail_bytes") or 0)
        if st.st_ino == last.get("new_inode") and tb and last.get("tail_sha256") and st.st_size >= tb \
                and _sha_range(f, 0, tb) == last["tail_sha256"]:
            return app                                            # the cut took effect
        n = int(last["archived_bytes"])
        if st.st_size >= n and _sha_range(f, 0, n) == last["sha256"]:
            # crash between the manifest line and os.replace: the archived bytes are still in the live file
            _append_manifest({"seq": max(e["seq"] for e in entries) + 1, "kind": "void", "voids": last["seq"],
                              "at": so._now_iso(), "reason": "swap did not happen (bytes still live)", "version": VERSION})
            STATS["voided"] += 1
            return applied_entries()
    raise so.Refused(409, "live file matches neither the last cut nor its archived prefix - manual check")


LINE_MAX = 16 * so.MIB              # one snapshot line is ~2.6 MB; never read more than this for one line


def _parse_line(f, off, size):
    """(bytes, dict | None) of the line starting at off: read 1 MiB at a time up to its newline (bounded memory)."""
    f.seek(off)
    buf, pos = bytearray(), off
    while pos < size and len(buf) < LINE_MAX:
        b = f.read(min(so.CHUNK, size - pos, LINE_MAX - len(buf)))
        if not b:
            break
        i = b.find(b"\n")
        if i >= 0:
            buf += b[:i + 1]
            break
        buf += b
        pos += len(b)
    ln = bytes(buf)
    try:
        rec = json.loads(ln)
    except Exception:
        rec = None
    return ln, rec if isinstance(rec, dict) else None


def _line_starts_back(f, end, k):
    """Offsets of the last k line starts before `end` (end just after a newline), newest first."""
    out, e = [], end
    while len(out) < k and e > 0:
        s = so._last_line_start(f, e)
        out.append(s)
        e = s
    return out


def writer_quiet(f, size, now=None):
    """(ok, detail): the unlocked roles writer has nothing to append until the next UTC day."""
    now = now or _clock()
    s = _line_starts_back(f, size, 1)
    if not s:
        return False, {"why": "empty file"}
    _ln, rec = _parse_line(f, s[0], size)
    if rec is None:
        return False, {"why": "last line does not parse"}
    day, at = rec.get("day"), rec.get("at")
    try:
        at_t = datetime.strptime(str(at), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return False, {"why": "last line has no readable 'at'", "day": day}
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    detail = {"last_day": day, "last_at": at, "today": now.date().isoformat(),
              "age_s": round((now - at_t).total_seconds()), "to_midnight_s": round((midnight - now).total_seconds())}
    if day != now.date().isoformat():
        return False, dict(detail, why="today's snapshot is not written yet (the writer may append now)")
    if (now - at_t).total_seconds() < QUIET_S:
        return False, dict(detail, why="the last line is too recent")
    if (midnight - now).total_seconds() < MIDNIGHT_GUARD_S:
        return False, dict(detail, why="too close to UTC midnight (the writer appends for the new day)")
    return True, detail


def _day_of(f, off, size):
    _ln, rec = _parse_line(f, off, size)
    return (rec or {}).get("day")


def trim(body, now=None):
    """(status, dict). Dry run unless body["dry_run"] is exactly False."""
    if not isinstance(body, dict):
        return 400, {"error": "JSON object body required"}
    try:
        n, lines, ino = (int(body[k]) for k in ("archived_bytes", "lines", "inode"))
        sha = str(body["sha256"]).lower()
        assert n > 0 and lines > 0 and len(sha) == 64 and all(c in "0123456789abcdef" for c in sha)
    except Exception:
        return 400, {"error": "archived_bytes (>0), sha256 (hex), lines (>0) and inode are required"}
    dry_run = body.get("dry_run") is not False
    if not so._MAINT_LOCK.acquire(blocking=False):
        return so._busy()
    try:
        if not so._IO_LOCK.acquire(blocking=False):
            return so._busy()
        try:
            return _trim_locked(n, lines, ino, sha, dry_run, now)
        except so.Refused as r:
            STATS["refused"] += 1
            return r.code, r.body
        except OSError as e:          # e.g. the swap failed (Windows: file open elsewhere): nothing swapped, temp removed;
            STATS["refused"] += 1     # a written manifest line is voided by the next reconcile - retry
            return 409, {"error": f"cut failed, nothing changed - retry ({type(e).__name__}: {str(e)[:160]})"}
        finally:
            so._IO_LOCK.release()
    finally:
        so._MAINT_LOCK.release()


def _trim_locked(n, lines, ino, sha, dry_run, now):
    _remove_stale_tmp()
    applied = reconcile()
    if any(e["sha256"] == sha for e in applied):
        STATS["already_applied"] += 1
        return 200, {"already_applied": True, "dry_run": dry_run, "version": VERSION}
    p = live_path()
    f = open(p, "rb")
    try:
        st = os.fstat(f.fileno())
        size = st.st_size
        if st.st_ino != ino:
            raise so.Refused(409, "inode mismatch", inode=st.st_ino)
        if size < n:
            raise so.Refused(409, "file shorter than the archived range", size=size)
        got, got_lines, last = so.hash_prefix(f, n)
        if got != sha or got_lines != lines:
            raise so.Refused(409, "sha256 / line count mismatch: nothing changed", sha256=got, lines=got_lines)
        if last != b"\n":
            raise so.Refused(409, "the archived range does not end at a line break")
        keep = _line_starts_back(f, size, MIN_KEEP_LINES)
        if len(keep) < MIN_KEEP_LINES or n > keep[-1]:
            raise so.Refused(409, f"the cut must leave at least {MIN_KEEP_LINES} complete lines live")
        ok, quiet = writer_quiet(f, size, now)
        if not ok:
            raise so.Refused(409, "writer not quiet: " + quiet["why"], **{k: v for k, v in quiet.items() if k != "why"})
        tail = size - n
        free = shutil.disk_usage(p.parent).free
        if free < tail + TRIM_FREE_MARGIN:
            raise so.Refused(409, "not enough free disk for the tail copy", free_bytes=free, need=tail + TRIM_FREE_MARGIN)
        info = {"size_now": size, "archived_bytes": n, "tail_bytes": tail, "free_bytes": free, "would_free_bytes": n,
                "first_day": _day_of(f, 0, n), "last_day": _day_of(f, so._last_line_start(f, n), n),
                "writer": quiet, "version": VERSION}
        if dry_run:
            return 200, dict(info, dry_run=True)
        entry = {"seq": max([e["seq"] for e in read_manifest()[0]] or [0]) + 1, "kind": "manual_trim", "name": NAME,
                 "sha256": sha, "lines": lines, "history_offset": sum(int(e["archived_bytes"]) for e in applied),
                 "first_day": info["first_day"], "last_day": info["last_day"], "copies": COPIES}
        res = _cut(f, n, size, entry)
        STATS["trims"] += 1
        return 200, dict(info, dry_run=False, **res)
    finally:
        if not f.closed:
            f.close()


def _cut(f, n, size, entry):
    """Copy [n,size) to the temp file, check it, write the manifest line, swap, then the backstop. f stays open (old inode)."""
    p, tmp = live_path(), _tmp()
    tail = size - n
    h = hashlib.sha256()
    try:
        with open(tmp, "wb") as out:
            f.seek(n)
            left = tail
            while left:
                b = f.read(min(so.CHUNK, left))
                if not b:
                    raise so.Refused(409, "tail read short")
                out.write(b)
                h.update(b)
                left -= len(b)
            out.flush()
            os.fsync(out.fileno())
        with open(tmp, "rb") as chk:
            if os.path.getsize(tmp) != tail or _sha_range(chk, 0, tail) != h.hexdigest():
                raise so.Refused(500, "tail copy did not read back")
        entry = dict(entry, archived_bytes=n, old_inode=os.fstat(f.fileno()).st_ino, new_inode=os.stat(tmp).st_ino,
                     live_size_at_cut=size, tail_bytes=tail, tail_sha256=h.hexdigest(), cut_at=so._now_iso(),
                     version=VERSION)
        _step("before_manifest")
        _append_manifest(entry)
        _step("before_replace")
        if os.fstat(f.fileno()).st_size != size or os.stat(p).st_ino != entry["old_inode"]:
            raise so.Refused(409, "the file changed during the cut: nothing swapped")   # reconcile voids the entry
        if os.name != "posix":
            f.close()                     # Windows cannot replace a file that is open; the backstop is posix-only (production)
        os.replace(tmp, p)
        so._fsync_dir(p.parent)
    except BaseException:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise
    _step("after_replace")
    late = _backstop(f, size, entry)
    return {"entry": entry, "late_bytes": late}


def _backstop(f, size, entry):
    """Bytes a writer appended to the OLD inode after the size check (it had opened the path before the swap) are moved
    to the end of the new file and recorded. Returns their count."""
    if f.closed:
        return 0
    time.sleep(0.05)
    grown = os.fstat(f.fileno()).st_size
    if grown <= size:
        return 0
    f.seek(size)
    extra = f.read(grown - size)
    with open(live_path(), "ab") as out:
        out.write(extra)
        out.flush()
        os.fsync(out.fileno())
    _append_manifest({"seq": max(e["seq"] for e in read_manifest()[0]) + 1, "kind": "late", "for": entry["seq"],
                      "bytes": len(extra), "sha256": hashlib.sha256(extra).hexdigest(), "at": so._now_iso(),
                      "version": VERSION})
    STATS["late_bytes"] += len(extra)
    return len(extra)


def status():
    entries, bad = read_manifest()
    p = live_path()
    try:
        st = os.stat(p)
        live = {"bytes": st.st_size, "inode": st.st_ino}
    except FileNotFoundError:
        live = None
    app = applied_entries(entries)
    return {"version": VERSION, "name": NAME, "live": live, "stats": dict(STATS),
            "manifest": {"entries": len(entries), "applied": len(app), "unreadable": bad,
                         "archived_bytes_total": sum(int(e["archived_bytes"]) for e in app)},
            "archived": archived_days(entries)}


def archived_days(entries=None):
    """[{seq, first_day, last_day, lines, sha256, bytes, copies}] of applied cuts (for /admin/role_snapshots)."""
    return [{k: e.get(k) for k in ("seq", "first_day", "last_day", "lines", "sha256", "archived_bytes", "cut_at", "copies")}
            for e in applied_entries(entries)]
