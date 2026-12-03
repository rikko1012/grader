"""mkc-1: shadow capture of the Polymarket match markets for every saved LoL forecast (flag LOL_MKT_CAPTURE, default OFF).

Why (model track 2026-12-03, logs/model_1203/lol/INVENTORY.md): the forward test of mk-1 (the live projection rescaled by
the market's win chance) needs the market's pre-match price on EVERY forecast. Production saves it only inside
lol_forecasts.inputs.team_win, and only when the offer carries a team name - PrizePicks yes, Underdog never (its "A vs B"
titles leave team = None, so forecast.team_win() returns early). The per-game Total Kills O/U, Games Total O/U and Game N
winner prices that lol/odds.match_odds already reads are saved nowhere.

What it does, ONLY when LOL_MKT_CAPTURE=1:
- After a forecast cycle has saved and committed its records, for each saved record it looks up the match markets for the
  record's series and team (names from c_series, the same lol/odds.match_odds the worker already calls, through the
  worker's 60 s event cache - no extra fetch per record) and writes:
  * lol_mkt_capture: one payload row per (series, team) when the payload changed and at least LOL_MKT_CAPTURE_EVERY_S
    (default 900 s) passed since that key's last row - captured_at (our clock), retrieved_at (the feed fetch time), the
    series price p_team, liquidity, flags, market id, per-game winner / total-kills / games-total prices;
  * lol_mkt_capture_link: one row per saved forecast id -> the payload row it was joined to, with platform, market_key,
    line, stat, scope, model_version. As-of: the payload's captured_at is either an earlier cycle's (throttled, <= 15 min
    before the forecast) or this cycle's, seconds after the forecast was saved; retrieved_at is the feed fetch time
    (the worker's 60 s event cache). A scorer counts it as pre-match only when captured_at and retrieved_at are both
    before the series' first game.
- Never an input: nothing here is read by forecast_one, the board, grades, chances, stakes, slips or settlement. A failure
  is swallowed and counted; the forecast cycle and its records are unchanged (they are committed before this runs).
- Bounded storage: rows older than LOL_MKT_CAPTURE_KEEP_DAYS (default 400) are deleted, and each table is capped
  (CAP_PAYLOAD / CAP_LINK rows, oldest deleted first), at most once per UTC day. Expected ~0.3-1.5 MB/day during a
  busy event (payload 0.8 KB measured on the saved 2026-10-17 Bo5 Polymarket page, <= 96 rows per (series, team) per
  day; link ~0.2 KB per saved forecast); hard cap ~150k x 0.8 KB + 400k x 0.2 KB = ~200 MB.
"""
import json
import os
import re
from datetime import datetime, timedelta, timezone

from . import store

VERSION = "mkc-1"
FLAG = "LOL_MKT_CAPTURE"
CAP_PAYLOAD = 150_000
CAP_LINK = 400_000
PRUNE_META = "mkc1:last_prune"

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


def keep_days():
    try:
        return max(1, int(os.getenv("LOL_MKT_CAPTURE_KEEP_DAYS", "400")))
    except ValueError:
        return 400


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


def capture_cycle(con, saved, market, now=None):
    """saved: [(forecast_id, forecast_at, rec)] of THIS cycle's committed records. market(team, opp, start) -> match_odds dict.
    Returns counts. Never raises."""
    counts = {"v": VERSION}
    if not enabled() or market is None or not saved:
        return counts
    try:
        ensure(con)
        now = now or datetime.now(timezone.utc)
        per_key = {}
        for fid, fat, rec in saved:
            try:
                sid, tid, opp = rec.get("sid"), rec.get("tid"), rec.get("opp_tid")
                if not sid or not tid:
                    counts["no_key"] = counts.get("no_key", 0) + 1
                    continue
                k = (sid, tid)
                if k not in per_key:
                    per_key[k] = _capture_key(con, k, opp, rec, market, now, counts)
                cid, cat = per_key[k]
                con.execute("INSERT INTO lol_mkt_capture_link (forecast_id, capture_id, captured_at, forecast_at, platform, market_key,"
                            " line, stat, scope, model_version, sid, tid) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (fid, cid, cat, fat, rec.get("platform"), rec.get("market_key"), rec.get("line"), rec.get("stat"),
                             rec.get("scope"), rec.get("model_version"), sid, tid))
                counts["linked"] = counts.get("linked", 0) + 1
            except Exception as e:      # noqa: BLE001 - one record never stops the others
                counts[f"error: {type(e).__name__}"] = counts.get(f"error: {type(e).__name__}", 0) + 1
        _prune(con, now, counts)
        con.commit()
    except Exception as e:      # noqa: BLE001 - the capture never affects the forecast cycle
        counts[f"error: {type(e).__name__}"] = counts.get(f"error: {type(e).__name__}", 0) + 1
        try:
            con.rollback()
        except Exception:      # noqa: BLE001
            pass
    return counts


def _capture_key(con, k, opp, rec, market, now, counts):
    """-> (capture row id, its captured_at) for (series, team): a new payload row when changed and due, else the last one."""
    sid, tid = k
    last = con.execute("SELECT id, captured_at, sha, found FROM lol_mkt_capture WHERE sid = ? AND tid = ? ORDER BY id DESC LIMIT 1",
                       (sid, tid)).fetchone()
    if last is not None and last["found"] == 1:          # only a found price is reused: a failed / missing lookup is retried
        # next cycle (transient-failure rule: never cache a failure)
        age = (now - (_parse(last["captured_at"]) or now)).total_seconds()
        if age < every_s():
            counts["throttled"] = counts.get("throttled", 0) + 1
            return last["id"], last["captured_at"]
    team, oname = team_names(con, sid, tid, opp)
    if not team:
        counts["no_team_name"] = counts.get("no_team_name", 0) + 1
        return (last["id"], last["captured_at"]) if last is not None else (None, None)
    try:
        o = market(team, oname, rec.get("series_start")) or {}
    except Exception as e:      # noqa: BLE001 - a failed lookup is logged as such (transient), never retried here
        o = {"found": False, "error": type(e).__name__}
    pl = payload_of(o)
    sha = store.sha(pl)
    if last is not None and last["sha"] == sha:
        counts["unchanged"] = counts.get("unchanged", 0) + 1
        return last["id"], last["captured_at"]
    cat = _iso(now)
    cur = con.execute("INSERT INTO lol_mkt_capture (v, captured_at, sid, tid, opp_tid, team_name, opp_name, series_start, best_of, found,"
                      " p_team, price_source, liquidity, market_id, retrieved_at, sha, payload) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (VERSION, cat, sid, tid, opp, team, oname, rec.get("series_start"), rec.get("best_of"), int(bool(pl.get("found"))),
                       pl.get("p"), pl.get("src"), pl.get("liq"), pl.get("market_id"), o.get("retrieved_at"), sha,
                       json.dumps(pl, default=str, separators=(",", ":"))))
    counts["captured"] = counts.get("captured", 0) + 1
    return cur.lastrowid, cat


def _prune(con, now, counts):
    day = now.strftime("%Y-%m-%d")
    if store.get_meta(con, PRUNE_META) == day:
        return
    cut = _iso(now - timedelta(days=keep_days()))
    n1 = con.execute("DELETE FROM lol_mkt_capture WHERE captured_at < ?", (cut,)).rowcount
    n2 = con.execute("DELETE FROM lol_mkt_capture_link WHERE forecast_at < ?", (cut,)).rowcount
    for tbl, cap in (("lol_mkt_capture", CAP_PAYLOAD), ("lol_mkt_capture_link", CAP_LINK)):
        top = con.execute(f"SELECT MAX(id) FROM {tbl}").fetchone()[0]
        if top is not None and top > cap:
            con.execute(f"DELETE FROM {tbl} WHERE id <= ?", (top - cap,))
    store.set_meta(con, PRUNE_META, day)
    counts["pruned"] = n1 + n2
