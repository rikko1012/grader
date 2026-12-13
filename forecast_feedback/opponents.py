"""Prospective H1 projection audit. Private, bounded, no export to any grader.

The clock is the actual write time, never the time of a forecast being replayed.
A book has one observation per player, event, stat, period and model version.
The original line, model and opponent comparison are immutable. A correction
to a settlement adds a new revision. A void removes the outcome from scoring.
"""

import hashlib
import json
import math
import os
import shutil
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from history_point import opponent_mean

FILE = "opponent-forward-v1.db"
CAP = 16 * 1024**2
CONTROL = "SCOUT_H2H_TRIALS"
# Only the cohorts with a prior screen. No extrapolation to other markets.
ELIGIBLE = {
    "lol": {(s, p) for s in ("kills", "deaths", "assists", "kills_assists") for p in ("map1", "maps1_2")}
    | {("kills_assists", "maps1_3")},
    "dota": {(s, "maps1_2") for s in ("kills", "deaths", "assists", "ud_fantasy")},
    "nhl": {("hits", "full_game")},
    "valorant": {("deaths", "maps1_2")},
}


def on():
    return os.getenv(CONTROL, "1") != "0" and os.getenv("SCOUT_SETTLED_FEEDBACK", "1") != "0"


def key(*parts):
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    ).digest()[:16]


def ts(v):
    x = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    if x.tzinfo is None:
        raise ValueError("time must have offset")
    return x.timestamp()


def number(v):
    return type(v) in (float, int) and math.isfinite(v)


def sample(event, opponent, games, made):
    """games are completed, exact stat and period, already matched by team ID.
    (id, start, available_at, total). No ambiguous duplicates, no same event.
    A known zero sample is logged as an unchanged control.
    """
    if not event or not opponent or str(opponent).lower() in ("?", "unknown", "none", "tbd", "tba", "0"):
        raise ValueError("missing opponent")
    when = ts(made)
    seen = {str(event)}
    rows = []
    for eid, start, known, v in games:
        if not eid or str(eid) in seen or not number(v):
            raise ValueError("unverified meeting")
        t, k = ts(start), ts(known)
        if not t < k <= when:
            raise ValueError("unavailable result")
        seen.add(str(eid))
        rows.append((t, str(eid), k, v))
    rows = sorted(rows, reverse=True)[:10]
    return (len(rows), sum(r[-1] for r in rows), key(opponent, rows))


def forecast(
    *, sport, platform, stat, period, event, player, version, ref, line, base, made, start, meetings
):
    if (stat, period) not in ELIGIBLE.get(sport, ()) or platform not in ("prizepicks", "underdog"):
        raise ValueError("outside campaign")
    if not all((event, player, version, ref)) or not number(line) or not number(base):
        raise ValueError("unverified forecast")
    first, lock = ts(made), ts(start)
    if first >= lock:
        raise ValueError("late forecast")
    n, total, evidence = meetings
    h = opponent_mean(base, total, n) if n else base
    if not number(h) or type(n) is not int or not 0 <= n <= 10 or not number(total) or (not n and total):
        raise ValueError("invalid historical support")
    group = (sport, platform, stat, period, str(version))
    return (
        key(*group, event, player),
        key(sport, ref),
        key(sport, event),
        json.dumps(group),
        first,
        lock,
        line,
        base,
        h,
        n,
        total,
        evidence,
    )


def resolved(sport, ref, actual, stamp):
    if not ref or (actual is not None and not number(actual)):
        raise ValueError("invalid result")
    return (key(sport, ref), actual, ts(stamp))


def _schema(db):
    size = db.execute("PRAGMA page_size").fetchone()[0]
    db.execute("PRAGMA max_page_count=" + str(CAP // size))
    db.execute("""CREATE TABLE IF NOT EXISTS frozen (
        k BLOB PRIMARY KEY, ref BLOB UNIQUE, event BLOB, labels TEXT, made REAL, start REAL,
        line REAL, base REAL, adjusted REAL, n INTEGER, total REAL, evidence BLOB, captured REAL
        ) WITHOUT ROWID""")
    db.execute("""CREATE TABLE IF NOT EXISTS results (
        id INTEGER PRIMARY KEY, ref BLOB NOT NULL, actual REAL, known REAL, observed REAL
        )""")
    db.execute("CREATE INDEX IF NOT EXISTS last_result ON results(ref,id DESC)")
    db.execute("""CREATE TABLE IF NOT EXISTS follow(
        ref BLOB PRIMARY KEY, kind TEXT, local_id TEXT, start REAL, checked REAL DEFAULT 0
        ) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS due ON follow(kind,checked,start)")
    db.execute("CREATE TABLE IF NOT EXISTS cursors(k TEXT PRIMARY KEY, pos INTEGER) WITHOUT ROWID")


def write(
    folder, predictions=(), outcomes=(), *, budget=0.075, clock=time.time, cursor=None, links=None, checked=()
):
    """Never delay model publication or open a database for an idle sport."""
    if not on() or not (predictions or outcomes or cursor or checked):
        return {}
    end = time.monotonic() + budget
    result = dict(saved=0, revisions=0, with_history=0)
    try:
        folder = Path(folder)
        path = folder / FILE
        if not predictions and not path.exists():
            return {}
        if shutil.disk_usage(folder).free < 512 * 1024**2:
            return {"error": "reserve"}
        with closing(sqlite3.connect(path, timeout=0.025)) as db, db:
            # sqlite3 does not start a transaction for DDL. One transaction
            # avoids six independent syncs on the first 75 ms capture, and a
            # failed setup cannot leave a partially initialized checkpoint.
            db.execute("BEGIN IMMEDIATE")
            _schema(db)
            # On recurring feeds record corrections first, so busy prediction
            # traffic cannot keep previously frozen offers open indefinitely.
            for ref, actual, known in outcomes:
                if time.monotonic() >= end:
                    result["partial"] = True
                    break
                at = clock()
                link = db.execute("SELECT start FROM frozen WHERE ref=?", (ref,)).fetchone()
                if not link or not link[0] < known <= at:
                    continue
                old = db.execute(
                    "SELECT actual,known FROM results WHERE ref=? ORDER BY id DESC LIMIT 1", (ref,)
                ).fetchone()
                if old and (old[0] == actual or old[1] > known):
                    continue
                db.execute(
                    "INSERT INTO results(ref,actual,known,observed) VALUES(?,?,?,?)", (ref, actual, known, at)
                )
                result["revisions"] += 1
            for row in predictions:
                if time.monotonic() >= end:
                    result["partial"] = True
                    break
                at = clock()
                if not row[4] <= at < row[5]:
                    result["late"] = result.get("late", 0) + 1
                    continue
                if db.execute(
                    "INSERT OR IGNORE INTO frozen VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (*row, at)
                ).rowcount:
                    if links and row[1] in links:
                        kind, local_id = links[row[1]]
                        db.execute(
                            "INSERT INTO follow (ref,kind,local_id,start) VALUES(?,?,?,?)",
                            (row[1], kind, local_id, row[5]),
                        )
                    result["saved"] += 1
                    result["with_history"] += int(row[9] > 0)
            if checked and not result.get("partial"):
                db.executemany("UPDATE follow SET checked=? WHERE ref=?", [(clock(), r) for r in checked])
            if cursor and not result.get("partial"):
                db.execute(
                    "INSERT INTO cursors VALUES(?,?) ON CONFLICT(k) DO UPDATE SET pos=MAX(pos,excluded.pos)",
                    cursor,
                )
            result["bytes"] = (
                db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
            )
    except Exception as exc:
        return {"error": type(exc).__name__}
    return result


def due(folder, kind, at):
    path = Path(folder) / FILE
    if not on() or not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.025)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='follow'").fetchone():
            return []
        return db.execute(
            """SELECT ref,local_id FROM follow
            WHERE kind=? AND start<=? AND checked<=? ORDER BY checked,start LIMIT 96""",
            (kind, at, at - 600),
        ).fetchall()


def rows(path):
    """Local read-only review only. Each forecast appears once with its latest resolution."""
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
        db.row_factory = sqlite3.Row
        for r in db.execute("""SELECT f.labels, hex(f.event) AS event, f.start, f.line, f.base, f.adjusted,
                f.n, f.made, f.captured, hex(f.k) AS sample, a.actual, a.known, a.observed FROM frozen f LEFT JOIN results a ON a.id=(
                  SELECT id FROM results WHERE ref=f.ref ORDER BY id DESC LIMIT 1)
                WHERE f.made<=f.captured AND f.captured<f.start ORDER BY f.labels,f.start,f.event"""):
            yield dict(r)
