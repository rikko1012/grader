"""tm-1 two-map BO3 history for the v3 CS2 player card (display only - never a grade, chance or stake input; not in picklog's
model hash). Owner 2026-11-30: when a member picks two maps, show the player's last 10 completed BO3s in which both maps were
played, the stat of those two maps only (never the third map), each map's value, the total, Over / Under / Push at today's line,
and the average, median and hit rate. Informational only.

Source: HLTV only (owner 2026-11-20), the same database and the same exact-id rule as hltv_maps (hltv._player_ids). One bounded
read per player (not per map pair): every completed BO3 of the last 12 months with the player's maps in order; the card filters the
pair itself, so changing the picks or the line needs no new request.

HLTV schema facts this relies on (checked on the 2026-11-05 full extract, cs2_scout_ops/data/cs2_full/hltv):
- best-of: scrape_queue.format is 'bo3' / 'bo5' / 'bo2' or a map code ('nuke', 'mrg', ...) = a BO1. 'bo3' is a BO3. A NULL format
  (the Oct 2025 - Oct 2026 backfill, 4,931 matches) is a BO3 only when the series row says so (below); any other format is out.
- series score: matches rows with mapid = 0 and sideid = 0 (one per team). A completed BO3 ends 2-0 or 2-1.
- map order: match_maps.number (1..n). Only maps actually played have a match_maps row (with a mapstatsid). A forfeited / default
  map has none and leaves a gap in the numbers; match_overview.forfeited_maps counts them. A series with a forfeited map, a map
  count that differs from the series score, or numbers that are not exactly 1..n is out (cancelled / incomplete / forfeited).
  In the extract, every format 'bo3' match with forfeited_maps = 0 has exactly 1..(won + lost) maps (19,571 of 19,571).
- per map: player_stats (mapid <> 0, sideid = 0) k / d, the map score in matches (mapid = the map, sideid = 0), headshots in
  map_headshots by match_maps.mapstatsid. perf_live's rules: a map without kills, deaths or the round score has no verified
  value; a headshot row of 0 with 12+ kills is no headshot row. Missing stays missing (null), never 0.
- duplicates: a series appears once (by HLTV match id) and each map number once within it, whatever rows the joins return.

Caching (700 members at once): hltv single flight per player, kept 15 minutes in hltv's bounded cache and on the data disk
(hltv_store); the read takes one of this module's own 2 HLTV read slots (SLOTS below - never hltv_maps' 3, so a cold burst of
series reads cannot crowd out the live map cards' player-maps reads; review 2026-11-30); a failed read keeps the last good answer
(transient-failure rule).
Flag: SCOUT_TWO_MAP_HISTORY == "1" (server.DEFAULT_ON sets it; "0" on Render turns it off). Off: no route, no field, no request."""
import os
import threading
from datetime import date, timedelta

import hltv
import hltv_maps

FLAG = "SCOUT_TWO_MAP_HISTORY"
DAYS = 365                # the last 12 months
MAX_ROWS = 3000           # map rows: one player's year is ~100-250 maps; the read is bounded whatever the data
MAX_SERIES = 300          # series kept in the answer (the busiest HLTV player of the 2026-11-05 extract: 192 BO3s in 12 months)
CAP = 10                  # the card shows the last 10 qualifying series
LOADER = None             # tests / local renders: loader(nick, team, since) -> (hltv id, rows) in place of the database read
SCOPES = ("1", "12", "123")   # Map 1, Maps 1-2, Maps 1-3 (the board's line scopes)
# own read slots (not hltv_maps.SLOTS): with shared slots a cold burst of distinct players doubled the reads on hltv_maps' 3 slots
# and player-maps answers went unavailable (review probe: 40 players over 5 s, 0.4 s reads: 0 -> 57 failed map-card loads).
# 2 slots + hltv_maps' 3 = at most 5 of the pool's 16 connections; each read is bounded by the 5 s statement timeout.
SLOTS = threading.BoundedSemaphore(2)
SLOT_WAIT = 2.0


def on(env=os.environ):
    return env.get(FLAG) == "1"


# one row per map the player played: (matchid, date, number, map name, k, d, hs, own map score, opp map score, opponent name,
# own series score, opp series score, format, forfeited_maps, [match_maps numbers of the match])
_SQL = """
SELECT ps.matchid, mo.date, mm.number, mp.name, ps.k, ps.d, h.hs, own.score, opp.score, ot.name,
       sown.score, sopp.score, sq.format, mo.forfeited_maps,
       (SELECT array_agg(x.number ORDER BY x.number) FROM match_maps x WHERE x.matchid = ps.matchid)
FROM player_stats ps
JOIN maps mp ON mp.mapid = ps.mapid
JOIN match_overview mo ON mo.matchid = ps.matchid
LEFT JOIN match_maps mm ON mm.matchid = ps.matchid AND mm.mapid = ps.mapid
LEFT JOIN map_headshots h ON h.mapstatsid = mm.mapstatsid AND h.playerid = ps.playerid
LEFT JOIN matches own ON own.matchid = ps.matchid AND own.teamid = ps.teamid AND own.mapid = ps.mapid AND own.sideid = 0
LEFT JOIN matches opp ON opp.matchid = ps.matchid AND opp.teamid <> ps.teamid AND opp.mapid = ps.mapid AND opp.sideid = 0
LEFT JOIN matches sown ON sown.matchid = ps.matchid AND sown.teamid = ps.teamid AND sown.mapid = 0 AND sown.sideid = 0
LEFT JOIN matches sopp ON sopp.matchid = ps.matchid AND sopp.teamid <> ps.teamid AND sopp.mapid = 0 AND sopp.sideid = 0
LEFT JOIN teams ot ON ot.teamid = sopp.teamid
LEFT JOIN scrape_queue sq ON sq.matchid = ps.matchid
WHERE ps.playerid = ANY(%(ids)s) AND ps.mapid <> 0 AND ps.sideid = 0 AND mo.date >= %(since)s AND mo.source = 'hltv'
ORDER BY mo.date DESC, ps.matchid DESC, mm.number
LIMIT %(lim)s
"""


def _int(v):
    n = hltv_maps._num(v)
    return int(n) if n is not None and n == int(n) else None


def verified_hs(k, hs):
    """The map's headshots when HLTV has a real headshot row (perf_live: 0 with 12+ kills is no row), else None."""
    k, hs = _int(k), _int(hs)
    if hs is None or k is None or (hs == 0 and k >= 12):
        return None
    return hs


def best_of_3(fmt, won, lost, forfeited, numbers):
    """(True, None) for a completed BO3, else (False, reason)."""
    f = str(fmt or "").strip().lower()
    if f and f != "bo3":
        return False, "format"                       # bo1 (a map code) / bo2 / bo5
    if won is None or lost is None or max(won, lost) != 2 or min(won, lost) > 1:
        return False, "incomplete"                   # cancelled / not a finished BO3 (a BO5 ends at 3)
    if forfeited is None or forfeited:
        return False, "forfeit"
    nums = sorted(n for n in (_int(x) for x in (numbers or [])) if n is not None)
    if nums != list(range(1, won + lost + 1)):
        return False, "incomplete"                   # a map missing / an extra map / a gap
    return True, None


def series_of(rows, truncated=False):
    """Completed BO3 series (newest first) from the map rows, plus the count left out by reason. truncated: the read hit its
    LIMIT, so the oldest match may be cut - it is left out."""
    by, order = {}, []
    for r in rows:
        mid = _int(r[0])
        if mid is None:
            continue
        if mid not in by:
            by[mid] = []
            order.append(mid)
        by[mid].append(r)
    if truncated and order:
        by.pop(order.pop())
    out, skipped = [], {}
    seen = set()
    for mid in order:
        if mid in seen:
            continue
        seen.add(mid)
        rs = by[mid]
        first = rs[0]
        won, lost = _int(first[10]), _int(first[11])
        ok, why = best_of_3(first[12], won, lost, _int(first[13]) if first[13] is not None else None, first[14])
        if not ok:
            skipped[why] = skipped.get(why, 0) + 1
            continue
        maps, nums = [], set()
        bad = False
        for r in rs:
            n = _int(r[2])
            if n is None:                            # the player's map has no match_maps row: the order is not known
                bad = True
                break
            if n in nums:                            # a duplicate row of the same map
                continue
            nums.add(n)
            k, d, own, opp = _int(r[4]), _int(r[5]), _int(r[7]), _int(r[8])
            verified = k is not None and d is not None and own is not None and opp is not None
            key = hltv_maps.map_key(r[3])
            maps.append({"n": n, "key": key, "kills": k if verified else None, "hs": verified_hs(k, r[6]) if verified else None})
        if bad:
            skipped["incomplete"] = skipped.get("incomplete", 0) + 1
            continue
        maps.sort(key=lambda m: m["n"])
        out.append({"id": mid, "date": str(first[1])[:10], "opp": first[9] or None, "won": won, "lost": lost,
                    "result": "W" if won > lost else "L", "maps": maps})
    out.sort(key=lambda s: (s["date"], s["id"]), reverse=True)
    return out[:MAX_SERIES], skipped


def _load(nick, team, since):
    """(hltv id, rows) from the HLTV database; (None, []) when the nick has no exact HLTV id. Raises on a failed read."""
    con = hltv._connect()
    try:
        with con.cursor() as cur:
            ids = hltv._player_ids(cur, nick, team)
            if not ids:
                return None, []
            params = {"ids": list(ids), "since": since, "lim": MAX_ROWS}
            try:
                cur.execute(_SQL, params)
            except Exception as e:
                if "source" not in str(e):
                    raise
                try:
                    con.rollback()
                except Exception:                    # noqa: BLE001 - an autocommit connection
                    pass
                cur.execute(_SQL.replace("AND mo.source = 'hltv'", ""), params)   # an older scraper database: no source column
            return ids[0], cur.fetchall()
    finally:
        con.close()


def _key(nick, team):
    return ("htmh", hltv._norm(nick), hltv._norm(team))


def build(rows, today=None, hltv_id=None):
    today = today or date.today()
    since = (today - timedelta(days=DAYS)).isoformat()
    rows = [r for r in rows if r[1] is not None and str(r[1])[:10] >= since]
    ser, skipped = series_of(rows, truncated=len(rows) >= MAX_ROWS)
    return {"v": 1, "source": "HLTV", "hltv_id": hltv_id, "since": since, "as_of": today.isoformat(), "months": 12,
            "series": ser, "left_out": skipped}


def for_player(nick, team=None, loader=None, today=None):
    """{"state": "ok", ...build()} | {"state": "none"} | {"state": "unavailable"}. Never raises."""
    if not nick:
        return {"state": "none"}
    loader = loader or LOADER
    if loader is None and not hltv.dsn():
        return {"state": "unavailable"}
    key = _key(nick, team)
    got = hltv._peek(key)
    if got is not hltv.MISS:
        return got

    def read():
        day = today or date.today()
        since = (day - timedelta(days=DAYS)).isoformat()
        try:
            if not SLOTS.acquire(timeout=SLOT_WAIT):
                raise TimeoutError("HLTV two-map history: all read slots busy")
            try:
                pid, rows = (loader or _load)(nick, team, since)
            finally:
                SLOTS.release()
        except Exception as e:                                   # noqa: BLE001 - the card shows its retry state, never a grade
            return hltv._remember(key, {"state": "unavailable", "transient": hltv.is_transient(e) or isinstance(e, TimeoutError)},
                                  ok=False)
        if not pid or not rows:
            return hltv._remember(key, {"state": "none", "hltv_id": pid})
        return hltv._remember(key, dict(build(rows, day, pid), state="ok"))
    try:
        return hltv.single_flight(key, read, lambda: hltv._peek(key))
    except Exception:                                            # noqa: BLE001
        return {"state": "unavailable"}


# ---------------------------------------------------------------- the qualification rule (web/v3/player.js tmQualify mirrors it)
def half_up(n, d, dp=1):
    """n/d rounded half up to dp places, as text (the card's fracText)."""
    s = 10 ** dp
    q = (2 * abs(n) * s + d) // (2 * d)
    whole, part = divmod(q, s)
    return f"{whole}.{part:0{dp}d}" if dp else str(whole)


def scope_of(period):
    """The board's period ('map1' / 'maps12' / 'maps13' or '1' / '12' / '123') -> '1' / '12' / '123'; None if unknown."""
    p = str(period or "")
    return {"map1": "1", "maps12": "12", "maps13": "123"}.get(p, p if p in SCOPES else None)


def qualify(series, a, b, stat="kills", scope="12", line=None, cap=CAP):
    """The card's rows for maps a + b (map keys): completed BO3s where the player played both maps with a verified value for the
    exact market (kills: the map's kills; hs: a real headshot row), newest first, each series once, at most cap. For a Maps 1-2
    line the two maps must be maps 1 and 2 of the series (either order). Only a Maps 1-2 line is compared with the two-map total
    (Over / Under / Push, hit rate = Overs / (Overs + Unders)); a Map 1 or Maps 1-3 line is not."""
    field = "hs" if stat == "hs" else "kills"
    scope = scope_of(scope)
    try:
        ln = float(line) if line is not None and line != "" else None
    except (TypeError, ValueError):
        ln = None
    comparable = scope == "12" and ln is not None
    rows, seen = [], set()
    for s in sorted(series or [], key=lambda s: (s.get("date") or "", s.get("id") or 0), reverse=True):
        if s.get("id") in seen:
            continue
        ma = [m for m in s.get("maps") or [] if m.get("key") == a]
        mb = [m for m in s.get("maps") or [] if m.get("key") == b]
        if a == b or not ma or not mb:
            continue
        ma, mb = ma[0], mb[0]
        va, vb = ma.get(field), mb.get(field)
        if not isinstance(va, int) or not isinstance(vb, int) or isinstance(va, bool) or isinstance(vb, bool):
            continue                                  # missing is not zero: the series does not count
        if scope == "12" and {ma.get("n"), mb.get("n")} != {1, 2}:
            continue                                  # a Maps 1-2 line: the pair must be maps 1 and 2
        seen.add(s.get("id"))
        total = va + vb
        at = None
        if comparable:
            at = "Over" if total > ln else "Under" if total < ln else "Push"
        rows.append({"id": s.get("id"), "date": s.get("date"), "opp": s.get("opp"), "result": s.get("result"),
                     "won": s.get("won"), "lost": s.get("lost"), "a": va, "an": ma.get("n"), "b": vb, "bn": mb.get("n"),
                     "total": total, "at": at})
        if len(rows) >= cap:
            break
    n = len(rows)
    out = {"n": n, "rows": rows, "comparable": comparable, "avg": None, "median": None,
           "over": None, "under": None, "push": None, "hit_rate": None}
    if n:
        tot = sorted(r["total"] for r in rows)
        out["avg"] = half_up(sum(tot), n)
        out["median"] = half_up(tot[n // 2], 1) if n % 2 else half_up(tot[n // 2 - 1] + tot[n // 2], 2)
    if comparable:
        o = sum(r["at"] == "Over" for r in rows)
        u = sum(r["at"] == "Under" for r in rows)
        out.update(over=o, under=u, push=n - o - u, hit_rate=half_up(100 * o, o + u) if o + u else None)
    return out

