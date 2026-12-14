"""Append-only ledger for the limited short-period role trial. Local reads only."""

from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import time
import zlib

from forecast_feedback import opportunity as op
from .. import store
from . import period_roles as roles, period_outcomes as outcomes

DIR = "pregame-periods-1214"
FILE_CAP = 48 * 1024**2
PACKED_LIMIT = 24 * 1024
WRITE_BATCH = 64


def schema(db):
    page = db.execute("PRAGMA page_size").fetchone()[0]
    db.execute(f"PRAGMA max_page_count={FILE_CAP // page}")
    db.executescript("""
       CREATE TABLE IF NOT EXISTS pregame(
           seq INTEGER PRIMARY KEY,k TEXT NOT NULL UNIQUE,event TEXT NOT NULL,started REAL NOT NULL,sealed REAL NOT NULL,
           body BLOB NOT NULL,digest TEXT NOT NULL);
       CREATE INDEX IF NOT EXISTS scheduled ON pregame(event,started);
       CREATE TABLE IF NOT EXISTS outcomes(
           seq INTEGER PRIMARY KEY,k TEXT NOT NULL,logged REAL NOT NULL,revision TEXT NOT NULL,result BLOB NOT NULL);
       CREATE INDEX IF NOT EXISTS latest ON outcomes(k,seq);
       CREATE TABLE IF NOT EXISTS reviewed(event TEXT PRIMARY KEY,stamp REAL NOT NULL);
       CREATE TABLE IF NOT EXISTS worker(id INTEGER PRIMARY KEY CHECK(id=1),doc TEXT NOT NULL);
    """)
    for table in ("pregame", "outcomes"):
        for operation in ("UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS preserve_{table}_{operation}
                           BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'append only'); END""")


def unpack(raw, dig, key):
    dec = zlib.decompressobj()
    payload = dec.decompress(raw, PACKED_LIMIT + 1)
    if len(payload) > PACKED_LIMIT or not dec.eof or dec.unused_data:
        raise ValueError("receipt_size")
    row = json.loads(payload)
    if (
        op.digest(row) != dig
        or roles.identity(row["quote"], row["forecast"]["model"]) != key
        or op.ts(row["sealed"]) < op.ts(row["issued"])
        or op.ts(row["sealed"]) >= cutoff(row["quote"])
    ):
        raise ValueError("receipt_identity")
    return row


def cutoff(q):
    return min(
        op.ts(q["start"]),
        op.ts(q["native_lock"]),
        op.ts(q["seen"]) + roles.pp_slate.MAX_AGE,
        op.ts(q["history_at"]) + roles.research.CACHE_AGE,
    )


def freeze(db, batch, at, production, clock):
    """Re-check time before committing. Discard an expired batch, never backdate."""
    prepared = []
    end = float("inf")
    for key, q, forecast, issued in batch:
        stop = cutoff(q)
        if (
            not max(op.ts(roles.REGISTERED), op.ts(q["seen"]), op.ts(q["history_at"]))
            <= issued
            <= at
            < stop - 1
            or key != roles.identity(q)
            or forecast.get("model") != roles.MODEL
        ):
            continue
        row = dict(
            protocol=roles.PROTOCOL,
            quote=q,
            forecast=forecast,
            issued=op.iso(issued),
            sealed=op.iso(at),
            production=production,
        )
        raw = op.encode(row)
        if len(raw) > PACKED_LIMIT:
            raise ValueError("oversize")
        prepared.append((key, q["event"], op.ts(q["start"]), at, zlib.compress(raw, 1), op.digest(row)))
        end = min(end, stop)
    if not prepared:
        return 0
    with db:
        changed = db.executemany(
            "INSERT INTO pregame(k,event,started,sealed,body,digest) VALUES(?,?,?,?,?,?) ON CONFLICT(k) DO NOTHING",
            prepared,
        ).rowcount
        if not at <= clock() < end:
            raise TimeoutError("late_batch")
    return changed


def _capture(root, sport, db, at, end, out, stage, clock):
    import os

    counters = out["counts"]
    docs = roles.requests(root, sport, at, counters)
    if not docs and not db.execute("SELECT 1 FROM pregame LIMIT 1").fetchone():
        return "no_supported_offers"
    stage("databases")
    with (
        closing(store.connect(root.parent / "canonical.db", read_only=True)) as canonical,
        closing(
            sqlite3.connect((root.parent / "games.db").resolve().as_uri() + "?mode=ro", uri=True, timeout=0.03)
        ) as games,
    ):
        games.row_factory = sqlite3.Row
        for con in (canonical, games):
            con.execute("PRAGMA busy_timeout=40")
            con.execute("PRAGMA cache_size=-2048")
            con.set_progress_handler(lambda: int(time.monotonic() >= end), 2500)
        stage("settlements")
        out["outcomes"] = outcomes.review(db, canonical, games, sport, at, end, unpack)
        if not docs:
            return "no_supported_offers"
        teams, events = roles.slate_scope.current(canonical, sport, at, [doc[2][0] for doc in docs], stage)
        out.update(members=len(teams), events=len(events))
        stage("matching")
        current = roles.heads(sport, docs, teams, events, counters)
        out["matched"] = len(current)
        if not current:
            return "no_eligible_schedule"
        pending = []
        for key, (q, history) in current.items():
            if db.execute("SELECT 1 FROM pregame WHERE k=?", (key,)).fetchone():
                counters["duplicate"] += 1
                continue
            pending.append((key, q, history))
        if not pending:
            return "ok"
        stage("workload")
        wanted = {(q["player"], day) for _, q, hist in pending for day, _, _ in hist}
        work = roles.load_work(games, sport, (q["player"] for _, q, _ in pending), at, end, wanted=wanted)
    stage("pregame")
    batch = []
    production = bool(os.environ.get("RENDER_SERVICE_ID"))

    def flush():
        written = freeze(db, batch, clock(), production, clock)
        counters["saved"] += written
        counters["skipped_at_lock"] += len(batch) - written
        batch.clear()

    for ix, (key, q, h) in enumerate(pending):
        if time.monotonic() >= end - 0.03:
            counters["deferred"] = len(pending) - ix
            break
        issued = clock()
        forecast = roles.project(q, h, work)
        if forecast is None:
            counters["unverified_workload"] += 1
            continue
        batch.append((key, q, forecast, issued))
        if len(batch) >= WRITE_BATCH:
            flush()
    if batch:
        flush()
    if counters["deferred"]:
        return "partial"
    return "ok" if counters["saved"] + counters["duplicate"] else "no_eligible_workloads"


def run_one(root, sport, seconds=1.8, clock=time.time):
    if not roles.enabled(sport):
        return {"status": "off"}
    at = clock()
    root = Path(root)
    end = time.monotonic() + min(3, seconds)
    path = root / DIR / (sport + ".db")
    if shutil.disk_usage(root).free < 1024**3 or (path.is_file() and path.stat().st_size > 0.93 * FILE_CAP):
        return {"status": "reserve"}
    path.parent.mkdir(parents=True, exist_ok=True)
    out = dict(checked=at, model=roles.MODEL, counts=Counter(), ms={})
    mark = time.monotonic()
    name = "read_offers"

    def stage(key):
        nonlocal name, mark
        now = time.monotonic()
        out["ms"][name] = round((now - mark) * 1000, 1)
        name, mark = key, now

    with closing(sqlite3.connect(path, timeout=0.04)) as db:
        schema(db)
        try:
            out["status"] = _capture(root, sport, db, at, end, out, stage, clock)
        except Exception as exc:
            out.update(
                status="budget" if time.monotonic() >= end else "error",
                failed_stage=name,
                error=type(exc).__name__,
            )
        stage("report")
        with db:
            db.execute("INSERT OR REPLACE INTO worker VALUES(1,?)", (json.dumps(out),))
    return out
