"""Pregame point-forecast trials. Private worker writes only, no member reader.

One frozen first quote per model pair and offer. Results are distinct, append-only
revisions from native grading jobs. No service, HTTP client or fitting dependency.
All model choices are hypotheses, never permission to stake or to change grades.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import sqlite3
import time
import zlib
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

FILE = "opportunity-1214.db"
CAP = 48 * 1024**2
MIN_FREE = 512 * 1024**2
PROTOCOL = "cec2c266cae174bf7f5f1890b27a013936c75f292201000190ed7a899691b65b"
REGISTERED = "2026-12-14T15:09:52Z"
IDENTITY = ("sport", "event", "player", "stat", "period", "platform", "offer", "revision")
GROUP = ("sport", "stat", "period", "platform", "version", "candidate_version")
SPORTS = {"cbb", "cfb", "wnba", "mlb", "nhl", "valorant", "cod", "cs2", "lol", "dota", "soccer", "tennis"}


def on(sport=None):
    return (os.getenv("SCOUT_OPPORTUNITY_TRIALS", "1") != "0"
            and os.getenv("SCOUT_SETTLED_FEEDBACK", "1") != "0"
            and (not sport or os.getenv("SCOUT_OPPORTUNITY_" + sport.upper(), "1") != "0"))


def now():
    return datetime.now(timezone.utc).isoformat()


def ts(iso):
    dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("timezone required")
    return dt.timestamp()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def number(v):
    return type(v) in (int, float) and math.isfinite(v)


def encode(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def digest(obj):
    return hashlib.sha256(encode(obj)).hexdigest()


def version(name, *files):
    """Content identity across Linux workers and Windows review checkouts."""
    h = hashlib.sha256(PROTOCOL.encode())
    for path in files:
        h.update(hashlib.sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).digest())
    return name + "@" + h.hexdigest()[:20]


def estimate(value, **facts):
    if not number(value):
        raise ValueError("non-finite forecast")
    return {"candidate": round(value, 6), "evidence": facts}


def skip(reason, **facts):
    return {"candidate": None, "missing": reason, "evidence": facts}


def _text(x):
    if type(x) not in (str, int) or str(x).strip().lower() in ("", "none", "unknown", "null", "?"):
        raise ValueError("missing identity")
    return str(x)


def prediction(*, sport, event, player, stat, period, platform, offer, revision, line,
               base, model, variant, baseline_at, known, start, ref, result, locator=None, quote=None):
    """Only call with a native pregame receipt and exactly matching source."""
    if sport not in SPORTS or not ref or not number(base) or not number(line):
        raise ValueError("unsupported forecast")
    if not ts(REGISTERED) <= ts(baseline_at) < ts(start) or ts(known) >= ts(start):
        raise ValueError("not a prospective baseline")
    if (result["candidate"] is None and not result.get("missing")) or (
        result["candidate"] is not None and (not number(result["candidate"]) or result.get("missing"))
    ):
        raise ValueError("invalid candidate")
    if not isinstance(result["evidence"], dict) or len(encode(result)) > 2048:
        raise ValueError("oversized evidence")
    fields = (sport, event, player, stat, period, platform, offer, revision)
    row = dict(zip(IDENTITY, map(_text, fields)))
    row.update(protocol=PROTOCOL, version=_text(model), candidate_version=_text(variant),
               line=line, baseline=base, baseline_at=iso(ts(baseline_at)), known=iso(ts(known)),
               start=iso(ts(start)), candidate=result["candidate"], evidence=result["evidence"],
               ref=digest([sport, ref]))
    if result.get("missing"):
        row["missing"] = _text(result["missing"])
    if quote is not None:
        kind, sides, observed = quote
        if (kind not in ("standard", "balanced") or sorted(sides) != ["over", "under"]
                or ts(observed) > ts(known)):
            raise ValueError("not a current standard offer")
        row.update(variant=kind, sides_offered=sorted(sides), quote_at=iso(ts(observed)))
    if locator is not None:
        row["locator"] = locator
    if len(encode(row)) > 6000:
        raise ValueError("oversized forecast")
    return row


def resolution(sport, ref, actual, available, *, void=False, pending=False):
    if (sport not in SPORTS or not ref or (void and pending)
            or ((void or pending) and actual is not None) or (not (void or pending) and not number(actual))):
        raise ValueError("invalid outcome")
    return sport, digest([sport, ref]), actual, ts(available), ('pending' if pending else 'void' if void else 'played')


def _schema(con):
    pages = CAP // con.execute("PRAGMA page_size").fetchone()[0]
    con.execute(f"PRAGMA max_page_count={pages}")
    con.executescript("""
    BEGIN IMMEDIATE;
    CREATE TABLE IF NOT EXISTS pairs(
        k BLOB PRIMARY KEY, sport TEXT NOT NULL, ref TEXT NOT NULL,
        start REAL NOT NULL, sealed REAL NOT NULL, body BLOB NOT NULL, receipt TEXT NOT NULL
    ) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS by_ref ON pairs(ref);
    CREATE INDEX IF NOT EXISTS sealed_by_sport ON pairs(sport,sealed);
    CREATE TABLE IF NOT EXISTS results(
        id INTEGER PRIMARY KEY, ref TEXT NOT NULL, actual REAL, available REAL NOT NULL, observed REAL NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('pending','void','played'))
    );
    CREATE INDEX IF NOT EXISTS latest ON results(ref,id DESC);
    CREATE TABLE IF NOT EXISTS pending(
        ref TEXT PRIMARY KEY, sport TEXT NOT NULL, start REAL NOT NULL, checked REAL NOT NULL DEFAULT 0,
        locator BLOB NOT NULL
    ) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS due ON pending(sport,checked,start);
    CREATE TABLE IF NOT EXISTS cursors(sport TEXT PRIMARY KEY, pos INTEGER NOT NULL);
    """)
    for table in ("pairs", "results"):
        for op in ("UPDATE", "DELETE"):
            con.execute(f"""CREATE TRIGGER IF NOT EXISTS immutable_{table}_{op}
                BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT,'immutable'); END""")


    con.commit()


def _deadline(row):
    end = ts(row["start"])
    if "quote_at" in row:
        end = min(end, ts(row["quote_at"]) + 1800)
    return min(end, ts(row["quote_until"])) if "quote_until" in row else end


def identity(row):
    """The first quote per native offer wins, including a first abstention."""
    keys = IDENTITY[:-1] + ("version", "candidate_version")
    return bytes.fromhex(digest([row[k] for k in keys]))[:20]


def recorded(folder, rows):
    """Avoid re-running expensive simulations on previously sealed offers."""
    if not rows or not (Path(folder) / FILE).is_file():
        return set()
    keys = [identity(r) for r in rows]
    seen = set()
    with closing(reader(folder)) as con:
        for i in range(0, len(keys), 128):
            group = keys[i:i+128]
            sql = "SELECT k FROM pairs WHERE k IN (" + ",".join("?" for _ in group) + ")"
            seen.update(k for k, in con.execute(sql, group))
    return seen


def _freeze(con, row, clock, daily=None):
    if not on(row["sport"]):
        return "off"
    lock = ts(row["start"])
    issued = clock()
    if not max(ts(row["baseline_at"]), ts(row["known"]), ts(REGISTERED)) <= issued < _deadline(row):
        return "outside_window"
    k = identity(row)
    if con.execute("SELECT 1 FROM pairs WHERE k=?", (k,)).fetchone():
        return "repeat"
    row = dict(row, issued=iso(issued),
               environment="production" if os.environ.get("RENDER_SERVICE_ID") else "non_production")
    if daily:
        worker, models = daily
        row = worker.annotate(models.get(row["sport"]), row)
    stamp = clock()
    if not issued <= stamp < _deadline(row):
        return "outside_window"
    body = dict(registered=REGISTERED, sealed=iso(stamp), forecasts=[row])
    blob = encode(body)
    ref = row["ref"]
    con.execute("INSERT INTO pairs VALUES(?,?,?,?,?,?,?)",
                (k, row["sport"], ref, lock, stamp, zlib.compress(blob, 1), hashlib.sha256(blob).hexdigest()))
    if "locator" in row:
        con.execute("INSERT OR IGNORE INTO pending(ref,sport,start,locator) VALUES(?,?,?,?)",
                    (ref, row["sport"], lock, encode(row["locator"])))
    return "missing:" + row["missing"] if row.get("missing") else "forecast"


def _resolve(con, value, clock):
    sport, ref, actual, available, status = value
    if not on(sport):
        return "off"
    row = con.execute("SELECT max(start) FROM pairs INDEXED BY by_ref WHERE ref=? AND sport=?", (ref, sport)).fetchone()
    if not row or row[0] is None:
        return "unmatched"
    current = clock()
    if not row[0] <= available <= current:
        return "outcome_timing"
    last = con.execute("SELECT actual,available,status FROM results WHERE ref=? ORDER BY id DESC LIMIT 1",
                       (ref,)).fetchone()
    if last:
        if last[1] > available:
            return "older_outcome"
        if last[0] == actual and last[2] == status:
            return "same_outcome"
        if last[1] == available:
            return "conflicting_outcome"
    con.execute("INSERT INTO results(ref,actual,available,observed,status) VALUES(?,?,?,?,?)",
                (ref, actual, available, current, status))
    return "corrected" if last else "settled"


def write(folder, rows=(), outcomes=(), *, checked=(), cursor=None, budget=.25, clock=time.time):
    """Bounded, independent SQLite file on worker disk. Never delete a record."""
    if not on() or not (rows or outcomes or checked or cursor):
        return {}
    root = Path(folder)
    if shutil.disk_usage(root).free < MIN_FREE:
        return {"paused": "disk_reserve"}
    path = root / FILE
    counts = Counter()
    daily = None
    # No gradient fitting in a write transaction or on a serving request.
    # A missing, stale or unreadable optional fit never prevents ordinary capture.
    if rows and os.getenv("RENDER_SERVICE_ID") and os.getenv("SCOUT_LINE_FEEDBACK", "1") == "1":
        try:
            from . import line_worker
            now = time.time()
            requested = {r["sport"] for r in rows if r.get("tail_protocol") and
                         abs(now-ts(r["baseline_at"])) < 3600}
            if requested and path.is_file():
                daily = line_worker, {s:line_worker.prepare(path,s,now) for s in requested}
        except Exception:
            counts["line_fit_deferred"] += 1
    with closing(sqlite3.connect(str(path), timeout=.06)) as con:
        _schema(con)
        # Cold storage allocation must not consume the entire first work slice.
        # Wall-clock lock, price and final commit checks remain in force.
        start = time.monotonic()
        with con:
            con.execute("BEGIN IMMEDIATE")
            # Commit results with the cursor, or leave the sweep resumable.
            for outcome in outcomes:
                if time.monotonic() - start > budget:
                    raise TimeoutError("opportunity settlement budget")
                counts[_resolve(con, outcome, clock)] += 1
            if cursor:
                con.execute("""INSERT INTO cursors VALUES(?,?) ON CONFLICT(sport)
                    DO UPDATE SET pos=max(pos,excluded.pos)""", cursor)
            con.executemany("UPDATE pending SET checked=? WHERE ref=?", [(clock(), r) for r in checked])
            # Stop new pairs before the file fills. Outstanding settlements and
            # corrections still have the remainder and no old history is purged.
            if rows:
                size = con.execute("PRAGMA page_count").fetchone()[0] * con.execute("PRAGMA page_size").fetchone()[0]
                if size >= CAP * .8:
                    counts["reserve_full"] = len(rows)
                    rows = ()
            # Leave margin for encoding & commit. No replayed prediction timestamp.
            expires = float("inf")
            for i, row in enumerate(rows):
                if time.monotonic() - start > budget:
                    counts["deferred"] += len(rows) - i
                    break
                if _deadline(row) <= clock() + 2:
                    counts["late"] += 1
                    continue
                status = _freeze(con, row, clock, daily)
                counts[status] += 1
                if status == "forecast" or status.startswith("missing:"):
                    expires = min(expires, _deadline(row))
            if clock() >= expires:
                raise TimeoutError("kickoff during capture")
    return dict(counts, bytes=path.stat().st_size, cap=CAP)


def reader(folder):
    return sqlite3.connect((Path(folder) / FILE).resolve().as_uri() + "?mode=ro", uri=True, timeout=.06)


def cursor(folder, sport):
    if not (Path(folder) / FILE).is_file():
        return 0
    with closing(reader(folder)) as con:
        found = con.execute("SELECT pos FROM cursors WHERE sport=?", (sport,)).fetchone()
        return found[0] if found else 0


def sealed_times(folder, sport, refs):
    if not refs:
        return {}
    with closing(reader(folder)) as con:
        return dict(con.execute(
            "SELECT ref,max(sealed) FROM pairs INDEXED BY by_ref WHERE sport=? AND ref IN ("
            + ",".join("?" for _ in refs) + ") GROUP BY ref", (sport, *refs)))


def due(folder, sport, *, limit=40, clock=time.time):
    """Rotate unresolved rows first and revisit settled rows for corrections."""
    if not (Path(folder) / FILE).is_file():
        return []
    t = clock()
    with closing(reader(folder)) as con:
        return [(ref, json.loads(raw)) for ref, raw in con.execute(
            """SELECT ref,locator FROM pending WHERE sport=? AND start<=? AND checked<=?
               ORDER BY checked,start LIMIT ?""", (sport, t, t - 1800, min(limit, 256)))]


def verified(body, receipt):
    raw = zlib.decompress(body)
    if hashlib.sha256(raw).hexdigest() != receipt:
        raise ValueError("changed prediction receipt")
    data = json.loads(raw)
    r, = data["forecasts"]
    if (data["registered"] != REGISTERED or r["protocol"] != PROTOCOL or
            not max(ts(REGISTERED), ts(r["baseline_at"]), ts(r["known"])) <=
            ts(r["issued"]) <= ts(data["sealed"]) < _deadline(r)):
        raise ValueError("invalid prediction clock or protocol")
    return data
