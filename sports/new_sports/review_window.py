"""Private forecast review. One small, time-limited read window per journal."""

from collections import deque
from contextlib import closing, ExitStack
import json
import sqlite3
import time

from forecast_feedback import opportunity as op
from . import forecast, receipt_archive, settle

WINDOW = 128
TOTAL = 192


def _fair(rows):
    """Give each sport a turn, oldest check first, even after a restart."""
    slots = sorted(rows.values(), key=lambda q: q[0][:2])
    while slots:
        for q in slots:
            yield q.popleft()
        slots = [q for q in slots if q]


def ready(folder, cutoff, deadline):
    """Bound the search as well as the results. Reserve one turn in four for revisions."""
    if not (folder / op.FILE).is_file() or time.monotonic() >= deadline:
        return
    first, review = {}, {}
    with closing(op.reader(folder)) as con:
        con.execute("BEGIN")
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        for sport in forecast.NEW_SPORTS:
            if not op.on(sport):
                continue
            if time.monotonic() >= deadline:
                return
            for ref, checked, start, linked in con.execute(
                """SELECT p.ref,p.checked,p.start,
                          EXISTS(SELECT 1 FROM results r INDEXED BY latest WHERE r.ref=p.ref)
                   FROM pending p INDEXED BY due
                   WHERE p.sport=? AND p.checked<=? AND p.start<=?
                   ORDER BY p.checked,p.start LIMIT ?""",
                (sport, cutoff - 1800, cutoff, WINDOW),
            ):
                group = review if linked else first
                group.setdefault(sport, deque()).append((checked, start, sport, ref))
        missing, revisits = _fair(first), _fair(review)
        for i in range(TOTAL):
            if time.monotonic() >= deadline:
                return
            a, b = (revisits, missing) if i % 4 == 3 else (missing, revisits)
            item = next(a, None) or next(b, None)
            if not item:
                return
            _, _, sport, ref = item
            raw, = con.execute("SELECT locator FROM pending WHERE ref=? AND sport=?", (ref, sport)).fetchone()
            yield sport, ref, json.loads(raw)


class Sources(ExitStack):
    """Connections, one settlement view, and at most eight exact as-of game reads.

    Nothing survives a worker pass. A newly arrived correction is visible on
    the next check. No pregame features, grades or resulting values are cached.
    """

    def __init__(self, root, deadline):
        super().__init__()
        self.root = root
        self.deadline = deadline
        self.events = {}
        self.readers = {}

    def _reader(self, path):
        if path not in self.readers:
            con = self.enter_context(closing(sqlite3.connect(
                path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.02)))
            con.set_progress_handler(lambda: int(time.monotonic() >= self.deadline), 1000)
            con.execute("BEGIN")
            self.readers[path] = con
        return self.readers[path]

    def latest(self, key):
        path = self.root / settle.DB_NAME
        db = self._reader(path)
        row = db.execute(
            """SELECT id,seq,status,payload FROM receipts INDEXED BY receipt_latest
               WHERE offer_key=? ORDER BY seq DESC LIMIT 1""", (key,)).fetchone()
        old = receipt_archive.latest_archived_receipt(db, path, key)
        if old and (not row or row[1] < old[1]):
            row = old
        if not row:
            return None
        return dict(json.loads(row[3]), id=row[0])

    def forecasts(self):
        return self._reader(self.root / forecast.DB_NAME)

    def event(self, path, sport, event, as_of):
        key = (path, sport, event, as_of)
        if key not in self.events:
            observed = settle.event_rows(*key)
            if len(observed) > 180:
                return observed
            while self.events and (len(self.events) >= 8 or
                                   sum(map(len, self.events.values())) + len(observed) > 360):
                self.events.pop(next(iter(self.events)))
            self.events[key] = observed
        return self.events[key]
