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
import shutil
import time
import zlib

from . import nhl_pp_keep, nhl_sources, store
from .nhl_pp_facts import BAD, _publish

NAME = ".nhl-board-pages-v1.bin"
VERSION = "regular-1:" + nhl_pp_keep.VERSION
LIMIT = nhl_sources.FILE_LIMIT
MAX_PLAYERS = 512
MAX_RAW = nhl_sources.MAX_PLAYER_BYTES
LIFE = nhl_sources.MAX_SECONDS
ERRORS = BAD + (zlib.error,)


class Pages:
    """At most one compressed file per active history DB, no second reader."""

    def __init__(self, history, path, at, view):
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
        self.origin = [*view[0][:3], version]
        self.file = path.with_name(NAME)
        self.slots = {}
        self.used = 0
        self.dirty = False
        self.hit = self.changed = self.saved = 0
        try:
            self._load()
        except ERRORS:
            self.slots.clear()
            self.used = 0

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
            pid, stamp, mark, length = json.loads(raw[pos:end])
            pos = end+1
            if (type(length) is not int or not 0 < length <= MAX_RAW or pos + length > len(raw)
                    or not isinstance(pid, str) or not pid.startswith("nhl:nhl:")
                    or not isinstance(mark, list) or len(mark) != 3 or not mark[0]
                    or len(self.slots) >= MAX_PLAYERS or pid in self.slots):
                raise ValueError("invalid source frame")
            if 0 <= self.now-stamp < LIFE:
                self.slots[pid] = stamp, mark, raw[pos:pos+length]
                self.used += length
            pos += length

    def get(self, pid):
        slot = self.slots.get(pid)
        if not slot or not self.source.alive():
            return
        stamp, mark, blob = slot
        if self.source.mark(pid) != mark:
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
        self.hit += 1
        return rows

    def keep(self, pid, rows):
        if (pid in self.slots or len(self.slots) >= MAX_PLAYERS or not self.source.alive()
                or not valid(rows, pid, self.at)):
            return
        view = self.history.nhl_fact_source(self.path, self.at)
        if not view or view[3] is not self.source.con:
            return
        # Only if the regular reader considered ALL revisions and no row
        # can become newly eligible by advancing time alone.
        if view[1].get(pid) != self.cutoff:
            return
        mark = self.source.mark(pid)
        if not mark or mark[0] < len(rows) or mark[2] > self.cutoff:
            return
        raw = json.dumps(rows, separators=(",", ":"), allow_nan=False).encode("ascii")
        if len(raw) > MAX_RAW:
            return
        blob = zlib.compress(raw, 1)
        if self.used + len(blob) > LIMIT - 4096 - 256*MAX_PLAYERS:
            return
        self.slots[pid] = (self.now, mark, blob)
        self.used += len(blob)
        self.saved += 1
        self.dirty = True

    def save(self):
        # Filesystem writes happen only after the archive snapshots close.
        if not self.dirty or shutil.disk_usage(self.file.parent).free < 512*1024*1024:
            return
        payload = bytearray(json.dumps([VERSION, self.origin]).encode("ascii") + b"\n")
        for pid, (stamp, mark, blob) in self.slots.items():
            head = json.dumps([pid, stamp, mark, len(blob)]).encode("ascii") + b"\n"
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
        self.left = 1.25
        self.errors = 0

    def read(self, path, pid):
        start = time.monotonic()
        active = None
        try:
            if self.left > 0 and start < self.end and isinstance(pid, str) and pid.startswith("nhl:nhl:"):
                if path not in self.files:
                    view = self.history.nhl_fact_source(path, self.at, pin=True)
                    self.files[path] = (Pages(self.history, path, self.at, view)
                                        if view and view[0] and view[0][2] and view[2]() else None)
                active = self.files[path]
                if active:
                    rows = active.get(pid)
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
        if active and self.left > 0 and start < self.end:
            try:
                active.keep(pid, rows)
            except ERRORS:
                self.errors += 1
            finally:
                self.left -= time.monotonic() - start
        return rows

    def finish(self, metrics):
        for path, pages in self.files.items():
            if not pages:
                continue
            try:
                pages.save()
            except ERRORS:
                self.errors += 1
            if metrics is not None:
                kind = "splits" if path.parent.name == "splits" else "boxes"
                for key in ("hit", "changed", "saved"):
                    metrics[f"nhl_board_{kind}_{key}"] = getattr(pages, key)
        if metrics is not None:
            metrics["nhl_board_check_ms"] = int(1000*(1.25 - self.left))
            if self.errors:
                metrics["nhl_board_check_errors"] = self.errors
