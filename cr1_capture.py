"""cr-1 capture (CS2 model track, 2026-12-03): a SHADOW LOGGER for the inputs of the cr-1 candidate (rank-direction
multiplier on the perf-2 route - protocol in cs2_scout_ops/logs/model_1203/cs2/PROTOCOL.md). The 2026-12-03 re-plan
(REPLAN_RULE.md) dropped cr-1 and chose mk-2p, which needs NO capture; this logger stays default OFF and is kept only so
the branch is safe if it is ever switched on.

What it saves, per board forecast row of the perf-2 route that the pick log APPENDS (never for a forecast it skips as
unchanged, never for another route): the forecast id + pick id + logged_at, the match start, prop / scope / line, the live
projection and its source, both HLTV team ids, the HLTV (VRS) ranking snapshot used (the latest stored `team_rankings`
date strictly before the match day, UTC) with both teams' rank in it (None = not in that snapshot = unranked), the series
format and the market win chance already on the forecast, and when the ranks were read.

Hard limits (review 2026-12-03 fixes):
- flag CS2_CR1_CAPTURE, default OFF ("1" = on). Off: pick_row adds nothing, no read, no file is created.
- No effect on any member surface, grade, chance, stake, slip or forecast row: it runs after the forecast row is written,
  outside the pick-log lock, in its own SQLite file, and never raises (a failure is counted, never retried per row).
- Board rows of the perf-2 route only (test == 2): never on a member's request path.
- The rank read is ONE small read of a whole day's snapshot, cached per match day (CACHE_TTL), and it runs on its OWN
  background thread, never on the pick-log writer: a row whose match day is not cached yet is saved at once with the
  reason "rank read pending" (counted) and only starts the read. So the single pick-log writer, shared with members'
  pick logging, never waits for HLTV at all. The read never waits for the shared HLTV pool either: when the breaker is
  on or every pooled connection is in use it is not started (counted). A failed or slow read starts a COOLDOWN during
  which no read is started at all (negative cache). Only one read is ever in flight.
- Bounded storage, NEVER deletes: at MAX_ROWS the row is skipped and counted (skipped_at_cap). Counters are kept in the
  same file (cr1_counts) and in memory, and the admin page returns both.
"""
import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

FLAG = "CS2_CR1_CAPTURE"
VERSION = "cr1-capture-2"
ROUTE = "perf-2"
RANK_RULE = "latest stored team_rankings snapshot dated strictly before the match day (UTC); team absent from it = unranked"
MAX_ROWS = 250_000              # hard cap, never deleted: ~0.5 kB a row on disk (measured 508 B) -> ~127 MB at the cap
SNAP_MAX = 2000                 # rows read from one snapshot at most (a stored VRS snapshot holds ~350 teams)
CACHE_TTL = 3600.0              # a day's snapshot is re-read at most hourly (a later stored snapshot can still be < match day)
CACHE_MAX = 8                   # match days held (each ~350 ints; worst case 8 x 2,000 entries ~ 2 MB)
COOLDOWN = 300.0                # after a failed or slow read: no read at all for this long (negative cache)
SLOW_S = 2.0                    # a read slower than this also starts the cooldown
PAGE_MAX = 2000
COUNT_KEYS = ("saved", "skipped_at_cap", "save_failed", "duplicate", "rank_read_ok", "rank_read_failed",
              "rank_read_skipped_cooldown", "rank_read_skipped_busy", "rank_read_skipped_inflight", "rank_cache_hit",
              "rank_read_pending", "not_perf2_route")

_LOCK = threading.Lock()
_READ = threading.Lock()        # one rank read in flight at most (non-blocking acquire: a second caller skips)
_CACHE = {}
_COOL = [0.0]                   # no read before this time (negative cache after a failed / slow read)
_INIT = [None]
_COUNTS = dict.fromkeys(COUNT_KEYS, 0)        # since process start
_PENDING = dict.fromkeys(COUNT_KEYS, 0)       # not yet added to the stored counters


def _count(key, n=1):
    with _LOCK:
        _COUNTS[key] = _COUNTS.get(key, 0) + n
        _PENDING[key] = _PENDING.get(key, 0) + n


def enabled():
    return os.environ.get(FLAG, "0") == "1"


def db_path():
    import picklog
    return Path(picklog.DB).with_name("cr1_capture.db")


def _num(v):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _int(v):
    try:
        return None if v is None else int(v)
    except (TypeError, ValueError):
        return None


def inputs_of(res, g, gi, test):
    """The small dict a pick row carries for the writer thread, or None (flag off, not a board row, not a grade, not the
    perf-2 route). Runs on the caller's thread: dictionary reads only, no I/O."""
    if not enabled() or test != 2:
        return None
    try:
        if (g or {}).get("projection_source") != ROUTE:
            _count("not_perf2_route")
            return None
        gi = gi or {}
        perf = gi.get("perf") if isinstance(gi.get("perf"), dict) else {}
        rs = perf.get("round_share") if isinstance(perf.get("round_share"), dict) else {}
        nm = res.get("next_match") or {}
        return {"prop": g.get("prop"), "scope": str(g.get("scope") or "12"), "line": _num(g.get("line")),
                "lambda": _num(g.get("lambda_final")), "source": g.get("projection_source"),
                "perf_version": perf.get("version"), "lambda_kills": _num(perf.get("lambda_kills")),
                "hs_per_kill": _num(perf.get("hs_per_kill")), "spread_c_kills": _num(perf.get("spread_c_kills")),
                "team_id": _int(rs.get("team_id")), "opp_id": _int(rs.get("opp_id") or perf.get("hltv_opp_team")),
                "match_start": nm.get("start"), "bo": gi.get("bo"), "p_win": _num((g.get("detail") or {}).get("p_win")),
                "opp_rank_inputs": _int(gi.get("opp_rank"))}
    except Exception:                                   # noqa: BLE001 - a capture never breaks a pick row
        return None


def _match_day(start):
    try:
        return datetime.fromisoformat(str(start).replace("Z", "+00:00")).astimezone(timezone.utc).date()
    except (TypeError, ValueError):
        return None


def _pool_busy():
    """True when a read would have to WAIT for the shared HLTV pool (breaker on, or every pooled connection in use).
    The capture then skips instead of holding the pick-log writer for up to hltv.POOL_WAIT seconds."""
    import hltv
    if time.time() < hltv._DOWN_UNTIL[0]:
        return True
    st = hltv._CONNS.stats()
    return st.get("idle", 0) == 0 and st.get("open", 0) >= st.get("max", 0)


def _snapshot(day):
    """(snapshot date, {team id: rank}) for a cached match day, or a reason string. Never does I/O itself: on a miss it
    STARTS the read on a background thread (one in flight at most, none during the cooldown or while the HLTV pool is
    busy) and returns "rank read pending"; the rows that arrive after the read finished use the cached day."""
    now = time.time()
    key = day.isoformat()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < CACHE_TTL:
            _COUNTS["rank_cache_hit"] += 1
            _PENDING["rank_cache_hit"] += 1
            return hit[1]
        cooling = now < _COOL[0]
    if cooling:
        _count("rank_read_skipped_cooldown")
        return "rank read skipped (cooldown after a failed or slow read)"
    try:
        busy = _pool_busy()
    except Exception:                                   # noqa: BLE001 - cannot tell: do not risk a wait
        busy = True
    if busy:
        _count("rank_read_skipped_busy")
        return "rank read skipped (HLTV pool busy or breaker on)"
    if not _READ.acquire(blocking=False):
        _count("rank_read_skipped_inflight")
        return "rank read skipped (another read in flight)"
    try:
        threading.Thread(target=_load, args=(day, key), name="cr1-rank-read", daemon=True).start()
    except Exception:                                   # noqa: BLE001 - no thread: nothing in flight
        _READ.release()
        _count("rank_read_failed")
        return "rank read failed (no thread)"
    _count("rank_read_pending")
    return "rank read pending (snapshot loading off the writer thread)"


def _load(day, key):
    """The background rank read (holds _READ, released here). Caches a success; a failure or a slow read starts the
    cooldown. Never raises."""
    t0 = time.time()
    try:
        try:
            val = _read_ranks(day)
        except Exception:                               # noqa: BLE001
            with _LOCK:
                _COOL[0] = time.time() + COOLDOWN
            _count("rank_read_failed")
            return
        with _LOCK:
            if time.time() - t0 > SLOW_S:
                _COOL[0] = time.time() + COOLDOWN
            if len(_CACHE) >= CACHE_MAX:
                _CACHE.clear()
            _CACHE[key] = (t0, val)
        _count("rank_read_ok")
    finally:
        _READ.release()


def wait_idle(timeout=10.0):
    """True once no rank read is in flight (tests and the admin page; never called on the writer thread)."""
    if _READ.acquire(timeout=timeout):
        _READ.release()
        return True
    return False


def _read_ranks(day):
    """(snapshot date, {team id: rank}) of the latest stored snapshot dated strictly before `day` - two small reads on one
    pooled connection. Raises on a database failure."""
    import hltv
    con = hltv._connect()
    try:
        with con.cursor() as cur:
            cur.execute("SET statement_timeout = 5000")
            cur.execute("SELECT max(date) FROM team_rankings WHERE date < %s", (day,))
            row = cur.fetchone()
            snap = row[0] if row else None
            if snap is None:
                return None, {}
            cur.execute("SELECT teamid, rank FROM team_rankings WHERE date = %s LIMIT %s", (snap, SNAP_MAX))
            return snap, {int(t): int(r) for t, r in cur.fetchall()}
    finally:
        try:
            con.close()
        except Exception:                               # noqa: BLE001
            pass


def prefetch(cin):
    """The rank lookup for one row (writer thread, outside the pick-log lock): a cache lookup only - never I/O, never a
    wait, never raises, and a failed read is never retried per row (see _snapshot)."""
    if not isinstance(cin, dict):
        return None
    out = {"in": cin, "read_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rank_rule": RANK_RULE}
    try:
        day = _match_day(cin.get("match_start"))
        if day is None:
            return dict(out, reason="no match start")
        if cin.get("team_id") is None or cin.get("opp_id") is None:
            return dict(out, reason="team or opponent not identified in HLTV")
        got = _snapshot(day)
        if isinstance(got, str):
            return dict(out, reason=got)
        snap, ranks = got
        if snap is None:
            return dict(out, reason="no ranking snapshot before the match day")
        return dict(out, snap_date=str(snap), own_rank=ranks.get(cin["team_id"]), opp_rank=ranks.get(cin["opp_id"]))
    except Exception as e:                              # noqa: BLE001
        return dict(out, reason=f"rank lookup failed ({type(e).__name__})")


def _connect():
    con = sqlite3.connect(db_path(), timeout=1)     # own file; a locked store costs the writer at most ~1 s, then counted
    if _INIT[0] != str(db_path()):
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("""CREATE TABLE IF NOT EXISTS cr1_capture (id INTEGER PRIMARY KEY, forecast_id INTEGER UNIQUE, pick_id INTEGER,
                       logged_at TEXT, read_at TEXT, match_start TEXT, prop TEXT, scope TEXT, line REAL, lambda REAL, source TEXT,
                       team_id INTEGER, opp_id INTEGER, snap_date TEXT, own_rank INTEGER, opp_rank INTEGER, bo INTEGER,
                       p_win REAL, reason TEXT, rec TEXT)""")
        con.execute("CREATE INDEX IF NOT EXISTS cr1_logged ON cr1_capture (logged_at)")
        con.execute("CREATE TABLE IF NOT EXISTS cr1_counts (name TEXT PRIMARY KEY, n INTEGER NOT NULL)")
        _INIT[0] = str(db_path())
    return con


def _flush_counts(con):
    with _LOCK:
        pend = {k: v for k, v in _PENDING.items() if v}
        for k in pend:
            _PENDING[k] = 0
    for k, v in pend.items():
        con.execute("INSERT INTO cr1_counts (name, n) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET n = n + excluded.n", (k, v))


def save(forecast_id, pick_id, logged_at, pre):
    """Store one captured row for an appended forecast. Never raises, never deletes; at MAX_ROWS the row is skipped and
    counted. Returns True when written."""
    if not isinstance(pre, dict) or forecast_id is None:
        return False
    try:
        cin = pre.get("in") or {}
        rec = {k: cin.get(k) for k in ("perf_version", "lambda_kills", "hs_per_kill", "spread_c_kills", "opp_rank_inputs")}
        rec.update(version=VERSION, rank_rule=pre.get("rank_rule"))
        con = _connect()
        try:
            wrote = False
            top = con.execute("SELECT COALESCE(max(id), 0) FROM cr1_capture").fetchone()[0]   # ids only grow: max(id) == rows;
            if top >= MAX_ROWS:                                       # read per save, so a second writer process is capped too
                _count("skipped_at_cap")
            else:
                cur = con.execute("INSERT OR IGNORE INTO cr1_capture (forecast_id, pick_id, logged_at, read_at, match_start, prop, "
                                  "scope, line, lambda, source, team_id, opp_id, snap_date, own_rank, opp_rank, bo, p_win, reason, rec) "
                                  "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                  (int(forecast_id), pick_id, logged_at, pre.get("read_at"), cin.get("match_start"), cin.get("prop"),
                                   cin.get("scope"), cin.get("line"), cin.get("lambda"), cin.get("source"), cin.get("team_id"),
                                   cin.get("opp_id"), pre.get("snap_date"), pre.get("own_rank"), pre.get("opp_rank"),
                                   _int(cin.get("bo")), cin.get("p_win"), pre.get("reason"),
                                   json.dumps(rec, sort_keys=True, default=str)))
                if cur.rowcount == 1:
                    _count("saved")
                    wrote = True
                else:
                    _count("duplicate")
            _flush_counts(con)
            con.commit()
        finally:
            con.close()
        return wrote
    except Exception:                                   # noqa: BLE001
        _count("save_failed")
        return False


def counts():
    """{since_start: in-memory counters, stored: counters kept in the capture file (None when it does not exist)}."""
    with _LOCK:
        mem = dict(_COUNTS)
    stored = None
    if db_path().exists():
        try:
            import sqlite_ro
            con = sqlite_ro.ro_connect(db_path(), timeout=5)
            try:
                stored = {k: n for k, n in con.execute("SELECT name, n FROM cr1_counts")}
            finally:
                con.close()
        except Exception:                               # noqa: BLE001
            stored = None
    return {"since_start": mem, "stored": stored, "max_rows": MAX_ROWS, "cooldown_until": _COOL[0] or None}


def page(after_id=0, limit=None):
    """Bounded keyset read for the admin export: rows with id > after_id, at most PAGE_MAX, plus the capture counters."""
    lim = max(1, min(int(limit or 500), PAGE_MAX))
    if not db_path().exists():
        return {"rows": [], "next_after": int(after_id or 0), "done": True, "enabled": enabled(), "version": VERSION,
                "counts": counts()}
    import sqlite_ro
    con = sqlite_ro.ro_connect(db_path(), timeout=5)       # escaped read-only URI (tests/test_sqlite_ro.py)
    con.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in con.execute("SELECT * FROM cr1_capture WHERE id > ? ORDER BY id LIMIT ?", (int(after_id or 0), lim))]
    finally:
        con.close()
    return {"rows": rows, "next_after": rows[-1]["id"] if rows else int(after_id or 0), "done": len(rows) < lim,
            "enabled": enabled(), "version": VERSION, "rank_rule": RANK_RULE, "counts": counts()}
