"""cr-1 capture (CS2 model track, 2026-12-03): a SHADOW LOGGER for the inputs of the registered cr-1 candidate
(rank-direction multiplier on the perf-2 route - protocol in cs2_scout_ops/logs/model_1203/cs2/PROTOCOL.md).

What it saves, per board forecast row the pick log APPENDS (never for a forecast it skips as unchanged):
  the forecast id + pick id + logged_at, the match start, prop / scope / line, the live projection and its source,
  both HLTV team ids, the HLTV (VRS) ranking snapshot used (the latest stored `team_rankings` date strictly before the
  match day, UTC - the same rule as the development data) with both teams' rank in it (None = not in that snapshot =
  unranked), the series format and the market win chance already on the forecast, and when the ranks were read.

Why a logger: the opponent rank is saved inside forecasts.inputs, but the player's OWN team rank is not saved anywhere per
forecast, and bulk inputs exports run ~90 s per 500 rows under the writer lock. This store is small and has its own paged
admin read (/admin/cr1_capture.json).

Hard limits:
- flag CS2_CR1_CAPTURE, default OFF ("1" = on). Off: pick_row adds nothing, no read, no file is created.
- No effect on any member surface, grade, chance, stake, slip or forecast row: it runs after the forecast row is written,
  outside the pick-log lock, in its own SQLite file, and never raises (a failure is recorded as a reason, or dropped).
- Board rows only (test == 2): never on a member's request path.
- Bounded storage: ~0.35 kB per row; at ~4,500 board forecast rows a day that is ~1.6 MB/day. Rows older than
  RETENTION_DAYS (75) are deleted, and the table never holds more than MAX_ROWS (250,000, ~90 MB worst case).
"""
import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

FLAG = "CS2_CR1_CAPTURE"
VERSION = "cr1-capture-1"
RANK_RULE = "latest stored team_rankings snapshot dated strictly before the match day (UTC); team absent from it = unranked"
RETENTION_DAYS = 75
MAX_ROWS = 250_000
PRUNE_EVERY = 500
CACHE_TTL = 3600.0
CACHE_MAX = 4000
PAGE_MAX = 2000

_LOCK = threading.Lock()
_CACHE = {}
_INIT = [None]
_N = [0]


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
    """The small dict a pick row carries for the writer thread, or None (flag off, not a board row, not a grade)."""
    if not enabled() or test != 2:
        return None
    try:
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


def _cached(key, fn):
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < CACHE_TTL:
            return hit[1]
    val = fn()
    with _LOCK:
        if len(_CACHE) >= CACHE_MAX:
            _CACHE.clear()
        _CACHE[key] = (now, val)
    return val


def _read_ranks(day, ids):
    """(snapshot date, {team id: rank}) from the HLTV database - two small reads. Raises on a database failure."""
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
            cur.execute("SELECT teamid, rank FROM team_rankings WHERE date = %s AND teamid = ANY(%s)", (snap, list(ids)))
            return snap, {int(t): int(r) for t, r in cur.fetchall()}
    finally:
        try:
            con.close()
        except Exception:                               # noqa: BLE001
            pass


def prefetch(cin):
    """The rank read for one row, done OUTSIDE the pick-log lock (writer thread). Never raises."""
    if not isinstance(cin, dict):
        return None
    out = {"in": cin, "read_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rank_rule": RANK_RULE}
    try:
        day = _match_day(cin.get("match_start"))
        ids = tuple(sorted({i for i in (cin.get("team_id"), cin.get("opp_id")) if i is not None}))
        if day is None:
            return dict(out, reason="no match start")
        if len(ids) < 2:
            return dict(out, reason="team or opponent not identified in HLTV")
        snap, ranks = _cached(("r", day.isoformat(), ids), lambda: _read_ranks(day, ids))
        if snap is None:
            return dict(out, reason="no ranking snapshot before the match day")
        return dict(out, snap_date=str(snap), own_rank=ranks.get(cin["team_id"]), opp_rank=ranks.get(cin["opp_id"]))
    except Exception as e:                              # noqa: BLE001
        return dict(out, reason=f"rank read failed ({type(e).__name__})")


def _connect():
    con = sqlite3.connect(db_path(), timeout=5)
    if _INIT[0] != str(db_path()):
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("""CREATE TABLE IF NOT EXISTS cr1_capture (id INTEGER PRIMARY KEY, forecast_id INTEGER UNIQUE, pick_id INTEGER,
                       logged_at TEXT, read_at TEXT, match_start TEXT, prop TEXT, scope TEXT, line REAL, lambda REAL, source TEXT,
                       team_id INTEGER, opp_id INTEGER, snap_date TEXT, own_rank INTEGER, opp_rank INTEGER, bo INTEGER,
                       p_win REAL, reason TEXT, rec TEXT)""")
        con.execute("CREATE INDEX IF NOT EXISTS cr1_logged ON cr1_capture (logged_at)")
        _INIT[0] = str(db_path())
    return con


def save(forecast_id, pick_id, logged_at, pre):
    """Store one captured row for an appended forecast. Never raises; returns True when written."""
    if not isinstance(pre, dict) or forecast_id is None:
        return False
    try:
        cin = pre.get("in") or {}
        rec = {k: cin.get(k) for k in ("perf_version", "lambda_kills", "hs_per_kill", "spread_c_kills", "opp_rank_inputs")}
        rec.update(version=VERSION, rank_rule=pre.get("rank_rule"))
        con = _connect()
        try:
            con.execute("INSERT OR IGNORE INTO cr1_capture (forecast_id, pick_id, logged_at, read_at, match_start, prop, scope, line, "
                        "lambda, source, team_id, opp_id, snap_date, own_rank, opp_rank, bo, p_win, reason, rec) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (int(forecast_id), pick_id, logged_at, pre.get("read_at"), cin.get("match_start"), cin.get("prop"),
                         cin.get("scope"), cin.get("line"), cin.get("lambda"), cin.get("source"), cin.get("team_id"),
                         cin.get("opp_id"), pre.get("snap_date"), pre.get("own_rank"), pre.get("opp_rank"), _int(cin.get("bo")),
                         cin.get("p_win"), pre.get("reason"), json.dumps(rec, sort_keys=True, default=str)))
            _N[0] += 1
            if _N[0] % PRUNE_EVERY == 0:
                prune(con)
            con.commit()
        finally:
            con.close()
        return True
    except Exception:                                   # noqa: BLE001
        return False


def prune(con, now=None):
    """Retention: rows logged more than RETENTION_DAYS ago, and anything beyond the newest MAX_ROWS."""
    cut = ((now or datetime.now(timezone.utc)) - timedelta(days=RETENTION_DAYS)).isoformat(timespec="seconds")
    con.execute("DELETE FROM cr1_capture WHERE logged_at < ?", (cut,))
    top = con.execute("SELECT max(id) FROM cr1_capture").fetchone()[0]
    if top is not None:
        con.execute("DELETE FROM cr1_capture WHERE id <= ?", (top - MAX_ROWS,))


def page(after_id=0, limit=None):
    """Bounded keyset read for the admin export: rows with id > after_id, at most PAGE_MAX."""
    lim = max(1, min(int(limit or 500), PAGE_MAX))
    if not db_path().exists():
        return {"rows": [], "next_after": int(after_id or 0), "done": True, "enabled": enabled(), "version": VERSION}
    import sqlite_ro
    con = sqlite_ro.ro_connect(db_path(), timeout=5)       # escaped read-only URI (tests/test_sqlite_ro.py)
    con.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in con.execute("SELECT * FROM cr1_capture WHERE id > ? ORDER BY id LIMIT ?", (int(after_id or 0), lim))]
    finally:
        con.close()
    return {"rows": rows, "next_after": rows[-1]["id"] if rows else int(after_id or 0), "done": len(rows) < lim,
            "enabled": enabled(), "version": VERSION, "rank_rule": RANK_RULE}
