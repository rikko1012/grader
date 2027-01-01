"""Keep whole, verified source pages between large NHL member passes.

A fresh receipt for a different skater, or an update to coverage, changes the
SQLite file even if none of this player's results changed. Under heavy I/O a
pass was rebuilding the front of the same slate and never reaching the tail.

Only the ordinary board uses this reader. It never handles an offer or a model
result. It runs after identity checks, on the original pinned snapshots.
The append-only observation indexes and completion clocks are the same ones
used by nhl_pp_keep. A changed mark, import still in progress, correction,
replacement DB, interrupted snapshot or bad cache takes the normal path.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import time
import zlib

from . import nhl_pp_keep, nhl_sources, nhl_window, store
from .nhl_pp_facts import BAD, _publish

NAME = ".nhl-board-pages-v1.bin"
MARKS_NAME = ".nhl-board-pages-marks-v1.bin"
MARKS_LIMIT = 64 * 1024
RESTART_SWITCH = "SPORTS_NHL_RESTART_0101"
MAX_NEW_ROWS = 20_000
UNSTAMPED = "9999-12-31T23:59:59+00:00"
VERSION = "regular-2:" + nhl_pp_keep.VERSION
LIMIT = nhl_sources.FILE_LIMIT
MAX_PLAYERS = 512
MAX_RAW = nhl_sources.MAX_PLAYER_BYTES
LIFE = nhl_sources.MAX_SECONDS
CHECK_SECONDS = 1.25
PLAN_SECONDS = .15  # per file, inside the existing check and prime clocks
PLAN_DELTA_SECONDS = .50
MARK_GROUP = 32
ERRORS = BAD + (zlib.error,)


def restart_on():
    """G8b (SPORTS_NHL_RESTART_0101, default on; "0" = exact prior behavior): verify saved NHL board
    pages across coverage/partial-write restarts via O(log N) append-only rowid watermarks instead of
    walking every player's index on cold OS pages, and finish already-computed in-memory position
    comparisons when the read loop hits form_deadline."""
    return os.getenv(RESTART_SWITCH, "1").strip().lower() not in ("0", "false", "off", "no")


class Pages:
    """At most one compressed file per active history DB, no second reader."""

    padded = False
    full_prime = False

    def __init__(self, history, path, at, view, origin):
        self.history, self.path, self.at = history, path, at
        self.cutoff = store._instant(at)
        self.now = time_from(self.cutoff)
        self.pin = view[0]
        self.source = nhl_pp_keep.Source(view, self.cutoff)
        # _stamp begins with resolved path, device and inode. Metadata updates
        # are allowed, replacement files are not. Segmented DBs never pin.
        # Import-clock corrections adjust previously readable revisions in
        # place. They always append to this audit log in the same transaction.
        con = self.source.con
        corrected = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND "
                                "name='import_availability_corrections'").fetchone()
        version = con.execute("SELECT MAX(rowid) FROM import_availability_corrections").fetchone()[0] if corrected else None
        self.origin = [*origin, version]
        self.imports = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND "
                                   "name='import_availability'").fetchone()
        self.file = path.with_name(NAME)
        self.slots = {}
        self.used = 0
        self.dirty = False
        self.hit = self.exact = self.changed = self.saved = 0
        self.ready = set()
        self.validated = set()  # actual reads, never populated by a planning hint
        self.direct = {}  # successful primary reads only, never persisted as pages
        self.batched = self.read_marks = self.delta_marks = self.mark_timeouts = 0
        self.shared = {}
        self.room = self.capacity = 0
        self._marks_file = path.with_name(MARKS_NAME)
        self._snap_mark = None
        self._marks = {}
        if restart_on() and self.source.stamp and self.source.alive():
            self._snap_mark = self._capture_snap_mark(con)
            self._marks = self._load_marks()
        try:
            self._load()
        except ERRORS:
            self.slots.clear()
            self.used = 0
        self.pending = set(self.slots)

    def _capture_snap_mark(self, con):
        """Capture O(log N) append-only watermarks on the already-pinned connection."""
        try:
            hi = con.execute("SELECT rowid, observed FROM observations ORDER BY rowid DESC LIMIT 1").fetchone()
            if hi is None:
                obs_min, obs_max = 0, 0
            else:
                if store._instant(hi[1]) > self.cutoff:
                    return None
                obs_max = int(hi[0])
                lo = con.execute("SELECT rowid FROM observations ORDER BY rowid ASC LIMIT 1").fetchone()
                obs_min = int(lo[0]) if lo else 0
            if self.imports:
                irow = con.execute(
                    "SELECT rowid, imported_at FROM import_availability ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
                if irow:
                    imp_max = int(irow[0])
                    unstamped = (irow[1] is None or irow[1] == UNSTAMPED
                                 or store._instant(irow[1]) > self.cutoff)
                else:
                    imp_max, unstamped = 0, False
                if not unstamped:
                    has_idx = con.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='index' AND name='import_availability_unstamped'"
                    ).fetchone()
                    if has_idx:
                        unstamped = con.execute(
                            f"SELECT 1 FROM import_availability INDEXED BY import_availability_unstamped "
                            f"WHERE imported_at='{UNSTAMPED}' LIMIT 1"
                        ).fetchone() is not None
                    else:
                        unstamped = con.execute(
                            "SELECT 1 FROM (SELECT imported_at FROM import_availability ORDER BY rowid DESC LIMIT 64) "
                            f"WHERE imported_at IS NULL OR imported_at='{UNSTAMPED}' OR imported_at>? LIMIT 1",
                            (self.cutoff,),
                        ).fetchone() is not None
            else:
                imp_max, unstamped = 0, False
            return [self.cutoff, obs_min, obs_max, imp_max, bool(unstamped)]
        except ERRORS:
            return None

    def _load_marks(self):
        try:
            with self._marks_file.open("rb") as f:
                check, raw = f.read(32), f.read(MARKS_LIMIT)
            if len(raw) + 32 > MARKS_LIMIT or check != hashlib.sha256(raw).digest():
                return {}
            parsed = json.loads(raw)
            if (not isinstance(parsed, list) or len(parsed) != 3
                    or parsed[0] != VERSION or parsed[1] != self.origin
                    or not isinstance(parsed[2], dict)):
                return {}
            out = {}
            for snap, mk in parsed[2].items():
                if (isinstance(snap, str) and snap and isinstance(mk, list) and len(mk) == 5
                        and isinstance(mk[0], str) and type(mk[1]) is int and type(mk[2]) is int
                        and type(mk[3]) is int and type(mk[4]) is bool
                        and 0 <= mk[1] <= mk[2] and mk[3] >= 0):
                    out[snap] = mk
            return out
        except ERRORS:
            return {}

    def _save_marks(self):
        if (not restart_on() or not self._snap_mark or self._snap_mark[4]
                or not self.source.stamp or not self.slots):
            return
        if shutil.disk_usage(self._marks_file.parent).free < 512 * 1024 * 1024:
            return
        live_snaps = {slot[2] for slot in self.slots.values() if slot[2]}
        if not live_snaps:
            return
        out = {s: mk for s, mk in self._marks.items() if s in live_snaps}
        if self.source.stamp in live_snaps:
            out[self.source.stamp] = self._snap_mark
        if not out:
            return
        payload = json.dumps([VERSION, self.origin, out], separators=(",", ":"), allow_nan=False).encode("ascii")
        if len(payload) + 32 <= MARKS_LIMIT:
            _publish(self._marks_file, payload)

    def _plan_delta(self, pending, ready, stop):
        """Verify pending slots via O(log N) append-only rowid delta instead of per-player index scans."""
        if (not restart_on() or not pending or not self._snap_mark or self._snap_mark[4]
                or not self._marks or not self.source.alive() or time.monotonic() >= stop):
            return pending
        _, cur_min, cur_max, cur_imp, _ = self._snap_mark
        by_snap = {}
        for pid in pending:
            snap = self.slots[pid][2]
            if snap and snap in self._marks:
                by_snap.setdefault(snap, []).append(pid)
        if not by_snap:
            return pending
        con = self.source.con
        for snap, pids in by_snap.items():
            if time.monotonic() >= stop or not self.source.alive():
                break
            saved_cutoff, saved_min, saved_max, saved_imp, saved_unstamped = self._marks[snap]
            if (saved_unstamped or saved_cutoff > self.cutoff or cur_imp != saved_imp
                    or cur_min != saved_min or not 0 <= cur_max - saved_max <= MAX_NEW_ROWS):
                continue
            if cur_max == saved_max:
                changed = set()
            else:
                con.set_progress_handler(lambda: int(time.monotonic() >= stop), 512)
                try:
                    changed = {r[0] for r in con.execute(
                        "SELECT DISTINCT player FROM observations WHERE rowid > ?", (saved_max,)
                    )}
                finally:
                    con.set_progress_handler(None, 0)
            if time.monotonic() >= stop or not self.source.alive():
                break
            for pid in pids:
                mark = self.slots[pid][1]
                if pid not in changed and mark[2] <= self.cutoff:
                    self.source.marks[pid] = mark
                    ready.add(pid)
                    self.delta_marks += 1
        return [pid for pid in pending if pid not in ready]

    def plan(self, players, stop):
        """Skip duplicate payload reads only. The actual get still verifies each frame."""
        source = self.source
        if not self.slots or not source.stamp or not source.alive():
            return
        current = [pid for pid in players if pid in self.slots]
        ready = {pid for pid in current if self.slots[pid][2] == source.stamp}
        # An unrelated coverage write invalidates the file stamp. The same
        # covering index as Source.mark can check a whole group on this pin.
        # Never assign a new frame stamp here, including on a complete group.
        pending = [pid for pid in current if pid not in ready]
        pending = self._plan_delta(pending, ready, stop)
        con = source.con
        for i in range(0, len(pending), MARK_GROUP):
            if time.monotonic() >= stop or not source.alive():
                break
            batch = pending[i:i + MARK_GROUP]
            keys = ",".join("?" * len(batch))
            con.set_progress_handler(lambda: int(time.monotonic() >= stop), 512)
            try:
                rows = con.execute("SELECT player,COUNT(*),MAX(rowid),MAX(observed) FROM observations "
                                   "INDEXED BY revision_latest WHERE sport='nhl' AND player IN ("
                                   + keys + ") GROUP BY player", batch).fetchall()
            finally:
                con.set_progress_handler(None, 0)
            if time.monotonic() >= stop or not source.alive():
                break
            for pid, count, latest, observed in rows:
                mark = [count, latest, observed]
                source.marks[pid] = mark
                self.batched += 1
                if observed <= self.cutoff and mark == self.slots[pid][1]:
                    ready.add(pid)
        if source.alive():
            self.ready = ready

    def reserve(self, transfers):
        """Only fill unused slots in the existing same-build price handoff."""
        rows = transfers[self.path][2] if self.path in transfers else {}
        if self.path.parent.name == "splits" and self.path in transfers and not rows:
            # An interrupted split prime has its own reserved fallback. It
            # may still fill every slot as individual cold reads complete.
            return
        self.capacity = nhl_window.MAX_PLAYERS - len(rows)
        if self.capacity > 0:
            self.room = nhl_window.MAX_TEXT - sum(len(raw) + len(when or "") + len(rev)
                                                  for group in rows.values() for raw, when, rev in group)

    def share(self, pid, rows):
        # Inverse of store._unpack. Preserve the original known-at and
        # import clocks separately. Never pass a mutable card or a reader.
        if len(self.shared) >= self.capacity or self.room <= 0 or pid not in self.ready or pid in self.shared:
            return
        packed, used = [], 0
        for row in rows:
            item = dict(row)
            revision = item.pop("_revision")
            imported = item.pop("imported_at", None)
            if imported:
                known = item.pop("source_known_at", None)
                if not known or item["known_at"] != max(imported, known):
                    return
                item["known_at"] = known
            if (item["known_at"] != item.get("observed_at") or "source_known_at" in item
                    or "imported_at" in row and not imported):
                return
            raw = json.dumps(item, allow_nan=False)
            used += len(raw) + len(imported or "") + len(revision)
            if used > self.room:
                return
            packed.append((raw, imported, revision))
        self.room -= used
        self.shared[pid] = packed

    def _load(self):
        with self.file.open("rb") as f:
            check, raw = f.read(32), f.read(LIMIT)
        if len(raw) + 32 > LIMIT or check != hashlib.sha256(raw).digest():
            return
        end = raw.index(b"\n", 0, 4096)
        if json.loads(raw[:end]) != [VERSION, self.origin]:
            return
        pos = end+1
        while pos < len(raw):
            end = raw.index(b"\n", pos, pos + 256)
            pid, stamp, mark, snapshot, length = json.loads(raw[pos:end])
            pos = end+1
            if (type(length) is not int or not 0 < length <= MAX_RAW or pos + length > len(raw)
                    or not isinstance(pid, str) or not pid.startswith("nhl:nhl:")
                    or not isinstance(mark, list) or len(mark) != 3 or not mark[0]
                    or snapshot is not None and (not isinstance(snapshot, str) or not snapshot)
                    or len(self.slots) >= MAX_PLAYERS or pid in self.slots):
                raise ValueError("invalid source frame")
            if 0 <= self.now-stamp < LIFE:
                self.slots[pid] = stamp, mark, snapshot, raw[pos:pos+length]
                self.used += length
            pos += length

    def _mark(self, pid, stop, *, prove):
        """Check only this player's revisions in the same pinned transaction."""
        con = self.source.con
        timed_out = False

        # The progress hook can go a whole short index lookup without firing.
        # Recheck between statements too. Count only a deadline we triggered,
        # not a lost pin, a driver timeout or an unrelated I/O error.
        def expired():
            nonlocal timed_out
            if not timed_out and time.monotonic() >= stop:
                self.mark_timeouts += 1
                timed_out = True
            return int(timed_out)

        if expired():
            raise TimeoutError
        # The ordinary prime has finished and removed its own handler.
        # Never let a slow aggregate keep running into the next player.
        con.set_progress_handler(expired, 512)
        try:
            mark = self.source.mark(pid)
            if not mark or mark[2] > self.cutoff or not self.source.alive():
                return
            if prove:
                # No exhaustive window (file changed during pin, or too
                # many revisions). Require every start and every import,
                # including revisions not present in the latest 40.
                if expired():
                    raise TimeoutError
                latest = con.execute("SELECT MAX(start) FROM observations INDEXED BY player_history "
                                     "WHERE sport='nhl' AND player=?", (pid,)).fetchone()[0]
                if not latest or latest >= self.cutoff:
                    return
                if self.imports and expired():
                    raise TimeoutError
                if self.imports and con.execute(
                        "SELECT 1 FROM observations o INDEXED BY revision_latest "
                        "WHERE sport='nhl' AND player=? AND EXISTS (SELECT 1 FROM import_availability i "
                        "WHERE i.revision=o.revision AND (i.imported_at IS NULL OR i.imported_at>?)) LIMIT 1",
                        (pid, self.cutoff)).fetchone():
                    return
            if expired():
                raise TimeoutError
            return mark
        finally:
            con.set_progress_handler(None, 0)

    def get(self, pid, stop):
        self.pending.discard(pid)
        slot = self.slots.get(pid)
        if not slot or not self.source.alive():
            return
        stamp, mark, snapshot, blob = slot
        # Same pinned DB + WAL as the exhaustive read: no index seek. A
        # different player's check cannot certify a frame we have not read.
        same = bool(snapshot) and snapshot == self.source.stamp
        # A partial plan can leave this slot unchecked while the regular
        # reader has already covered all its revisions. Use that same-pin
        # aggregate, never the saved slot or a trimmed list of games.
        if (not same and self.source.stamp and pid not in self.source.marks
                and os.getenv("SPORTS_NHL_BOARD_READ_MARKS_0101", "1") == "1"):
            marks = getattr(self.history, "nhl_board_marks", {}).get(self.path, {})
            if pid in marks:
                view = self.history.nhl_fact_source(self.path, self.at)
                if (view and view[0] == self.pin and view[3] is self.source.con and view[2]()
                        and view[1].get(pid) == self.cutoff):
                    self.source.remember(pid, marks[pid])
                    if pid in self.source.marks:
                        self.read_marks += 1
        if not same and self._mark(pid, stop, prove=not self.source.stamp) != mark:
            self.changed += 1
            self.used -= len(blob)
            self.slots.pop(pid)
            self.dirty = True
            return
        reader = zlib.decompressobj()
        buf = reader.decompress(blob, MAX_RAW + 1)
        if not reader.eof or reader.unused_data or len(buf) > MAX_RAW:
            return
        rows = json.loads(buf)
        if not valid(rows, pid, self.at) or not self.source.alive():
            return
        if same:
            self.exact += 1
        elif self.source.stamp:
            # Rechecked on this view, with the ORIGINAL age and cutoff.
            self.slots[pid] = stamp, mark, self.source.stamp, blob
            self.dirty = True
        self.hit += 1
        self.validated.add(pid)
        return rows

    def keep(self, pid, rows, stop):
        """Return 'full' for storage pressure only. A failed proof is never a capacity miss."""
        if pid in self.slots:
            return
        if len(self.slots) >= MAX_PLAYERS:
            return "full"
        if not self.source.alive() or not valid(rows, pid, self.at):
            return
        complete = False
        if self.source.stamp:
            view = self.history.nhl_fact_source(self.path, self.at)
            if not view or view[3] is not self.source.con:
                return
            complete = view[1].get(pid) == self.cutoff
            if complete:
                # Same live pin, exhaustive primary read, no later imports.
                # Preserve the independent mark and clock checks below.
                marks = getattr(self.history, "nhl_board_marks", {}).get(self.path, {})
                if pid in marks and pid not in self.source.marks:
                    self.source.marks[pid] = marks[pid]
                    self.read_marks += 1
        mark = self._mark(pid, stop, prove=not complete)
        if not mark or mark[0] < len(rows) or mark[2] > self.cutoff or not self.source.alive():
            return
        raw = json.dumps(rows, separators=(",", ":"), allow_nan=False).encode("ascii")
        if len(raw) > MAX_RAW:
            return
        blob = zlib.compress(raw, 1)
        if self.used + len(blob) > LIMIT - 4096 - 256*MAX_PLAYERS:
            return "full"
        self.slots[pid] = self.now, mark, self.source.stamp, blob
        self.validated.add(pid)
        self.used += len(blob)
        self.saved += 1
        self.dirty = True

    def save(self):
        # Filesystem writes happen only after the archive snapshots close.
        if not self.dirty:
            if (restart_on() and self._snap_mark and not self._snap_mark[4]
                    and self.source.stamp and self.source.stamp not in self._marks
                    and any(slot[2] == self.source.stamp for slot in self.slots.values())):
                self._save_marks()
            return
        if shutil.disk_usage(self.file.parent).free < 512*1024*1024:
            return
        payload = bytearray(json.dumps([VERSION, self.origin]).encode("ascii") + b"\n")
        for pid, (stamp, mark, snapshot, blob) in self.slots.items():
            head = json.dumps([pid, stamp, mark, snapshot, len(blob)]).encode("ascii") + b"\n"
            if len(head) >= 256 or len(payload) + len(head) + len(blob) + 32 > LIMIT:
                break
            payload += head
            payload += blob
        _publish(self.file, payload)
        self._save_marks()


def time_from(value):
    from datetime import datetime
    return datetime.fromisoformat(value).timestamp()


def valid(rows, pid, at):
    if not isinstance(rows, list) or not 0 < len(rows) <= 40:
        return False
    # The normal history reader returns official rows with explicit revision
    # and known-at clocks. Never persist a placeholder or a failed read.
    cutoff = store._instant(at)
    for r in rows:
        if (r.get("sport") != "nhl" or r.get("source") != "nhl" or r.get("player_id") != pid
                or not r.get("event_id", "").startswith("nhl:nhl:") or not r.get("_revision")
                or not r.get("known_at") or not r.get("start")
                or r["start"] >= cutoff or r["known_at"] > cutoff):
            return False
    return True


class Slate:
    """Cap the optional validation cost inside the current board's time allowance."""

    def __init__(self, history, at, end, *, share=False):
        self.history, self.at, self.end = history, at, end
        self.share = share
        self.direct = (share and os.getenv("SPORTS_NHL_BOARD_PRIMARY_1229", "1") == "1"
                       and os.getenv("SPORTS_NHL_BOARD_MARKS_1229", "1") == "1"
                       and os.getenv("SPORTS_NHL_BOARD_FACTS_1229", "1") == "1")
        self.files = {}
        self.interrupted = {}
        self.left = CHECK_SECONDS
        self.errors = 0
        self.failures = {}

    def _failed(self, exc):
        # Only closed, numeric categories reach the admin history. Never
        # include provider content, player fields, exception text or paths.
        if isinstance(exc, sqlite3.Error):
            cause = "interrupted" if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT else "sqlite"
        elif isinstance(exc, TimeoutError):
            cause = "timeout"
        elif isinstance(exc, OSError):
            cause = "io"
        elif isinstance(exc, zlib.error):
            cause = "compressed"
        else:
            cause = "invalid"
        self.failures[cause] = self.failures.get(cause, 0) + 1
        self.errors += 1

    def _open(self, path):
        view = self.history.nhl_fact_source(path, self.at, pin=True)
        if view and view[0] and len(view[0]) >= 3 and view[0][2] and view[2]():
            return Pages(self.history, path, self.at, view, view[0][:3])
        # If a collector committed while the WAL opened, its physical
        # stamp cannot certify any player. The batch can still prove one
        # at a time on that original, unsegmented, same-file transaction.
        pin = getattr(self.history, "nhl_board_pin", None)
        if (not view and pin and path.name == "history.db"
                and (path.parent.name == "nhl" or path.parts[-3:] == ("nhl", "splits", "history.db"))
                and os.getenv("SPORTS_NHL_WINDOW_REUSE", "1") == "1"
                and os.getenv("SPORTS_NHL_LARGE_SLATE_1217", "1") == "1"
                and os.getenv("SPORTS_NHL_PP_FACTS_1227", "1") == "1"
                and os.getenv("SPORTS_NHL_PP_PIN_1228", "1") == "1"):
            opened = pin(path)
            if opened:
                origin, alive, con = opened
                return Pages(self.history, path, self.at, (None, {}, alive, con), origin)

    def prime(self, path, players, deadline):
        """Leave the two ordinary bulk reads their original snapshot, size and deadline."""
        self._submit(path, self._plan(path, players, deadline), deadline)

    def prime_pair(self, boxes, splits):
        """Skip a scorer batch only when both files cover their whole roster."""
        # Shrinking a 96+ player roster can collapse its interruptible
        # groups into one query. Skipping one file can also shift a paid
        # group past the reorder turn on the other. Preserve both rosters
        # and deadlines unless every page in both batches is on hand.
        first = self._plan(*boxes, whole=True)
        second = self._plan(*splits, whole=True)
        for path, players, deadline in (boxes, splits):
            roster = []
            if first or second:
                roster = list(dict.fromkeys(players))
                if path in self.files:
                    self.files[path].full_prime = True
            self._submit(path, roster, deadline)

    def _plan(self, path, players, deadline, *, whole=False):
        roster = list(dict.fromkeys(players))
        start = time.monotonic()
        plan_cap = PLAN_DELTA_SECONDS if restart_on() else PLAN_SECONDS
        stop = min(self.end, deadline, start + min(plan_cap, self.left))
        if (len(roster) >= 24 and stop > start
                and os.getenv("SPORTS_NHL_BOARD_PLAN_1229", "1") == "1"):
            # Only the original prime and prefetch roster can take these
            # slots. A cache hit must not expand the board read to a new tail.
            current = roster[:nhl_sources.NHL_SLATE]
            try:
                active = self._open(path) if path.with_name(NAME).is_file() else None
                if active:
                    self.files[path] = active
                if active and time.monotonic() < stop:
                    active.plan(current, stop)
                    if (active.ready and active.source.alive()
                            and time.monotonic() < min(self.end, deadline, start + self.left)):
                        todo = [pid for pid in current if pid not in active.ready]
                        # Preserve the ordinary overflow and price handoff
                        # paths when a short, mixed cold group remains.
                        if not whole and todo and len(todo) < 24:
                            todo.extend([pid for pid in current if pid in active.ready][:24-len(todo)])
                            active.ready.difference_update(todo)
                            active.padded = True
                        roster = todo
                    else:
                        active.ready.clear()
            except ERRORS as exc:
                self._failed(exc)
            finally:
                self.left -= time.monotonic() - start
        return roster

    def _submit(self, path, roster, deadline):
        if roster:
            if (self.share and hasattr(self.history, "nhl_board_marks")
                    and os.getenv("SPORTS_NHL_BOARD_MARKS_1229", "1") == "1"):
                self.history.nhl_board_marks[path] = {}
            self.history.prime_nhl(path, roster, self.at, deadline)
        active = self.files.get(path)
        start = time.monotonic()
        if self.share and active and active.ready and self.left > 0 and start < self.end:
            try:
                transfers = {}
                self.history.bind_nhl(transfers, self.at, False)
                active.reserve(transfers)
            except ERRORS as exc:
                self._failed(exc)
            finally:
                self.left -= time.monotonic() - start

    def handoff(self, transfers):
        """Keep the normal second pin, stamp, cutoff and capacity checks on the price pass."""
        for path, active in self.files.items():
            if not active or not active.shared or not active.source.alive():
                continue
            view = self.history.nhl_fact_source(path, self.at)
            if not view or view[3] is not active.source.con or not view[2]():
                continue
            stamp, at, packed, priority, complete = transfers.get(path, (view[0], self.at, {}, frozenset(), view[1]))
            # A later split fallback may have claimed the reserved slots.
            if stamp != view[0] or at != self.at or len(packed) + active.capacity != nhl_window.MAX_PLAYERS:
                continue
            for pid, rows in active.shared.items():
                packed.setdefault(pid, rows)
            transfers[path] = stamp, at, packed, priority.union(active.shared), complete

    def primed(self, path):
        """In-memory scheduling hints. Every use still goes through read()."""
        ready = self.history.primed_nhl(path, self.at)
        active = self.files.get(path)
        if (active and active.ready and self.left > 0 and time.monotonic() < self.end
                and active.source.alive()):
            return ready | active.ready
        return ready

    def padded_hint(self, path, pid):
        """A scheduling hint for a mixed batch that repeated warm players.

        Use only the existing frame and comparison. Do not change which
        players counted as skipped or their eligibility for handoff.
        """
        page = self.files.get(path)
        if (not page or not page.padded or self.left <= 0 or time.monotonic() >= self.end
                or not page.source.stamp or not page.source.alive() or pid in page.ready or pid not in page.slots):
            return False
        at, mark, snapshot, _ = page.slots[pid]
        return (0 <= page.now - at < LIFE and (snapshot == page.source.stamp
                or mark == page.source.marks.get(pid) and mark[2] <= page.cutoff))

    def warm_nhl(self, path, player, *, as_of, period=False):
        """Keep an optional skater visible after a duplicate prime was skipped.

        Never open a page or issue SQL here. Require the original stamped
        snapshot or an exact mark already checked by this pass's bulk plan.
        The ordinary role and repricing validators still check every offer.
        """
        start = None
        try:
            rows = self.history.warm_nhl(path, player, as_of=as_of, period=period)
            if rows is not None or self.at != as_of or self.left <= 0:
                return rows
            start = time.monotonic()
            stop = min(self.end, start + self.left)
            active = self.files.get(path)
            if (not active or not active.source.stamp or not isinstance(player, str)
                    or not player.startswith("nhl:nhl:") or not active.source.alive()
                    or (period and path.parts[-3:] != ("nhl", "splits", "history.db"))
                    or (not period and path.parts[-2:] != ("nhl", "history.db"))):
                return
            slot = active.slots.get(player)
            if not slot or start >= stop:
                return
            stamp, mark, snapshot, _ = slot
            if not 0 <= active.now - stamp < LIFE:
                return
            if (snapshot != active.source.stamp
                    and (player not in active.ready or active.source.marks.get(player) != mark)):
                return
            rows = active.get(player, stop)
            if time.monotonic() < stop:
                return rows
        except ERRORS as exc:
            self._failed(exc)
        finally:
            if start is not None:
                self.left -= time.monotonic() - start

    def read(self, path, pid):
        start = time.monotonic()
        active = None
        try:
            if self.left > 0 and start < self.end and isinstance(pid, str) and pid.startswith("nhl:nhl:"):
                if path not in self.files:
                    self.files[path] = self._open(path)
                active = self.files[path]
                if active:
                    active.direct.pop(pid, None)
                    # A verified source window survived a cancelled bulk read.
                    # Use the normal authoritative fallback below. Do not spend
                    # a fresh validation query to create an optional board slot.
                    if pid in self.interrupted.get(path, ()) and pid not in active.ready:
                        active = None
                if active:
                    rows = active.get(pid, min(self.end, start + self.left))
                    if rows is not None:
                        if self.share and time.monotonic() < min(self.end, start + self.left):
                            try:
                                active.share(pid, rows)
                            except ERRORS as exc:
                                self._failed(exc)
                        return rows
        except ERRORS as exc:
            self._failed(exc)
        finally:
            self.left -= time.monotonic() - start
        # Preserve the original fallback, including the existing exception
        # handler and bounded retry for a transient split read.
        rows = self.history(path, "nhl", pid, 40, as_of=self.at)
        start = time.monotonic()
        # Cold-prefix writes must not use all the time for checking loaded
        # players later in this pass. Nothing is reserved on an empty cache.
        reserve = CHECK_SECONDS / 2 if any(p and p.pending for p in self.files.values()) else 0
        if active and self.left > 0 and start < self.end and (self.left > reserve or self.direct):
            try:
                stop = min(self.end, start + self.left)
                pressure = self.left <= reserve
                if not pressure:
                    pressure = active.keep(pid, rows, stop) == "full"
                # A complete primary read may not fit the compressed page
                # cache. Record only actual deliveries, never primed hints.
                # Board.capture still checks both exhaustive marks, cutoffs
                # and physical pins. A failed/expired read cannot enter here.
                if (self.direct and active.source.stamp and active.source.alive()
                        and pid in getattr(self.history, "nhl_board_marks", {}).get(path, {})
                        and (pid in active.validated
                             or pressure and pid not in active.slots and valid(rows, pid, self.at))
                        and time.monotonic() < stop):
                    active.direct[pid] = len(rows)
            except ERRORS as exc:
                self._failed(exc)
            finally:
                self.left -= time.monotonic() - start
        return rows

    def finish(self, metrics):
        for path, pages in self.files.items():
            kind = "splits" if path.parent.name == "splits" else "boxes"
            if not pages:
                if metrics is not None:
                    metrics[f"nhl_board_{kind}_no_pin"] = 1
                continue
            try:
                pages.save()
            except ERRORS as exc:
                self._failed(exc)
            if metrics is not None:
                if not pages.source.stamp:
                    metrics[f"nhl_board_{kind}_unstamped"] = 1
                if pages.ready and not pages.full_prime:
                    metrics[f"nhl_board_{kind}_prime_skipped"] = len(pages.ready)
                if pages.batched:
                    metrics[f"nhl_board_{kind}_batch_marks"] = pages.batched
                if pages.delta_marks:
                    metrics[f"nhl_board_{kind}_delta_marks"] = pages.delta_marks
                if pages.read_marks:
                    metrics[f"nhl_board_{kind}_read_marks"] = pages.read_marks
                for key in ("hit", "exact", "changed", "saved"):
                    metrics[f"nhl_board_{kind}_{key}"] = getattr(pages, key)
        if metrics is not None:
            metrics["nhl_board_check_ms"] = int(1000*(CHECK_SECONDS - self.left))
            if self.errors:
                metrics["nhl_board_check_errors"] = self.errors
                for key, n in self.failures.items():
                    metrics["nhl_board_check_" + key] = n
                timeouts = sum(p.mark_timeouts for p in self.files.values() if p)
                if timeouts:
                    metrics["nhl_board_mark_timeouts"] = timeouts
