#!/usr/bin/env python3
"""
hltv_source.py - the CS2 data client on the owner's own HLTV database (the hltv-scraper Postgres, read through hltv.py's
pool). Owner order 2026-12-05: "get rid of all bo3.gg". It answers every method the old BO3.gg client (bo3.BO3) answered,
with BO3-SHAPED dicts built from HLTV tables, so cs2_scout / picklog / server read the same keys as before:

  ids        HLTV ids: player = players.playerid, team = teams.teamid, match = matchid, game (one map) = mapstatsid
  slugs      player 'hltvp-<id>', team 'hltvt-<id>', match 'hltv-<matchid>' (the pick log's existing HLTV-match form, so new
             picks settle through picklog._settle_hltv), event 'hltv-ev-<normalised event name>'
  scoreboard player_stats (sideid 0, the map's total row: kills, deaths, ADR, KAST) + map_player_stats (headshots,
             assists, flash assists, opening kills 'ok' / deaths 'od', traded deaths 'td') + map_headshots (headshots
             when map_player_stats has none); map number from match_maps.number; rounds = both teams' map scores
  roster     the team's ACTIVE lineup = the players of its latest series whose own team is this one (the team of the
             majority of their last 5 series) - a stand-in for one or two series stays on his own team; nobody is
             'benched' (HLTV has no bench list), so benched players are simply not on the lineup
  schedule   upcoming_matches (the scraper's HLTV schedule; a snapshot older than SCHEDULE_MAX_AGE_H is a transient
             failure, never 'no match'); teams resolved by exact name variants / verified aliases (never fuzzy)

What HLTV has no record of is None (never invented): steam id, BO3.gg's own rating scale, trade KILLS (HLTV stores traded
DEATHS - another quantity - kept as trade_death only), hit groups (the body-shot AWP test), player nationality, the
team-join date, a bench list, a match's tier, the pre-match veto / announced maps of an upcoming match.

Transient rule: a failed read raises (hltv.is_transient: unreachable / timed out / pool busy) and is never cached; the
caller keeps its last grade. Finished data is cached in memory (bounded by bytes); concurrent identical reads share one
database read (hltv.single_flight).
"""
import os
import re
import time
from datetime import date, datetime, timedelta, timezone

import hltv
import membudget

SOURCE = "hltv"
P_PREFIX, T_PREFIX, M_PREFIX, E_PREFIX = "hltvp-", "hltvt-", "hltv-", "hltv-ev-"
HISTORY_DAYS = 400            # the BO3.gg client's scoreboard horizon (KEEP_GAME_DAYS): every window reads <= 365 days
HOME_SERIES = 5               # a player's own team: the team of the majority of his last 5 series (newest breaks ties)
HOME_DAYS = 180
SCHEDULE_MAX_AGE_H = hltv.SCHEDULE_MAX_AGE_H
MOVED_CORE = 3                    # lineup players sharing one other home team that count as this team's core (_roster)
STARTED_H = 3                    # a schedule row this many hours past its start, not yet marked live, counts as current

TTL = {"player": 600, "series": 600, "match": 1800, "match_partial": 300, "board": 6 * 3600, "board_partial": 300,
       "team": 1800, "team_series": 600, "teams_idx": 3600, "maps": 6 * 3600, "sched": 300, "events": 3600, "search": 600,
       "event_type": 3600}
_MEM = membudget.BudgetLRU("hltv_source", membudget.env_mb("HLTV_SOURCE_MEM_MB", 120))
STATS = {"reads": 0, "hits": 0, "queries": 0}


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())


def map_name(name):
    """HLTV's 'Dust 2' -> 'de_dust2' (the BO3.gg form; the same as hltv._series_rows, so rows pair in cs2_scout._twins)."""
    return "de_" + _norm(name) if name else None


def player_slug(pid):
    return f"{P_PREFIX}{pid}" if pid is not None else None


def team_slug(tid):
    return f"{T_PREFIX}{tid}" if tid is not None else None


def event_slug(name):
    return f"{E_PREFIX}{_norm(name)}" if _norm(name) else None


def _id_of(slug, prefix):
    s = str(slug or "")
    if s.startswith(prefix) and s[len(prefix):].isdigit():
        return int(s[len(prefix):])
    raise LookupError(f"not an HLTV {prefix.rstrip('-')} id: {slug!r}")


# ------------------------------------------------------------------ database plumbing
def _need_db():
    if not hltv.dsn():
        raise hltv.Unavailable("HLTV database not configured (HLTV_DB_DSN)")


def _run(fn):
    """fn(cur) on one pooled read-only connection. Every exception propagates (transient ones are hltv.is_transient)."""
    _need_db()
    con = hltv._connect()
    try:
        with con.cursor() as cur:
            return fn(cur)
    finally:
        con.close()


def _exec(cur, sql, params=None):
    STATS["queries"] += 1
    cur.execute(sql, params)
    return cur.fetchall()


def _cached(key, ttl, read, fresh=False):
    """A good answer from memory while younger than ttl s, else one shared read (hltv.single_flight). Failures are never
    stored: the exception reaches every caller of this flight."""
    if not fresh:
        hit = _MEM.get(key)
        if hit is not None and time.time() - hit[0] < hit[2]:
            STATS["hits"] += 1
            return hit[1]

    def go():
        STATS["reads"] += 1
        val = read()
        t = ttl(val) if callable(ttl) else ttl
        if t > 0:
            _MEM.put(key, (time.time(), val, t))
        return val

    def peek():
        hit = _MEM.get(key)
        return hit[1] if hit is not None and time.time() - hit[0] < hit[2] else hltv.MISS
    if fresh:
        return go()
    return hltv.single_flight(("hltv_source",) + tuple(key), go, peek)


# ------------------------------------------------------------------ whole-table lookups (small, cached)
def _teams_index(fresh=False):
    """{"by_id": {teamid: (name, country, country_name)}, "by_norm": {normalised name: [teamid, ...]}}."""
    def read():
        rows = _run(lambda cur: _exec(cur, "SELECT teamid, name, country, country_name FROM teams"))
        by_id, by_norm = {}, {}
        for tid, name, c, cn in rows:
            by_id[tid] = (name, c, cn)
            by_norm.setdefault(_norm(name), []).append(tid)
        return {"by_id": by_id, "by_norm": by_norm}
    return _cached(("teams_idx",), TTL["teams_idx"], read, fresh)


def _maps_index():
    return _cached(("maps",), TTL["maps"], lambda: dict(_run(lambda cur: _exec(cur, "SELECT mapid, name FROM maps"))))


def team_name(tid):
    return (_teams_index()["by_id"].get(tid) or (None,))[0] if tid is not None else None


def resolve_team(name):
    """The HLTV team id of a schedule / book team name, in hltv.canonical_team_id's order: the exact name, a verified alias
    (team_aliases.json via matchid), then the org-affix variants. None when unknown or ambiguous (two HLTV teams)."""
    vs = hltv.team_name_variants(name)
    if not vs:
        return None
    idx = _teams_index()["by_norm"]

    def one(v):
        ids = idx.get(v) or []
        return ids[0] if len(ids) == 1 else (False if len(ids) > 1 else None)
    tid = one(vs[0])
    if tid is not None:
        return tid or None
    alias = hltv.alias_team_id(name)
    if alias:
        return alias
    for v in vs[1:]:
        tid = one(v)
        if tid is not None:
            return tid or None
    return None


def _team_dict(tid, name=None):
    return {"id": tid, "slug": team_slug(tid), "name": name if name is not None else team_name(tid), "rank": None}


# ------------------------------------------------------------------ matches (BO3.gg /matches rows)
def _read_matches(ids):
    """{matchid: BO3-shaped match} for finished HLTV matches."""
    def q(cur):
        mo = _exec(cur, "SELECT matchid, event, date, lan, forfeited_maps FROM match_overview WHERE matchid = ANY(%s)", (ids,))
        sc = _exec(cur, "SELECT matchid, teamid, mapid, score FROM matches WHERE matchid = ANY(%s) AND sideid = 0", (ids,))
        mm = _exec(cur, """SELECT mm.matchid, mm.number, mm.mapid, mm.mapstatsid,
                                  (SELECT count(*) FROM map_rounds r WHERE r.mapstatsid = mm.mapstatsid)
                           FROM match_maps mm WHERE mm.matchid = ANY(%s)""", (ids,))
        vt = _exec(cur, "SELECT matchid, step, teamid, action, mapid FROM map_vetoes WHERE matchid = ANY(%s)", (ids,))
        return mo, sc, mm, vt
    mo, sc, mm, vt = _run(q)
    maps = _maps_index()
    scores, teams_of = {}, {}
    for mid, tid, mapid, s in sc:
        scores.setdefault(mid, {}).setdefault(mapid, {})[tid] = s
        teams_of.setdefault(mid, set()).add(tid)
    games, vetoes = {}, {}
    for mid, num, mapid, msid, nrounds in mm:
        games.setdefault(mid, []).append((num, mapid, msid, nrounds))
    for mid, step, tid, act, mapid in vt:
        vetoes.setdefault(mid, []).append((step, tid, act, mapid))
    out = {}
    for mid, event, d, lan, ff in mo:
        tids = sorted(t for t in teams_of.get(mid, ()) if t is not None)[:2]
        if len(tids) < 2:
            continue
        t1, t2 = tids
        day = d.isoformat()
        gl = []
        for num, mapid, msid, nrounds in sorted(games.get(mid, []), key=lambda g: g[0] or 9):
            ms = (scores.get(mid) or {}).get(mapid) or {}
            if msid is None or t1 not in ms or t2 not in ms:
                continue
            a, b = ms[t1] or 0, ms[t2] or 0
            w, l_ = (t1, t2) if a > b else (t2, t1)
            g = {"id": msid, "match_id": mid, "map_name": map_name(maps.get(mapid)), "number": num, "state": "done",
                 "status": "finished", "winner_clan_score": max(a, b), "loser_clan_score": min(a, b), "begin_at": day,
                 "rounds_count": a + b, "winner_team_clan": {"team_id": w}, "loser_team_clan": {"team_id": l_}}
            if nrounds and nrounds < a + b:
                g["partial"] = True          # round history shorter than the score: captured before the map finished
            gl.append(g)
        series = (scores.get(mid) or {}).get(0) or {}
        s1 = series.get(t1) if series.get(t1) is not None else sum(1 for g in gl if g["winner_team_clan"]["team_id"] == t1)
        s2 = series.get(t2) if series.get(t2) is not None else sum(1 for g in gl if g["winner_team_clan"]["team_id"] == t2)
        vs = sorted(vetoes.get(mid, []), key=lambda v: v[0] or 0)
        bo = (sum(1 for v in vs if v[2] == "picked") + (1 if any(v[2] == "leftover" for v in vs) else 0)) if vs else None
        out[mid] = {
            "id": mid, "slug": f"{M_PREFIX}{mid}", "status": "defwin" if (ff and not gl) else "finished",
            "start_date": day, "end_date": None, "team1_id": t1, "team2_id": t2,
            "winner_team_id": t1 if s1 > s2 else t2 if s2 > s1 else None,
            "loser_team_id": t2 if s1 > s2 else t1 if s2 > s1 else None,
            "team1_score": s1, "team2_score": s2, "bo_type": bo or None, "tier": None, "tier_rank": None,
            "team1": _team_dict(t1), "team2": _team_dict(t2),
            "tournament": {"id": None, "slug": event_slug(event), "name": event or None, "tier": None, "tier_rank": None},
            "env": None if lan is None else ("lan" if lan else "online"),
            "games": gl, "source": SOURCE,
            "match_maps": [{"order": st, "team_id": tid, "choice_type": {"picked": 1, "removed": 2}.get(act, 3),
                            "map_name": map_name(maps.get(mapid))} for st, tid, act, mapid in vs],
        }
    return out


def _matches(ids, fresh=False):
    """[BO3-shaped match] for these match ids, in the given order (unknown ids left out). Cached per match."""
    ids = [int(i) for i in dict.fromkeys(ids) if i is not None]
    got, miss = {}, []
    for i in ids:
        hit = None if fresh else _MEM.get(("match", i))
        if hit is not None and time.time() - hit[0] < hit[2]:
            got[i] = hit[1]
            STATS["hits"] += 1
        else:
            miss.append(i)
    for k in range(0, len(miss), 200):
        chunk = miss[k:k + 200]
        STATS["reads"] += 1
        new = _read_matches(chunk)
        for i, m in new.items():
            t = TTL["match_partial"] if any(g.get("partial") for g in m["games"]) else TTL["match"]
            _MEM.put(("match", i), (time.time(), m, t))
        got.update(new)
    return [got[i] for i in ids if i in got]


# ------------------------------------------------------------------ scoreboards (BO3.gg /games/<id>/players_stats rows)
_BOARD_SQL = """
SELECT mm.mapstatsid, mm.matchid, ps.playerid, p.name, ps.teamid, ps.k, ps.d, ps.adr, ps.kast, ps.rating,
       coalesce(mps.hs, mh.hs), mps.a, mps.fa, mps.td, mps.ok, mps.od, mps.mk, mps.clutches, own.score, opp.score, opp.teamid
FROM match_maps mm
JOIN player_stats ps ON ps.matchid = mm.matchid AND ps.mapid = mm.mapid AND ps.sideid = 0
JOIN players p ON p.playerid = ps.playerid
LEFT JOIN map_player_stats mps ON mps.mapstatsid = mm.mapstatsid AND mps.playerid = ps.playerid AND mps.sideid = 0
LEFT JOIN map_headshots mh ON mh.mapstatsid = mm.mapstatsid AND mh.playerid = ps.playerid
LEFT JOIN matches own ON own.matchid = mm.matchid AND own.teamid = ps.teamid AND own.mapid = mm.mapid AND own.sideid = 0
LEFT JOIN matches opp ON opp.matchid = mm.matchid AND opp.teamid <> ps.teamid AND opp.mapid = mm.mapid AND opp.sideid = 0
WHERE mm.mapstatsid = ANY(%s)
"""


def _row(r):
    msid, mid, pid, nick, tid, k, d, adr, kast, rating, hs, a, fa, td, ok, od, mk, cl, own, opp, oid = r
    rounds = (own or 0) + (opp or 0)
    tname, oname = team_name(tid), team_name(oid)
    return {"game_id": msid, "clan_name": tname, "enemy_clan_name": oname,
            "win": None if own is None or opp is None else own > opp,
            "kills": k, "death": d, "assists": a, "headshots": hs,
            "first_kills": ok, "first_death": od,
            "trade_kills": None,          # HLTV records traded DEATHS ('td'), not trade kills - another quantity
            "trade_death": td, "kast": None if kast is None else round(kast / 100, 4),
            "player_rating": None,        # BO3.gg's own rating scale - HLTV's rating is hltv_rating
            "hltv_rating": rating, "multikills": mk, "flash_assists": fa,
            "adr": adr, "damage": round(adr * rounds) if adr is not None and rounds else None, "clutches": cl,
            "team_clan": {"team_id": tid, "clan_name": tname, "team": _team_dict(tid, tname)},
            "steam_profile": {"id": None, "steam_id_64": None, "nickname": nick, "player_id": pid,
                              "player": {"id": pid, "slug": player_slug(pid), "nickname": nick}}}


# One bounded, indexed count per requested map, in the same statement as
# the scoreboard. A separate read could see a repair after a stale board.
_BOARD_ROUNDS_SQL = _BOARD_SQL.replace("opp.teamid\nFROM", "opp.teamid, hist.nr\nFROM").replace(
    "WHERE mm.mapstatsid = ANY(%s)",
    """LEFT JOIN (SELECT mapstatsid, count(*) AS nr FROM map_rounds
           WHERE mapstatsid = ANY(%s) GROUP BY mapstatsid) hist ON hist.mapstatsid = mm.mapstatsid
WHERE mm.mapstatsid = ANY(%s)""")


def _boards(ids, fresh=False):
    check = os.environ.get("CS2_HLTV_MAP_PARTIAL_1215", "0").strip() == "1"
    policy = "board-rounds" if check else "board"
    ids = [int(i) for i in dict.fromkeys(ids) if i is not None]
    got, miss = {}, []
    for i in ids:
        hit = None if fresh else _MEM.get((policy, i))
        if hit is not None and time.time() - hit[0] < hit[2]:
            got[i] = hit[1]
            STATS["hits"] += 1
        else:
            miss.append(i)
    for k in range(0, len(miss), 150):
        chunk = miss[k:k + 150]
        STATS["reads"] += 1
        sql, args = (_BOARD_ROUNDS_SQL, (chunk, chunk)) if check else (_BOARD_SQL, (chunk,))
        rows = _run(lambda cur: _exec(cur, sql, args))
        new = {i: [] for i in chunk}
        for r in rows:
            row = _row(r[:-1] if check else r)
            if check:
                own, opp, _, nr = r[-4:]
                if nr and nr < (own or 0) + (opp or 0):
                    row["partial"] = True
            new[r[0]].append(row)
        for i, b in new.items():
            b.sort(key=lambda x: (x["team_clan"]["team_id"] or 0, -(x["kills"] or 0)))
            partial = len(b) < 10 or (check and any(r.get("partial") for r in b))
            t = TTL["board_partial"] if partial else TTL["board"]
            _MEM.put((policy, i), (time.time(), b, t))
        got.update(new)
    return got


# ------------------------------------------------------------------ players
def _player_series(pids, days=HISTORY_DAYS, fresh=False):
    """{playerid: [(matchid, teamid, date iso), ...] newest first} - every series he played (a map row) in `days`."""
    pids = [int(p) for p in dict.fromkeys(pids) if p is not None]
    got, miss = {}, []
    for p in pids:
        hit = None if fresh else _MEM.get(("series", p, days))
        if hit is not None and time.time() - hit[0] < hit[2]:
            got[p] = hit[1]
        else:
            miss.append(p)
    if miss:
        STATS["reads"] += 1
        rows = _run(lambda cur: _exec(cur, """
            SELECT DISTINCT ps.playerid, ps.matchid, ps.teamid, mo.date
            FROM player_stats ps JOIN match_overview mo ON mo.matchid = ps.matchid
            WHERE ps.playerid = ANY(%s) AND ps.sideid = 0 AND ps.mapid <> 0
              AND mo.date >= current_date - %s::int""", (miss, int(days))))
        new = {p: [] for p in miss}
        for p, mid, tid, d in rows:
            new[p].append((mid, tid, d.isoformat()))
        for p, ss in new.items():
            ss.sort(key=lambda x: (x[2], x[0]), reverse=True)
            _MEM.put(("series", p, days), (time.time(), ss, TTL["series"]))
        got.update(new)
    return got


def home_team(series):
    """His own team: the team of the majority of his last HOME_SERIES series; a tie goes to the newest of the tied teams."""
    last = series[:HOME_SERIES]
    if not last:
        return None
    n = {}
    for _, tid, _ in last:
        n[tid] = n.get(tid, 0) + 1
    top = max(n.values())
    return next(tid for _, tid, _ in last if n[tid] == top)


# ------------------------------------------------------------------ teams
def _team_series(tid, fresh=False):
    """[(matchid, date iso)] newest first: the team's series in the last HISTORY_DAYS."""
    def read():
        rows = _run(lambda cur: _exec(cur, """
            SELECT DISTINCT m.matchid, mo.date FROM match_overview mo
            JOIN matches m ON m.matchid = mo.matchid AND m.teamid = %s AND m.sideid = 0
            WHERE mo.date >= current_date - %s::int""", (int(tid), HISTORY_DAYS)))
        return sorted(((m, d.isoformat()) for m, d in rows), key=lambda x: (x[1], x[0]), reverse=True)
    return _cached(("team_series", int(tid)), TTL["team_series"], read, fresh)


def _roster(tid, fresh=False):
    """The team's active lineup (see module doc): [{"id", "slug", "nickname", "status": 1, "is_coach": False, "country"}]."""
    def read():
        ser = _team_series(tid, fresh)
        if not ser:
            return []
        latest = ser[0][0]
        rows = _run(lambda cur: _exec(cur, """
            SELECT DISTINCT ps.playerid, p.name FROM player_stats ps JOIN players p ON p.playerid = ps.playerid
            WHERE ps.matchid = %s AND ps.teamid = %s AND ps.sideid = 0 AND ps.mapid <> 0""", (latest, int(tid))))
        homes = _player_series([r[0] for r in rows], HOME_DAYS, fresh)
        home_of = {pid: home_team(homes.get(pid) or []) for pid, _ in rows}
        # a core that moved together (a rebrand / new org: 'THE UNIT' -> 'THE GRIT'): 3+ of this lineup share one other home
        # team - they are this team's players, not stand-ins (a stand-in is the one whose history differs from the rest)
        n_from = {}
        for h in home_of.values():
            if h is not None and h != int(tid):
                n_from[h] = n_from.get(h, 0) + 1
        moved = {h for h, n in n_from.items() if n >= MOVED_CORE}
        out = []
        for pid, nick in sorted(rows, key=lambda r: _norm(r[1])):
            if home_of[pid] != int(tid) and home_of[pid] not in moved:
                continue                     # a stand-in: his own team is another one
            out.append({"id": pid, "slug": player_slug(pid), "nickname": nick, "status": 1, "is_coach": False,
                        "country": {"code": None, "name": None}})
        return out
    return _cached(("team", int(tid)), TTL["team"], read, fresh)


# ------------------------------------------------------------------ schedule
def _schedule(fresh=False):
    """[(matchid, time, live, team1, team2, event, format)] of the scraper's HLTV schedule snapshot. A snapshot older than
    SCHEDULE_MAX_AGE_H raises (transient): a stalled scraper is never 'no upcoming match'."""
    def read():
        def q(cur):
            age = _exec(cur, "SELECT max(scraped_at) >= now() - make_interval(hours => %s) FROM upcoming_matches",
                        (SCHEDULE_MAX_AGE_H,))
            if not (age and age[0][0]):
                raise hltv.Unavailable("HLTV schedule snapshot is older than %d h" % SCHEDULE_MAX_AGE_H)
            return _exec(cur, "SELECT matchid, time, live, team1, team2, event, format FROM upcoming_matches")
        return [(m, t.isoformat() if t else None, bool(lv), a, b, e or None, f or None) for m, t, lv, a, b, e, f in _run(q)]
    return _cached(("sched",), TTL["sched"], read, fresh)


def _bo_of(fmt):
    m = re.search(r"(\d+)", str(fmt or ""))
    n = int(m.group(1)) if m else None
    return n if n in (1, 2, 3, 5, 7) else None


def _upcoming_dict(row):
    mid, t, live, a, b, event, fmt = row
    t1, t2 = resolve_team(a), resolve_team(b)
    start = (t or "").replace("+00:00", "Z") if t else None
    return {"id": mid, "slug": f"{M_PREFIX}{mid}", "status": "current" if live else "upcoming", "start_date": start,
            "end_date": None, "team1_id": t1, "team2_id": t2, "winner_team_id": None, "loser_team_id": None,
            "team1_score": None, "team2_score": None, "bo_type": _bo_of(fmt), "tier": None, "tier_rank": None,
            "team1": {"id": t1, "slug": team_slug(t1), "name": a, "rank": None},
            "team2": {"id": t2, "slug": team_slug(t2), "name": b, "rank": None},
            "tournament": {"id": None, "slug": event_slug(event), "name": event, "tier": None, "tier_rank": None},
            "games": [], "source": SOURCE}


def _known(name):
    return bool(name) and _norm(name) != "tbd"


# ------------------------------------------------------------------ the client
class HLTVSource:
    """Drop-in for bo3.BO3 (same methods, BO3-shaped answers) reading only the HLTV database."""
    source = SOURCE

    def __init__(self, ttl_hours=12, background=False):
        self.ttl = ttl_hours
        self.background = background
        self.requests = 0

    def close(self):
        pass

    def _fresh(self, ttl=None):
        return self.ttl <= 0 or (ttl is not None and ttl <= 0)

    @staticmethod
    def owns_slug(slug):
        """A player slug this client can read (HLTV ids). A BO3.gg slug from an older link / warm list is not: the caller
        finds the player by name instead (never a BO3.gg id read as an HLTV id)."""
        return str(slug or "").startswith(P_PREFIX) and str(slug)[len(P_PREFIX):].isdigit()

    # ---- players
    def search_players(self, q, limit=10, team_hint=None):
        """{"results": [{"id", "slug", "nickname", "team": {...}, "last_map"}]}: the exact nickname first (an inactive
        namesake - no map in HISTORY_DAYS - is left out when an active one exists), its verified HLTV alias
        (hltv.PLAYER_ALIASES; only when the alias played for team_hint, as hltv._player_ids), then names starting with /
        containing the query; most recently active first within each group. Never fuzzy."""
        k = _norm(q)
        if not k:
            return {"results": []}
        nicks = hltv.player_nicks(q)
        dated = os.environ.get("CS2_HLTV_SEARCH_TEAM_1215", "0").strip() == "1"
        # The LEFT JOIN also retains career rows outside HISTORY_DAYS. Never
        # accept those NULL dates as evidence for an alias on today's team.
        team = ("(array_agg(ps.teamid ORDER BY mo.date DESC NULLS LAST, ps.matchid DESC) "
                "FILTER (WHERE mo.date IS NOT NULL))[1]" if dated else
                "(array_agg(ps.teamid ORDER BY mo.date DESC, ps.matchid DESC))[1]")

        def read():
            return _run(lambda cur: _exec(cur, f"""
                WITH c AS (SELECT playerid, name FROM players
                           WHERE lower(regexp_replace(name, '[^a-zA-Z0-9]', '', 'g')) = ANY(%(nicks)s)
                              OR lower(regexp_replace(name, '[^a-zA-Z0-9]', '', 'g')) LIKE %(like)s
                           LIMIT 300)
                SELECT c.playerid, c.name, max(mo.date),
                       {team}
                FROM c LEFT JOIN player_stats ps ON ps.playerid = c.playerid AND ps.sideid = 0 AND ps.mapid <> 0
                LEFT JOIN match_overview mo ON mo.matchid = ps.matchid AND mo.date >= current_date - %(days)s::int
                GROUP BY c.playerid, c.name""", {"nicks": nicks, "like": "%" + k + "%", "days": HISTORY_DAYS}))
        rows = _cached(("search-dated" if dated else "search", k), TTL["search"], read, self._fresh())
        groups = {0: [], 1: [], 2: [], 3: []}
        for pid, name, last, tid in rows:
            n = _norm(name)
            if n == k:
                g = 0
            elif n in nicks:
                if not team_hint or not tid or not hltv.same_team(team_hint, team_name(tid)):
                    continue                 # an alias candidate only for the team the line lists
                g = 1
            elif n.startswith(k):
                g = 2
            else:
                g = 3
            groups[g].append((pid, name, last.isoformat() if last else None, tid))
        if any(x[2] for x in groups[0] + groups[1]):
            groups[0] = [x for x in groups[0] if x[2]]      # inactive namesakes out when an active one exists
        out = []
        for g in (0, 1, 2, 3):
            for pid, name, last, tid in sorted(groups[g], key=lambda x: (x[2] or "", x[0]), reverse=True):
                out.append({"id": pid, "slug": player_slug(pid), "nickname": name, "first_name": None, "last_name": None,
                            "country": None, "image_url": None, "last_map": last,
                            "team": _team_dict(tid) if tid else None})
        return {"results": out[:limit], "total": {"count": len(out)}}

    def player(self, slug):
        """{"id", "slug", "nickname", "team": his own team (home_team), "joined_team_at": None (HLTV has no join date)}."""
        pid = _id_of(slug, P_PREFIX)
        fresh = self._fresh()
        name = _cached(("pname", pid), TTL["player"], lambda: (_run(lambda cur: _exec(
            cur, "SELECT name FROM players WHERE playerid = %s", (pid,))) or [[None]])[0][0], fresh)
        if name is None:
            raise LookupError(f"no HLTV player {pid}")
        ser = _player_series([pid], HISTORY_DAYS, fresh).get(pid) or []
        tid = home_team(ser)
        if ser and ser[0][1] != tid and any(x["id"] == pid for x in _roster(ser[0][1], fresh)):
            tid = ser[0][1]                  # his newest team counts him in its lineup (a core that moved together)
        return {"id": pid, "slug": player_slug(pid), "nickname": name, "team": _team_dict(tid) if tid else {},
                "joined_team_at": None, "source": SOURCE}

    def player_stats(self, slug, days):
        """BO3.gg's per-window totals with hit groups: HLTV has no hit groups (the body-shot AWP test reads 'unknown')."""
        return {"general_stats": {}, "map_stats": [], "accuracy_stats": []}

    def player_matches(self, player_id, pages=3, ttl=None):
        """Every finished HLTV series he played in the last HISTORY_DAYS, newest first."""
        fresh = self._fresh(ttl) or (ttl is not None and ttl <= 0.25)
        ser = _player_series([int(player_id)], HISTORY_DAYS, fresh).get(int(player_id)) or []
        ms = _matches([m for m, _, _ in ser], fresh)
        return {"results": ms, "total": {"count": len(ms)}}

    # ---- teams
    def team(self, slug):
        tid = _id_of(slug, T_PREFIX)
        name = team_name(tid)
        if name is None:
            raise LookupError(f"no HLTV team {tid}")
        return {"id": tid, "slug": team_slug(tid), "name": name, "players": _roster(tid, self._fresh()), "source": SOURCE}

    def team_fresh(self, slug, ttl_hours=0.5):
        """The team at most ttl_hours old (server.team_fresh: a page that looks changed). The lineup cache is never older
        than TTL["team"] (30 min); a shorter limit re-reads it."""
        if ttl_hours * 3600 >= TTL["team"]:
            return self.team(slug)
        tid = _id_of(slug, T_PREFIX)
        return {"id": tid, "slug": team_slug(tid), "name": team_name(tid), "players": _roster(tid, True), "source": SOURCE}

    def team_name(self, slug):
        try:
            return team_name(_id_of(slug, T_PREFIX))
        except LookupError:
            return None

    def search_teams(self, q, limit=5):
        """Exact name variants / verified aliases only (resolve_team) - never 'the first search hit'."""
        tid = resolve_team(q)
        return {"results": [_team_dict(tid)] if tid else []}

    def team_recent(self, team_id, limit=30):
        if team_id is None or not isinstance(team_id, int):
            return {"results": []}
        ser = _team_series(team_id, self._fresh())
        return {"results": _matches([m for m, _ in ser[:limit]], self._fresh())}

    def team_country(self, slug):
        """(code, country name) of the team's HLTV flag."""
        try:
            got = _teams_index()["by_id"].get(_id_of(slug, T_PREFIX))
        except LookupError:
            return None
        return (got[1], got[2]) if got else None

    # ---- schedule
    def slate_raw(self, hours=36, back_hours=0, statuses=("upcoming", "current")):
        """Matches on the HLTV schedule starting between now - back_hours and now + hours, earliest first."""
        now = datetime.now(timezone.utc)
        lo, hi = now - timedelta(hours=back_hours), now + timedelta(hours=hours)
        out = []
        for row in _schedule(self._fresh()):
            if not row[1] or not (_known(row[3]) and _known(row[4])):
                continue
            t = datetime.fromisoformat(row[1])
            # started up to STARTED_H ago but not yet 'live' in the snapshot: current (hltv._next_match's 3 h rule)
            started = not row[2] and now - timedelta(hours=STARTED_H) <= t <= now
            if (row[2] or started) and "current" in statuses:
                out.append(dict(_upcoming_dict(row), status="current"))
            elif not row[2] and "upcoming" in statuses and lo < t <= hi:
                out.append(_upcoming_dict(row))
        return sorted(out, key=lambda m: m["start_date"] or "")

    def team_upcoming(self, team_id):
        """BO3.gg's per-team list: upcoming AND current matches (a started one is 'current'; callers that need a match not
        yet started - cs2_scout.upcoming_matches - filter on status, as they did on BO3.gg)."""
        if team_id is None:
            return {"results": []}
        now = datetime.now(timezone.utc)
        out = []
        for row in _schedule(self._fresh()):
            if not row[1]:
                continue
            t = datetime.fromisoformat(row[1])
            started = not row[2] and now - timedelta(hours=STARTED_H) <= t <= now
            if not (row[2] or started or t > now):
                continue
            if team_id in (resolve_team(row[3]), resolve_team(row[4])):
                out.append(dict(_upcoming_dict(row), status="current") if row[2] or started else _upcoming_dict(row))
        return {"results": sorted(out, key=lambda m: m["start_date"] or "")}

    def todays_matches(self):
        return {"results": self.slate_raw(24)}

    def tournament(self, slug):
        """{"name", "event_type": "lan" / "online" / ""}: HLTV's events list (exact normalised name), else the LAN flag
        the event's played matches carry (all the same), else "" (unknown)."""
        key = str(slug or "")[len(E_PREFIX):] if str(slug or "").startswith(E_PREFIX) else None
        if not key:
            raise LookupError(f"not an HLTV event: {slug!r}")

        def read():
            def q(cur):
                ev = _exec(cur, "SELECT name, lan FROM events WHERE lan IS NOT NULL "
                                "AND lower(regexp_replace(name, '[^a-zA-Z0-9]', '', 'g')) = %s", (key,))
                if ev:
                    return {"name": ev[0][0], "event_type": "lan" if ev[0][1] else "online"}
                mo = _exec(cur, "SELECT min(event), array_agg(DISTINCT lan) FROM match_overview "
                                "WHERE lan IS NOT NULL AND lower(regexp_replace(event, '[^a-zA-Z0-9]', '', 'g')) = %s", (key,))
                flags = (mo[0][1] if mo else None) or []
                if len(flags) == 1:
                    return {"name": mo[0][0], "event_type": "lan" if flags[0] else "online"}
                return {"name": mo[0][0] if mo else None, "event_type": ""}
            return _run(q)
        return _cached(("event_type", key), TTL["event_type"], read, self._fresh())

    # ---- scoreboards
    def game_players_many(self, game_ids):
        return _boards(game_ids, self._fresh()) if game_ids else {}

    def game_players(self, game_id, finished=True):
        return _boards([game_id], self._fresh()).get(int(game_id)) or []

    def game_players_fresh(self, game_id):
        return _boards([game_id], True).get(int(game_id)) or []

    def game_short_stats(self, game_id):
        return [{"player_id": (r["steam_profile"] or {}).get("player_id"), "kills_sum": r.get("kills"),
                 "headshots_sum": r.get("headshots")} for r in self.game_players_fresh(game_id)]

    # ---- vetoes
    def match_veto(self, slug):
        mid = _id_of(slug, M_PREFIX)
        got = _matches([mid], self._fresh())
        if not got:
            raise LookupError(f"no finished HLTV match {mid}")
        return got[0]

    def match_veto_many(self, slugs):
        ids = {}
        for s in slugs or []:
            try:
                ids[s] = _id_of(s, M_PREFIX)
            except LookupError as e:
                ids[s] = e
        got = {m["id"]: m for m in _matches([i for i in ids.values() if isinstance(i, int)], self._fresh())}
        return {s: (got.get(i) if isinstance(i, int) and i in got else LookupError(str(s))) for s, i in ids.items()}


def stats():
    return dict(STATS, cache=_MEM.stats())
