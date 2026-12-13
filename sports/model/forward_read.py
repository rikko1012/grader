"""Reuse a verified, unchanged NBA/NFL quote set only within one pre-write pass.

No cross-request cache. A different DB connection writing, any write on this
connection, a wider scope, or a newly eligible revision invalidates the window.
"""

import os
import sqlite3

from .. import slate_read, store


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
            self.rows = []
            self.by_id = {}
            self.stamp = None
            before = self._stamp()
            data, _ = slate_read.current(self.db, self.league, ids, cut, forward=True)
            self.rows = [(rid, o) for rid, o, meta in data]
            if before is not None and self._stamp() == before:
                self.stamp = before
                self.events = ids
                self.by_id = {rid: (m["last_seen_at"], m["last_source_updated_at"]) for rid, _, m in data}
        self.cut = cut
        return [(rid, o) for rid, o in self.rows if o.event_id in ids]

    def times(self, rid):
        if rid in self.by_id:
            return self.by_id[rid]
        # A write while reading: retain the per-quote lookup.
        meta = store.row_meta(self.db, rid)
        return meta.get("last_seen_at"), meta.get("last_source_updated_at")
