"""research-1220 CS2: the research data behind the player-card tabs (PDF: Player page, Split-filter engine, Research tabs, Defense
rankings page, Matchup). HLTV only (owner 2026-11-20: CS2 stats from HLTV, never BO3.gg). Display / research only: nothing here is
a grade, chance, stake or projection input and nothing is logged; the split chance sits beside the official chance, never in place
of it, and the official grade is untouched.

Reads (all bounded, all cached - research_cache: single flight, byte-bounded LRU, the last good answer kept on a failed read):
  player  one read per player per PLAYER_TTL: the player's HLTV maps of the last 365 days (every map, every stat column), teammates'
          kills on those maps (kill share, finish rank) and the opponents' VRS ranks around those dates. LIMIT MAX_ROWS.
  league  one aggregate per LEAGUE_TTL for every member: per team, the stats its opponents recorded over DEF_DAYS (defense), the
          event tiers (median VRS rank of the teams at each event over TIER_DAYS) and every team's rank now / four weeks ago.
          Built in a background thread; members never wait for it (the last good copy, or "pending").
  opponent one read per opponent per OPP_TTL: every player's maps against that team over DEF_DAYS (Similar).
  prices  one read per PRICES_TTL of the moneyline log (moneyline.py ml_forecasts, never archived): the last pre-match market
          chance per HLTV match - the only stored historical match price. Coverage starts when that log started (Oct 2026).
          The read takes most of a minute on the live disk, so no member waits for it (prices-ready-1224, SCOUT_PRICES_READY,
          "0" = as before): it runs behind the readers, who get the last copy, after a restart the one in PRICES_FILE.
  picks   indexed read of the pick log by exact match slug (picks_match) for Similar's past lines and the model's miss.
Rules stated once (research_api.md): HIGH_ROUND_RULE, BLOWOUT_RULE, TIER_RULE, research_core.defense_label, SPLIT_CHANCE_BASIS."""
import bisect
import json
import math
import os
import threading
import time
from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone

import research_cache as cache
import research_core as rc

DAYS = 365
DEF_DAYS = 120
TIER_DAYS = 365
MAX_ROWS = 3000                # map rows of one player's year (~100-250 maps); the read is bounded whatever the data
MAX_MATE_ROWS = 20000
MAX_SERIES = 150
PLAYER_TTL = 900
LEAGUE_TTL = 6 * 3600
LEAGUE_RETRY = 600
OPP_TTL = 3600
PRICES_TTL = 3600
PRICES_FILE, PRICES_FILE_H = "research_prices.json", 72      # beside the moneyline log; a copy older than this is not used
PRICES_CUTOFF = "earliest-baseline-start-1"  # includes unpriced baseline rows
FORM_TTL = 1800
MAPS_SERIES = 30               # a team's newest series read for the pick / ban / win table
MAPS_DAYS = 180

LOADER = None                  # tests: loader(nick, team, since) -> (hltv player id, map rows, mate rows, rank rows)
LEAGUE_LOADER = None           # tests: loader(def_since, tier_since) -> (defense rows, event-team rows, rank rows)
OPP_LOADER = None              # tests: loader(opponent name, since) -> (hltv team id, rows)
PRICES_LOADER = None           # tests: loader() -> [(match_id, team_a, team_b, prob_a)]
PICKS_LOADER = None            # tests: loader(slugs) -> [dict rows]
FORM_LOADER = None             # tests: loader(team name) -> {"team_id", "series": [...], "roster": [...], "lineup": [...]}

# research's own HLTV read slots (never the live card's hltv_maps.SLOTS): at most READ_SLOTS member-triggered research reads
# (player year, opponent, team form, team maps) hold a pool connection at once. A read that finds every slot busy for
# SLOT_WAIT s raises research_cache.Busy - a 503 with Retry-After that is NOT kept, so the next request simply tries again.
READ_SLOTS = threading.BoundedSemaphore(max(1, int(os.environ.get("RESEARCH_HLTV_SLOTS", "2") or 2)))
SLOT_WAIT = .15

STATS = ("kills", "hs", "assists", "deaths")
STAT_OF_PROP = {"kills": "kills", "hs": "hs"}
SCOPES = {"1": (1,), "12": (1, 2), "123": (1, 2, 3)}
MARKETS = tuple(f"{s}:{sc}" for s in STATS for sc in SCOPES)
OT_ROUNDS = 24                 # MR12: a map past 24 rounds went to overtime
BLOWOUT_MARGIN = 8
HIGH_ROUND_RULE = ("High round: a map that went to overtime (more than 24 rounds, MR12). A series is high round when any of its "
                   "counted maps was.")
BLOWOUT_RULE = "Blowout: a map won or lost by 8 or more rounds (13-5 or wider). A series is a blowout when every counted map was."
TIER_RULE = ("Event tier from HLTV only: the median VRS rank of the teams that played the event (each team's rank on the latest "
             "snapshot on or before its first match there, else its earliest later snapshot; never ranked = 300): S <= 12, A <= 30, "
             "B <= 60, C <= 120, D above.")
TIERS = ((12, "S"), (30, "A"), (60, "B"), (120, "C"))
UNRANKED = 300
SPLIT_CHANCE_BASIS = ("The live grade's own saved distribution and side rule (push removed, the kills cap). Only the player's "
                      "own form term is re-read on the filtered maps: kills per round (and headshots per kill on a headshot "
                      "line) with the live performance model's time weights (120-day half-life), shrunk toward the player's "
                      "own rate on all maps by the model's prior size (300 rounds; 25 kills for headshots per kill), as a "
                      "ratio to that own rate. No filter = exactly the official chance; a filter that keeps no maps for this "
                      "line gives no chance.")
FIELDS_MAP = ("n", "map", "k", "d", "a", "hs", "adr", "kast", "rating", "rounds", "own", "opp", "team_k", "finish", "ot", "blowout")


def _int(v):
    n = rc.num(v)
    return int(n) if n is not None and n == int(n) else None


def _day(v):
    return str(v)[:10] if v is not None else None


def _norm(s):
    return rc.norm(s)


def map_key(name):
    import hltv_maps
    return hltv_maps.map_key(name)


def _same_team(a, b):
    if not a or not b:
        return False
    if _norm(a) == _norm(b):
        return True
    try:
        import hltv
        return bool(hltv.same_team(a, b))
    except Exception:                                  # noqa: BLE001
        return False


def bo_of(fmt, won, lost, played):
    f = str(fmt or "").strip().lower()
    if f in ("bo1", "bo2", "bo3", "bo5"):
        return int(f[2])
    if f and not f.startswith("bo"):
        return 1                                       # a map code ('nuke', 'mrg') = a best of one (two_map_history)
    w, l_ = _int(won), _int(lost)
    if w is not None and l_ is not None:
        top = max(w, l_)
        return {1: 1, 2: 3, 3: 5}.get(top)
    return 1 if played == 1 else None


def tier_of(median_rank):
    if median_rank is None:
        return None
    for cut, t in TIERS:
        if median_rank <= cut:
            return t
    return "D"


class _slot:
    def __enter__(self):
        if not READ_SLOTS.acquire(timeout=SLOT_WAIT):
            raise cache.Busy("HLTV research read: all research read slots busy")
        return self

    def __exit__(self, *a):
        READ_SLOTS.release()
        return False


# ======================================================================================================== player read

_PLAYER_SQL = """
SELECT ps.matchid, mo.date, mm.number, mp.name, ps.mapid, ps.teamid, t.name, opp.teamid, ot.name,
       own.score, opp.score, ps.k, ps.d, mps.a, coalesce(mps.hs, mh.hs), ps.adr, ps.kast, ps.rating,
       mps.ok, mps.od, mo.lan, mo.event, sq.format, sown.score, sopp.score, mo.forfeited_maps
FROM player_stats ps
JOIN match_overview mo ON mo.matchid = ps.matchid
JOIN maps mp ON mp.mapid = ps.mapid
JOIN teams t ON t.teamid = ps.teamid
JOIN matches own ON own.matchid = ps.matchid AND own.teamid = ps.teamid AND own.mapid = ps.mapid AND own.sideid = 0
JOIN matches opp ON opp.matchid = ps.matchid AND opp.teamid <> ps.teamid AND opp.mapid = ps.mapid AND opp.sideid = 0
JOIN teams ot ON ot.teamid = opp.teamid
LEFT JOIN match_maps mm ON mm.matchid = ps.matchid AND mm.mapid = ps.mapid
LEFT JOIN map_player_stats mps ON mps.mapstatsid = mm.mapstatsid AND mps.playerid = ps.playerid AND mps.sideid = 0
LEFT JOIN map_headshots mh ON mh.mapstatsid = mm.mapstatsid AND mh.playerid = ps.playerid
LEFT JOIN matches sown ON sown.matchid = ps.matchid AND sown.teamid = ps.teamid AND sown.mapid = 0 AND sown.sideid = 0
LEFT JOIN matches sopp ON sopp.matchid = ps.matchid AND sopp.teamid <> ps.teamid AND sopp.mapid = 0 AND sopp.sideid = 0
LEFT JOIN scrape_queue sq ON sq.matchid = ps.matchid
WHERE ps.playerid = ANY(%(ids)s) AND ps.sideid = 0 AND ps.mapid <> 0 AND mo.date >= %(since)s AND mo.source = 'hltv'
  AND mo.date <= current_date AND mo.forfeited_maps = 0
ORDER BY mo.date DESC, ps.matchid DESC, mm.number
LIMIT %(lim)s
"""
_MATES_SQL = """
SELECT ps.matchid, ps.mapid, ps.teamid, ps.playerid, p.name, ps.k, ps.d
FROM player_stats ps JOIN players p ON p.playerid = ps.playerid
JOIN unnest(%(m)s::int[], %(t)s::int[]) AS want(matchid, teamid) ON want.matchid = ps.matchid AND want.teamid = ps.teamid
WHERE ps.sideid = 0 AND ps.mapid <> 0
LIMIT %(lim)s
"""
_RANKS_SQL = "SELECT teamid, date, rank FROM team_rankings WHERE teamid = ANY(%(t)s) AND date >= %(since)s ORDER BY teamid, date"


def _load_player(nick, team, since):
    import hltv
    con = hltv._connect()
    try:
        with con.cursor() as cur:
            ids = hltv._player_ids(cur, nick, team)
            if not ids:
                return None, [], [], []
            cur.execute(_PLAYER_SQL, {"ids": list(ids), "since": since, "lim": MAX_ROWS})
            rows = cur.fetchall()
            if not rows:
                return ids[0], [], [], []
            pairs = sorted({(r[0], r[5]) for r in rows})
            cur.execute(_MATES_SQL, {"m": [p[0] for p in pairs], "t": [p[1] for p in pairs], "lim": MAX_MATE_ROWS})
            mates = cur.fetchall()
            opps = sorted({r[7] for r in rows if r[7] is not None})
            rs = (date.fromisoformat(since) - timedelta(days=60)).isoformat()
            cur.execute(_RANKS_SQL, {"t": opps, "since": rs})
            ranks = cur.fetchall()
            return ids[0], rows, mates, ranks
    finally:
        con.close()


def _rank_index(ranks):
    by = {}
    for tid, d, rk in ranks:
        if tid is None or rk is None:
            continue
        by.setdefault(tid, []).append((_day(d), int(rk)))
    for v in by.values():
        v.sort()
    return by


def rank_at(index, tid, day, later=False):
    """The team's VRS rank on the latest snapshot on or before `day` (YYYY-MM-DD), or None. later=True (event tiers only): a
    team with no snapshot that old takes its earliest later one."""
    rows = index.get(tid)
    if not rows or not day:
        return None
    i = bisect.bisect_right(rows, (day, 10 ** 9)) - 1
    if i >= 0:
        return rows[i][1]
    return rows[0][1] if later else None


def verified_hs(k, hs):
    """The map's headshots when HLTV has a real headshot row (0 with 12+ kills is no row), else None."""
    k, hs = _int(k), _int(hs)
    if hs is None or k is None or (hs == 0 and k >= 12) or hs > k:
        return None
    return hs


def build_player(pid, rows, mates, ranks, today=None):
    """The cached per-player base: {"hltv_id", "since", "as_of", "series": [series newest first], "mates": {...}}.
    A series is one HLTV match: {"id", "date", "event", "env", "bo", "team", "team_id", "opp", "opp_id", "opp_rank",
    "maps_won", "maps_lost", "maps_played", "result", "score", "forfeit", "maps": [[FIELDS_MAP...]]}. A map with no map
    order (no match_maps row: forfeited / not read) has n = None: it counts for form (Role, KPR) but never for a Map 1 /
    Maps 1-2 / Maps 1-3 value."""
    today = today or date.today()
    since = (today - timedelta(days=DAYS)).isoformat()
    rix = _rank_index(ranks)
    teams, mate_rows = {}, {}
    for mid, mapid, tid, mpid, name, k, d in mates:
        teams.setdefault((mid, mapid, tid), []).append((mpid, name, _int(k)))
    by, order, seen = {}, [], set()
    for r in rows:
        mid, mapid = r[0], r[4]
        if (not mid or not mapid or (mid, mapid) in seen or not _day(r[1])
                or not since <= _day(r[1]) <= today.isoformat() or r[25]
                or not r[5] or not r[7] or r[5] == r[7] or not _final_score(_int(r[9]), _int(r[10]))):
            continue
        seen.add((mid, mapid))
        if mid not in by:
            by[mid] = []
            order.append(mid)
        by[mid].append(r)
    out = []
    for mid in order[:MAX_SERIES]:
        rs = by[mid]
        first = rs[0]
        tid, oid = first[5], first[7]
        maps = []
        for r in sorted(rs, key=lambda x: (x[2] is None, x[2] or 0)):
            k, d, own, opp = _int(r[11]), _int(r[12]), _int(r[9]), _int(r[10])
            rounds = own + opp if own is not None and opp is not None else None
            roster = teams.get((mid, r[4], tid), ())
            tk = fin = None
            # A truncated teammate query or a changed lineup must not create
            # an artificial first-place finish or a one-player market share.
            if (len(roster) == len({p for p, _, _ in roster}) == 5
                    and all(p and kk is not None and kk >= 0 for p, _, kk in roster)
                    and any(p == pid and kk == k for p, _, kk in roster)):
                tk = sum(kk for _, _, kk in roster)
                fin = 1 + sum(kk > k for _, _, kk in roster)
            ot = rounds is not None and rounds > OT_ROUNDS
            blow = own is not None and opp is not None and abs(own - opp) >= BLOWOUT_MARGIN
            maps.append([_int(r[2]), map_key(r[3]), k, d, _int(r[13]), verified_hs(k, r[14]), rc.rnd(r[15], 1), rc.rnd(r[16], 1),
                         rc.rnd(r[17], 2), rounds, own, opp, tk, fin, ot, blow])
            if tk:
                for p, name, kk in roster:
                    m = mate_rows.setdefault(tid, {}).setdefault(p, {"name": name, "maps": 0, "k": 0, "team_k_on": 0})
                    m["maps"] += 1
                    m["k"] += kk
                    m["team_k_on"] += tk
        won, lost = _int(first[23]), _int(first[24])
        played = sum(1 for m in maps if m[0] is not None)
        if won is None or lost is None:
            won = sum(1 for m in maps if m[10] is not None and m[11] is not None and m[10] > m[11])
            lost = sum(1 for m in maps if m[10] is not None and m[11] is not None and m[10] < m[11])
        day = _day(first[1])
        lan = first[20]
        out.append({"id": int(mid), "date": day, "event": first[21] or None, "env": None if lan is None else ("lan" if lan else "online"),
                    "bo": bo_of(first[22], first[23], first[24], played), "team": first[6], "team_id": tid, "opp": first[8], "opp_id": oid,
                    "opp_rank": rank_at(rix, oid, day), "maps_won": won, "maps_lost": lost, "maps_played": played,
                    "result": "W" if won > lost else "L" if lost > won else None, "score": f"{won}-{lost}",
                    "forfeit": bool(_int(first[25])), "maps": maps})
    mates_out = {}
    for tid, ps in mate_rows.items():
        mates_out[str(tid)] = {str(p): {"name": m["name"], "maps": m["maps"], "k": m["k"], "team_k_on": m["team_k_on"]}
                               for p, m in ps.items() if m["maps"]}
    return {"v": 1, "source": "HLTV", "hltv_id": pid, "since": since, "as_of": today.isoformat(), "series": out, "mates": mates_out}


def player_base(nick, team, today=None):
    """{"state": "ok", ...build_player} | {"state": "none"} (no HLTV player). Raises cache.Unavailable / cache.Busy."""
    key = ("r1220-player", _norm(nick), _norm(team), today)

    def read():
        day = today or date.today()
        since = (day - timedelta(days=DAYS)).isoformat()
        loader = LOADER
        if loader is None:
            import hltv
            if not hltv.dsn():
                raise RuntimeError("HLTV database not configured")
            loader = _load_player
        with _slot():
            pid, rows, mates, ranks = loader(nick, team, since)
        if not pid or not rows:
            return {"state": "none", "hltv_id": pid}
        return dict(build_player(pid, rows, mates, ranks, day), state="ok")
    return cache.fetch(key, read, PLAYER_TTL)


# ======================================================================================================== series rows per market

def scope_value(maps, stat, scope):
    """The stat over the scope's maps (Map 1 / Maps 1-2 / Maps 1-3), or None when a scope map was not played or the stat is
    missing on one of them (the way a line settles: Maps 1-2 needs both maps)."""
    want = SCOPES[scope]
    selected = [m for m in maps if type(m[0]) is int and m[0] in want]
    got = {m[0]: m for m in selected}
    if len(selected) != len(want) or len(got) != len(want):
        return None
    col = {"kills": 2, "deaths": 3, "assists": 4, "hs": 5}[stat]
    vals = [got[n][col] for n in want]
    if any(v is None for v in vals):
        return None
    return sum(vals)


def series_rows(base, scope, prices=None, tiers=None):
    """The base series as split-filter rows for one map scope: every market value, the counted maps' rounds / flags, the
    event tier and the pre-match win chance of the player's team (when the moneyline log has the match)."""
    out = []
    prices = prices or {}
    tiers = tiers or {}
    want = SCOPES[scope]
    for s in (base or {}).get("series") or ():
        counted = [m for m in s["maps"] if m[0] in want]
        full = len(counted) == len(want)
        rounds = sum(m[9] for m in counted) if full and all(m[9] is not None for m in counted) else None
        row = {k: v for k, v in s.items() if k != "maps"}
        row.update(maps=s["maps"], counted_maps=[m[1] for m in counted], maps_counted=len(counted) if full else 0,
                   rounds=rounds, high_round=bool(full and any(m[14] for m in counted)),
                   blowout=bool(full and counted and all(m[15] for m in counted)),
                   values={f"{st}:{sc}": scope_value(s["maps"], st, sc) for st in STATS for sc in SCOPES},
                   tier=tiers.get(_norm(s.get("event"))), win_p=team_price(prices.get(s["id"]), s.get("team")))
        out.append(row)
    return out


def team_price(entry, team):
    """The player's team's pre-match chance from one moneyline-log entry (team_a, team_b, prob_a), or None."""
    if not entry or not team:
        return None
    a, b, pa = entry
    pa = rc.num(pa)
    if pa is None or not 0 <= pa <= 1:
        return None
    if _same_team(a, team) and not _same_team(b, team):
        return round(pa, 4)
    if _same_team(b, team) and not _same_team(a, team):
        return round(1 - pa, 4)
    return None


def market_of(x):
    return f"{STAT_OF_PROP.get(x.get('prop'), x.get('prop'))}:{x.get('scope') or '12'}"


# ======================================================================================================== prices (moneyline log)

def _load_prices():
    import moneyline
    p = moneyline.db_path()
    if not p.exists():
        return []
    import sqlite_ro
    con = sqlite_ro.ro_connect(p, timeout=2)
    try:
        since = (date.today() - timedelta(days=DAYS + 30)).isoformat()
        cur = con.execute("""SELECT match_id, team_a, team_b, prob_a, logged_ts, start FROM ml_forecasts
                             WHERE model_version = ? AND match_id LIKE 'hltv:%' AND start IS NOT NULL
                               AND logged_ts >= ?
                             ORDER BY match_id, logged_ts""", (moneyline.MODEL_VERSION, since))
        return pre_match_prices(cur, moneyline._parse)
    finally:
        con.close()


def pre_match_prices(rows, parse):
    """[(match_id, team_a, team_b, prob_a)]: per match, the market baseline's (ml-baseline-1 only: never the shadow candidate
    or another model's row logged at the same time) last valid price logged strictly before the start. Even a missing quote
    can move the start earlier. Compare parsed UTC times, never text. rows: (match_id, team_a,
    team_b, prob_a, logged_ts, start) ordered by match_id - one match is held at a time."""
    out = []

    def close(group):
        starts = [s for s in (parse(r[5]) for r in group) if s is not None]
        if not starts:
            return
        start = min(starts)
        best = None
        for r in group:
            price = rc.num(r[3])
            if price is None or not 0 <= price <= 1:
                continue
            at = parse(r[4])
            if at is not None and at < start and (best is None or at > best[0]):
                best = (at, r)
        if best:
            r = best[1]
            out.append((r[0], r[1], r[2], r[3]))
    group, cur_id = [], None
    for r in rows:
        if r[0] != cur_id and group:
            close(group)
            group = []
        cur_id = r[0]
        group.append(r)
    if group:
        close(group)
    return out


class PendingPrices(dict):
    """No verified snapshot yet. A completed search with no prices returns a plain dict."""


_PEER_PRICES = ContextVar("cs2_peer_prices", default=False)


def peer_prices():
    """Similar can refresh a partial result, so skip the normal first-read wait on this request only."""
    token = _PEER_PRICES.set(True)
    try:
        return prices()
    finally:
        _PEER_PRICES.reset(token)


def prices():
    """{hltv match id (int): (team_a, team_b, prob_a)} - the last pre-match market chance logged per match. {} when none."""
    def read():
        rows = PRICES_LOADER() if PRICES_LOADER else _load_prices()
        out = {}
        for r in rows:
            mid = str(r[0] or "")
            if not mid.startswith("hltv:") or not mid[5:].isdigit():
                continue
            out[int(mid[5:])] = (r[1], r[2], r[3])
        return out
    key = ("r1220-prices",)
    try:
        if PRICES_LOADER or os.environ.get("SCOUT_PRICES_READY", "1").strip().lower() in ("0", "false", "off", "no"):
            return cache.fetch(key, read, PRICES_TTL)
        fresh = cache.fresh(key)
        if fresh is not None:
            return fresh
        kept = cache.peek(key)
        if kept is None:
            kept = _prices_file()
            if kept is not None:
                cache.keep_old(key, kept)
        with _PRICES_LOCK:
            go = not _PRICES_BG[0]
            _PRICES_BG[0] = True
        if go:
            try:
                threading.Thread(target=_prices_behind, args=(key, read), name="research-prices", daemon=True).start()
            except BaseException:                      # no thread to be had: the next reader tries again
                _PRICES_BG[0] = False
        if _PEER_PRICES.get():
            # The reader may already have finished, including a valid empty result.
            if kept is None:
                kept = cache.peek(key)
            return PendingPrices() if kept is None else kept
        until = time.time() + cache.WAIT               # no copy anywhere (the first start): as long as a second reader always waited
        while kept is None and time.time() < until and _PRICES_BG[0]:
            time.sleep(.02)
            kept = cache.peek(key)
        return kept or {}
    except (cache.Unavailable, cache.Busy):
        return PendingPrices() if _PEER_PRICES.get() else {}


_PRICES_LOCK, _PRICES_BG = threading.Lock(), [False]


def _prices_behind(key, read):
    """The slow read, one at a time and never on a member's request; a good one is also kept for the next restart."""
    try:
        def both():
            out = read()
            _prices_file(out)
            return out
        cache.fetch(key, both, PRICES_TTL)
    except (cache.Unavailable, cache.Busy):
        pass
    finally:
        _PRICES_BG[0] = False


def _prices_file(save=None):
    """The last good answer on disk (match id, teams, chance: nothing about a member). None = none young enough. Never raises."""
    import moneyline
    path = moneyline.db_path().parent / PRICES_FILE
    try:
        if save is None:
            if time.time() - path.stat().st_mtime > PRICES_FILE_H * 3600:
                return None
            doc = json.loads(path.read_text(encoding="utf-8"))
            # The baseline model did not change when the start rule changed.
            # Earlier snapshots have no timestamps to recheck on a cold start.
            if doc.get("model") != moneyline.MODEL_VERSION or doc.get("cutoff") != PRICES_CUTOFF:
                return None
            return {int(r[0]): (r[1], r[2], r[3]) for r in doc["rows"]}
        if save:                                       # an empty read never replaces a good copy
            tmp = path.with_name(PRICES_FILE + ".tmp")
            tmp.write_text(json.dumps({"model": moneyline.MODEL_VERSION, "cutoff": PRICES_CUTOFF,
                                       "rows": [[k, *v] for k, v in save.items()]},
                                      separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, path)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return None


# ======================================================================================================== league artifact

_DEF_SQL = """
SELECT opp.teamid, ot.name, count(DISTINCT (ps.matchid, ps.mapid)), count(*),
       sum(ps.k), count(ps.k), sum(ps.d), count(ps.d), sum(mps.a), count(mps.a),
       sum(coalesce(mps.hs, mh.hs)) FILTER (WHERE coalesce(mps.hs, mh.hs) IS NOT NULL AND NOT (coalesce(mps.hs, mh.hs) = 0 AND ps.k >= 12)
                                          AND coalesce(mps.hs, mh.hs) <= ps.k),
       count(*) FILTER (WHERE coalesce(mps.hs, mh.hs) IS NOT NULL AND NOT (coalesce(mps.hs, mh.hs) = 0 AND ps.k >= 12)
                        AND coalesce(mps.hs, mh.hs) <= ps.k),
       sum(own.score + opp.score)
FROM player_stats ps
JOIN match_overview mo ON mo.matchid = ps.matchid
JOIN matches own ON own.matchid = ps.matchid AND own.teamid = ps.teamid AND own.mapid = ps.mapid AND own.sideid = 0
JOIN matches opp ON opp.matchid = ps.matchid AND opp.teamid <> ps.teamid AND opp.mapid = ps.mapid AND opp.sideid = 0
JOIN teams ot ON ot.teamid = opp.teamid
LEFT JOIN match_maps mm ON mm.matchid = ps.matchid AND mm.mapid = ps.mapid
LEFT JOIN map_player_stats mps ON mps.mapstatsid = mm.mapstatsid AND mps.playerid = ps.playerid AND mps.sideid = 0
LEFT JOIN map_headshots mh ON mh.mapstatsid = mm.mapstatsid AND mh.playerid = ps.playerid
WHERE ps.sideid = 0 AND ps.mapid <> 0 AND mo.date >= %(since)s AND mo.source = 'hltv'
  AND mo.date <= current_date AND mo.forfeited_maps = 0
GROUP BY opp.teamid, ot.name
"""
_EVENT_SQL = """
SELECT mo.event, min(mo.date), m.teamid FROM match_overview mo
JOIN matches m ON m.matchid = mo.matchid AND m.mapid = 0 AND m.sideid = 0
WHERE mo.date >= %(since)s AND mo.source = 'hltv' AND mo.event IS NOT NULL
  AND mo.date <= current_date
GROUP BY mo.event, m.teamid
"""
_ALL_RANKS_SQL = "SELECT teamid, date, rank FROM team_rankings WHERE date >= %(since)s"
_LEAGUE = {"doc": None, "at": 0.0, "tried": 0.0, "running": False, "error": None}
_LEAGUE_LOCK = threading.Lock()


def _league_path():
    base = os.environ.get("CS2_DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, ".cache", "research_cs2_league.json")


def _load_league(def_since, tier_since):
    import hltv
    con = hltv._connect()
    try:
        with con.cursor() as cur:
            # pool connections are autocommit (SET LOCAL would be ignored): a session SET, as hltv._load_index does - the pool
            # sees "set statement_timeout" and resets the connection to its 5 s limit when it is handed back
            cur.execute("SET statement_timeout = 60000")
            cur.execute(_DEF_SQL, {"since": def_since})
            d = cur.fetchall()
            cur.execute(_EVENT_SQL, {"since": tier_since})
            e = cur.fetchall()
            cur.execute(_ALL_RANKS_SQL, {"since": (date.fromisoformat(tier_since) - timedelta(days=60)).isoformat()})
            r = cur.fetchall()
            return d, e, r
    finally:
        try:
            con.rollback()
        except Exception:                              # noqa: BLE001
            pass
        con.close()


def build_league(def_rows, event_rows, rank_rows, today=None):
    today = today or date.today()
    teams = {}
    for row in def_rows:
        tid, name, maps, pm, k, kn, d, dn, a, an, hs, hsn, rounds = row
        teams[str(tid)] = {"name": name, "maps": int(maps or 0), "player_maps": int(pm or 0),
                           "kills": rc.num(k), "kills_n": int(kn or 0), "deaths": rc.num(d), "deaths_n": int(dn or 0),
                           "assists": rc.num(a), "assists_n": int(an or 0), "hs": rc.num(hs), "hs_n": int(hsn or 0),
                           "rounds": rc.num(rounds)}
    table = rc.defense_table(teams, STATS)
    rix = _rank_index(r for r in rank_rows if _day(r[1]) and _day(r[1]) <= today.isoformat())
    ev = {}
    for event, first, tid in event_rows:
        if not _day(first) or _day(first) > today.isoformat():
            continue
        rk = rank_at(rix, tid, _day(first), later=True)
        ev.setdefault(_norm(event), {"name": event, "ranks": []})["ranks"].append(rk if rk is not None else UNRANKED)
    tiers, names = {}, {}
    for k, e in ev.items():
        if len(e["ranks"]) < 2:
            continue
        med = rc.median(e["ranks"])
        tiers[k] = tier_of(med)
        names[k] = e["name"]
    now_ranks = {}
    for tid, rows in rix.items():
        last = rows[-1]
        then = rank_at(rix, tid, (date.fromisoformat(last[0]) - timedelta(days=28)).isoformat())
        now_ranks[str(tid)] = {"rank": last[1], "as_of": last[0], "rank_4w_ago": then,
                               "change": (then - last[1]) if then is not None else None}
    return {"v": 1, "source": "HLTV", "as_of": today.isoformat(), "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "window_days": DEF_DAYS, "defense": table, "tiers": tiers, "events": names, "ranks": now_ranks,
            "rules": {"tier": TIER_RULE, "defense": DEFENSE_RULE}}


DEFENSE_RULE = (f"Stats a team allowed: what the players facing it recorded, per opposing player per map, over the last {DEF_DAYS} "
                f"days of HLTV maps. % vs league = against the average of every team. Rank 1 = allows the most. Soft at +"
                f"{rc.SOFT_PCT:.0f}% or more, Tough at {rc.TOUGH_PCT:.0f}% or less, Neutral between; under {rc.DEFENSE_MIN_MAPS} "
                f"maps no rank or label.")


def _league_refresh():
    try:
        from research_capacity import archive_slot
        today = date.today()
        ds, ts = (today - timedelta(days=DEF_DAYS)).isoformat(), (today - timedelta(days=TIER_DAYS)).isoformat()
        with archive_slot() as acquired:
            if acquired and LEAGUE_LOADER is None:
                import hltv
                if not hltv.dsn():
                    raise RuntimeError("HLTV database not configured")
                pool = hltv._CONNS.stats()
                acquired = pool["max"] - pool["open"] + pool["idle"] >= min(4, pool["max"])
            if not acquired:
                with _LEAGUE_LOCK:
                    _LEAGUE.update(tried=time.time() - LEAGUE_RETRY + 60)
                return
            d, e, r = (LEAGUE_LOADER or _load_league)(ds, ts)
            doc = build_league(d, e, r, today)
        if not doc["defense"]["teams"]:
            raise RuntimeError("empty defense table")     # a failed read, never an empty artifact swapped in
        with _LEAGUE_LOCK:
            _LEAGUE.update(doc=doc, at=time.time(), error=None)
        try:
            import json
            p = _league_path()
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, separators=(",", ":"))
            os.replace(tmp, p)
        except OSError:
            pass
    except Exception as e:                             # noqa: BLE001 - the last good artifact stays
        with _LEAGUE_LOCK:
            _LEAGUE["error"] = f"{type(e).__name__}: {str(e)[:160]}"
    finally:
        with _LEAGUE_LOCK:
            _LEAGUE["running"] = False


def league(block=False):
    """The league artifact (defense, tiers, ranks), or None while the first build runs. Never reads on a member's request: a
    stale artifact starts one background rebuild and is served meanwhile. block=True (tests, the warm job): build now."""
    with _LEAGUE_LOCK:
        doc, at, tried, running = _LEAGUE["doc"], _LEAGUE["at"], _LEAGUE["tried"], _LEAGUE["running"]
    if doc is None and not tried:
        try:
            import json
            with open(_league_path(), encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict) and saved.get("v") == 1:
                with _LEAGUE_LOCK:
                    _LEAGUE.update(doc=saved, at=os.path.getmtime(_league_path()))
                doc, at = saved, os.path.getmtime(_league_path())
        except (OSError, ValueError):
            pass
    now = time.time()
    due = doc is None or now - at > LEAGUE_TTL
    if due and not running and now - tried > (LEAGUE_RETRY if doc is None or tried else 0):
        with _LEAGUE_LOCK:
            if _LEAGUE["running"]:
                return _LEAGUE["doc"]
            _LEAGUE.update(running=True, tried=now)
        if block:
            _league_refresh()
        else:
            threading.Thread(target=_league_refresh, name="research-league", daemon=True).start()
    with _LEAGUE_LOCK:
        return _LEAGUE["doc"]


def league_reset():
    with _LEAGUE_LOCK:
        _LEAGUE.update(doc=None, at=0.0, tried=0.0, running=False, error=None)


def team_key(league_doc, name):
    """The league artifact's key (HLTV team id as text) of a board team name, or None."""
    if not league_doc or not name:
        return None
    teams = (league_doc.get("defense") or {}).get("teams") or {}
    n = _norm(name)
    exact = [k for k, t in teams.items() if _norm(t.get("name")) == n]
    if len(exact) == 1:
        return exact[0]
    near = [k for k, t in teams.items() if _same_team(name, t.get("name"))]
    return near[0] if len(near) == 1 else None


# ======================================================================================================== tabs

def _tonight(price):
    """The player's team's no-vig chance tonight from a team-odds entry, or None."""
    return (price or {}).get("p_team")


def gamelog(base, x, line, tonight=None, prices_=None, tiers=None):
    scope = str(x.get("scope") or "12")
    rows = series_rows(base, scope, prices_, tiers)
    market = market_of(x)
    doc = {"sport": "cs2", "source": "HLTV", "market": market, "markets": list(MARKETS), "line": rc.num(line),
           "map_fields": list(FIELDS_MAP), "since": (base or {}).get("since"), "as_of": (base or {}).get("as_of"),
           "rules": {"high_round": HIGH_ROUND_RULE, "blowout": BLOWOUT_RULE, "tier": TIER_RULE},
           "coverage": {"series": len(rows), "with_price": sum(1 for r in rows if r.get("win_p") is not None),
                        "with_rank": sum(1 for r in rows if r.get("opp_rank") is not None),
                        "with_tier": sum(1 for r in rows if r.get("tier"))},
           "tonight_p": rc.rnd(tonight, 3),
           "series": [_wire(r) for r in rows]}
    return rc.budget(doc)


def _wire(r):
    return {"id": r["id"], "date": r["date"], "event": r.get("event"), "tier": r.get("tier"), "env": r.get("env"), "bo": r.get("bo"),
            "team": r.get("team"), "opp": r.get("opp"), "opp_rank": r.get("opp_rank"), "result": r.get("result"), "score": r.get("score"),
            "maps_won": r.get("maps_won"), "maps_lost": r.get("maps_lost"), "maps_played": r.get("maps_played"),
            "win_p": r.get("win_p"), "rounds": r.get("rounds"), "high_round": r.get("high_round"), "blowout": r.get("blowout"),
            "forfeit": r.get("forfeit"), "values": {k: v for k, v in r["values"].items() if v is not None}, "maps": r["maps"]}


# --------------------------------------------------------------------------------------------- split chance

def _weighted_rate(maps_by_day, today_ord, hs=False):
    """perf._wsum over [(day ordinal, map row)]: (sum w*k, sum w*rounds) or, hs=True, (sum w*hs, sum w*k) over valid HS rows."""
    import perf
    hl = perf.PARAMS["hl"]
    a = b = 0.0
    for d, m in maps_by_day:
        if d >= today_ord:
            continue
        w = math.exp(-(today_ord - d) / hl)
        if hs:
            if m[5] is None or m[2] is None:
                continue
            a += w * m[5]
            b += w * m[2]
        else:
            if m[2] is None or m[9] is None:
                continue
            a += w * m[2]
            b += w * m[9]
    return a, b


def form_ratio(all_series, kept, today=None):
    """(kills-per-round ratio, headshots-per-kill ratio, maps kept) or None when the player has no counted rounds.

    The kept maps' kills per round (perf-2's time weights) shrunk toward the PLAYER'S OWN all-maps rate by perf-2's prior
    size (k0 rounds; k_hs kills for headshots per kill), over that own rate. A small filter therefore stays near the player's
    own level (ratio near 1), never pulled toward the league average; kept = every series gives exactly 1."""
    import perf
    p = perf.PARAMS
    today_ord = (today or date.today()).toordinal() + 1      # history strictly before tomorrow: every past map counts

    def maps_of(rows):
        out = []
        for s in rows:
            try:
                d = date.fromisoformat(s["date"]).toordinal()
            except (KeyError, TypeError, ValueError):
                continue
            out += [(d, m) for m in s["maps"]]
        return out
    ma, mk = maps_of(all_series), maps_of(kept)
    nk = sum(1 for _, m in mk if m[2] is not None)
    k_all, r_all = _weighted_rate(ma, today_ord)
    if r_all <= 0 or k_all <= 0:
        return None
    if [s.get("id") for s in kept] == [s.get("id") for s in all_series]:
        return 1.0, 1.0, nk
    own = k_all / r_all
    k_k, r_k = _weighted_rate(mk, today_ord)
    kr = ((k_k + p["k0"] * own) / (r_k + p["k0"])) / own
    h_all, hk_all = _weighted_rate(ma, today_ord, hs=True)
    hr = 1.0
    if h_all > 0 and hk_all > 0:
        own_h = h_all / hk_all
        h_k, hk_k = _weighted_rate(mk, today_ord, hs=True)
        hr = ((h_k + p["k_hs"] * own_h) / (hk_k + p["k_hs"])) / own_h
    return kr, hr, nk


def _calibrated_split(x, all_series, kept, line, today):
    """Replay the map that produced this exact shown side. Never grade or apply a second map."""
    import esports_cal as ec
    unavailable = {"available": False, "reason": "This line has no matching calibration for a split."}
    raw, shown, tag = x.get("p_raw"), x.get("p"), x.get("cal_v")
    if any(isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 1 for p in (raw, shown)):
        return unavailable
    try:
        layer = ec._obj()
        if not layer or not tag or tag != ec._tag(layer):
            return unavailable
        # The usual line_chance check still has to reproduce the raw model at the observed offer.
        base = {k: v for k, v in x.items() if k not in ("cal_v", "p_raw")}
        base["p"] = raw
        result = split_chance(base, all_series, kept, line, today)
        if not result.get("available"):
            return result
        def adjusted(item):
            side = item.get("side")
            if side not in ("over", "under"):
                raise ValueError("no side")
            value = ec._side_chance(layer, x["prop"], x.get("scope"), side, item["p_side"])
            if value is None or not 0 <= value <= 1:
                raise ValueError("no matching calibration bin")
            return round(value, 3)
        official = result["official"]
        if ({"More": "over", "Less": "under"}.get(x.get("side")) != official["side"]
                or abs(adjusted(official) - shown) > .00051):
            return unavailable
        at = official["at_this_line"]
        if not at:
            return unavailable
        at["p_side"] = adjusted(at)
        official["p_side"] = shown
        p = adjusted(result)
        result["p_side"] = p
        result["p_over"] = p if result["side"] == "over" else round(1 - p, 3)
        result["p_under"] = round(1 - result["p_over"], 3)
        result["calibration"] = tag
        result["basis"] += " The same calibration as the line is applied once."
        return result
    except (AttributeError, KeyError, TypeError, ArithmeticError, ValueError):
        return unavailable


def split_chance(x, all_series, kept, line, today=None):
    """{"side", "p_side", "p_over", "p_under", "p_push", "projection", "official": {...}, "basis"} on the kept series, or
    {"available": False, "reason"} when the row's saved distribution is not the one behind its grade (line_chance's own check)."""
    import line_chance
    import dist_view
    if x.get("cal_v") or x.get("p_raw") is not None:
        return _calibrated_split(x, all_series, kept, line, today)
    base_line = x.get("graded_line") if x.get("graded_line") is not None else x.get("line")
    official = line_chance.cs2_at(x, base_line)
    if official is None:
        return {"available": False, "reason": "Grader's saved distribution for this line is not available."}
    try:
        line = float(line)
    except (TypeError, ValueError):
        return {"available": False, "reason": "No line."}
    market = market_of(x)
    filtered = [s.get("id") for s in kept] != [s.get("id") for s in all_series]
    # the thin flag and the empty check count maps the way the split summary does: the line's own maps, series with a value
    counted = sum(int(s.get("maps_counted") or 0) for s in kept if rc.num((s.get("values") or {}).get(market)) is not None)
    if filtered and counted == 0:
        return {"available": False, "reason": "No maps for this line in the filtered sample."}
    fr = form_ratio(all_series, kept, today) if filtered else (1.0, 1.0, None)
    if fr is None:
        return {"available": False, "reason": "No past maps to compare."}
    kr, hr, form_maps = fr
    dist = dict(x["dist"])
    if dist.get("kind") == "normal":
        lam, sd = float(dist["lam"]), float(dist["sd"])
        lam2 = lam * kr
        dist.update(lam=lam2, sd=sd / math.sqrt(max(lam, 1.0)) * math.sqrt(max(lam2, 1.0)))
    elif dist.get("kind") == "hs_bb":
        dist.update(lam_kills=float(dist["lam_kills"]) * kr, hs_per_kill=min(max(float(dist["hs_per_kill"]) * hr, 1e-6), 1 - 1e-6))
    else:
        return {"available": False, "reason": "Grader's saved distribution for this line is not available."}
    pmf = dist_view.pmf(dist)
    if not pmf:
        return {"available": False, "reason": "Grader's saved distribution for this line is not available."}
    mean = sum(k * v for k, v in pmf.items())
    o, u, q = line_chance._three(pmf, line)
    got = line_chance._cs2_side(o, u, x.get("prop"), mean, line)
    if got is None:
        return {"available": False, "reason": "No chance at this line."}
    side, pm = got
    po, pu = round(pm, 3), round(1 - pm, 3)
    at_line = line_chance.cs2_at(x, line)
    return {"available": True, "line": line, "side": side, "p_side": po if side == "over" else pu, "p_over": po, "p_under": pu,
            "p_push": round(q, 4), "projection": round(mean, 1), "form_ratio": round(kr, 4),
            **({"hs_ratio": round(hr, 4)} if dist.get("kind") == "hs_bb" else {}),
            "maps": counted, "thin": counted < rc.MIN_SPLIT_MAPS,
            "form_maps": form_maps if filtered else sum(1 for s in kept for m in s["maps"] if m[2] is not None),
            "official": {"line": rc.num(base_line), "side": official["side"], "p_side": official["p_side"],
                         "at_this_line": None if at_line is None else {"side": at_line["side"], "p_side": at_line["p_side"]}},
            "basis": SPLIT_CHANCE_BASIS}


def split(base, x, q, tonight=None, prices_=None, tiers=None, today=None):
    scope = str(x.get("scope") or "12")
    rows = series_rows(base, scope, prices_, tiers)
    market = market_of(x)
    f = rc.parse_filters(q, MARKETS)
    kept = rc.apply_filters(rows, f, market)
    line = rc.num(q.get("line")) if rc.num(q.get("line")) is not None else rc.num(x.get("line"))
    slider = f.get("stat") or market
    # An alternate distribution has its own scope and no implicit quote.
    out = rc.split_summary(rows, kept, slider, line if slider == market else rc.num(q.get("line")),
                           maps_of=lambda r: len(SCOPES[slider.split(":")[1]]))
    out.update(sport="cs2", market=market, slider_market=f.get("stat") or market, filters={k: v for k, v in f.items()},
               split_chance=split_chance(x, rows, kept, line, today), tonight=tonight_setting(x, tonight))
    if f.get("stat") and f["stat"] != market:
        line_vals = rc.split_summary(rows, kept, market, line)
        out["line_market"] = {k: line_vals[k] for k in ("n", "avg", "median", "over", "under", "push", "maps", "thin")}
    return out


def tonight_setting(x, tonight=None, opp_rank=None):
    """The "Tonight's setting" preset: the filters that describe tonight's match, for one click on the card."""
    f = {}
    env = None
    try:
        import hltv
        env = hltv.event_env_from_title(x.get("event")) if x.get("event") else None
    except Exception:                                  # noqa: BLE001
        env = None
    if env in ("lan", "online"):
        f["env"] = env
    if _int(x.get("bo")):
        f["bo"] = [_int(x.get("bo"))]
    if tonight is not None:
        lo = max(0.0, round(tonight - rc.ODDS_BAND, 2))
        f.update(winp_lo=lo, winp_hi=min(1.0, round(tonight + rc.ODDS_BAND, 2)))
    if opp_rank:
        f.update(rank_lo=max(1, opp_rank - 10), rank_hi=opp_rank + 10)
    return f


# --------------------------------------------------------------------------------------------- role

def role(base, x, line, tonight=None, today=None):
    scope = str(x.get("scope") or "12")
    rows = series_rows(base, scope)
    market = market_of(x)
    team = x.get("team_name") or x.get("team")
    mine = [r for r in rows if _same_team(r.get("team"), team)] if team else rows
    tid = mine[0].get("team_id") if mine else None
    pid = (base or {}).get("hltv_id")
    all_maps = [m for r in mine for m in r["maps"]]
    kd_maps = [m for m in all_maps if m[2] is not None and m[3] is not None]
    k, d = sum(m[2] for m in kd_maps), sum(m[3] for m in kd_maps)
    team_k = sum(m[12] for m in all_maps if m[12] and m[2] is not None)
    k_on = sum(m[2] for m in all_maps if m[12] and m[2] is not None)
    rated = [(m[8], m[9]) for m in all_maps if m[8] is not None and m[9]]
    hs_rows = [(m[5], m[2]) for m in all_maps if m[5] is not None and m[2]]
    rounds = sum(m[9] for m in all_maps if m[9] and m[2] is not None)
    round_kills = sum(m[2] for m in all_maps if m[9] and m[2] is not None)
    mates = ((base or {}).get("mates") or {}).get(str(tid)) or {}
    lst = []
    for p, m in mates.items():
        if m["maps"] < 3 or not m["team_k_on"]:
            continue
        lst.append({"name": m["name"], "maps": m["maps"], "share": round(m["k"] / m["team_k_on"], 3),
                    "kills_per_map": round(m["k"] / m["maps"], 1), "me": str(p) == str(pid)})
    lst.sort(key=lambda e: (-e["share"], e["name"] or ""))
    spot = next((i + 1 for i, e in enumerate(lst) if e["me"]), None)
    per_map = {}
    for m in all_maps:
        if m[2] is None or not m[9] or not m[1]:
            continue
        e = per_map.setdefault(m[1], {"maps": 0, "kills": 0, "rounds": 0})
        e["maps"] += 1
        e["kills"] += m[2]
        e["rounds"] += m[9]
    wl = rc.wins_losses(mine, market, line)
    tag = None
    try:
        import cs2_roles
        tag = cs2_roles.card_role(x.get("nick") or x.get("player"), team, facts=True)
    except Exception:                                  # noqa: BLE001
        tag = None
    flags = [str(f) for f in (x.get("flags") or ())]
    return {"sport": "cs2", "market": market, "line": rc.num(line), "team": team, "maps": len(all_maps), "series": len(mine),
            "spot": spot, "of": len(lst) or None, "kill_share": round(k_on / team_k, 3) if team_k else None,
            "team_kill_share": lst, "finish": rc.finish_distribution([m[13] for m in all_maps if m[2] is not None]),
            "wins_losses": wl, "tonight_p": rc.rnd(tonight, 3),
            "if_win_lose": {"p_win": rc.rnd(tonight, 3), "expected": rc.blend(wl["win"]["avg"], wl["loss"]["avg"], tonight),
                            "basis": "p x average in wins + (1 - p) x average in losses, tonight's no-vig win chance"},
            "kd": round(k / d, 2) if d else None, "kpr": round(round_kills / rounds, 3) if rounds else None,
            "rating": round(sum(a * b for a, b in rated) / sum(b for _, b in rated), 2) if rated else None,
            "hs_pct": round(100.0 * sum(a for a, _ in hs_rows) / sum(b for _, b in hs_rows), 1) if hs_rows else None,
            "per_map": {mk: {"maps": e["maps"], "kpr": round(e["kills"] / e["rounds"], 3), "kills_per_map": round(e["kills"] / e["maps"], 1)}
                        for mk, e in sorted(per_map.items())},
            "tag": {"role": x.get("role_label") or (tag or {}).get("role") or None, "stat_role": (tag or {}).get("stat_role"),
                    "awper": bool(x.get("awp") is True or "awp" in str(x.get("role_label") or "").lower()),
                    "awp_share": (tag or {}).get("awp_share"), "igl": bool((tag or {}).get("igl"))},
            "stand_in": any("stand-in" in f.lower() for f in flags) or bool(x.get("is_standin")),
            "role_change": str(x.get("awp_src") or "").startswith("Role change")}


# --------------------------------------------------------------------------------------------- defense

def defense_for(league_doc, opponent, prop):
    """The opponent's defense entry for the line's stat, or None."""
    k = team_key(league_doc, opponent)
    if not k:
        return None
    t = league_doc["defense"]["teams"][k]
    return {"team": t["name"], "team_id": k, "maps": t["maps"], "stat": STAT_OF_PROP.get(prop, prop),
            "stats": t["stats"], "focus": t["stats"].get(STAT_OF_PROP.get(prop, prop))}


def rankings(league_doc, stat="kills", limit=300):
    teams = (league_doc or {}).get("defense", {}).get("teams") or {}
    rows = []
    for k, t in teams.items():
        s = (t.get("stats") or {}).get(stat) or {}
        if s.get("rank") is None:
            continue
        rows.append({"team": t["name"], "team_id": k, "maps": t["maps"], **s,
                     "spider": {st: (t["stats"].get(st) or {}).get("pct") for st in STATS}})
    rows.sort(key=lambda r: r["rank"])
    return {"sport": "cs2", "stat": stat, "stats": list(STATS), "league": (league_doc or {}).get("defense", {}).get("league"),
            "window_days": DEF_DAYS, "as_of": (league_doc or {}).get("as_of"), "rule": DEFENSE_RULE, "teams": rows[:limit]}


def softest_tonight(league_doc, board_rows, limit=25):
    """Tonight's graded CS2 lines against the softest defenses for their stat (Soft first, then by % vs league)."""
    out = []
    for book, rid, x, rec in board_rows:
        d = defense_for(league_doc, x.get("opp_name") or x.get("opponent"), x.get("prop"))
        f = (d or {}).get("focus") or {}
        if f.get("pct") is None or f.get("rank") is None:
            continue
        sc = (rec or {}).get("scout") or {}
        out.append({"book": book, "id": rid, "player": x.get("nick") or x.get("player"), "team": x.get("team_name") or x.get("team"),
                    "opp": d["team"], "market": market_of(x), "line": x.get("line"), "side": sc.get("side"), "p_side": sc.get("p_side"),
                    "grade": sc.get("grade"), "start": x.get("start"), "allowed": f.get("allowed"), "league": f.get("league"),
                    "pct": f.get("pct"), "rank": f.get("rank"), "of": f.get("of"), "label": f.get("label")})
    out.sort(key=lambda r: (-(r["pct"] or 0), r["player"] or ""))
    return out[:limit]


# --------------------------------------------------------------------------------------------- team form

def _form_read(team):
    with _slot():
        return _form_read_now(team)


def _form_read_now(team):
    if FORM_LOADER is not None:
        return FORM_LOADER(team)
    import hltv_source as hs
    tid = hs.resolve_team(team)
    if not tid:
        return {"team_id": None, "series": [], "roster": [], "lineup": []}
    ser = hs._team_series(tid)[:15]
    matches = hs._matches([m for m, _ in ser])
    roster = hs._roster(tid)
    lineup = []
    if matches:
        g = next((g for g in matches[0].get("games") or [] if g.get("id")), None)
        if g:
            board = hs._boards([g["id"]]).get(int(g["id"])) or []
            lineup = [{"id": r["steam_profile"]["player_id"], "nickname": r["steam_profile"]["nickname"]} for r in board
                      if (r.get("team_clan") or {}).get("team_id") == tid]
    return {"team_id": tid, "series": matches, "roster": roster, "lineup": lineup}


def team_form(team, league_doc=None, today=None):
    """Rank + movement, W/L streak, the newest series with map scores, event tier, the roster with a stand-in flag and the
    days since the last match. Raises cache.Unavailable / cache.Busy."""
    def read():
        return _form_read(team)
    raw = cache.fetch(("r1220-form", _norm(team)), read, FORM_TTL)
    tid = raw.get("team_id")
    today = today or date.today()
    tiers = (league_doc or {}).get("tiers") or {}
    series = []
    for m in raw.get("series") or []:
        me1 = m.get("team1_id") == tid
        opp = (m.get("team2") if me1 else m.get("team1")) or {}
        own_s, opp_s = (m.get("team1_score"), m.get("team2_score")) if me1 else (m.get("team2_score"), m.get("team1_score"))
        maps = []
        for g in m.get("games") or []:
            w = (g.get("winner_team_clan") or {}).get("team_id")
            a, b = g.get("winner_clan_score"), g.get("loser_clan_score")
            mine = (a, b) if w == tid else (b, a)
            known = w is not None and a is not None and b is not None
            maps.append({"map": map_key(g.get("map_name")) or g.get("map_name"), "n": g.get("number"),
                         "score": f"{mine[0]}-{mine[1]}" if known else None, "won": (w == tid) if w is not None else None})
        both = own_s is not None and opp_s is not None       # a missing score is missing, never 0
        res = None if not both else "W" if own_s > opp_s else "L" if opp_s > own_s else None
        ev = (m.get("tournament") or {}).get("name")
        series.append({"id": m.get("id"), "date": m.get("start_date"), "opp": opp.get("name"), "score": f"{own_s}-{opp_s}" if both else None,
                       "result": res, "event": ev, "tier": tiers.get(_norm(ev)), "env": m.get("env"), "bo": m.get("bo_type"),
                       "maps": maps, "forfeit": m.get("status") == "defwin"})
    streak = None
    if series and series[0]["result"]:
        n = 0
        for s in series:
            if s["result"] != series[0]["result"]:
                break
            n += 1
        streak = {"result": series[0]["result"], "n": n, "label": f"{series[0]['result']}{n}"}
    roster_ids = {str(p.get("id")) for p in raw.get("roster") or []}
    lineup = raw.get("lineup") or []
    players = [{"id": p.get("id"), "nickname": p.get("nickname"), "stand_in": str(p.get("id")) not in roster_ids if roster_ids else None}
               for p in lineup] or [{"id": p.get("id"), "nickname": p.get("nickname"), "stand_in": False} for p in raw.get("roster") or []]
    last = series[0]["date"] if series else None
    rank = ((league_doc or {}).get("ranks") or {}).get(str(tid)) if tid else None
    wl = [s["result"] for s in series[:10] if s["result"]]
    return {"sport": "cs2", "team": team, "team_id": tid, "rank": rank, "streak": streak,
            "last10": {"won": wl.count("W"), "lost": wl.count("L")}, "series": series,
            "roster": players, "stand_in": any(p.get("stand_in") for p in players),
            "days_since_last": (today - date.fromisoformat(last)).days if last else None, "last_match": last}


# --------------------------------------------------------------------------------------------- similar

_OPP_SQL = """
SELECT ps.matchid, mo.date, mm.number, mp.name, ps.playerid, p.name, ps.teamid, t.name, ps.k, ps.d, mps.a,
       coalesce(mps.hs, mh.hs), own.score, om.score, sown.score, sopp.score
FROM matches om
JOIN match_overview mo ON mo.matchid = om.matchid
JOIN scrape_queue sq ON sq.matchid = om.matchid AND sq.status = 'done'
JOIN player_stats ps ON ps.matchid = om.matchid AND ps.mapid = om.mapid AND ps.teamid <> om.teamid AND ps.sideid = 0
JOIN players p ON p.playerid = ps.playerid
JOIN teams t ON t.teamid = ps.teamid
JOIN maps mp ON mp.mapid = ps.mapid
JOIN matches own ON own.matchid = ps.matchid AND own.teamid = ps.teamid AND own.mapid = ps.mapid AND own.sideid = 0
LEFT JOIN match_maps mm ON mm.matchid = ps.matchid AND mm.mapid = ps.mapid
LEFT JOIN map_player_stats mps ON mps.mapstatsid = mm.mapstatsid AND mps.playerid = ps.playerid AND mps.sideid = 0
LEFT JOIN map_headshots mh ON mh.mapstatsid = mm.mapstatsid AND mh.playerid = ps.playerid
LEFT JOIN matches sown ON sown.matchid = ps.matchid AND sown.teamid = ps.teamid AND sown.mapid = 0 AND sown.sideid = 0
LEFT JOIN matches sopp ON sopp.matchid = ps.matchid AND sopp.teamid = om.teamid AND sopp.mapid = 0 AND sopp.sideid = 0
WHERE om.teamid = %(tid)s AND om.sideid = 0 AND om.mapid <> 0 AND mo.date >= %(since)s AND mo.source = 'hltv'
  AND mo.forfeited_maps = 0 AND mo.date <= current_date
  AND mm.number BETWEEN 1 AND 5 AND mm.mapstatsid IS NOT NULL
ORDER BY mo.date DESC, ps.matchid DESC
LIMIT %(lim)s
"""


def _load_opp(opponent, since):
    import hltv
    con = hltv._connect()
    try:
        with con.cursor() as cur:
            tid = hltv.canonical_team_id(cur, opponent)
            if not tid:
                return None, []
            cur.execute(_OPP_SQL, {"tid": tid, "since": since, "lim": 4000})
            return tid, cur.fetchall()
    finally:
        con.close()


def _final_score(a, b):
    if any(type(v) is not int or v < 0 for v in (a, b)):
        return False
    high, low = max(a, b), min(a, b)
    return ((high == 13 and low <= 11) or
            (high >= 16 and (high - 16) % 3 == 0 and 2 <= high - low <= 4))


def opponent_rows(opponent, today=None):
    """Every player's series against this team over DEF_DAYS: {"team_id", "series": [{"id", "date", "player", "player_id", "team",
    "maps": [[n, map, k, d, a, hs]], "won", "lost"}]}. Raises cache.Unavailable / cache.Busy."""
    def read():
        day = today or date.today()
        since = (day - timedelta(days=DEF_DAYS)).isoformat()
        loader = OPP_LOADER
        if loader is None:
            import hltv
            if not hltv.dsn():
                raise RuntimeError("HLTV database not configured")
            loader = _load_opp
        with _slot():
            tid, rows = loader(opponent, since)
        by, invalid, seen = {}, set(), set()
        clipped = rows[-1][0] if len(rows) >= 4000 else None
        for r in rows:
            mid, d, n, mname, pid, pname, tid2, tname, k, dd, a, hs, own, opp, sw, sl = r
            if (not tid or not tid2 or tid2 == tid or not pid or not mid or mid == clipped or not pname or not tname
                    or not d or _day(d) > day.isoformat() or type(n) is not int or not 1 <= n <= 5
                    or (mid, pid, n) in seen or (mid, pid, mname) in seen or not _final_score(own, opp)):
                invalid.add((mid, pid))
                continue
            seen.add((mid, pid, n))
            seen.add((mid, pid, mname))
            e = by.setdefault((mid, pid), {"id": int(mid), "date": _day(d), "player": pname, "player_id": pid, "team": tname, "team_id": tid2,
                                           "won": _int(sw), "lost": _int(sl), "maps": []})
            if e["team_id"] != tid2 or e["team"] != tname or e["date"] != _day(d) or e["player"] != pname:
                invalid.add((mid, pid))
                continue
            e["maps"].append([_int(n), map_key(mname), _int(k), _int(dd), _int(a), verified_hs(k, hs), _int(own), _int(opp)])
        out = sorted((v for k, v in by.items() if k not in invalid), key=lambda e: (e["date"], e["id"]), reverse=True)
        for e in out:
            e["maps"].sort(key=lambda m: (m[0] is None, m[0] or 0))
        return {"team_id": tid, "series": out[:1500]}
    return cache.fetch(("r1220-opp", _norm(opponent), today), read, OPP_TTL)


def _cold_team_names():
    """One small local read per cold comparison, without starting an HLTV index load.

    Keep ambiguous spellings ambiguous. The live resolver wins as soon as it is ready.
    """
    try:
        import matchid
        if matchid.ready():
            return {}
        with matchid.ALIASES_PATH.open('rb') as f:
            raw = f.read(131073)
        if len(raw) > 131072:
            return {}
        names = {}
        for row in json.loads(raw)['aliases']:
            if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip()
                                                    for k in ('name', 'hltv_name', 'proof')):
                continue
            tid = row.get('team_id')
            spelling, canonical = matchid.norm(row.get('name')), matchid.norm(row.get('hltv_name'))
            if type(tid) is not int or tid <= 0 or not spelling or not canonical:
                continue
            for key in (spelling, canonical):
                names.setdefault(key, set()).add((tid, canonical))
        return names
    except (ImportError, AttributeError, KeyError, OSError, TypeError, ValueError):
        return {}


def _cold_peer_price(quote, rows, opponent, opponent_id, names):
    """A verified alias can only restore the side of this exact historical match."""
    import matchid
    team, tid = rows[0].get('team'), rows[0].get('team_id')
    if (not names or matchid.ready() or not team or not opponent or type(tid) is not int or tid <= 0 or
            type(opponent_id) is not int or opponent_id <= 0 or tid == opponent_id or
            any(v.get('team_id') != tid or v['team'] != team for v in rows)):
        return None
    a, b, p = quote
    target = {(tid, matchid.norm(team))}
    if names.get(matchid.norm(team)) != target or _same_team(team, opponent):
        return None
    for own, other in ((a, b), (b, a)):
        if names.get(matchid.norm(own)) != target or _same_team(own, opponent):
            continue
        if not _same_team(other, opponent) or names.get(matchid.norm(other)) == target:
            continue
        if any(key in names and (len(names[key]) != 1 or next(iter(names[key]))[0] != opponent_id)
               for key in (matchid.norm(other), matchid.norm(opponent))):
            continue
        # Only substitute the verified name, never a probability from another game.
        return team_price((team, b, p) if own == a else (a, team, p), team)
    return None


def similar(x, opp_doc, prices_=None, picks_rows=None, tonight=None):
    """Other players against tonight's opponent: their value of this market in each series, their spot on their team in that
    series (finish by this stat over the counted maps), their role, their team's pre-match chance, their offered line and result
    where the pick log has one, and how the model's projection did against this team (actual - projection)."""
    scope = str(x.get("scope") or "12")
    stat = STAT_OF_PROP.get(x.get("prop"), x.get("prop"))
    prices_ = prices_ or {}
    opponent = x.get("opp_name") or x.get("opponent")
    line_of = {}
    miss, missed = [], set()
    for p in picks_rows or []:
        mid = str(p.get("match_slug") or "")
        if not mid.startswith("hltv-"):
            continue
        k = (mid[5:], _norm(p.get("player")), p.get("prop"), str(p.get("scope") or "12"))
        if (p.get("line_type") or "standard") == "standard" and k not in line_of:
            line_of[k] = p
        # the model's miss against this team: this line's market only (prop + map scope), players FACING the team (never its
        # own players), one row per player and series (the same pick copied for another book counts once)
        if (p.get("actual") is None or p.get("lambda") is None or (p.get("line_type") or "standard") != "standard"
                or p.get("prop") != x.get("prop") or k[3] != scope or k in missed):
            continue
        if _same_team(p.get("team"), opponent) or not _same_team(p.get("opponent"), opponent):
            continue
        a, lam = rc.num(p.get("actual")), rc.num(p.get("lambda"))
        if a is None or lam is None:
            continue
        missed.add(k)
        miss.append((k, a - lam))
    by_series = {}
    for e in (opp_doc or {}).get("series") or ():
        by_series.setdefault(e["id"], []).append(e)
    rows = []
    cold_names = None
    for mid, es in by_series.items():
        vals = {}
        for e in es:
            v = scope_value(e["maps"], stat, scope)
            vals[e["player_id"]] = v
        ranked = sorted((v, pid) for pid, v in vals.items() if v is not None)
        full_team = (len(ranked) == len(es) == 5 and len({e.get("team") for e in es}) == 1 and es[0].get("team"))
        quote = prices_.get(mid)
        series_price = team_price(quote, es[0]["team"]) if full_team else None
        if full_team and quote and series_price is None:
            if cold_names is None:
                cold_names = _cold_team_names()
            if cold_names:
                series_price = _cold_peer_price(quote, es, opponent, opp_doc.get("team_id"), cold_names)
        for e in es:
            v = vals.get(e["player_id"])
            spot = None
            if full_team and v is not None:
                spot = 1 + sum(1 for vv, pid in ranked if pid != e["player_id"] and vv > v)
            lp = line_of.get((str(mid), _norm(e["player"]), x.get("prop"), scope))
            tag = None
            try:
                import cs2_roles
                tag = cs2_roles.card_role(e["player"], e["team"], facts=True)
            except Exception:                          # noqa: BLE001
                tag = None
            line = rc.num((lp or {}).get("line"))
            rows.append({"id": mid, "date": e["date"], "player": e["player"], "team": e["team"], "value": v, "spot": spot,
                         "role": (tag or {}).get("role") or (tag or {}).get("stat_role"),
                         "awper": bool((tag or {}).get("awp_share") is not None and (tag or {}).get("awp_share") >= 0.3),
                         "win_p": series_price if full_team else team_price(quote, e["team"]), "result": (None if e["won"] is None or e["lost"] is None else
                                                                           "W" if e["won"] > e["lost"] else "L" if e["lost"] > e["won"] else None),
                         "line": line, "vs_line": None if line is None or v is None else ("over" if v > line else "under" if v < line else "push"),
                         "projection": rc.rnd((lp or {}).get("lambda")),
                         "book": (lp or {}).get("book"), "at": (lp or {}).get("logged_at")})
    rows.sort(key=lambda r: (r["date"] or "", r["id"]), reverse=True)
    ds = [d for _, d in miss]
    lined = [r for r in rows if r["vs_line"] in ("over", "under")]
    return {"sport": "cs2", "market": market_of(x), "opponent": x.get("opp_name") or x.get("opponent"), "window_days": DEF_DAYS,
            "tonight_p": rc.rnd(tonight, 3), "rows": rows[:300],
            "vs_line": {"n": len(lined), "over": sum(1 for r in lined if r["vs_line"] == "over"),
                        "under": sum(1 for r in lined if r["vs_line"] == "under")},
            "model_vs_team": {"n": len(ds), "avg_miss": rc.rnd(rc.mean(ds), 2),
                              "direction": None if not ds else ("undershot" if rc.mean(ds) > 0 else "overshot" if rc.mean(ds) < 0 else "even"),
                              "basis": "actual - Grader projection on this line's market (same stat and maps), every settled "
                                       "standard line of a player facing this team in the pick log, one per player and series"},
            "coverage": {"series": len(by_series), "with_line": sum(1 for r in rows if r["line"] is not None),
                         "with_price": sum(1 for r in rows if r["win_p"] is not None)}}


# --------------------------------------------------------------------------------------------- matchup / odds / maps

def matchup(x, base, tonight_entry, prices_=None):
    """Moneyline (no-vig), exact-score chances (books: none stored - derived from the series price, basis stated), expected
    maps, and the team's record in past series priced near tonight's price (the player's own series with this team)."""
    scope = str(x.get("scope") or "12")
    rows = [r for r in series_rows(base, scope, prices_) if _same_team(r.get("team"), x.get("team_name") or x.get("team"))]
    p = (tonight_entry or {}).get("p_team")
    bo = _int(x.get("bo")) or None                   # unknown series length: no derived scores, never a best-of-3 guess
    return {"sport": "cs2", "team": x.get("team_name") or x.get("team"), "opp": x.get("opp_name") or x.get("opponent"), "bo": bo,
            "moneyline": tonight_entry, "exact_score": {"available": False, "reason": "No book exact-score prices are stored."},
            "derived_scores": rc.series_scores(p, bo) if bo in (3, 5) else None,
            "record_at_odds": rc.odds_record(rows, p)}


def by_odds(base, x, tonight=None, prices_=None):
    scope = str(x.get("scope") or "12")
    rows = series_rows(base, scope, prices_)
    out = rc.by_odds(rows, market_of(x), tonight)
    out.update(sport="cs2", source="moneyline log (the market baseline: the last Polymarket / Kalshi market chance logged before the start)")
    return out


def _team_maps(team, today=None):
    """{map: {"picked", "banned", "played", "won", "series"}} over the team's newest MAPS_SERIES series in MAPS_DAYS."""
    def read():
        import hltv_source as hs
        with _slot():
            tid = hs.resolve_team(team)
            if not tid:
                return {"team_id": None, "series": []}
            cut = ((today or date.today()) - timedelta(days=MAPS_DAYS)).isoformat()
            ser = [m for m, d in hs._team_series(tid) if d >= cut][:MAPS_SERIES]
            return {"team_id": tid, "series": hs._matches(ser)}
    raw = cache.fetch(("r1220-tmaps", _norm(team)), read, FORM_TTL) if FORM_LOADER is None else FORM_LOADER(team)
    tid = raw.get("team_id")
    tab = {}
    n = 0
    for m in raw.get("series") or []:
        n += 1
        for v in m.get("match_maps") or []:
            if v.get("team_id") != tid:
                continue
            k = map_key(v.get("map_name"))
            if not k:
                continue
            e = tab.setdefault(k, {"picked": 0, "banned": 0, "played": 0, "won": 0})
            if v.get("choice_type") == 1:
                e["picked"] += 1
            elif v.get("choice_type") == 2:
                e["banned"] += 1
        for g in m.get("games") or []:
            k = map_key(g.get("map_name"))
            if not k:
                continue
            e = tab.setdefault(k, {"picked": 0, "banned": 0, "played": 0, "won": 0})
            e["played"] += 1
            e["won"] += int((g.get("winner_team_clan") or {}).get("team_id") == tid)
    for e in tab.values():
        e.update(pick_pct=rc.pct(e["picked"], n), ban_pct=rc.pct(e["banned"], n), played_pct=rc.pct(e["played"], n),
                 win_pct=rc.pct(e["won"], e["played"]))
    return {"team": team, "team_id": tid, "series": n, "maps": tab}


def maps_merged(x, base):
    """One map card: each team's pick / ban / win / played %, the veto estimate and map chances (veto-1 / map chances: the
    stored answers, dict lookups) and the player's kills per map over 12 months."""
    team, opp = x.get("team_name") or x.get("team"), x.get("opp_name") or x.get("opponent")
    out = {"sport": "cs2", "team": team, "opp": opp, "window": {"series": MAPS_SERIES, "days": MAPS_DAYS}}
    for side, name in (("team_maps", team), ("opp_maps", opp)):
        try:
            out[side] = _team_maps(name)
        except cache.Busy:
            raise                                      # no free read slot: a retry (503), never a half-empty tab kept 90 s
        except Exception:                              # noqa: BLE001 - one block missing, never a failed card
            out[side] = None
    try:
        import veto_serve
        out["veto"] = veto_serve.for_match(x.get("match_id")) if x.get("match_id") else None
    except Exception:                                  # noqa: BLE001
        out["veto"] = None
    try:
        import mapchances
        out["map_chances"] = mapchances.for_match(x.get("match_id")) if x.get("match_id") else None
    except Exception:                                  # noqa: BLE001
        out["map_chances"] = None
    try:
        import hltv_maps
        keys, src = hltv_maps.pool_for(x.get("match_id"))
        out["pool"] = {"keys": keys, "source": src}
    except Exception:                                  # noqa: BLE001
        out["pool"] = None
    per = {}
    for s in (base or {}).get("series") or ():
        for m in s["maps"]:
            if m[1] and m[2] is not None and m[9]:
                e = per.setdefault(m[1], {"maps": 0, "kills": 0, "rounds": 0, "hs": 0, "hs_maps": 0})
                e["maps"] += 1
                e["kills"] += m[2]
                e["rounds"] += m[9]
                if m[5] is not None:
                    e["hs"] += m[5]
                    e["hs_maps"] += 1
    out["player_maps"] = {k: {"maps": e["maps"], "kills_per_map": round(e["kills"] / e["maps"], 1), "kpr": round(e["kills"] / e["rounds"], 3),
                              "hs_per_map": round(e["hs"] / e["hs_maps"], 1) if e["hs_maps"] else None}
                          for k, e in sorted(per.items())}
    return out
