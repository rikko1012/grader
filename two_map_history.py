"""tm-1 two-map BO3 history for the v3 CS2 player card (display only - never a grade, chance or stake input; not in picklog's
model hash). Owner 2026-11-30: when a member picks two maps, show the player's last 10 completed BO3s in which both maps were
played, the stat of those two maps only (never the third map), each map's value, the selected-map total, Over / Under / Push at
today's line, and the average, median and hit rate. Informational only.
r5b (owner 2026-11-30): a Maps 1-2 line is compared only with rows where the pair were maps 1 and 2 of the series; a row where the
pair sat at other positions is shown as research context (map numbers + selected-map total, no result) and never counted (qualify).

Source: HLTV only (owner 2026-11-20), the same database and the same exact-id rule as hltv_maps (hltv._player_ids). One bounded
read per player (not per map pair): every completed BO3 of the last 12 months with the player's maps in order; the card filters the
pair itself, so changing the picks or the line needs no new request.

HLTV schema facts this relies on (checked on the 2026-11-05 full extract, cs2_scout_ops/data/cs2_full/hltv):
- best-of: scrape_queue.format is 'bo3' / 'bo5' / 'bo2' or a map code ('nuke', 'mrg', ...) = a BO1. 'bo3' is a BO3. A NULL format
  (the Oct 2025 - Oct 2026 backfill, 4,931 matches) is a BO3 only when the series row says so (below); any other format is out.
- series score: matches rows with mapid = 0 and sideid = 0 (one per team). A completed BO3 ends 2-0 or 2-1.
- map order: match_maps.number (1..n). Only maps actually played have a match_maps row (with a mapstatsid). A forfeited / default
  map has none and leaves a gap in the numbers; match_overview.forfeited_maps counts them. In the extract, every format 'bo3' match
  with forfeited_maps = 0 has exactly 1..(won + lost) maps (19,571 of 19,571).
- forfeits (owner 2026-11-30, r5): the series score counts a forfeited map, so the forfeited map NUMBERS are the gap: 1..(won + lost)
  minus the match_maps numbers. The rule needs that gap to hold exactly forfeited_maps numbers (true for all 282 BO3-shaped
  forfeited series of the extract) and the map NAME of each forfeited number from the veto: map_vetoes 'picked' + 'leftover' in
  step order is the map order (23,891 of 23,892 vetoed BO3s without a forfeit agree with match_maps), and every map the player
  played must sit at its own veto position. Then the forfeited maps are named (280 of 282) and the series is kept with its played
  maps plus "ff" (number + map); otherwise the whole series is out as 'forfeit_ambiguous' (2 of 282: a 7-step all-picked veto).
  A player row on a map with no match_maps row is never a played map; it is allowed only when the veto names that map as the
  forfeited one (HLTV lists player stats for a map it records as forfeited: match 2389824, Dust2). A pair counts only when both
  selected maps were played with verified stats; a forfeited selected map is 'selected_map_forfeited' for that pair (qualify).
  The series result stays the series score.
- per map: player_stats (mapid <> 0, sideid = 0) k / d, the map score in matches (mapid = the map, sideid = 0), headshots in
  map_headshots by match_maps.mapstatsid. perf_live's rules: a map without kills, deaths or the round score has no verified
  value; a headshot row of 0 with 12+ kills is no headshot row. Missing stays missing (null), never 0.
- duplicates: a series appears once (by HLTV match id) and each map number once within it, whatever rows the joins return.

Caching (700 members at once): hltv single flight per player, kept 15 minutes in hltv's bounded cache and on the data disk
(hltv_store); the read takes one of hltv_maps' 3 HLTV read slots; a failed read keeps the last good answer (transient-failure rule).
Flag: SCOUT_TWO_MAP_HISTORY == "1" (server.DEFAULT_ON sets it; "0" on Render turns it off). Off: no route, no field, no request."""
import os
from datetime import date, timedelta

import hltv
import hltv_maps

FLAG = "SCOUT_TWO_MAP_HISTORY"
VERSION = 2               # r5: forfeited series with both selected maps played are kept ("ff"); per-pair left_out reasons
DAYS = 365                # the last 12 months
MAX_ROWS = 3000           # map rows: one player's year is ~100-250 maps; the read is bounded whatever the data
MAX_SERIES = 300          # series kept in the answer (the busiest HLTV player of the 2026-11-05 extract: 192 BO3s in 12 months)
CAP = 10                  # the card shows the last 10 qualifying series
LOADER = None             # tests / local renders: loader(nick, team, since) -> (hltv id, rows) in place of the database read
SCOPES = ("1", "12", "123")   # Map 1, Maps 1-2, Maps 1-3 (the board's line scopes)
# series-level reasons (build()["left_out"]; a pair's left_out counts one when both its maps were played in that series)
SERIES_REASONS = ("not_bo3", "cancelled", "incomplete", "forfeit_ambiguous")
# pair-level reasons (qualify()["left_out"]): the series held both selected maps (any positions; r5b) and has no row
PAIR_REASONS = ("selected_map_forfeited", "selected_map_missing_stats")
REASONS = PAIR_REASONS + SERIES_REASONS


def on(env=os.environ):
    return env.get(FLAG) == "1"


# one row per map the player played: (matchid, date, number, map name, k, d, hs, own map score, opp map score, opponent name,
# own series score, opp series score, format, forfeited_maps, [match_maps numbers of the match], [veto map order: picked + leftover])
# r5 review: the veto is read only for a row of a forfeited series (CASE evaluates the subquery only when the condition holds),
# so the read costs nothing extra for the ~99% of series without a forfeit, whatever indexes map_vetoes has
_VETO_SQL = """(SELECT array_agg(vm.name ORDER BY v.step) FROM map_vetoes v JOIN maps vm ON vm.mapid = v.mapid
         WHERE v.matchid = ps.matchid AND v.action IN ('picked', 'leftover'))"""
_VETO_COL = "CASE WHEN mo.forfeited_maps > 0 THEN " + _VETO_SQL + " END"
_SQL = """
SELECT ps.matchid, mo.date, mm.number, mp.name, ps.k, ps.d, h.hs, own.score, opp.score, ot.name,
       sown.score, sopp.score, sq.format, mo.forfeited_maps,
       (SELECT array_agg(x.number ORDER BY x.number) FROM match_maps x WHERE x.matchid = ps.matchid),
       """ + _VETO_COL + """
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


def best_of_3(fmt, won, lost, forfeited=None, numbers=None):
    """(True, None, forfeited numbers) for a completed BO3, else (False, reason, None). The forfeited numbers are the gap in the
    match_maps numbers 1..(won + lost); they must be exactly forfeited_maps many (else 'incomplete' without a forfeit,
    'forfeit_ambiguous' with one). forfeit_names() gives their maps."""
    f = str(fmt or "").strip().lower()
    if f and f != "bo3":
        return False, "not_bo3", None                # bo1 (a map code) / bo2 / bo5
    if won is None or lost is None or max(won, lost) != 2 or min(won, lost) > 1:
        return False, "cancelled", None              # cancelled / not a finished BO3 (a BO5 ends at 3)
    if forfeited is None:
        return False, "incomplete", None             # no forfeit count from HLTV: the series is not known complete
    total = won + lost
    nums = [n for n in (_int(x) for x in (numbers or [])) if n is not None]
    if len(set(nums)) != len(nums) or any(n < 1 or n > total for n in nums):
        return False, ("forfeit_ambiguous" if forfeited else "incomplete"), None
    gap = sorted(set(range(1, total + 1)) - set(nums))
    if len(gap) != forfeited:
        return False, ("forfeit_ambiguous" if forfeited else "incomplete"), None   # a map missing with no forfeit / counts disagree
    return True, None, gap


def forfeit_names(gap, veto, played):
    """{forfeited number: map key} from the veto order (picked + leftover: exactly 3 maps), or None when the veto cannot name
    them: no veto, not 3 maps, a repeated map, or a map the player played not at its own veto position. played: [(n, key)]."""
    keys = [hltv_maps.map_key(v) for v in (veto or [])]
    if len(keys) != 3 or not all(keys) or len(set(keys)) != 3:
        return None
    if any(n < 1 or n > 3 or keys[n - 1] != k for n, k in played):
        return None
    return {n: keys[n - 1] for n in gap}


def series_of(rows, truncated=False, excluded=None):
    """Completed BO3 series (newest first) from the map rows, plus the count left out by reason. truncated: the read hit its
    LIMIT, so the oldest match may be cut - it is left out. excluded (a list): receives each series left out whole, newest first,
    {"id", "date", "why", "maps": [{"n", "key"}]} (the maps the player has rows for), for the per-pair reasons."""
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
        veto = first[15] if len(first) > 15 else None

        def leave(why):
            skipped[why] = skipped.get(why, 0) + 1
            if excluded is not None:
                keys, ms = set(), []
                for r in rs:
                    k = hltv_maps.map_key(r[3])
                    if k and k not in keys:
                        keys.add(k)
                        ms.append({"n": _int(r[2]), "key": k})
                excluded.append({"id": mid, "date": str(first[1])[:10], "why": why, "maps": ms})
        ok, why, gap = best_of_3(first[12], won, lost, _int(first[13]) if first[13] is not None else None, first[14])
        if not ok:
            leave(why)
            continue
        played = sorted({(_int(r[2]), hltv_maps.map_key(r[3])) for r in rs if _int(r[2]) is not None})
        listed = {_int(x) for x in (first[14] or [])}
        if (len({n for n, _ in played}) != len(played) or len({k for _, k in played}) != len(played)
                or any(n not in listed for n, _ in played)):
            leave("forfeit_ambiguous" if gap else "incomplete")   # one number on two maps / one map at two numbers / not listed
            continue
        ff = None
        if gap:
            ff = forfeit_names(gap, veto, played)
            if ff is None:
                leave("forfeit_ambiguous")
                continue
        maps, nums = [], set()
        bad = False
        for r in rs:
            n = _int(r[2])
            if n is None:                            # the player's map has no match_maps row
                if ff and hltv_maps.map_key(r[3]) in ff.values():
                    continue                         # the veto names it as the forfeited map: never a played map
                bad = True                           # the order is not known
                break
            if n in nums:                            # a duplicate row of the same map
                continue
            nums.add(n)
            k, d, own, opp = _int(r[4]), _int(r[5]), _int(r[7]), _int(r[8])
            verified = k is not None and d is not None and own is not None and opp is not None
            key = hltv_maps.map_key(r[3])
            maps.append({"n": n, "key": key, "kills": k if verified else None, "hs": verified_hs(k, r[6]) if verified else None})
        if bad:
            leave("forfeit_ambiguous" if gap else "incomplete")
            continue
        maps.sort(key=lambda m: m["n"])
        s = {"id": mid, "date": str(first[1])[:10], "opp": first[9] or None, "won": won, "lost": lost,
             "result": "W" if won > lost else "L", "maps": maps}
        if ff:
            s["ff"] = [{"n": n, "key": ff[n]} for n in sorted(ff)]   # the forfeited maps (the result stays the series score)
        out.append(s)
    out.sort(key=lambda s: (s["date"], s["id"]), reverse=True)
    if excluded is not None:
        excluded.sort(key=lambda s: (s["date"], s["id"]), reverse=True)
        del excluded[MAX_SERIES:]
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
            sql = _SQL
            while True:
                try:
                    cur.execute(sql, params)
                    break
                except Exception as e:
                    msg = str(e)
                    if "map_vetoes" in msg and _VETO_SQL in sql:
                        sql = sql.replace(_VETO_SQL, "NULL")     # no veto table: every forfeited series is 'forfeit_ambiguous'
                    elif "source" in msg and "AND mo.source = 'hltv'" in sql:
                        sql = sql.replace("AND mo.source = 'hltv'", "")   # an older scraper database: no source column
                    else:
                        raise
                    try:
                        con.rollback()
                    except Exception:                # noqa: BLE001 - an autocommit connection
                        pass
            return ids[0], cur.fetchall()
    finally:
        con.close()


def _key(nick, team):
    return ("htmh2", hltv._norm(nick), hltv._norm(team))   # v2 (r5): a v1 answer kept on the data disk is never served


def build(rows, today=None, hltv_id=None):
    today = today or date.today()
    since = (today - timedelta(days=DAYS)).isoformat()
    rows = [r for r in rows if r[1] is not None and str(r[1])[:10] >= since]
    excluded = []
    ser, skipped = series_of(rows, truncated=len(rows) >= MAX_ROWS, excluded=excluded)
    return {"v": VERSION, "source": "HLTV", "hltv_id": hltv_id, "since": since, "as_of": today.isoformat(), "months": 12,
            "series": ser, "left_out": skipped, "excluded": excluded}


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
            if not hltv_maps.SLOTS.acquire(timeout=hltv_maps.SLOT_WAIT):
                raise TimeoutError("HLTV two-map history: all read slots busy")
            try:
                pid, rows = (loader or _load)(nick, team, since)
            finally:
                hltv_maps.SLOTS.release()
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


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def qualify(series, a, b, stat="kills", scope="12", line=None, cap=CAP, excluded=None):
    """The card's rows for maps a + b (map keys): completed BO3s where the player played both maps with a verified value for the
    exact market (kills: the map's kills; hs: a real headshot row), newest first, each series once, at most cap rows shown. A
    forfeited map that is not selected never leaves a series out; a forfeited selected map always does.
    Map positions (r5b, owner 2026-11-30): for a Maps 1-2 line a row is at the prop's maps ("prop_maps") only when a and b were
    maps 1 and 2 of that series (either order); only those rows are compared with the line (Over / Under / Push, hit rate = Overs /
    (Overs + Unders), pushes counted from the rows). A row where the pair sat at other positions (maps 1 + 3, maps 2 + 3) is shown
    as research context: its map numbers and selected-map total, "at" None, never in the Over / Under / Push counts or the hit
    rate. avg / median: over the prop_maps rows for a Maps 1-2 line (ctx_avg / ctx_median over the context rows); over every row
    for a Map 1, Maps 1-3 or unknown line, where every row is research context and nothing is compared.
    left_out (every series of the answer, not only the newest 10): a series that held both selected maps (at any positions) and
    has no row, by reason - 'selected_map_forfeited', 'selected_map_missing_stats', and the series-level reasons of `excluded`
    (build()["excluded"]) when both selected maps were played in that series."""
    field = "hs" if stat == "hs" else "kills"
    scope = scope_of(scope)
    try:
        ln = float(line) if line is not None and line != "" else None
    except (TypeError, ValueError):
        ln = None
    comparable = scope == "12" and ln is not None
    rows, seen, left = [], set(), {}

    def why(r):
        left[r] = left.get(r, 0) + 1
    for s in sorted(series or [], key=lambda s: (s.get("date") or "", s.get("id") or 0), reverse=True):
        if s.get("id") in seen or a == b:
            continue
        pos = {}
        for f in s.get("ff") or []:
            if f.get("key"):
                pos.setdefault(f["key"], (f.get("n"), None))
        for m in s.get("maps") or []:
            if m.get("key") and m["key"] not in pos:
                pos[m["key"]] = (m.get("n"), m)
        if a not in pos or b not in pos:
            continue                                  # the series did not hold the pair
        (na, ma), (nb, mb) = pos[a], pos[b]
        seen.add(s.get("id"))
        if ma is None or mb is None:
            why("selected_map_forfeited")
            continue
        va, vb = ma.get(field), mb.get(field)
        if not _is_int(va) or not _is_int(vb):
            why("selected_map_missing_stats")         # missing is not zero: the series does not count
            continue
        if len(rows) >= cap:
            continue
        total = va + vb
        prop_maps = scope == "12" and {na, nb} == {1, 2}
        at = None
        if comparable and prop_maps:
            at = "Over" if total > ln else "Under" if total < ln else "Push"
        rows.append({"id": s.get("id"), "date": s.get("date"), "opp": s.get("opp"), "result": s.get("result"),
                     "won": s.get("won"), "lost": s.get("lost"), "a": va, "an": ma.get("n"), "b": vb, "bn": mb.get("n"),
                     "total": total, "prop_maps": prop_maps, "at": at})
    for e in excluded or []:
        if a == b or e.get("id") in seen:
            continue
        pos = {}
        for m in e.get("maps") or []:
            if m.get("key"):
                pos.setdefault(m["key"], m.get("n"))
        if a not in pos or b not in pos:
            continue
        seen.add(e.get("id"))
        why(e.get("why") or "incomplete")
    n = len(rows)
    main = [r["total"] for r in rows if r["prop_maps"]] if scope == "12" else [r["total"] for r in rows]
    ctx = [r["total"] for r in rows if not r["prop_maps"]] if scope == "12" else []
    k = sum(r["prop_maps"] for r in rows)
    out = {"n": n, "rows": rows, "comparable": comparable, "prop_maps": k, "other_positions": n - k,
           "avg": None, "median": None, "ctx_avg": None, "ctx_median": None,
           "over": None, "under": None, "push": None, "hit_rate": None,
           "left_out": {r: left[r] for r in REASONS if left.get(r)}}
    out["avg"], out["median"] = _avg_median(main)
    out["ctx_avg"], out["ctx_median"] = _avg_median(ctx)
    if comparable:
        o = sum(r["at"] == "Over" for r in rows)
        u = sum(r["at"] == "Under" for r in rows)
        p = sum(r["at"] == "Push" for r in rows)
        out.update(over=o, under=u, push=p, hit_rate=half_up(100 * o, o + u) if o + u else None)
    return out


def _avg_median(tot):
    """(average, median) of the totals as half-up text, (None, None) for none"""
    n = len(tot)
    if not n:
        return None, None
    tot = sorted(tot)
    med = half_up(tot[n // 2], 1) if n % 2 else half_up(tot[n // 2 - 1] + tot[n // 2], 2)
    return half_up(sum(tot), n), med
