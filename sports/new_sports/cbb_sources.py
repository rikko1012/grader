"""Bounded CBB source pages. No offer, identity, projection or selected game log is stored.

Keep all revisions or none. Use the member batch's own pinned transaction.
A different frame, segmented archive or incomplete page uses normal history.
"""
import base64
import hashlib
import json
import shutil
import time
import zlib

from . import nhl_sources as source, nhl_window, store
from .nhl_pp_facts import BAD, _publish, _raw

NAME = ".cbb-card-sources-v1.bin"
LIMIT = source.FILE_LIMIT
MAX_PLAYERS = 256
ERRORS = BAD + (zlib.error,)


class Pages:
    def __init__(self, directory, history, at):
        self.db, self.path = directory / "history.db", directory / NAME
        self.history, self.at = history, at
        self.started = time.time()
        self.slots = {}
        self.pin = None
        self.opened = self.save = False
        self.hits = self.loaded = 0

    def _open(self):
        self.opened = True
        if self.db.parent.name != "cbb" or not hasattr(self.history, "rate_snapshot"):
            return
        # First read in this batch. Pin before comparing the DB and WAL
        # stamps. The archive-aware batch refuses a pin on a segmented DB.
        before = source._stamp(self.db)
        con = self.history.rate_snapshot(self.db)
        if con is None or not con.in_transaction:
            return
        con.execute("SELECT 1 FROM observations LIMIT 1").fetchone()
        if not before or before != source._stamp(self.db):
            return
        self.imports = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                   "AND name='import_availability'").fetchone()
        self.pin, self.stamp = con, before
        if not self.path.is_file():
            return
        with self.path.open("rb") as f:
            checksum, blob = f.read(32), f.read(LIMIT)
        if len(blob) + 32 > LIMIT or hashlib.sha256(blob).digest() != checksum:
            return
        stamp, created, slots = json.loads(blob)
        if (stamp == before and 0 <= self.started - created < source.MAX_SECONDS
                and isinstance(slots, dict) and len(slots) <= MAX_PLAYERS
                and all(isinstance(k, str) and isinstance(v, str) for k, v in slots.items())):
            self.slots, self.started = slots, created

    def _page(self, pid):
        if pid in self.slots:
            block = base64.b64decode(self.slots[pid], validate=True)
            reader = zlib.decompressobj()
            raw = reader.decompress(block, source.MAX_PLAYER_BYTES + 1)
            if not reader.eof or reader.unused_data or len(raw) > source.MAX_PLAYER_BYTES:
                return
            rows = json.loads(raw)
            if (not isinstance(rows, list) or len(rows) > source.MAX_REVISIONS
                    or any(not isinstance(r, list) or len(r) != 8 or type(r[4]) is not int
                           or not all(isinstance(r[i], str) for i in (0, 1, 2, 3, 5, 6))
                           or (r[7] is not None and not isinstance(r[7], str)) for r in rows)):
                return
            self.hits += 1
            return rows
        if len(self.slots) >= MAX_PLAYERS:
            return
        known = ("(SELECT imported_at FROM import_availability WHERE revision=o.revision)"
                 if self.imports else "NULL")
        sql = ("SELECT event,scope,start,observed,rowid,revision,payload," + known +
               " FROM observations o WHERE sport='cbb' AND player=? LIMIT ?")
        rows, size = [], 0
        for row in self.pin.execute(sql, (pid, source.MAX_REVISIONS + 1)):
            size += len(row[6])
            if len(rows) >= source.MAX_REVISIONS or size > source.MAX_PLAYER_BYTES:
                return
            rows.append(row)
        if not self.pin.in_transaction:
            return
        raw = _raw(rows)
        if len(raw) <= source.MAX_PLAYER_BYTES:
            packed = base64.b64encode(zlib.compress(raw, 1)).decode("ascii")
            if sum(map(len, self.slots.values())) + len(packed) <= LIMIT - 4096 - MAX_PLAYERS * 64:
                self.slots[pid] = packed
                self.loaded += 1
        return rows

    def read(self, pid):
        try:
            if not self.opened:
                self._open()
            if (self.pin is not None and self.pin.in_transaction and pid.startswith("cbb:espn:")
                    and self.history.rate_snapshot(self.db) is self.pin):
                rows = self._page(pid)
                if rows is not None and self.pin.in_transaction:
                    # Rank again for this exact cutoff, including imports and
                    # corrections becoming eligible on an otherwise quiet DB.
                    ranked = nhl_window.select(rows, store._instant(self.at), limit=40)
                    return store._unpack(ranked)
        except ERRORS:
            pass
        if self.pin is not None and not self.pin.in_transaction:
            return store.history(self.db, "cbb", pid, 40, as_of=self.at)
        return self.history(self.db, "cbb", pid, 40, as_of=self.at)

    def finish(self, metrics, room):
        self.save = bool(room and self.loaded and self.pin is not None and self.pin.in_transaction)
        if metrics is not None:
            metrics["cbb_source_hits"] = self.hits
            metrics["cbb_source_loaded"] = self.loaded

    def flush(self):
        # The owning history_batch has closed its transaction by now.
        try:
            if (self.save and source._stamp(self.db) == self.stamp
                    and shutil.disk_usage(self.path.parent).free >= 512 * 1024 * 1024):
                blob = _raw([self.stamp, self.started, self.slots])
                if len(blob) + 32 <= LIMIT:
                    _publish(self.path, blob)
        except ERRORS:
            pass


def fits(available, pending):
    """Require room for the entire price cap and every staged standard log."""
    from offer_contracts import new_sports_prices as wire
    from . import member
    try:
        spare = available - wire.MAX_WIRE - 1024
        return spare >= 0 and sum(member._size(row) + 1 for row in pending) <= spare
    except (TypeError, ValueError, OverflowError):
        return False


class _PricePages(Pages):
    """A new price transaction may read, never fill or publish, the primary cache."""

    def _open(self):
        self.opened = True
        if self.path.is_file():
            super()._open()

    def _page(self, pid):
        if pid in self.slots:
            return super()._page(pid)
        return None  # Pages.read falls back to this transaction's ordinary history reader.


def attach_prices(directory, rows, at, room, seconds):
    """Run the ordinary CBB price pass with a read-only source window.

    A different process can have published the file. Pages first pins this
    reader's own database and WAL, then checks the original stamp, checksum
    and age. Each offer still resolves its own current roster and event.
    """
    from . import member_research
    with store.history_batch() as history:
        pages = _PricePages(directory, history, at)
        member_research._attach(directory, "cbb", rows, at, room, seconds, history, cbb=pages)
        return pages.hits
