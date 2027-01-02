"""What one NBA / NFL board build leaves for the next one, and the moment a build reads the apps (2026-12-23).

Live 2026-12-23: a build took 100-160 s and got a turn every 15-50 minutes. Most of it was the same answer worked out again:
the current revision of every offer (two index walks over every stored revision, most of it from a disk 10x larger than its
page cache) and the last 60 games of every player (thousands of stored stat rows each, unchanged since the last final).

SPORTS_BOARD_KEEP_1223 (default on; 0 = every build works everything out again). Kept in <SPORTS_DATA_DIR>/snapshots_keep/<league>/:
  slate.bin    which stored rows are the current offers of the slate, and up to which row that was looked at. The next build
               looks only at the rows stored since; every identity touched is then looked up with board_read.heads' own query.
  games.bin    per player: which stored rows his games came from, and where they stand in his history file. The same rows
               (compared by row id: a row never changes and its id is never used again) = the same games, read back from there.
Every file a build writes is the same byte for byte. Another slate, another code version, an unreadable or odd file, a missing
row or a clock that went back = worked out again; and everything is, whatever the files say, every
SPORTS_BOARD_KEEP_FULL_S (3 h). The same switch lets a board row with several lines read each book quote once
(market_view.book_list, `once`).

SPORTS_BOARD_NEWEST_1223 (default on; 0 = the build carries what was stored when its process started).
  pinned()     the build's clock is read together with ONE view of the store, held until the offers are read. The lines a
               read stores in one transaction (its withdrawals too, worker._store_offers) are therefore on the board together
               or not at all, and the time the board states for an app is the time of the read whose lines it carries.
  Watch        just before files are written: PrizePicks' or Underdog's lines the board holds are older than
               SPORTS_BOARD_NEWER_S (240 s) and a newer read of that app was stored meanwhile -> the build starts again, once,
               with that read. Not for a sportsbook: the books job stores one every few seconds, all night.
               Seen by its new rows: a read that only confirmed every line does not start a build again.
"""
from __future__ import annotations

import functools
import hashlib
import json
import marshal
import os
import sys
import tempfile
import time
import zlib
from array import array
from contextlib import contextmanager
from pathlib import Path

from . import board_read, store

VERSION = "bk-1"
NEW_ROWS_MAX = 60000            # more new offer rows than this: the two index walks are the cheaper read
OFF = ("0", "false", "off", "no")


def _on(name):
    return os.environ.get(name, "1").strip().lower() not in OFF


def on():
    return _on("SPORTS_BOARD_KEEP_1223") and board_read.on()


def newest_on():
    return _on("SPORTS_BOARD_NEWEST_1223")


def _num(name, default):
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return float(default)


def _say(msg):
    sys.stderr.write(f"  board_keep {msg}\n")


# --------------------------------------------------------------------------------------------------------------- files
def _save(path, obj):
    """marshal + checksum, written aside and moved in place. A failure keeps nothing (the next build works it out)."""
    data = marshal.dumps(obj)
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".bin")
        with os.fdopen(fd, "wb") as f:
            f.write(hashlib.blake2b(data, digest_size=16).digest())
            f.write(data)
        os.replace(tmp, path)
    except OSError as e:
        _say(f"{path.name} not kept: {type(e).__name__}")
        try:
            if tmp:
                os.unlink(tmp)
        except OSError:
            pass


def _load(path):
    """The kept object, or None (missing, cut short, damaged, another Python's format)."""
    try:
        raw = path.read_bytes()
        if len(raw) < 17 or hashlib.blake2b(raw[16:], digest_size=16).digest() != raw[:16]:
            return None
        return marshal.loads(raw[16:])
    except (OSError, ValueError, EOFError, TypeError):
        return None


def _drop(path):
    try:
        path.unlink()
    except OSError:
        pass


@functools.lru_cache(maxsize=1)
def _code():
    """Digest of the code whose answers are kept: a release works everything out again."""
    h = hashlib.blake2b(f"{VERSION}|{sys.version}".encode(), digest_size=16)
    here = Path(__file__).resolve().parent
    names = ("board_keep", "board_read", "slate_read", "snapshots", "markets", "store", "names", "identity", "capabilities")
    for p in [here / f"{n}.py" for n in names] + sorted((here / "contracts").glob("*.py")):
        h.update(p.read_bytes() if p.exists() else b"-")
    return h.hexdigest()


def _db(con):
    """The store file this connection reads (path + file number): another file has other row ids."""
    path = next((r[2] for r in con.execute("PRAGMA database_list") if r[1] == "main"), "") or ""
    try:
        return f"{path}|{os.stat(path).st_ino}"
    except OSError:
        return f"{path}|"


def _due(full_at):
    """Time for a run that uses nothing kept (also when the clock went back)."""
    age = time.time() - full_at
    return not 0 <= age < _num("SPORTS_BOARD_KEEP_FULL_S", 3 * 3600)


# --------------------------------------------------------------------------------------------------------------- slate
class Slate:
    """The slate's stored offer revisions (`rids`) and the current ones among them (`heads`: identity -> row id), as
    board_read.slate_rids / board_read.heads give them. used: "kept" or why it was worked out again."""

    def __init__(self, con, league, event_ids, as_of, folder):
        self.path, self.used, self.rids, self.heads = Path(folder) / "slate.bin", "", None, None
        self.con, self.league, self.as_of = con, league, as_of
        self.slate = tuple(sorted(set(event_ids)))
        self.cur = board_read._plain(con)
        self.ident = (VERSION, _code(), _db(con), league)

    def read(self):
        """(rids, sorted row ids of the current offers); None when this store needs the previous read."""
        self.top = self.cur.execute("SELECT MAX(rid) FROM records").fetchone()[0] or 0    # BEFORE the reads: a row stored
        why = self._kept()                                                               # meanwhile is looked at next time
        if why and self._full() is None:
            return None
        self.used = why or "kept"
        return self.rids, sorted(self.heads.values())

    def again(self):
        """Nothing kept (a kept row is gone): both walks."""
        self.used = "a kept row is gone"
        return None if self._full() is None else (self.rids, sorted(self.heads.values()))

    def _kept(self):
        """Bring the kept answer up to date; a reason when it cannot be used."""
        k = _load(self.path)
        try:
            ident, slate, as_of, top, name, full_at, pending, rids, heads = k
            if ident != self.ident:
                return "other code, store or league"
            if slate != self.slate:
                return "other games"
            if as_of > self.as_of or top > self.top:
                return "went back"
            if name != store.row_name(self.con, top):
                return "another store"
            if _due(full_at):
                return "due"
            held = array("q")
            held.frombytes(rids)
            heads = {(s, key): rid for s, key, rid in heads}
        except (TypeError, ValueError):
            return "nothing kept"
        cols = "rid, source, source_key, league, event_id, known_at"
        new = self.cur.execute(f"SELECT {cols} FROM records NOT INDEXED WHERE rid > ? AND rid <= ? AND kind = 'offer' LIMIT ?",
                               (top, self.top, NEW_ROWS_MAX + 1)).fetchall()
        if len(new) > NEW_ROWS_MAX:
            return "too many new rows"
        for i in range(0, len(pending), board_read.BATCH):
            part = pending[i:i + board_read.BATCH]
            got = self.cur.execute(f"SELECT {cols} FROM records WHERE rid IN ({board_read._marks(len(part))})", part).fetchall()
            new.extend(got)
        games, touched, later, fresh = set(self.slate), set(), [], set()
        for rid, source, key, league, event_id, known in new:
            if known > self.as_of:                       # not known yet at this build's time: looked at again next time
                if league == self.league or event_id in games:
                    later.append(rid)
                continue
            if event_id in games and not board_read.has(held, rid):
                fresh.add(rid)
            if league == self.league:
                touched.add((source, key))
        if fresh:
            held = array("q", sorted([*held, *fresh])) if min(fresh) < (held[-1] if held else 0) else held + array("q", sorted(fresh))
        for k in touched:
            r = self.cur.execute(board_read.HEAD_SQL, (*k, self.league, self.as_of)).fetchone()
            if r is not None and board_read.has(held, r[0]):
                heads[k] = r[0]
            else:
                heads.pop(k, None)
        self.rids, self.heads, self.pending, self.full_at = held, heads, later, full_at
        return ""

    def _full(self):
        self.rids = board_read.slate_rids(self.con, self.slate, self.as_of)
        self.heads = board_read.current_heads(self.con, self.league, self.rids, self.as_of)
        self.full_at = time.time()
        if self.heads is None:
            return None
        lim = board_read.FUTURE_MAX + 1
        pend = {r for r, in self.cur.execute("SELECT rid FROM records INDEXED BY records_league WHERE kind = 'offer' AND "
                                             "league = ? AND known_at > ? LIMIT ?", (self.league, self.as_of, lim))}
        for i in range(0, len(self.slate), board_read.BATCH):
            part = self.slate[i:i + board_read.BATCH]
            pend.update(r for r, in self.cur.execute(
                "SELECT rid FROM records INDEXED BY records_event WHERE kind = 'offer' AND event_id IN "
                f"({board_read._marks(len(part))}) AND known_at > ? LIMIT ?", (*part, self.as_of, lim)))
        self.pending = sorted(pend)
        return self.rids

    def save(self):
        if len(self.pending) > board_read.FUTURE_MAX:
            return _drop(self.path)
        _save(self.path, (self.ident, self.slate, self.as_of, self.top, store.row_name(self.con, self.top), self.full_at,
                          self.pending, self.rids.tobytes(),
                          [(s, k, rid) for (s, k), rid in self.heads.items()]))


# -------------------------------------------------------------------------------------------------------------- games
class Games:
    """snapshots.player_games() of the board's players. The games themselves stand in the player's history file; kept here is
    which stored rows they came from, and where they stand in that file (checked by length and checksum)."""

    def __init__(self, con, league, as_of, teams, folder, history_dir, compute):
        self.con, self.league, self.as_of, self.dir, self.compute = con, league, as_of, Path(history_dir), compute
        self.path = Path(folder) / "games.bin"
        self.cur = board_read._plain(con)
        views = sorted((tid, t.abbr, t.name) for tid, t in teams.items())
        self.ident = (VERSION, _code(), _db(con), league, repr(views))
        self.events, self.made, self.spent, self.kept, self.text = {}, {}, 0.0, 0, None
        self.full_at, self.old = time.time(), {}
        k = _load(self.path)
        try:
            ident, full_at, old = k
            if ident == self.ident and not _due(full_at):
                self.full_at, self.old = full_at, old
        except (TypeError, ValueError):
            pass

    def _event_rows(self, ids):
        """[row ids of this game's stored event rows known at as_of] per game: index entries only, each game once a build."""
        need = [x for x in ids if x not in self.events]
        for x in need:
            self.events[x] = []
        for i in range(0, len(need), board_read.BATCH):
            part = need[i:i + board_read.BATCH]
            for eid, rid in self.cur.execute(
                    "SELECT event_id, rid FROM records INDEXED BY records_event WHERE kind = 'event' AND event_id IN "
                    f"({board_read._marks(len(part))}) AND known_at <= ? ORDER BY event_id, rid", (*part, self.as_of)):
                self.events[eid].append(rid)
        return [self.events[x] for x in ids]

    def _digest(self, pid, order, ids):
        h = hashlib.blake2b(array("q", order).tobytes(), digest_size=16)
        h.update(repr(self._event_rows(ids)).encode())
        h.update(repr([r for r, in self.cur.execute(
            "SELECT rid FROM records INDEXED BY records_player WHERE kind = 'membership' AND player_id = ? AND known_at <= ? "
            "ORDER BY rid", (pid, self.as_of))]).encode())
        return h.digest()

    def get(self, pid, name):
        """The player's games; self.text = the same as JSON text (None: not kept)."""
        t0 = time.time()
        try:
            return self._get(pid, name)
        finally:
            self.spent += time.time() - t0

    def _get(self, pid, name):
        self.text = None
        order = board_read.stat_index(self.con, pid, self.as_of)
        e = self.old.pop(pid, None)
        if e:
            digest, ids, at, until, start, size, crc = e
            # `until`: the first start after the build that made them - a game counts from its start time on
            if at <= self.as_of and (until is None or self.as_of <= until) and digest == self._digest(pid, order, ids):
                try:
                    with open(self.dir / f"{name}.json", "rb") as f:
                        f.seek(start)
                        text = f.read(size)
                    if len(text) == size and zlib.crc32(text) == crc:
                        games = json.loads(text)
                        self.text, self.kept = text, self.kept + 1
                        self.made[pid] = (digest, ids, self.as_of, until, crc)
                        return games
                except (OSError, ValueError):
                    pass
        seen = {}
        games = self.compute(pid, seen)
        if "ids" in seen:
            text = json.dumps(games, separators=(",", ":"), default=str, allow_nan=False).encode()
            if repr(json.loads(text)) == repr(games):     # read back it is the very same (types and order too)
                self.text = text
                ids = seen["ids"]
                self.made[pid] = (self._digest(pid, order, ids), ids, self.as_of, seen["until"], zlib.crc32(text))
        return games

    def write(self, pid, name, head, games, extra, writer):
        """The history file {**head, "games": games, **extra}, byte for byte what `writer` (snapshots._write) writes; games
        that were read back are not encoded again."""
        path = self.dir / f"{name}.json"
        made = self.made.pop(pid, None)
        if self.text is None or made is None or "games" in head or "games" in extra or set(head) & set(extra):
            return writer(path, {**head, "games": games, **extra})
        dump = lambda o: json.dumps(o, separators=(",", ":"), default=str, allow_nan=False).encode()    # noqa: E731
        first = dump(head)[:-1] + b',"games":'
        size = write_bytes(path, first + self.text + (b"," + dump(extra)[1:] if extra else b"}"))
        self.made[pid] = (*made[:4], len(first), len(self.text), made[4])
        self.text = None
        return size

    def save(self):
        """After the last player: only players whose history file stands. A player off the board today keeps his entry (his file
        stands too, and is checked when he is back) until the next full run."""
        _save(self.path, (self.ident, self.full_at, {**self.old, **{p: e for p, e in self.made.items() if len(e) == 7}}))


def write_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return len(data)


# ------------------------------------------------------------------------------------------------- the newest finished read
@contextmanager
def pinned(con):
    """One view of the store until released (or the block ends): yields release(). A writer is never held up (WAL); without
    WAL, or inside a caller's transaction, nothing is held."""
    held = False
    if not con.in_transaction and \
            str(con.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal":
        con.execute("BEGIN")
        con.execute("SELECT 1 FROM records LIMIT 1").fetchone()          # the view is taken by the first read
        held = True

    def release():
        nonlocal held
        if held and con.in_transaction:
            con.rollback()                               # reads only: nothing to undo
        held = False
    try:
        yield release
    finally:
        release()


class Newer(Exception):
    """An app's newer read was stored while this build ran."""


class Watch:
    """Asked just before files are written. began: when this process began this league's build."""

    def __init__(self, con, league, began):
        self.con, self.league, self.began, self.top = con, league, began, None

    def start(self, top):
        self.top = top

    def check_tail(self, event_ids, last_read):
        """A cheap positive proof before expensive work. Never a freshness proof.

        While the store was pinned, a replacement can have committed. Look
        only at the last 256 row ids. A busy sportsbook can push a relevant
        record out of that window, so check() still scans the full interval
        before publication. Use the same one-restart limit and cutoff.
        """
        if self.top is None or not _on("SPORTS_BOARD_EARLY_NEWER_0102"):
            return
        high = self.con.execute("SELECT MAX(rid) FROM records").fetchone()[0]
        if high is not None and high > self.top:
            self.check(event_ids, last_read, tail=(max(self.top, high - 256), high))

    def check(self, event_ids, last_read, *, tail=None):
        """Raise Newer when an app's lines on this board are old and a newer read of it is stored: started again, the board
        carries that read minutes (a turn) sooner than the next build would."""
        if self.top is None or time.time() - self.began > _num("SPORTS_BOARD_NEWER_MAX_S", 240):
            return                                       # never into the scheduler's time limit
        from .contracts import parse_utc
        from .grade_rules import PICKEM
        old = _num("SPORTS_BOARD_NEWER_S", 240)
        games = set(event_ids)
        newest = {}
        bounds, args = ("rid > ?", (self.top,)) if tail is None else ("rid > ? AND rid <= ?", tail)
        for plat, eid, known in board_read._plain(self.con).execute(
                f"SELECT platform, event_id, known_at FROM records NOT INDEXED WHERE {bounds} AND kind = 'offer' AND league = ? "
                f"AND platform IN ({board_read._marks(len(PICKEM))})", (*args, self.league, *PICKEM)):
            if eid in games and known > newest.get(plat, ""):
                newest[plat] = known
        for plat, known in sorted(newest.items()):
            had = last_read.get(plat)
            if had is None or (parse_utc(known) - parse_utc(had)).total_seconds() >= old:
                raise Newer(f"{plat} read {known}, board held {had}")


def folder(snapshots_root, league):
    """Beside the snapshots folder, never in it: that one holds what is served, and nothing else."""
    root = Path(snapshots_root)
    return root.with_name(root.name + "_keep") / league
