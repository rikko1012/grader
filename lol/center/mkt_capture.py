"""mkc-1: shadow capture of the Polymarket match markets for every saved LoL forecast (flag LOL_MKT_CAPTURE, default OFF).

Why (model track 2026-12-03, logs/model_1203/lol/INVENTORY.md): the forward test of mk-1 (the live projection rescaled by
the market's win chance) needs the market's pre-match price on EVERY forecast. Production saves it only inside
lol_forecasts.inputs.team_win, and only when the offer carries a team name - PrizePicks yes, Underdog never (its "A vs B"
titles leave team = None, so forecast.team_win() returns early). The per-game Total Kills O/U, Games Total O/U and Game N
winner prices that lol/odds.match_odds already reads are saved nowhere.

What it does, ONLY when LOL_MKT_CAPTURE=1 (worker process only - python -m lol.center.worker - never a member request):
- After a forecast cycle has saved and committed its records, for each (series, team) of the saved records it looks up
  the match markets (names from c_series, the same lol/odds.match_odds the worker already calls, through the worker's
  60 s event cache) and writes:
  * lol_mkt_capture: one payload row per (series, team) when the payload changed and at least LOL_MKT_CAPTURE_EVERY_S
    (default 900 s) passed since that key's last FOUND row - captured_at (our clock), retrieved_at (the feed fetch time),
    the series price p_team, liquidity, flags, market id, per-game winner / total-kills / games-total prices; a miss
    records whether an open listing was near the start and whether either team name was seen in it (cached events only);
  * lol_mkt_capture_link: one row per saved forecast id -> the payload row it was joined to, with platform, market_key,
    line, stat, scope, model_version.
- Shared-writer safety (review 2026-12-03): every lookup runs BEFORE the first INSERT, so no write transaction is open
  while the feed is called (the worker's other threads write the same SQLite file). The first failing lookup (exception,
  or a feed answer older than STALE_S) trips a breaker: the rest of the cycle is skipped and counted, and later cycles
  skip lookups for a back-off (60 s doubling to 15 min, process memory). A cycle's lookups stop after
  LOL_MKT_CAPTURE_BUDGET_S (default 60 s), skipped and counted. A failure is never stored as a price, never cached.
- Never an input: nothing here is read by forecast_one, the board, grades, chances, stakes, slips or settlement. A failure
  is swallowed and counted; the forecast cycle and its records are unchanged (they are committed before this runs).
- Bounded storage, NEVER deleted (holdout rows must survive): hard caps CAP_PAYLOAD / CAP_LINK rows; at a cap new rows
  are skipped and counted (skipped_cap_payload / skipped_cap_link, visible in the worker's forecast counts). Sizes
  measured in SQLite (2026-12-03, 600 Bo3 payloads with 3 kill lines per game + 4,800 links): payload ~1.25 KB/row,
  link ~0.28 KB/row (split inferred from the measured total), cycle peak ~1.2 MB Python memory. Caps 600k x 1.25 KB + 1M x
  0.28 KB = ~1.03 GB at most; expected
  ~1-3 MB/day while LoL lines are open (Worlds: ~1,300 saved forecasts/day), 0 when none are.
"""
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

from . import store

VERSION = "mkc-1"
FLAG = "LOL_MKT_CAPTURE"
CAP_PAYLOAD = 600_000           # rows, never deleted: at the cap new payload rows are skipped and counted (~1,900/day x 200 d = 380k)
CAP_LINK = 1_000_000            # rows, never deleted (2,500 saved forecasts/day x 200-day holdout = 500k, 2x margin)
MISS_NEAR_MAX = 8               # near-start listings whose names a miss stores (bounded)
STALE_S = 600                   # a found answer whose feed fetch is older than this = the feed is failing (stale cache)
BACKOFF_S = (60, 900)           # breaker back-off: first, max (doubles per consecutive failed cycle)
_BREAKER = {"until": None, "fails": 0}
_mono = time.monotonic

SCHEMA = """
CREATE TABLE IF NOT EXISTS lol_mkt_capture (id INTEGER PRIMARY KEY AUTOINCREMENT, v TEXT, captured_at TEXT NOT NULL,
    sid TEXT NOT NULL, tid TEXT NOT NULL, opp_tid TEXT, team_name TEXT, opp_name TEXT, series_start TEXT, best_of INTEGER,
    found INTEGER, p_team REAL, price_source TEXT, liquidity REAL, market_id TEXT, retrieved_at TEXT, sha TEXT, payload TEXT);
CREATE INDEX IF NOT EXISTS lmc_key ON lol_mkt_capture (sid, tid, id);
CREATE TABLE IF NOT EXISTS lol_mkt_capture_link (id INTEGER PRIMARY KEY AUTOINCREMENT, forecast_id INTEGER NOT NULL,
    capture_id INTEGER, captured_at TEXT, forecast_at TEXT, platform TEXT, market_key TEXT, line REAL, stat TEXT, scope TEXT,
    model_version TEXT, sid TEXT, tid TEXT);
CREATE INDEX IF NOT EXISTS lmcl_f ON lol_mkt_capture_link (forecast_id);
"""


def enabled():
    return os.getenv(FLAG, "0") == "1"


def every_s():
    try:
        return max(0, int(os.getenv("LOL_MKT_CAPTURE_EVERY_S", "900")))
    except ValueError:
        return 900


def budget_s():
    try:
        return max(1.0, float(os.getenv("LOL_MKT_CAPTURE_BUDGET_S", "60")))
    except ValueError:
        return 60.0


def reset_breaker():
    _BREAKER.update(until=None, fails=0)


def _trip(now):
    _BREAKER["fails"] += 1
    _BREAKER["until"] = now + timedelta(seconds=min(BACKOFF_S[0] * 2 ** (_BREAKER["fails"] - 1), BACKOFF_S[1]))


def ensure(con):
    con.executescript(SCHEMA)


def _iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def team_names(con, sid, tid, opp_tid):
    """(team name, opponent name) of the series from c_series, matched on canonical ids; None when unknown."""
    s = con.execute("SELECT team1, team2, team1_name, team2_name FROM c_series WHERE sid = ?", (sid,)).fetchone()
    if not s:
        return None, None
    ids = {store.canonical_id(con, s["team1"]) if s["team1"] else None: s["team1_name"],
           store.canonical_id(con, s["team2"]) if s["team2"] else None: s["team2_name"]}
    return clean(ids.get(tid)), clean(ids.get(opp_tid))


def clean(name):
    """Leaguepedia disambiguation suffix off ('LYON (2024 American Team)' -> 'LYON'); seen on dev c_series names."""
    return re.sub(r"\s*\([^)]*\)\s*$", "", name).strip() or None if name else None


def payload_of(o):
    """The compact, comparable part of a match_odds() answer (the fetch time is kept apart so it never forces a write)."""
    if not o or not o.get("found"):
        return {"found": False, "note": (o or {}).get("note") or (o or {}).get("error")}
    games = {k: {"p": v.get("team_prob"), "liq": v.get("liquidity")} for k, v in (o.get("games") or {}).items()}
    return {"found": True, "p": o.get("team_prob"), "src": o.get("source"), "liq": o.get("liquidity"), "flags": o.get("flags") or [],
            "market_id": o.get("market_id"), "best_of": o.get("best_of"), "start": o.get("start"), "games": games,
            "games_total": o.get("games_total") or [], "total_kills": o.get("total_kills") or {}}


def _inc(counts, k, n=1):
    counts[k] = counts.get(k, 0) + n


def capture_cycle(con, saved, market, now=None):
    """saved: [(forecast_id, forecast_at, rec)] of THIS cycle's committed records. market(team, opp, start) -> match_odds dict.
    Returns counts. Never raises. Phase 1 reads and looks up (no write transaction open); phase 2 writes and commits."""
    counts = {"v": VERSION}
    if not enabled() or market is None or not saved:
        return counts
    try:
        ensure(con)
        now = now or datetime.now(timezone.utc)
        if con.in_transaction:
            con.commit()                 # nothing of ours is pending; never hold a transaction across the lookups
        plan, t0 = {}, _mono()
        for fid, fat, rec in saved:      # phase 1: one plan per (series, team), lookups only
            sid, tid = rec.get("sid"), rec.get("tid")
            if sid and tid and (sid, tid) not in plan:
                try:
                    plan[(sid, tid)] = _plan_key(con, (sid, tid), rec, market, now, counts, t0)
                except Exception as e:      # noqa: BLE001 - one key never stops the others
                    _inc(counts, f"error: {type(e).__name__}")
                    plan[(sid, tid)] = {"last": None}
        if con.in_transaction:
            con.commit()
        n_pay = _rows(con, "lol_mkt_capture")
        n_link = _rows(con, "lol_mkt_capture_link")
        done = {}
        for fid, fat, rec in saved:      # phase 2: short write transaction
            try:
                sid, tid = rec.get("sid"), rec.get("tid")
                if not sid or not tid:
                    _inc(counts, "no_key")
                    continue
                k = (sid, tid)
                if k not in done:
                    p = plan.get(k) or {"last": None}
                    last = p.get("last")
                    ref = (last["id"], last["captured_at"]) if last is not None else (None, None)
                    if p.get("row") is not None:
                        if n_pay >= CAP_PAYLOAD:
                            _inc(counts, "skipped_cap_payload")
                        else:
                            cur = con.execute("INSERT INTO lol_mkt_capture (v, captured_at, sid, tid, opp_tid, team_name, opp_name,"
                                              " series_start, best_of, found, p_team, price_source, liquidity, market_id, retrieved_at,"
                                              " sha, payload) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", p["row"])
                            n_pay += 1
                            _inc(counts, "captured")
                            ref = (cur.lastrowid, p["row"][1])
                    done[k] = ref
                cid, cat = done[k]
                if n_link >= CAP_LINK:
                    _inc(counts, "skipped_cap_link")
                    continue
                con.execute("INSERT INTO lol_mkt_capture_link (forecast_id, capture_id, captured_at, forecast_at, platform, market_key,"
                            " line, stat, scope, model_version, sid, tid) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (fid, cid, cat, fat, rec.get("platform"), rec.get("market_key"), rec.get("line"), rec.get("stat"),
                             rec.get("scope"), rec.get("model_version"), sid, tid))
                n_link += 1
                _inc(counts, "linked")
            except Exception as e:      # noqa: BLE001 - one record never stops the others
                _inc(counts, f"error: {type(e).__name__}")
        con.commit()
    except Exception as e:      # noqa: BLE001 - the capture never affects the forecast cycle
        _inc(counts, f"error: {type(e).__name__}")
        try:
            con.rollback()
        except Exception:      # noqa: BLE001
            pass
    return counts


def _rows(con, tbl):
    """Row count of an append-only table (never deleted, AUTOINCREMENT ids from 1, so MAX(id) is the count)."""
    return con.execute(f"SELECT COALESCE(MAX(id), 0) FROM {tbl}").fetchone()[0]


def _plan_key(con, k, rec, market, now, counts, t0):
    """-> {"last": the key's last payload row or None, "row": a new payload row's values or None}. Reads + one lookup only."""
    sid, tid = k
    last = con.execute("SELECT id, captured_at, sha, found FROM lol_mkt_capture WHERE sid = ? AND tid = ? ORDER BY id DESC LIMIT 1",
                       (sid, tid)).fetchone()
    if last is not None and last["found"] == 1:          # only a found price is reused: a failed / missing lookup is retried
        # next cycle (transient-failure rule: never cache a failure)
        age = (now - (_parse(last["captured_at"]) or now)).total_seconds()
        if age < every_s():
            _inc(counts, "throttled")
            return {"last": last}
    team, oname = team_names(con, sid, tid, rec.get("opp_tid"))
    if not team:
        _inc(counts, "no_team_name")
        return {"last": last}
    if _BREAKER["until"] is not None and now < _BREAKER["until"]:
        _inc(counts, "skipped_breaker")
        return {"last": last}
    if _mono() - t0 > budget_s():
        _inc(counts, "skipped_budget")
        return {"last": last}
    failed = False
    try:
        o = market(team, oname, rec.get("series_start")) or {}
    except Exception as e:      # noqa: BLE001 - a failed lookup is logged as such (transient), never retried here
        o, failed = {"found": False, "error": type(e).__name__}, True
    if not failed and o.get("found"):
        ra = _parse(o.get("retrieved_at"))
        if ra is not None and (now - ra).total_seconds() > STALE_S:
            failed = True
            _inc(counts, "stale_feed")
    if failed:
        _inc(counts, "lookup_failed")
        _trip(now)
    elif _BREAKER["fails"]:
        reset_breaker()
    pl = payload_of(o)
    if not pl["found"] and not failed:
        pl["miss"] = miss_reason(team, oname, rec.get("series_start"))
    sha = store.sha(pl)
    if last is not None and last["sha"] == sha:
        _inc(counts, "unchanged")
        return {"last": last}
    row = (VERSION, _iso(now), sid, tid, rec.get("opp_tid"), team, oname, rec.get("series_start"), rec.get("best_of"),
           int(bool(pl.get("found"))), pl.get("p"), pl.get("src"), pl.get("liq"), pl.get("market_id"), o.get("retrieved_at"), sha,
           json.dumps(pl, default=str, separators=(",", ":")))
    return {"last": last, "row": row}


def miss_reason(team, opp, start):
    """For a not-found lookup: open moneyline listings within the match window of the start, and whether either team name
    appears in one - read from lol/odds' CACHED events only (no fetch) - plus the first MISS_NEAR_MAX of those listings'
    outcome names and start, so a reviewer can tell 'no market for this match' from 'name miss' for the registration gate.
    None when no cached events."""
    try:
        from .. import odds, teams
        events = (odds._EV or {}).get("data")
        if events is None:
            return None
        want = odds.when(start) if start else None
        near, names = 0, []
        team_seen = opp_seen = 0
        for ev in events:
            ml = next((m for m in ev.get("markets") or [] if m.get("sportsMarketType") == "moneyline"), None)
            if not ml or ml.get("closed"):
                continue
            st = odds.when(ml.get("gameStartTime"))
            if want is not None and (st is None or abs((st - want).total_seconds()) > odds.MATCH_WINDOW_H * 3600):
                continue
            near += 1
            outs = odds._jl(ml.get("outcomes")) or []
            if len(names) < MISS_NEAR_MAX:
                names.append({"teams": [str(x)[:60] for x in outs[:2]], "start": ml.get("gameStartTime")})
            team_seen |= any(teams.same_team(team, x) for x in outs)
            opp_seen |= bool(opp) and any(teams.same_team(opp, x) for x in outs)
        return {"open_near_start": near, "team_seen": bool(team_seen), "opp_seen": bool(opp_seen), "near": names}
    except Exception as e:      # noqa: BLE001 - diagnostics only
        return {"error": type(e).__name__}
