"""Short-lived read-through for NHL, college football and delayed VLR history on an unchanged file.

Keep only source rows. Re-run correction ranking, import-time, pre-game, player,
opponent and market checks on every pass. Unrelated to the forecast, payout,
settlement and training stores. A missed or damaged cache is a normal cold read.
"""
import base64
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import time
import zlib
from pathlib import Path

from . import nhl_window

FILE_LIMIT = 2400 * 1024
MAX_PLAYER_BYTES = 192 * 1024
MAX_REVISIONS = 256
MAX_PLAYERS = 128
NHL_SLATE = 320       # compressed player slots only. File and per-query limits are unchanged.
CFB_PLAYERS = 256
CFB_SLOTS = 512       # Storage only. The grouped query still stops at CFB_PLAYERS.
MAX_SECONDS = 900
WAL_PROOF_BYTES = 4 * 1024 * 1024  # one bounded read, in small chunks


def _wal_enabled(path):
    if path.name != "history.db":
        return False
    sport = path.parent.name
    if sport == "splits":
        sport = path.parent.parent.name
        if sport not in ("nhl", "cfb"):
            return False
    return sport in ("nhl", "cfb", "cbb", "valorant") and os.getenv(
        "SPORTS_" + sport.upper() + "_WAL_PROOF_1231", "1") == "1"


def _wal_proof(path, reader, before, header):
    """Bind the entire small history WAL to this particular open file.

    On Linux the SQLite driver can change a WAL's ctime on a read-only
    open. That alone used to evict every skater, even between two pins
    with identical data. Keep the DB's original stamp and the WAL's file
    identity, length, mtime and header. Replace just the WAL ctime with a
    complete content check. Never accept a partial or replaced file.
    """
    def same(st):
        return (os.path.samestat(st, before) and st.st_size == before.st_size
                and st.st_mtime_ns == before.st_mtime_ns)

    # On Windows path and descriptor ctime may mean creation and change
    # respectively. Compare each with itself, never mix the two clocks.
    opened = os.fstat(reader.fileno())
    if not same(opened):
        raise ValueError("WAL changed at open")
    digest = hashlib.sha256(header)
    remaining = before.st_size - len(header)
    while remaining > 0:
        chunk = reader.read(min(128 * 1024, remaining))
        if not chunk:
            raise ValueError("short WAL")
        digest.update(chunk)
        remaining -= len(chunk)
    extra = reader.read(1)
    finished = os.fstat(reader.fileno())
    after = path.stat()
    if (extra or not same(finished) or not same(after)
            or opened.st_ctime_ns != finished.st_ctime_ns or before.st_ctime_ns != after.st_ctime_ns):
        raise ValueError("WAL changed during verification")
    return "wal1:" + digest.hexdigest()


def _stamp(path):
    """Use only around opening a new pinned read. A WAL commit need not change the main DB."""
    out = [str(path.resolve())]
    for f in (path, Path(str(path) + "-wal")):
        try:
            stat = f.stat()
        except FileNotFoundError:
            if f == path:
                raise
            continue
        if f != path and not stat.st_size:
            continue
        version = stat.st_ctime_ns
        with f.open("rb") as reader:
            header = reader.read(100 if f == path else 32)
            if len(header) < 32:
                raise ValueError("partial file")
            if f != path and stat.st_ino and 32 <= stat.st_size <= WAL_PROOF_BYTES and _wal_enabled(path):
                version = _wal_proof(f, reader, stat, header)
        out.extend([stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, version, header.hex()])
    return out


def _encode(x):
    return json.dumps(x, separators=(",", ":"), allow_nan=False).encode("ascii")


def start(path, *, sport="nhl"):
    if (sport not in ("nhl", "cfb", "valorant") or path.name != "history.db"
            or (sport == "valorant" and path.parent.name != sport)
            or os.environ.get("SPORTS_" + sport.upper() + "_WINDOW_REUSE", "1") != "1"
            or path.parent.name != sport and not (path.parent.name=="splits" and path.parent.parent.name==sport)):
        return None
    try:
        return _stamp(path)
    except (OSError, ValueError, RuntimeError):
        return None


def open_window(path, before, con):
    if not before or con is None or not con.in_transaction:
        return None
    try:
        # Force the read snapshot before comparing both physical stamps.
        con.execute("SELECT 1 FROM observations LIMIT 1").fetchone()
        if _stamp(path) == before:
            return Window(path, before, con)
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        pass
    return None


class Window:
    def __init__(self, path, stamp, con):
        self.source = path
        self.stamp = stamp
        self.con = con
        self.sport = path.parent.parent.name if path.parent.name == "splits" else path.parent.name
        if self.sport not in ("nhl","cfb","valorant"):
            raise ValueError("unsupported history directory")
        # 120 maps can require more than 200 source revisions including
        # correction and import stamps. A complete VLR window must fit both
        # serialization and decompression or it is reread on every board.
        # Only one player is decoded at once. Keep the shared disk cap.
        self.player_bytes = MAX_PLAYER_BYTES * (2 if self.sport == "valorant" else 1)
        self.sample = 120 if self.sport == "valorant" else 40
        self.limit = CFB_PLAYERS if self.sport=="cfb" else MAX_PLAYERS
        self.wide = self.sport == "nhl" and os.environ.get("SPORTS_NHL_LARGE_SLATE_1217", "1") == "1"
        if self.wide:
            self.limit = NHL_SLATE
        elif self.sport == "cfb" and os.environ.get("SPORTS_CFB_LARGE_SLATE_1226", "1") == "1":
            self.wide = True
            self.limit = CFB_SLOTS
        self.complete_at = {} if (self.wide and self.sport == "nhl" and
                                  os.getenv("SPORTS_NHL_PP_FACTS_1227", "1") == "1") else None
        self.path = path.with_name("." + self.sport + "-card-sources-v1.bin")
        self.players = {}
        self.priority = frozenset()
        self.primary_priority = None  # Same-build NHL roster only, never written to disk.
        self.primary_cutoff = None
        self.before_interrupt = frozenset()  # Scheduling hints on this primary snapshot only.
        self.board_marks = None
        self.full = False
        self.dirty = False
        self.reused = self.loaded = 0
        self.started = time.time()
        self.has_import = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'").fetchone()
        try:
            with self.path.open("rb") as f:
                blob = f.read(FILE_LIMIT+1)
            if len(blob) > FILE_LIMIT or len(blob) <= 32 or hashlib.sha256(blob[32:]).digest() != blob[:32]:
                return
            item = json.loads(blob[32:])
            if (type(item) is dict and item.get("id") == stamp and
                    0 <= self.started - item["created"] < MAX_SECONDS and
                    type(item["players"]) is dict and len(item["players"]) <= self.limit and
                    all(isinstance(p, str) and isinstance(v, str)
                        for p, v in item["players"].items())):
                self.players = item["players"]
                self.started = item["created"]
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            pass

    def mark_complete(self, player, values, cutoff):
        # Only an exhaustive, already available window stays invariant when
        # advancing time on the same DB. Includes imports and later revisions.
        # The bulk reader trims only after proving this over the whole set.
        if self.complete_at is not None and len(self.complete_at) < 1024 and cutoff and values:
            if all(r[2] < cutoff and r[3] <= cutoff and (not r[7] or r[7] <= cutoff) for r in values):
                self.complete_at[player] = cutoff

    def cache(self, player, values, cutoff=None, *, before_trim=0, replacing=0):
        self.mark_complete(player, values, cutoff)
        if not self.con.in_transaction or max(len(values), before_trim) > MAX_REVISIONS or player in self.players:
            return
        if self.full and not self.priority and not replacing:
            return
        if self.wide:
            # No data can become newly available in an unchanged snapshot
            # once every stored row, start and import is already in the past.
            # Keep all versions if any clock is pending. Never use a reduced
            # list for an earlier query. The DB/WAL stamp binds the whole set.
            floor = cutoff if before_trim else None
            if (self.sport == "nhl" and cutoff and len(values) > self.sample
                    and all(r[2] < cutoff and r[3] <= cutoff and (not r[7] or r[7] <= cutoff) for r in values)):
                chosen = {rev for _, _, rev in nhl_window.select(values, cutoff, limit=self.sample)}
                values = [r for r in values if r[5] in chosen]
                floor = cutoff
            raw = _encode([floor, values])
        else:
            raw = _encode(values)
        if len(raw) > self.player_bytes:
            return
        if self.wide:
            packed = "w" + base64.b64encode(zlib.compress(raw, 1 if self.sport == "cfb" else 5)).decode("ascii")
            # The temporary compressed pool is also bounded. Drop optional
            # reads first. A miss always has the ordinary source reader.
            retained = sum(map(len, self.players.values()))
            # Keep space for the file header and player IDs. With a sequential
            # slate larger than the byte budget, FIFO would lose every hit.
            # Only an explicit CFB primary group can displace a resident slot.
            pool = FILE_LIMIT - 4096 - self.limit * 64 if self.sport == "cfb" else 2 * FILE_LIMIT
            if replacing and self.sport == "cfb" and len(packed) <= replacing:
                # A full legacy file can still shrink one validated entry at
                # a time. Never exceed the original total, even temporarily.
                pool = min(FILE_LIMIT, max(pool, retained + replacing))
                self.full = False
            while len(self.players) >= self.limit or retained + len(packed) > pool:
                if self.sport == "cfb" and not self.priority:
                    self.full = True
                    return
                priority = self.primary_priority or self.priority
                victim = next((pid for pid in self.players if pid not in priority), None)
                if victim is None:
                    return
                retained -= len(self.players.pop(victim))
        elif len(self.players) >= self.limit:
            first = next((pid for pid in self.players if pid not in self.priority), None)
            if first is None:
                return
            self.players.pop(first)
        self.players[player] = packed if self.wide else zlib.compress(raw, 1).hex()
        self.loaded += 1
        self.dirty = True

    def get(self, player, cutoff):
        packed = self.players.get(player)
        if packed is None:
            return None
        try:
            decoder = zlib.decompressobj()
            wide = self.wide and isinstance(packed, str) and packed.startswith("w")
            blob = base64.b64decode(packed[1:], validate=True) if wide else bytes.fromhex(packed)
            data = decoder.decompress(blob, self.player_bytes+1)
            if not decoder.eof or decoder.unused_data or len(data) > self.player_bytes:
                raise ValueError("incomplete source rows")
            values = json.loads(data)
            if wide:
                if not isinstance(values, list) or len(values) != 2:
                    raise ValueError("incorrect packed NHL source")
                floor, values = values
                if floor is not None and (not isinstance(floor, str) or cutoff < floor):
                    return None
            if (type(values) is not list or len(values) > MAX_REVISIONS or
                    any(type(row) is not list or len(row) != 8 or type(row[4]) is not int
                        or not all(isinstance(row[i], str) for i in (0, 1, 2, 3, 5, 6))
                        or (row[7] is not None and not isinstance(row[7], str)) for row in values)):
                raise ValueError("bad source window")
            if self.wide and not wide and self.con.in_transaction:
                # Free the space taken by legacy hex slots, on demand and
                # only after validation against the same snapshot.
                self.players.pop(player)
                if self.sport == "cfb":
                    self.cache(player, values, cutoff, replacing=len(packed))
                    self.players.setdefault(player, packed)
                else:
                    self.cache(player, values, cutoff)
            self.mark_complete(player, values, cutoff)
            return nhl_window.select(values, cutoff, limit=self.sample)
        except (ValueError, zlib.error, TypeError, KeyError, RecursionError, IndexError):
            self.players.pop(player, None)
            return None

    def _nhl_overflow(self, player, cutoff, known):
        """Read only the selected payloads from this pinned snapshot. Never cache a partial source."""
        # A skater can have four or more revisions of every game. Use the covering
        # index for the newest observed candidate, with the same rowid tiebreak
        # as store.history. If ANY candidate is too early to use, an older
        # correction might win. Let the ordinary reader rerank the whole set.
        # The second rowid stands in for the payload until select has ranked it.
        sql = """SELECT event,scope,start,observed,rowid,revision,rowid,""" + known + """
                 FROM observations o WHERE rowid IN (
                     SELECT rid FROM (
                         SELECT rowid AS rid, ROW_NUMBER() OVER (
                             PARTITION BY event,scope ORDER BY observed DESC,rowid DESC) AS rn
                         FROM observations INDEXED BY revision_latest
                         WHERE sport='nhl' AND player=? AND observed<=?
                     ) WHERE rn=1 LIMIT ?
                 ) ORDER BY rowid"""
        candidates = []
        for row in self.con.execute(sql, (player, cutoff, MAX_REVISIONS + 1)):
            if len(candidates) >= MAX_REVISIONS or row[2] >= cutoff or (row[7] and row[7] > cutoff):
                return None
            candidates.append(row)
        if not self.con.in_transaction:
            return None
        ranked = nhl_window.select(candidates, cutoff, limit=self.sample)
        if not ranked:
            return []
        ids = [r[0] for r in ranked]
        query = "SELECT rowid,payload FROM observations WHERE rowid IN (" + ",".join("?" * len(ids)) + ")"
        pages, size = {}, 0
        for rid, payload in self.con.execute(query, ids):
            size += len(payload)
            if size > self.player_bytes:
                return None
            pages[rid] = payload
        if not self.con.in_transaction or pages.keys() != set(ids):
            return None
        return [(pages[rid], stamp, rev) for rid, stamp, rev in ranked]

    def single(self, player, cutoff):
        """Bounded progress after a cold bulk-read deadline. No partial player windows."""
        if not self.con.in_transaction or not player.startswith(self.sport + ":"):
            return None
        got = self.get(player, cutoff)
        if got is not None:
            self.reused += 1
            return got
        # Do not decode a whole window only to discard it on the 257th row.
        known = ("(SELECT imported_at FROM import_availability WHERE revision=o.revision)"
                 if self.has_import else "NULL")
        sql = "SELECT event,scope,start,observed,rowid,revision,payload,"+known+(
            " FROM observations o WHERE sport=? AND player=? LIMIT ?")
        try:
            primary = (self.wide and self.sport == "nhl" and cutoff and self.primary_cutoff == cutoff
                       and player.startswith("nhl:nhl:") and os.getenv("SPORTS_NHL_RANK_OVERFLOW_1228", "1") == "1")
            if primary and self.con.execute("SELECT 1 FROM observations INDEXED BY revision_latest "
                                            "WHERE sport='nhl' AND player=? LIMIT 1 OFFSET ?",
                                            (player, MAX_REVISIONS)).fetchone():
                return self._nhl_overflow(player, cutoff, known)
            values, size = [], 0
            for row in self.con.execute(sql, (self.sport, player, MAX_REVISIONS+1)):
                size += len(row[6])
                if len(values) >= MAX_REVISIONS or size > self.player_bytes:
                    if primary:
                        values.clear()
                        return self._nhl_overflow(player, cutoff, known)
                    return None
                values.append(row)
            self.cache(player, values, cutoff)
            if (self.board_marks is not None and self.primary_cutoff == cutoff
                    and self.complete_at.get(player) == cutoff and values
                    and self.con.in_transaction and len(self.board_marks) < self.limit):
                self.board_marks[player] = nhl_window.board_mark(values)
            return nhl_window.select(values, cutoff, limit=self.sample)
        except (ValueError, TypeError, sqlite3.Error):
            return None

    def flush(self):
        if not self.dirty:
            return
        tmp = None
        try:
            if (_stamp(self.source) != self.stamp or
                    shutil.disk_usage(self.path.parent).free < 512*1024*1024):
                return
            used = 0
            keep = {}
            # Keep full histories for the active ungraded slate first, even
            # after the optional matchup loop visits more than 128 players.
            keys = list(reversed(self.players))
            priority = self.primary_priority or self.priority
            if priority:
                keys.sort(key=lambda k: k not in priority)
            for k in keys:
                v = self.players[k]
                size = len(v) + len(_encode(k)) + 8
                if used + size > FILE_LIMIT - 4096:
                    continue
                used += size
                keep[k] = v
            payload = _encode(dict(id=self.stamp, created=self.started, players=dict(reversed(keep.items()))))
            if len(payload)+32 > FILE_LIMIT:
                return
            with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix="." + self.sport + "-tmp-", delete=False) as f:
                tmp = Path(f.name)
                f.write(hashlib.sha256(payload).digest())
                f.write(payload)
            os.replace(tmp, self.path)
        except (OSError, ValueError, TypeError, RuntimeError):
            return
        finally:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
