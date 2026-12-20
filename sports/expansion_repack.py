"""Lossless, rowid-preserving repack of the soccer / tennis forecast and learning stores (storage-1220).

Why: the archive steps (expansion_scan.compact_forecasts, expansion_learning.compact / compact_archived) move each cold
row's large fields into a verified archive file and UPDATE the row to a short stub. SQLite only rebalances a page when
it overflows, so a shrinking UPDATE leaves the page mostly empty, and new rows are appended at the end of the table and
never reuse that room. The stores' write stops count live pages (expansion_archive.live_bytes), so the archived history
kept its old size: soccer forecasts.db held 255.8 MiB live on 2026-12-20 for ~175 MiB of rows. VACUUM would repack it
but is not allowed on forecasts.db (implicit rowids are read as positions by the export / review readers) and does not
finish inside the learning job's budget on the 118 MiB soccer learning.db (the 2026-12-20 ops snapshot shows its reclaim
"deferred: interrupted").

What: one short write transaction per batch, inside SQLite only:
  copy rows (rowid + every column) of a contiguous rowid range into a TEMP table -> DELETE that range -> INSERT the same
  rows back with their own rowids -> re-read the range and require the identical (rowid, values) list -> COMMIT, else
  ROLLBACK. Nothing is added, dropped or changed: ids, rowids, payload bytes, review rows and archive files are exactly
  as before. The deleted pages go to the freelist and the rows land densely in reused pages, so live bytes fall.

Which rows: only a range whose every row is already in its final archived form (forecasts: payload has 'archived';
learning predictions: 'archived' and storage_version >= 2), never the newest row. A row that is still not archived 8
days after its start (an event that was never checked) is stepped over, not rewritten. The cursor (repack_progress,
in the store itself) only moves forward and is saved in the same transaction as its batch, so a crash or a timeout
repeats at most one batch and a finished range is not rewritten again.

Runs after the learning cycle (expansion_learning.main), in the job's own process (the only writer of both stores),
inside its own budget, so publication, capture and settlement keep every second they had. SPORTS_REPACK_1220=0: off
(nothing is read or written, the cycle and its status file are byte-identical to before).
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import time
from contextlib import closing
from datetime import timedelta

VERSION = "repack-1220"
BATCH = 400                 # rows per transaction (archived stubs are ~1.2-2 KB: ~1 MB of rows)
STALE_DAYS = 8              # CORRECTION_DAYS (7) + 1: an unarchived row this old is a never-checked event
DISK_FLOOR_MB = 2048        # same floor as expansion_archive: never rewrite onto an almost full disk
BUDGET_S = 6.0              # post-cycle window (job timeout 45 s, cycle budget 20 s)
JOB_END_S = 36.0            # the window never runs past this many seconds after the job started (kill at 45 s)

# store file -> (table, start column, SQL that is 1 when the row is in its final archived form)
TABLES = {
    "forecasts.db": ("forecasts", "start", "json_extract(payload,'$.archived') IS NOT NULL"),
    "learning.db": ("predictions", "start_at",
                    "json_extract(payload,'$.archived') IS NOT NULL AND "
                    "coalesce(json_extract(payload,'$.storage_version'),0)>=2"),
}


def enabled():
    return os.environ.get("SPORTS_REPACK_1220", "1").strip() != "0"


def budget_s():
    try:
        return max(0.0, min(30.0, float(os.environ.get("SPORTS_REPACK_BUDGET_S", BUDGET_S))))
    except ValueError:
        return BUDGET_S


def _columns(c, table):
    info = c.execute(f"PRAGMA table_info({table})").fetchall()
    if not info:
        raise ValueError("no such table")
    # An INTEGER PRIMARY KEY is the rowid itself; such tables are never sparse this way and are not handled here.
    if any(r[5] and str(r[2]).upper() == "INTEGER" for r in info):
        raise ValueError("rowid alias table")
    return [r[1] for r in info]


def _cursor(c, table):
    c.execute("CREATE TABLE IF NOT EXISTS repack_progress (tbl TEXT PRIMARY KEY, through INTEGER NOT NULL, at TEXT)")
    row = c.execute("SELECT through FROM repack_progress WHERE tbl=?", (table,)).fetchone()
    return int(row[0]) if row else 0


def _save(c, table, through, now):
    c.execute("INSERT INTO repack_progress VALUES (?,?,?) ON CONFLICT(tbl) DO UPDATE SET through=excluded.through, "
              "at=excluded.at", (table, through, now))


def _plan(rows, stale_before, newest):
    """rows: [(rowid, done, start)] in rowid order after the cursor. -> (rewrite, new cursor or None).
    A leading run of finished rows is rewritten (rewrite=True); a leading run of stale unfinished rows is stepped over
    without being touched (rewrite=False); anything else (a fresh row, the newest row) stops the walk until it is
    archived (None)."""
    through, rewrite = None, None
    for rid, done, start in rows:
        if rid >= newest:
            break
        stale = not done and isinstance(start, str) and start < stale_before
        kind = True if done else (False if stale else None)
        if kind is None or (rewrite is not None and kind != rewrite):
            break
        rewrite, through = kind, rid
    return bool(rewrite), through


def repack_table(path, now, deadline, batch=BATCH):
    """Repack one store's slimmed table until `deadline` (time.monotonic()). -> report dict (never raises on a busy or
    full store: the rows simply stay where they are)."""
    from . import expansion_archive as xa
    from .contracts import parse_utc
    table, start_col, done_sql = TABLES[path.name]
    out = {"rows": 0, "batches": 0, "stepped": 0}
    if not path.exists():
        return {"state": "no_store"}
    try:
        if shutil.disk_usage(path.parent).free < DISK_FLOOR_MB * 1048576:
            return {"state": "disk_floor"}
    except OSError:
        return {"state": "disk_unknown"}
    out["before_bytes"] = xa.live_bytes(path)
    stale_before = (parse_utc(now) - timedelta(days=STALE_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with closing(sqlite3.connect(path, timeout=0.5, isolation_level=None)) as c:
        c.execute("PRAGMA temp_store=MEMORY")
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND tbl_name=?", (table,)).fetchone():
            return {"state": "has_trigger"}
        cols = _columns(c, table)
        if "rid" in cols:
            return {"state": "unexpected_columns"}
        names = ",".join(f'"{n}"' for n in cols)
        tmp = f"temp.repack_{table}"
        # No declared types: BLOB affinity keeps every value exactly as stored.
        c.execute(f"CREATE TEMP TABLE IF NOT EXISTS repack_{table} (rid, {names})")
        select = f"SELECT rowid,{names} FROM main.{table} WHERE rowid>? AND rowid<=? ORDER BY rowid"
        while time.monotonic() < deadline:
            ok = False
            try:
                c.execute("BEGIN IMMEDIATE")        # a store another writer holds -> "busy", rows stay where they are
                cur = _cursor(c, table)
                newest = c.execute(f"SELECT coalesce(max(rowid),0) FROM main.{table}").fetchone()[0]
                head = c.execute(f"SELECT rowid,({done_sql}),{start_col} FROM main.{table} WHERE rowid>? "
                                 f"ORDER BY rowid LIMIT ?", (cur, batch)).fetchall()
                rewrite, through = _plan(head, stale_before, newest)
                if through is None:
                    c.execute("ROLLBACK")
                    ok = True
                    out["state"] = "caught_up"
                    break
                if rewrite:
                    lo, hi = cur, through
                    before = c.execute(select, (lo, hi)).fetchall()
                    c.execute(f"DELETE FROM {tmp}")
                    c.execute(f"INSERT INTO {tmp} SELECT rowid,{names} FROM main.{table} WHERE rowid>? AND rowid<=?",
                              (lo, hi))
                    deleted = c.execute(f"DELETE FROM main.{table} WHERE rowid>? AND rowid<=?", (lo, hi)).rowcount
                    c.execute(f"INSERT INTO main.{table}(rowid,{names}) SELECT rid,{names} FROM {tmp} ORDER BY rid")
                    after = c.execute(select, (lo, hi)).fetchall()
                    c.execute(f"DELETE FROM {tmp}")
                    if deleted != len(before) or after != before:
                        raise RuntimeError("repack verification mismatch")
                    out["rows"] += len(before)
                    out["batches"] += 1
                else:
                    out["stepped"] += sum(1 for r in head if r[0] <= through)
                _save(c, table, through, now)
                c.execute("COMMIT")
                ok = True
            except sqlite3.OperationalError as e:
                out["state"] = "busy" if "locked" in str(e) or "busy" in str(e) else "error"
                if out["state"] == "error":
                    out["error"] = f"OperationalError: {str(e)[:120]}"
                break
            finally:
                if not ok and c.in_transaction:
                    c.execute("ROLLBACK")
        else:
            out.setdefault("state", "budget")
        try:
            out["through"] = _cursor(c, table)
        except sqlite3.OperationalError:
            out["through"] = None
        try:
            c.execute("PRAGMA busy_timeout=100")
            out["checkpoint"] = list(c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone())
        except sqlite3.Error:
            out["checkpoint"] = None
    out["after_bytes"] = xa.live_bytes(path)
    return out


def run(sport, now=None, budget=None):
    """Repack forecasts.db then learning.db of `sport` inside `budget` seconds. -> compact report."""
    from . import expansion_board as boards
    from .contracts import now_utc
    if not enabled():
        return {"state": "off"}
    now = now or now_utc()
    budget = budget_s() if budget is None else budget
    t0 = time.monotonic()
    root = boards.root(sport)
    out = {"version": VERSION}
    steps = (("learning_runtime", lambda d: _runtime(sport, d)),
             ("forecasts", lambda d: repack_table(root / "forecasts.db", now, d)),
             ("learning", lambda d: repack_table(root / "learning.db", now, d)))
    for i, (key, fn) in enumerate(steps):
        # Each step gets at least an equal share; time a step does not use passes to the next.
        left = budget - (time.monotonic() - t0)
        if left <= 0:
            out[key] = {"state": "deferred_budget"}
            continue
        deadline = time.monotonic() + (left / (len(steps) - i) if i < len(steps) - 1 else left)
        try:
            out[key] = fn(deadline)
        except Exception as e:      # incl. lzma.LZMAError / EOFError from a bad learning archive: recorded, never raised
            out[key] = {"error": f"{type(e).__name__}: {str(e)[:160]}"}
    out["seconds"] = round(time.monotonic() - t0, 2)
    return out


def _runtime(sport, deadline):
    """The learning store's existing second slimming step (expansion_learning.compact_archived: verified against the
    archive file before any row changes), given time after the cycle. In the cycle it shares ~1 s with the archive
    scan and a VACUUM reserve, so archived predictions waited at their first, larger stub. Only finished (v2) rows are
    repacked, so this runs first."""
    from . import expansion_board as boards
    from . import expansion_learning as learn
    if not (boards.root(sport) / "learning.db").exists():
        return {"state": "no_store"}
    with closing(learn.connect(sport)) as c:
        return {"rows": learn.compact_archived(c, boards.root(sport) / "archive" / "learning", deadline)}


def after_cycle(sport, result, now=None, budget=None):
    """Called by expansion_learning.main after cycle(): repack, then refresh the status file's storage block (ops and
    the runway read it) with the repack report under upkeep. Off: `result` is returned untouched, nothing written."""
    if not enabled() or not isinstance(result, dict):
        return result
    from . import expansion_board as boards
    from . import expansion_forecasts as fc
    from . import expansion_learning as learn
    from .expansion_history import atomic_json
    rep = run(sport, now=now, budget=budget)
    errors = {k: v["error"] for k, v in rep.items() if isinstance(v, dict) and v.get("error")}
    if errors:
        rep["error"] = "; ".join(f"{k}: {v}" for k, v in errors.items())[:240]
    if isinstance(result.get("upkeep"), dict):
        result["upkeep"]["repack"] = rep
    result["storage"] = {"learning": learn._step(learn.storage, sport), "forecasts": learn._step(fc.storage, sport)}
    try:
        atomic_json(boards.root(sport) / "learning-status.json", result)
    except OSError:
        pass
    return result
