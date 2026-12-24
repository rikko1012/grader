"""The forecast run's copy of the current NBA / NFL slate, kept from run to run (sports-fast-1223).

Every 30 minutes model-forward worked out the current revision of every offer on the slate again: one walk of all of the
league's stored offers, then the table row of every current one, most of them lines removed hours ago (live 2026-12-23:
74.6 s NBA + 50.6 s NFL, on a 17.6 GB store behind ~1.5 GB of page cache). The snapshot step then did it once more.

Kept here instead: per league, which stored row is current for each identity, its times, and its payload
(model/forward_slate_<league>.db, a cache and nothing else). The next read needs only what can have changed:
  * new revisions: the rows above the highest rid read (rids only grow; store.py never rewrites a stored revision);
  * new sightings: store.put moves last_seen_at / last_source_updated_at in place, and records_feed_seen finds the rows
    seen since (MARGIN_MIN before the last read: a reader's fetch time is older than its write). A sighting missed this
    way would be dated over MARGIN_MIN before the last run: far too old for any quote rule (15 min) to use;
  * rows moved to the archive: only an identity unseen for archive.AFTER_H can be; the old ones are looked up.
Anything not provable this way (a wider slate, an earlier cut-off, a replaced store, a row dated ahead, an odd or
unreadable file) is a full read, and so is one read every FULL_EVERY_H hours, which is also compared with the kept copy.
Same rows, order and times as slate_read.current(forward=True): tests/test_forward_slate_1223.py.
SPORTS_FORWARD_SLATE_KEEP=0: forward_read.Window as before, and nothing is kept.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import zlib
from datetime import timedelta

from .. import board_read, config, store
from ..contracts import parse_utc
from .forward_read import BATCH, Window

V = 1
FULL_EVERY_H = 4.0
MARGIN_MIN = 180                    # far longer than any writer lives between fetch and commit (kill limits: 15-20 min)
DELTA_MAX = 250000                  # more new offer rows than this since the last run: one full read
UNUSED = ("unibet_au", "pointsbet_au", "hardrockbet")   # display-only books: every reader of the window skips them and
#                                                         none has a forecast, so they are not kept (source = platform)
INDEXES = {"records_event", "records_offer_seen", "records_league", "records_feed_seen", "records_current", "records_rid"}


def on():
    return os.environ.get("SPORTS_FORWARD_SLATE_KEEP", "1").strip().lower() not in ("0", "false", "off", "no")


def path(league):
    return config.DATA_DIR / "model" / f"forward_slate_{league}.db"


def ready(con):
    try:
        return (on() and board_read.on() and board_read.ready(con)
                and INDEXES <= {r[1] for r in con.execute("PRAGMA main.index_list(records)")})
    except sqlite3.Error:
        return False


def _before(stamp, **delta):
    return (parse_utc(stamp) - timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parts(xs, n=BATCH):
    xs = list(xs)
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def _marks(xs):
    return ",".join("?" * len(xs))


class Slate:
    """heads: (source, source_key) -> [revision, rid, record_id, event_id, last_seen_at, last source
    time or None (= the payload's own, as store.row_meta)]."""

    def __init__(self, league):
        self.league = league
        self.heads = {}
        self.events = frozenset()
        self.cut = self.top = self.anchor = self.full_at = None
        self.kept = {}                           # rid -> record id (identity, revision, content) of the payloads in the file
        self.why = None                          # why the last advance() had to be a full read

    # ---------------------------------------------------------------------------------------------------- the file
    def load(self):
        """The kept copy, or False (missing, unreadable, another version)."""
        p = path(self.league)
        if not p.exists():
            self.why = "no file"
            return False
        try:
            con = sqlite3.connect(p, timeout=5)
            try:
                d = json.loads(zlib.decompress(con.execute("SELECT v FROM state WHERE k = 'slate'").fetchone()[0]))
                self.kept = dict(con.execute("SELECT rid, rec FROM pay"))
            finally:
                con.close()
            if d["v"] != V or d["league"] != self.league or not isinstance(d["top"], int):
                raise ValueError("another version")
            self.heads = {(h[0], h[1]): h[2:] for h in d["heads"]}
            if len(self.heads) != len(d["heads"]) or any(len(h) != 6 or type(h[0]) is not int or type(h[1]) is not int
                                                         for h in self.heads.values()):
                raise ValueError("odd rows")
            self.events, self.cut, self.top = frozenset(d["events"]), str(d["cut"]), d["top"]
            self.anchor, self.full_at = d["anchor"], float(d["full_at"])
            return True
        except (sqlite3.Error, zlib.error, OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as e:
            self.__init__(self.league)
            self.why = f"unreadable: {type(e).__name__}"
            return False

    def save(self, blobs):
        """blobs: rid -> (record id, stored payload) not in the file yet. One transaction; a failure only costs the cache."""
        p = path(self.league)
        body = json.dumps({"v": V, "league": self.league, "top": self.top, "anchor": self.anchor, "cut": self.cut,
                           "full_at": self.full_at, "events": sorted(self.events),
                           "heads": [[*k, *h] for k, h in self.heads.items()]}, separators=(",", ":"))
        want = {(h[1], h[2]) for h in self.heads.values()}
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            for attempt in (0, 1):
                try:
                    con = sqlite3.connect(p, timeout=5, isolation_level=None)
                    try:
                        con.execute("PRAGMA journal_mode=DELETE")
                        con.execute("PRAGMA synchronous=NORMAL")
                        con.execute("BEGIN IMMEDIATE")
                        con.execute("CREATE TABLE IF NOT EXISTS state (k TEXT PRIMARY KEY, v BLOB)")
                        con.execute("CREATE TABLE IF NOT EXISTS pay (rid INTEGER PRIMARY KEY, rec TEXT, v BLOB)")
                        have = set(con.execute("SELECT rid, rec FROM pay"))
                        con.executemany("DELETE FROM pay WHERE rid = ? AND rec IS ?", sorted(have - want, key=str))
                        con.executemany("INSERT OR REPLACE INTO pay VALUES (?, ?, ?)",
                                        ((rid, *blobs[rid]) for rid in sorted(blobs)))
                        con.execute("INSERT OR REPLACE INTO state VALUES ('slate', ?)",
                                    (zlib.compress(body.encode("utf-8"), 1),))
                        con.execute("COMMIT")
                    finally:
                        con.close()
                    return True
                except sqlite3.DatabaseError:            # not a database any more: written again from nothing
                    if attempt:
                        raise
                    for suffix in ("", "-journal"):
                        q = p.with_name(p.name + suffix)
                        if q.exists():
                            q.unlink()
        except (sqlite3.Error, OSError):
            return False

    def kept_payloads(self, rids):
        """(rid, stored payload) from the file, in file order. rids: rid -> record id; a payload of another record is not it."""
        if not any(rid in self.kept for rid in rids):
            return
        try:
            con = sqlite3.connect(path(self.league), timeout=5)
            try:
                for rid, rec, blob in con.execute("SELECT rid, rec, v FROM pay"):
                    if rid in rids and rids[rid] == rec:
                        yield rid, blob
            finally:
                con.close()
        except sqlite3.Error:
            return                                       # the rest is read from the store

    def stored_payloads(self, con, rids):
        cur = con.cursor()
        cur.row_factory = None
        for part in _parts(sorted(rids)):
            yield from cur.execute(f"SELECT rid, payload FROM records WHERE rid IN ({_marks(part)})", part).fetchall()

    # ------------------------------------------------------------------------------------------- reading the store
    def advance(self, con, ids, cut, top):
        """Bring this copy to (ids, cut) inside the caller's read transaction. -> False: only a full read can answer."""
        self.why = self._advance(con, frozenset(ids), cut, top)
        return self.why is None

    def _advance(self, con, ids, cut, top):
        if self.top is None:
            return self.why or "first read"
        if not ids <= self.events:
            return "wider slate"
        if cut < self.cut or top < self.top:
            return "earlier cut-off"
        cur = con.cursor()
        cur.row_factory = None
        row = cur.execute("SELECT record_id FROM records WHERE rid = ?", (self.top,)).fetchone()
        if self.anchor is None or row is None or row[0] != self.anchor:
            return "another store"
        league = self.league
        if self.cut < cut and cur.execute(
                "SELECT 1 FROM records INDEXED BY records_league WHERE kind='offer' AND league=? AND known_at>? AND "
                "known_at<=? AND rid<=? LIMIT 1", (league, self.cut, cut, self.top)).fetchone():
            return "row dated ahead"
        heads = {k: list(h) for k, h in self.heads.items() if h[3] in ids}
        # ---- new revisions (the rid range: see forward_read)
        latest, n = {}, 0
        for rid, source, key, rev, known in cur.execute(
                "SELECT rid, source, source_key, revision, known_at FROM records NOT INDEXED WHERE rid>? AND rid<=? AND "
                "kind='offer' AND league=? AND late=0", (self.top, top, league)):
            n += 1
            if n > DELTA_MAX:
                return "too many new rows"
            if known > cut:
                return "row dated ahead"
            if source in UNUSED:
                continue
            if rev > latest.get((source, key), (-1,))[0]:
                latest[source, key] = rev, rid
        fresh = {}
        for part in _parts(sorted(rid for _, rid in latest.values())):
            for r in cur.execute("SELECT rid, record_id, event_id, last_seen_at, "
                                 "COALESCE(last_source_updated_at, source_updated_at) FROM records WHERE rid IN "
                                 f"({_marks(part)})", part):
                if r[2] in ids:
                    fresh[r[0]] = r[1:]
        for k, (rev, rid) in latest.items():
            old = self.heads.get(k)
            if old is not None and old[0] >= rev:
                return "revision order"
            if rid in fresh:
                heads[k] = [rev, rid, *fresh[rid]]
            else:
                heads.pop(k, None)                       # moved to a game outside this slate
        # ---- new sightings of the rows kept
        by_rid = {h[1]: h for h in heads.values() if h[1] <= self.top}
        since, seen = _before(self.cut, minutes=MARGIN_MIN), []
        for source in sorted({k[0] for k, h in heads.items() if h[1] in by_rid}):
            seen.extend(r for r, in cur.execute(
                "SELECT rid FROM records INDEXED BY records_feed_seen WHERE kind='offer' AND platform=? AND "
                "coalesce(last_seen_at, observed_at)>=?", (source, since)) if r in by_rid)
        self._retime(cur, seen, by_rid)
        # ---- rows moved to the archive meanwhile (whole identities unseen for AFTER_H)
        from .. import archive
        hours = min(float(archive.AFTER_H) / 2, 24.0)
        edge = _before(cut, hours=hours)
        old = {h[2]: k for k, h in heads.items() if (h[4] or "") < edge}
        there = set()
        for part in _parts(sorted(old)):
            there.update(r for r, in cur.execute(
                f"SELECT record_id FROM records INDEXED BY records_rid WHERE record_id IN ({_marks(part)})", part))
        for rec, k in old.items():
            if rec in there:
                continue
            r = cur.execute(
                "SELECT revision, rid FROM records INDEXED BY records_current WHERE kind='offer' AND source=? AND "
                "source_key=? AND late=0 AND league=? AND known_at<=? ORDER BY revision DESC LIMIT 1",
                (*k, league, cut)).fetchone()
            r = r and cur.execute("SELECT revision, rid, record_id, event_id, last_seen_at, "
                                  "COALESCE(last_source_updated_at, source_updated_at) FROM records WHERE rid=?",
                                  (r[1],)).fetchone()
            if r and r[3] in ids:
                heads[k] = list(r)
            else:
                heads.pop(k)
        self._set(cur, heads, ids, cut, top)
        return None

    def _retime(self, cur, rids, by_rid):
        for part in _parts(sorted(rids)):
            for rid, seen, last in cur.execute(
                    "SELECT rid, last_seen_at, COALESCE(last_source_updated_at, source_updated_at) FROM records WHERE rid "
                    f"IN ({_marks(part)})", part):
                by_rid[rid][4:] = seen, last

    def _set(self, cur, heads, ids, cut, top):
        row = cur.execute("SELECT record_id FROM records WHERE rid = ?", (top,)).fetchone()
        self.heads, self.events, self.cut, self.top = heads, frozenset(ids), cut, top
        self.anchor = row[0] if row else None

    def full(self, con, ids, cut, top):
        """The same heads read from the store alone. -> False when board_read cannot answer it."""
        ids = frozenset(ids)
        if board_read.historical(con, self.league, cut):
            return False
        rids = board_read.heads(con, self.league, board_read.slate_rids(con, ids, cut), cut)
        if rids is None:
            return False
        cur = con.cursor()
        cur.row_factory = None
        heads = {}
        for part in _parts(rids):
            for r in cur.execute("SELECT source, source_key, revision, rid, record_id, event_id, last_seen_at, "
                                 "COALESCE(last_source_updated_at, source_updated_at) FROM records WHERE rid IN "
                                 f"({_marks(part)})", part):
                if r[5] in ids and r[0] not in UNUSED:
                    heads[r[0], r[1]] = list(r[2:])
        self._set(cur, heads, ids, cut, top)
        self.full_at = time.time()
        return True


class KeptWindow(Window):
    """forward_read.Window on a Slate: the first read of a run starts from the last run's copy, later ones from this one's."""

    def __init__(self, db, league):
        super().__init__(db, league)
        self.slate = None
        self.offers = {}                                 # rid -> OfferSnapshot
        self.given_up = False
        self.report = {"kept": 0, "full": 0, "checked": 0, "mismatch": 0}
        self.why = None

    def _snapshot_read(self, ids, cut):
        try:
            if self._from_slate(frozenset(ids), cut):
                return
        except Exception as e:                           # noqa: BLE001 - whatever is wrong with the copy, the store answers
            self.why = f"{type(e).__name__}: {str(e)[:120]}"
        # the previous window from here on, from nothing: its own catch-up must not start from this one's rows
        self.given_up, self.slate, self.offers, self.stamp, self.top = True, None, {}, None, None
        self.rows, self.by_id, self.heads = [], {}, {}
        super()._snapshot_read(ids, cut)

    def _from_slate(self, ids, cut):
        if self.given_up:
            return False                                 # this run already reads the previous way
        first = self.slate is None
        self.db.execute("BEGIN")
        try:
            top = self.db.execute("SELECT MAX(rid) FROM records").fetchone()[0] or 0
            stamp = (self.db.total_changes, self.db.execute("PRAGMA main.data_version").fetchone()[0])
            if not top:
                return False
            s = self.slate
            if first:
                s = Slate(self.league)
                s.load()
            due = first and s.full_at is not None and not 0 <= time.time() - s.full_at < FULL_EVERY_H * 3600
            ok = s.advance(self.db, ids, cut, top)
            if ok and due:                               # the safety net: a full read now and then, compared
                f = Slate(self.league)
                if f.full(self.db, ids, cut, top):
                    self.report["checked"] = 1
                    self.report["mismatch"] = sum(1 for k in f.heads.keys() | s.heads.keys()
                                                  if f.heads.get(k) != s.heads.get(k))
                    f.kept = s.kept
                    s, ok = f, True
                    self.report["full"] += 1
            elif not ok:
                self.why = s.why
                kept = {} if s.why == "another store" else s.kept
                s = Slate(self.league)
                if not s.full(self.db, ids, cut, top):
                    return False
                s.kept = kept
                self.report["full"] += 1
            else:
                self.report["kept"] += 1
            if self.platforms is not None:
                s.heads = {k: h for k, h in s.heads.items() if k[0] in self.platforms}
            self._fill(s, stamp, first)
            return True
        finally:
            self.db.rollback()                           # nothing was written: this only ends the view

    def _fill(self, s, stamp, first):
        want = {h[1]: h[2] for h in s.heads.values()}
        whose = {h[1]: k for k, h in s.heads.items()}
        offers = {rid: o for rid, o in self.offers.items() if rid in want}
        blobs, need = {}, {r: rec for r, rec in want.items() if r not in offers}
        for kept in (True, False):
            for rid, blob in (s.kept_payloads(need) if kept else s.stored_payloads(self.db, need)):
                try:
                    o = board_read.record(store._unpack(blob))
                    if kept and o.identity() != whose[rid]:
                        raise ValueError("another offer")
                except Exception:                        # noqa: BLE001 - a damaged kept payload is read from the store
                    if not kept:
                        raise
                    s.kept.pop(rid, None)
                    continue
                offers[rid] = o
                if first and s.kept.get(rid) != want[rid]:
                    blobs[rid] = want[rid], blob
            need = {r: rec for r, rec in want.items() if r not in offers}
        if need:
            raise sqlite3.DatabaseError("a current offer row disappeared inside one read view")
        if first and s.save(blobs):
            s.kept.update((rid, b[0]) for rid, b in blobs.items())
        self.slate, self.offers, self.stamp, self.events, self.top = s, offers, stamp, set(s.events), s.top
        self.rows = [(h[2], offers[h[1]]) for _, h in sorted(s.heads.items(), key=lambda kv: kv[0])]
        self.by_id = {h[2]: (h[4], h[5] or offers[h[1]].source_updated_at) for h in s.heads.values()}

    def only(self, platforms):
        super().only(platforms)
        if self.slate is not None:
            self.slate.heads = {k: h for k, h in self.slate.heads.items() if k[0] in self.platforms}
            keep = {h[1] for h in self.slate.heads.values()}
            self.offers = {rid: o for rid, o in self.offers.items() if rid in keep}


def open_window(db, league):
    """KeptWindow when the store and the switches allow it, else forward_read's own answer (Window or None)."""
    from . import forward_read
    window = forward_read.open_window(db, league)
    if window is not None and forward_read.delta_on() and ready(db):
        return KeptWindow(db, league)
    return window


def current(con, league, event_ids, now):
    """{record id: rid} of every current offer of these games from the kept copy, brought up to date - what
    pipeline.current_offer_ids reads from the store. None = read it there. Nothing is saved."""
    try:
        return _current(con, league, event_ids, now)
    except Exception:                                    # noqa: BLE001 - publishing never depends on this cache
        return None


def _current(con, league, event_ids, now):
    if not ready(con) or con.in_transaction:
        return None
    s, ids = Slate(league), frozenset(event_ids)
    if not s.load() or not 0 <= time.time() - s.full_at < FULL_EVERY_H * 3600 + 3600:
        return None
    con.execute("BEGIN")
    try:
        top = con.execute("SELECT MAX(rid) FROM records").fetchone()[0] or 0
        if con.execute("SELECT 1 FROM records INDEXED BY records_league WHERE kind='offer' AND league=? AND known_at>? "
                       "LIMIT 1", (league, now)).fetchone() or not s.advance(con, ids, now, top):
            return None                                  # current_offer_ids has no cut-off: a row dated ahead counts there
        return {h[2]: h[1] for h in s.heads.values()}
    finally:
        con.rollback()
