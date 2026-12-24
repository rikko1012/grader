"""em-1 (jobs-1223): per game, how many settlement and forecast records the store holds, their newest rid and rid sum -
kept between runs, so a run reads only the rows stored since the last one.

WHY. results-public and results-ledger ask the same question on every run: which games changed? Both answered it by
walking the event index of every settled game of the season (live 2026-12-23: 81 s of game lists + 86 s of signatures in
one results-public run with 0 of 135 parts to read; 24 s + 17 s in a results-ledger run with nothing to do).

WHY IT IS EXACT. Every job only ever ADDS settlement and forecast records to the NBA / NFL store (corrections are new
revisions, the archive moves offers only - store.archived_kinds is empty) and rid is AUTOINCREMENT: never reused, and one
writer at a time commits, so every rid up to the newest one seen is there. The one script that deletes settlements, run by
hand (scripts/sports_exchange_rows.py), removes this file afterwards. The count, newest rid and rid sum of a game up to rid T,
plus the rows in (T, now], are the count, newest rid and rid sum now.

SAFETY NET. Everything is counted again from the store: every FULL_S; when the row at the kept newest rid is not the one
that stood there (another store; store.row_name); when the archive may hold one of the two kinds; on another VERSION; when the kept file cannot be read.
Each run also counts a few kept games again (CHECK_EVENTS, all in turn): one difference and everything is counted again.
SPORTS_EVENT_MARKS=0, or a file that cannot be written: read() answers None and the callers read the store as before.

File: <SPORTS_DATA_DIR>/event_marks.db (small: one row per game and kind)."""
from __future__ import annotations

import os
import sqlite3
import time

from . import config, store

VERSION = "em-2"            # em-2: the kept newest row's name
FILE = "event_marks.db"
KINDS = ("settlement", "forecast")
FULL_S = 24 * 3600
CHECK_EVENTS = 3
NONE = (0, None, None)
_SCHEMA = ("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
           "CREATE TABLE IF NOT EXISTS mark (kind TEXT NOT NULL, ev TEXT NOT NULL, n INTEGER NOT NULL, top INTEGER NOT "
           "NULL, tot INTEGER NOT NULL, PRIMARY KEY (kind, ev)) WITHOUT ROWID",
           "CREATE TABLE IF NOT EXISTS league (ev TEXT NOT NULL, lg TEXT NOT NULL, PRIMARY KEY (ev, lg)) WITHOUT ROWID")
_COUNT = ("SELECT COUNT(*), MAX(rid), SUM(rid) FROM main.records INDEXED BY records_event WHERE kind=? AND event_id=? "
          "AND rid<=?")


def on():
    return os.environ.get("SPORTS_EVENT_MARKS", "1").strip().lower() not in ("0", "false", "no", "off")


def path():
    return config.DATA_DIR / FILE


def text(mark):
    """The signature text both callers have always stored: "count:newest rid:rid sum"."""
    return "%s:%s:%s" % tuple(mark)


def settled_ids(con):
    """Every game id that holds a settlement, by one index seek each (never a walk of the settlement entries)."""
    out, last = [], ""
    while True:
        last = con.execute("SELECT MIN(event_id) FROM main.records INDEXED BY records_event WHERE kind='settlement' AND "
                           "event_id > ?", (last,)).fetchone()[0]
        if last is None:
            return out
        out.append(last)


def of_league(ids, league):
    """The ids `LIKE '<league>:%'` picks (LIKE ignores ASCII case)."""
    low = league + ":"
    return [x for x in ids if x[:len(low)].lower() == low]


class Marks:
    def __init__(self, con, db):
        self.con, self.db, self.top, self.stats = con, db, 0, {}

    def _meta(self, k):
        r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r[0] if r else None

    def _set(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, str(v)))

    def _count(self, kind, ev, top):
        return tuple(self.con.execute(_COUNT, (kind, ev, top)).fetchone())

    def _kept(self, top, now):
        """The kept newest rid, or None: count again."""
        if self._meta("version") != VERSION:
            return None
        kept, full = int(self._meta("top")), float(self._meta("full_at"))
        if not 0 <= now - full < FULL_S or kept > top or self._meta("name") != str(store.row_name(self.con, kept)):
            return None
        after = self._meta("checked") or ""
        rows = self.db.execute("SELECT kind, ev, n, top, tot FROM mark WHERE kind || ':' || ev > ? ORDER BY kind, ev "
                               "LIMIT ?", (after, CHECK_EVENTS)).fetchall()
        for kind, ev, *mark in rows:
            if self._count(kind, ev, kept) != tuple(mark):
                self.stats["differs"] = ev
                return None
        self._set("checked", f"{rows[-1][0]}:{rows[-1][1]}" if len(rows) == CHECK_EVENTS else "")
        return kept

    def refresh(self, now=None):
        now = time.time() if now is None else now
        t0 = time.monotonic()
        top = self.con.execute("SELECT COALESCE(MAX(rid), 0) FROM main.records").fetchone()[0]
        try:
            kept = self._kept(top, now)
        except (TypeError, ValueError):
            kept = None
        if kept is None:
            for t in ("mark", "league", "meta"):
                self.db.execute(f"DELETE FROM {t}")
            for ev in settled_ids(self.con):
                m = self._count("settlement", ev, top)
                if m[0]:
                    self.db.execute("INSERT INTO mark VALUES ('settlement',?,?,?,?)", (ev, *m))
            self._set("version", VERSION)
            self._set("full_at", now)
            self.stats["full"] = True
        else:
            new = {}
            for rid, kind, ev in self.con.execute(
                    "SELECT rid, kind, event_id FROM main.records NOT INDEXED WHERE rid>? AND rid<=? AND kind IN "
                    "('settlement','forecast')", (kept, top)):
                if ev is not None:
                    n, newest, tot = new.get((kind, ev), (0, 0, 0))
                    new[(kind, ev)] = (n + 1, max(newest, rid), tot + rid)
            for (kind, ev), (n, newest, tot) in new.items():
                hit = self.db.execute("UPDATE mark SET n=n+?, top=MAX(top,?), tot=tot+? WHERE kind=? AND ev=?",
                                      (n, newest, tot, kind, ev)).rowcount
                if not hit and kind == "settlement":    # a forecast mark is counted when it is first asked for
                    self.db.execute("INSERT INTO mark VALUES (?,?,?,?,?)", (kind, ev, n, newest, tot))
            self.stats["new_rows"] = sum(v[0] for v in new.values())
        self._set("top", top)
        self._set("name", store.row_name(self.con, top))
        self.top = top
        self.stats["refresh_s"] = round(time.monotonic() - t0, 2)
        return self

    def mark(self, kind, ev):
        """(count, newest rid, rid sum) of the game's records of this kind; (0, None, None) for none."""
        r = self.db.execute("SELECT n, top, tot FROM mark WHERE kind=? AND ev=?", (kind, ev)).fetchone()
        if r is not None:
            return tuple(r)
        if kind == "settlement":
            return NONE
        m = self._count(kind, ev, self.top)
        if m[0]:
            self.db.execute("INSERT INTO mark VALUES (?,?,?,?,?)", (kind, ev, *m))
        return m

    def has_forecast(self, ev, league):
        """Does the game hold a forecast of this league? A yes is kept (nothing is deleted), a no is asked again."""
        if self.db.execute("SELECT 1 FROM league WHERE ev=? AND lg=?", (ev, league)).fetchone():
            return True
        yes = self.con.execute("SELECT 1 FROM main.records INDEXED BY records_event WHERE kind='forecast' AND "
                               "event_id=? AND league=? LIMIT 1", (ev, league)).fetchone() is not None
        if yes:
            self.db.execute("INSERT INTO league VALUES (?,?)", (ev, league))
        return yes

    def events(self, league):
        """The settled games of the league that hold a forecast of it, sorted."""
        ids = [r[0] for r in self.db.execute("SELECT ev FROM mark WHERE kind='settlement' ORDER BY ev")]
        return [ev for ev in of_league(ids, league) if self.has_forecast(ev, league)]


def read(con, league, stats=None):
    """{game: (settlement mark, forecast mark)} as text, in game order, of the league's settled games that hold a
    forecast of it - or None: the caller reads the store as before. The kept file is saved before this returns."""
    if not on():
        return None
    db = None
    try:
        if set(KINDS) & store.archived_kinds(con) or not any(
                r[1] == "records_event" for r in con.execute("PRAGMA main.index_list('records')")):
            return None
        path().parent.mkdir(parents=True, exist_ok=True)
        for again in (False, True):
            try:
                db = sqlite3.connect(str(path()), timeout=5, isolation_level=None)
                for ddl in _SCHEMA:
                    db.execute(ddl)
                db.execute("BEGIN IMMEDIATE")
                m = Marks(con, db).refresh()
                out = {ev: (text(m.mark("settlement", ev)), text(m.mark("forecast", ev))) for ev in m.events(league)}
                db.execute("COMMIT")
                if stats is not None:
                    stats.update(m.stats)
                return out
            except sqlite3.DatabaseError as e:
                if again or db is None or not any(x in str(e) for x in ("not a database", "malformed", "no such column")):
                    raise
                db.close()
                for suffix in ("", "-wal", "-shm", "-journal"):     # a damaged file of ours: made again once
                    try:
                        os.unlink(str(path()) + suffix)
                    except OSError:
                        pass
    except (sqlite3.Error, OSError):
        return None
    finally:
        if db is not None:
            db.close()                                  # an unfinished transaction is rolled back
