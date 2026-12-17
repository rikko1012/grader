"""Short, restartable reads of the soccer/tennis stores for lossless archive work.

The cursor is a work hint only, never a forecast key or a claim that a row was
archived. New checks, corrections and rows moved by a repack are seen on the
next sweep. Payloads must still pass the existing archive checks.
"""
import os
import time


def enabled():
    return os.environ.get("SPORTS_PAGED_UPKEEP_1217", "1") == "1"


# Bound the number of *inspected* rows, including ineligible and already slim
# rows. LIMIT on a sorted JSON predicate alone can still read the entire store.
PAGE = 96
BATCH = 384
_TABLE = {"forecasts": "forecasts", "learning": "predictions", "runtime": "predictions"}
_QUERY = {
    "forecasts": """SELECT f.id,f.offer_key,f.competition,f.event_id,f.start,f.payload
        FROM forecasts f NOT INDEXED
        WHERE f.rowid>? AND f.rowid<=? AND f.start<?
          AND EXISTS (SELECT 1 FROM checked k WHERE k.event_key=f.competition||'|'||f.event_id)
          AND json_extract(f.payload,'$.archived') IS NULL ORDER BY f.rowid""",
    "learning": """SELECT id,competition,event_id,player_id,stat,scope,start_at,made_at,payload
        FROM predictions p NOT INDEXED
        WHERE p.rowid>? AND p.rowid<=? AND p.start_at<?
          AND EXISTS (SELECT 1 FROM reviews r WHERE r.prediction_id=p.id)
          AND json_extract(payload,'$.archived') IS NULL ORDER BY p.rowid""",
    "runtime": """SELECT * FROM predictions NOT INDEXED
        WHERE rowid>? AND rowid<=? AND json_extract(payload,'$.archived') IS NOT NULL
          AND coalesce(json_extract(payload,'$.storage_version'),0)<2 ORDER BY rowid""",
}


class Scan:
    """One row per store and stage. A frozen end prevents starvation on a growing feed."""

    def __init__(self, db, name, deadline, cutoff=None):
        self.db, self.name, self.deadline = db, name, deadline
        self.args = () if name == "runtime" else (cutoff,)
        self.table = _TABLE[name]
        self.examined = 0
        db.execute("""CREATE TABLE IF NOT EXISTS maintenance_progress (
            stage TEXT PRIMARY KEY, last_row INTEGER NOT NULL, end_row INTEGER NOT NULL)""")
        row = db.execute("SELECT last_row,end_row FROM maintenance_progress WHERE stage=?", (name,)).fetchone()
        end = db.execute(f"SELECT max(rowid) FROM {self.table}").fetchone()[0] or 0
        self.last, self.end = (tuple(row) if row and 0 < row[0] < row[1] <= end else (0, end))
        self.stop = self.last
        self.until = deadline - min(.22, .20 * max(0., deadline - time.monotonic()))

    def take(self):
        """Read contiguous pages, stopping before the time needed for an atomic write."""
        data = []
        self.stop = self.last
        size = PAGE if self.name == "runtime" else BATCH
        while self.stop < self.end and len(data) + PAGE <= size and time.monotonic() < self.until:
            keys = self.db.execute(
                f"SELECT rowid FROM {self.table} NOT INDEXED WHERE rowid>? AND rowid<=? ORDER BY rowid LIMIT ?",
                (self.stop, self.end, PAGE)).fetchall()
            if not keys:
                self.stop = self.end
                break
            upper = keys[-1][0]
            data.extend(self.db.execute(_QUERY[self.name], (self.stop, upper, *self.args)))
            self.examined += len(keys)
            self.stop = upper
            # An interrupted verification, or multiple archive parts in a
            # single page, must not require rereading all empty pages.
            if not data:
                self.last = upper
        return data

    def accepted(self):
        # Only called after a verified archive + commit or a page with no work.
        self.last = self.stop

    def finish(self):
        if self.last != 0:
            pair = (self.last, self.end) if self.last < self.end else (0, 0)
            with self.db:
                self.db.execute("INSERT INTO maintenance_progress VALUES (?,?,?) "
                                "ON CONFLICT(stage) DO UPDATE SET last_row=excluded.last_row,end_row=excluded.end_row",
                                (self.name, *pair))
        return {"scanned": self.examined, "complete": self.last >= self.end}



def compact_forecasts(sport, now=None, budget_s=4, days=None):
    """Use the frozen model's archive policy, encoding and eligibility.

    The model file is also used in live forecast fingerprints. Keep the
    maintenance changes here so that no live forecast version changes.
    """
    import json
    from contextlib import closing
    from datetime import timedelta
    from . import expansion_forecasts as fc, expansion_archive as xa
    from .contracts import now_utc, parse_utc

    if days is None:
        days = fc.SLIM_AFTER_DAYS
    if not (fc.boards.root(sport) / "forecasts.db").exists():
        # Empty installations bootstrap the store through the model owner.
        return fc.compact(sport, now, budget_s=budget_s, days=days)
    now = now or now_utc()
    t0 = time.monotonic()
    if fc.storage(sport)['live_mb'] >= 0.5 * fc.MAX_BYTES / 1048576:
        days = min(days, 1)             # past half the cap, slim checked events after one day
    cutoff = (parse_utc(now) - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')
    adir = fc.boards.root(sport)/'archive'/'forecasts'
    out = {'rows': 0, 'parts': 0}
    cols = ('id', 'offer_key', 'competition', 'event_id', 'start', 'payload')
    with closing(fc.connect(sport)) as c:
        c.execute('CREATE TABLE IF NOT EXISTS checked(event_key TEXT PRIMARY KEY, at TEXT)')
        xa.ensure(c)
        c.commit()
        out['leftovers_removed'] = xa.remove_leftovers(c, adir, 'forecasts')
        sweep = (Scan(c, 'forecasts', t0 + budget_s, cutoff)
                 if enabled() and time.monotonic() < t0 + budget_s else None)
        while time.monotonic() - t0 < budget_s:
            if sweep is not None:
                rows = sweep.take()
            else:
                rows = c.execute('''SELECT f.id,f.offer_key,f.competition,f.event_id,f.start,f.payload FROM forecasts f
                    JOIN checked k ON k.event_key=f.competition||'|'||f.event_id
                    WHERE f.start<? AND json_extract(f.payload,'$.archived') IS NULL ORDER BY f.start,f.id LIMIT 2000''',
                                 (cutoff,)).fetchall()
            if not rows:
                if sweep is not None:
                    sweep.accepted()
                break
            rows = [tuple(r) for r in rows]
            name = xa.next_name(c, adir, 'forecasts')
            res = xa.archive_part(c, adir, 'forecasts', 'forecasts', cols, rows,
                                  'UPDATE forecasts SET payload=? WHERE id=? AND payload=?',
                                  [(fc.encode(fc.slim(json.loads(r[5]), name)), r[0], r[5]) for r in rows],
                                  key_col='start')
            out['rows'] += res['rows']
            out['parts'] += 1
            if sweep is not None:
                sweep.accepted()
        if sweep is not None:
            out['scan'] = sweep.finish()
        out['archived'] = xa.stats(c)
    out['seconds'] = round(time.monotonic()-t0, 2)
    return out
