"""Reuse a verified, unchanged NBA/NFL quote set only within one pre-write pass.

No cross-request cache. A different DB connection writing, any write on this
connection, a wider scope, or a newly eligible revision makes the window catch up (below) or read again.

fwd-read-1217: an invalidated window is brought up to date from the rows written since, not read again. The books job writes
canonical.db during nearly every run, so one NBA run read and decoded the whole slate four times (~125 s each of a 900 s kill,
live 2026-12-16) and NFL was never reached. Offer rows are append-only (rid AUTOINCREMENT; store.py only moves last_seen_at /
last_source_updated_at in place, archive.py only deletes), so: the new rids give every changed identity, a deleted or unexpected
row falls back to the full read, and the times of every kept row are read again. Same rows, order and times as the full read
(tests/test_forward_read_1217.py). SPORTS_FORWARD_READ_DELTA=0: the full read each time.
"""

import os
import sqlite3

from .. import slate_read, store
from ..contracts import from_dict

BATCH = 400
DELTA_MAX = 20000                          # more new rows than this: one full read is cheaper


def delta_on():
    return os.getenv("SPORTS_FORWARD_READ_DELTA", "1").strip().lower() in ("1", "on", "true", "yes")


def open_window(db, league):
    if (
        league in ("nba", "nfl")
        and isinstance(db, sqlite3.Connection)
        and os.getenv("SPORTS_FORWARD_READ_1213", "1").strip().lower() in ("1", "on", "true", "yes")
    ):
        # Old or partially restored databases can lack the optional covering index.
        # Keep the reference reader active until all three indexes are present.
        indexes = {r[1] for r in db.execute("PRAGMA main.index_list(records)")}
        if {"records_event", "records_offer_seen", "records_league"} <= indexes:
            return Window(db, league)
    return None


class Window:
    def __init__(self, db, league):
        self.db = db
        self.league = league
        self.stamp = None
        self.rows = []
        self.by_id = {}
        self.events = set()
        self.cut = None
        self.heads = {}                    # (source, source_key) -> (record_id, rid, revision) of each kept row
        self.top = None                    # the highest rid the rows were read at
        self.full = self.delta = 0         # reads of each kind
        self.platforms = None              # only(): the apps still wanted

    def _stamp(self):
        if self.db.in_transaction:
            return None
        return (self.db.total_changes, self.db.execute("PRAGMA main.data_version").fetchone()[0])

    def _valid(self, ids, cut):
        if (
            self.stamp is None
            or not ids.issubset(self.events)
            or cut < self.cut
            or self._stamp() != self.stamp
        ):
            return False
        if self.cut < cut:
            # A future-dated observation can become eligible without a write.
            row = self.db.execute(
                "SELECT 1 FROM records INDEXED BY records_league WHERE kind='offer' AND league=? "
                "AND known_at>? AND known_at<=? LIMIT 1",
                (self.league, self.cut, cut),
            ).fetchone()
            if row or self._stamp() != self.stamp:
                return False
        return True

    def read(self, events, cut):
        ids = set(events)
        if not self._valid(ids, cut):
            if delta_on() and not self.db.in_transaction:
                self._snapshot_read(ids, cut)
            else:
                self._full_read(ids, cut)
        self.cut = cut
        return [(rid, o) for rid, o in self.rows
                if o.event_id in ids and (self.platforms is None or o.platform in self.platforms)]

    def _full_read(self, ids, cut):
        self.full += 1
        self.rows, self.by_id, self.heads = [], {}, {}
        self.stamp = self.top = None
        before = self._stamp()
        data, _ = slate_read.current(self.db, self.league, ids, cut, forward=True)
        self.rows = [(rid, o) for rid, o, meta in data]
        if before is not None and self._stamp() == before:
            self._keep(data, ids, before)

    def _keep(self, data, ids, stamp):
        self.stamp = stamp
        self.events = ids
        self.by_id = {rid: (m["last_seen_at"], m["last_source_updated_at"]) for rid, _, m in data}

    def _snapshot_read(self, ids, cut):
        """One read transaction: a write by the books job meanwhile is simply not in this view, and the next read adds it."""
        self.db.execute("BEGIN")
        try:
            top = self.db.execute("SELECT MAX(rid) FROM records").fetchone()[0] or 0
            stamp = (self.db.total_changes, self.db.execute("PRAGMA main.data_version").fetchone()[0])
            if self._catch_up(ids, cut, top, stamp):
                return
            self.full += 1
            self.rows, self.by_id, self.heads = [], {}, {}
            self.stamp = self.top = None
            data, _ = slate_read.current(self.db, self.league, ids, cut, forward=True)
            self.rows = [(rid, o) for rid, o, meta in data]
            self._keep(data, ids, stamp)
            self._index(data, top)
        finally:
            self.db.rollback()                                     # nothing was written: this only ends the view

    def only(self, platforms):
        """Release every other book's rows; later reads return these platforms only."""
        self.platforms = frozenset(platforms)
        self.heads = {k: v for k, v in self.heads.items() if v[3].platform in self.platforms}
        self.rows = [x for x in self.rows if x[1].platform in self.platforms]
        keep = {rid for rid, _ in self.rows}
        self.by_id = {rid: t for rid, t in self.by_id.items() if rid in keep}

    def times(self, rid):
        if rid in self.by_id:
            return self.by_id[rid]
        # A write while reading: retain the per-quote lookup.
        meta = store.row_meta(self.db, rid)
        return meta.get("last_seen_at"), meta.get("last_source_updated_at")

    def _index(self, data, top):
        """Remember which database row each kept offer is. Any gap: no catch-up, the next change is a full read."""
        found, ids = {}, [key for key, _, _ in data]
        for i in range(0, len(ids), BATCH):
            part = ids[i:i + BATCH]
            found.update((r[0], (r[1], r[2])) for r in self.db.execute(
                f"SELECT record_id,source,rid FROM records WHERE record_id IN ({','.join('?' * len(part))})", part))
        heads = {(found[key][0], m["source_key"]): (key, found[key][1], m["revision"], o) for key, o, m in data if key in found}
        if len(heads) == len(data):
            self.heads, self.top = heads, top

    def _catch_up(self, ids, cut, top, stamp):
        """Apply every offer row written since the last read. False = not provably the same as a full read."""
        if self.stamp is None or self.top is None or not ids.issubset(self.events) or cut < self.cut:
            return False
        db, league = self.db, self.league
        if self.cut < cut and db.execute(
                "SELECT 1 FROM records INDEXED BY records_league WHERE kind='offer' AND league=? AND known_at>? AND known_at<=? "
                "AND rid<=? LIMIT 1", (league, self.cut, cut, self.top)).fetchone():
            return False                                           # a row dated ahead of the last read became current
        # NOT INDEXED = the rid range. Left to choose, SQLite walked every stored offer of every league in records_offer_seen
        # to find these few rows (52.6 s cold / 5.5 s cached on a 0.4M row store, 0.06 / 0.005 s with it) - twice per league and run.
        new = db.execute("SELECT rid,source,source_key,revision,known_at FROM records NOT INDEXED WHERE rid>? AND rid<=? "
                         "AND kind='offer' AND league=? AND late=0 LIMIT ?", (self.top, top, league, DELTA_MAX + 1)).fetchall()
        if len(new) > DELTA_MAX or any(r[4] > cut for r in new):
            return False
        heads, latest, fresh = dict(self.heads), {}, {}
        for rid, source, key, rev, _ in new:
            k = source, key
            if rev > latest.get(k, (-1,))[0]:
                latest[k] = rev, rid
        rids = sorted(rid for _, rid in latest.values())
        for i in range(0, len(rids), BATCH):
            part = rids[i:i + BATCH]
            for r in db.execute(f"SELECT rid,record_id,payload FROM records WHERE rid IN ({','.join('?' * len(part))})", part):
                fresh[r[0]] = r[1], from_dict(store._unpack(r[2]))
        for k, (rev, rid) in latest.items():
            old = heads.get(k)
            if old is not None and old[2] >= rev:
                return False                                       # revisions only grow: anything else is read again
            key, offer = fresh[rid]
            if offer.event_id in self.events and (self.platforms is None or offer.platform in self.platforms):
                heads[k] = key, rid, rev, offer
            else:
                heads.pop(k, None)                                 # moved to a game outside this slate
        times, kept = {}, sorted(v[1] for v in heads.values())
        for i in range(0, len(kept), BATCH):
            part = kept[i:i + BATCH]
            for r in db.execute(f"SELECT record_id,last_seen_at,last_source_updated_at,source_updated_at FROM records "
                                f"WHERE rid IN ({','.join('?' * len(part))})", part):
                times[r[0]] = r[1], r[2] or r[3]
        if len(times) != len(heads):
            return False                                           # a kept row was archived meanwhile
        for key, _, _, offer in heads.values():
            if not times[key][1]:                                  # slate_read's fallback for rows from before that column
                times[key] = times[key][0], offer.source_updated_at
        self.heads, self.top, self.stamp, self.by_id = heads, top, stamp, times
        self.rows = [(heads[k][0], heads[k][3]) for k in sorted(heads)]
        self.delta += 1
        return True
