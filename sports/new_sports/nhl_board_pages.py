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
import time
import zlib

from . import nhl_pp_keep, nhl_sources, store
from .nhl_pp_facts import BAD, _publish

NAME = ".nhl-board-pages-v1.bin"
VERSION = "regular-2:" + nhl_pp_keep.VERSION
LIMIT = nhl_sources.FILE_LIMIT
MAX_PLAYERS = 512
MAX_RAW = nhl_sources.MAX_PLAYER_BYTES
LIFE = nhl_sources.MAX_SECONDS
CHECK_SECONDS = 1.25
ERRORS = BAD + (zlib.error,)


class Pages:
    """At most one compressed file per active history DB, no second reader."""

    def __init__(self, history, path, at, view, origin):
        self.history, self.path, self.at = history, path, at
        self.cutoff = store._instant(at)
        self.now = time_from(self.cutoff)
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
        try:
            self._load()
        except ERRORS:
            self.slots.clear()
            self.used = 0
        self.pending = set(self.slots)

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
        if time.monotonic() >= stop:
            raise TimeoutError
        # The ordinary prime has finished and removed its own handler.
        # Never let a slow aggregate keep running into the next player.
        con.set_progress_handler(lambda: int(time.monotonic() >= stop), 512)
        try:
            mark = self.source.mark(pid)
            if not mark or mark[2] > self.cutoff or not self.source.alive():
                return
            if prove:
                # No exhaustive window (file changed during pin, or too
                # many revisions). Require every start and every import,
                # including revisions not present in the latest 40.
                latest = con.execute("SELECT MAX(start) FROM observations INDEXED BY player_history "
                                     "WHERE sport='nhl' AND player=?", (pid,)).fetchone()[0]
                if not latest or latest >= self.cutoff:
                    return
                if self.imports and con.execute(
                        "SELECT 1 FROM observations o INDEXED BY revision_latest "
                        "WHERE sport='nhl' AND player=? AND EXISTS (SELECT 1 FROM import_availability i "
                        "WHERE i.revision=o.revision AND (i.imported_at IS NULL OR i.imported_at>?)) LIMIT 1",
                        (pid, self.cutoff)).fetchone():
                    return
            if time.monotonic() >= stop:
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
        return rows

    def keep(self, pid, rows, stop):
        if (pid in self.slots or len(self.slots) >= MAX_PLAYERS or not self.source.alive()
                or not valid(rows, pid, self.at)):
            return
        complete = False
        if self.source.stamp:
            view = self.history.nhl_fact_source(self.path, self.at)
            if not view or view[3] is not self.source.con:
                return
            complete = view[1].get(pid) == self.cutoff
        mark = self._mark(pid, stop, prove=not complete)
        if not mark or mark[0] < len(rows) or mark[2] > self.cutoff or not self.source.alive():
            return
        raw = json.dumps(rows, separators=(",", ":"), allow_nan=False).encode("ascii")
        if len(raw) > MAX_RAW:
            return
        blob = zlib.compress(raw, 1)
        if self.used + len(blob) > LIMIT - 4096 - 256*MAX_PLAYERS:
            return
        self.slots[pid] = self.now, mark, self.source.stamp, blob
        self.used += len(blob)
        self.saved += 1
        self.dirty = True

    def save(self):
        # Filesystem writes happen only after the archive snapshots close.
        if not self.dirty or shutil.disk_usage(self.file.parent).free < 512*1024*1024:
            return
        payload = bytearray(json.dumps([VERSION, self.origin]).encode("ascii") + b"\n")
        for pid, (stamp, mark, snapshot, blob) in self.slots.items():
            head = json.dumps([pid, stamp, mark, snapshot, len(blob)]).encode("ascii") + b"\n"
            if len(head) >= 256 or len(payload) + len(head) + len(blob) + 32 > LIMIT:
                break
            payload += head
            payload += blob
        _publish(self.file, payload)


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

    def __init__(self, history, at, end):
        self.history, self.at, self.end = history, at, end
        self.files = {}
        self.left = CHECK_SECONDS
        self.errors = 0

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

    def read(self, path, pid):
        start = time.monotonic()
        active = None
        try:
            if self.left > 0 and start < self.end and isinstance(pid, str) and pid.startswith("nhl:nhl:"):
                if path not in self.files:
                    self.files[path] = self._open(path)
                active = self.files[path]
                if active:
                    rows = active.get(pid, min(self.end, start + self.left))
                    if rows is not None:
                        return rows
        except ERRORS:
            self.errors += 1
        finally:
            self.left -= time.monotonic() - start
        # Preserve the original fallback, including the existing exception
        # handler and bounded retry for a transient split read.
        rows = self.history(path, "nhl", pid, 40, as_of=self.at)
        start = time.monotonic()
        # Cold-prefix writes must not use all the time for checking loaded
        # players later in this pass. Nothing is reserved on an empty cache.
        reserve = CHECK_SECONDS / 2 if any(p and p.pending for p in self.files.values()) else 0
        if active and self.left > reserve and start < self.end:
            try:
                active.keep(pid, rows, min(self.end, start + self.left))
            except ERRORS:
                self.errors += 1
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
            except ERRORS:
                self.errors += 1
            if metrics is not None:
                if not pages.source.stamp:
                    metrics[f"nhl_board_{kind}_unstamped"] = 1
                for key in ("hit", "exact", "changed", "saved"):
                    metrics[f"nhl_board_{kind}_{key}"] = getattr(pages, key)
        if metrics is not None:
            metrics["nhl_board_check_ms"] = int(1000*(CHECK_SECONDS - self.left))
            if self.errors:
                metrics["nhl_board_check_errors"] = self.errors
