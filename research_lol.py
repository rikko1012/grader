"""research-1220 LoL research data (Track A2): the player-card research tabs for a LoL board row, from lol.db only (read-only
sqlite_ro; the member app never imports lol - lol/tests/test_lol_isolation.py). Display only: nothing here writes or changes a
forecast, grade, chance, stake or settlement.

Reads (each one shared and bounded by research_cache):
  - player base: the player's games over 400 days (c_player_games + c_series + c_games, index cpg_pid), the teammates' rows of
    the same games (index cpg_sid), opponent names (entities, merged ids followed);
  - team form / opponent rows: c_series by team (small table) + c_player_games by series (index cpg_sid);
  - league artifact (background, once a day): the defense aggregate over 120 days and the saved forecasts' pre-match team win
    chances and projections (lol_forecasts.inputs), so no request ever scans those tables.
Same game counting as workspace_lol.series_values / the settlement: remade / forfeited games and unfinished series are left out."""
import json
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import research_cache as cache
import research_core as rc

DAYS = 400
DEF_DAYS = 120
MAX_GAMES = 600
MAX_SERIES = 150
PLAYER_TTL = 900
FORM_TTL = 900
OPP_TTL = 1800
LEAGUE_TTL = 24 * 3600
LEAGUE_RETRY = 300
STATS = ("kills", "deaths", "assists", "cs", "fantasy_points")
SCOPES = {"Map 1": "1", "Maps 1-2": "12", "Maps 1-3": "123"}
SCOPE_GAMES = {"1": (1,), "12": (1, 2), "123": (1, 2, 3)}
MARKETS = tuple(f"{s}:{d}" for s in STATS for d in ("1", "12", "123"))
LONG_GAME_S = 35 * 60
STOMP_KILLS = 15
SHRINK_GAMES = 6.0
LONG_RULE = f"A long game ran past {LONG_GAME_S // 60} minutes; a series is long when any counted game was."
STOMP_RULE = f"A stomp: a counted game ended {STOMP_KILLS}+ team kills apart."
DEFENSE_RULE = (f"What a team allowed: what the players facing it recorded, per opposing player per game, over the last {DEF_DAYS} "
                f"days of completed games in the LoL data center; by role too. % vs league = against the average of every team. "
                f"Rank 1 = allows the most. Soft at +{rc.SOFT_PCT:.0f}% or more, Tough at {rc.TOUGH_PCT:.0f}% or less, Neutral "
                f"between; under {rc.DEFENSE_MIN_MAPS} games no rank or label.")
SPLIT_CHANCE_BASIS = ("Grader's saved negative binomial for this line (used only when it reproduces the printed chance), its mean "
                      "scaled by the player's per-game average on the filtered games over the average on every game, the filtered "
                      f"average shrunk toward the full one by {SHRINK_GAMES:.0f} games; same dispersion; the live side rule. With no "
                      "filter it is the printed chance.")
WIN_P_SOURCE = "Pre-match match-winner market chance saved with the Grader's forecast for that series (Polymarket midpoint)."
FANTASY = "Underdog fantasy: kills 3, assists 2, deaths -1, CS 0.02 (lol/center/settle._value)."

LOADER = None          # tests: fn(srv, pid, since) -> (games rows, mates rows, names {tid: label})
OPP_LOADER = None      # tests: fn(srv, opp_tid, since) -> rows
FORM_LOADER = None     # tests: fn(srv, tid) -> {"series": [...], "lineup": [...], "recent": [...]}
LEAGUE_LOADER = None   # tests: fn(srv, since) -> (def rows, forecast rows)
_LOCK = threading.Lock()
_LEAGUE = {"doc": None, "at": 0.0, "running": False, "fail_at": 0.0}


def on():
    return rc.on()


def _open(srv):
    import sqlite3
    import sqlite_ro
    path = Path(srv.LOL_CENTER) / "lol.db"
    if not path.exists():
        raise cache.Unavailable("lol.db")
    con = sqlite_ro.ro_connect(path, timeout=.12)
    con.row_factory = sqlite3.Row
    return con


def _canonical(con, eid):
    seen = set()
    while eid and eid not in seen:
        seen.add(eid)
        r = con.execute("SELECT v FROM meta WHERE k = ?", (f"merged:{eid}",)).fetchone()
        if not r:
            return eid
        try:
            eid = json.loads(r[0])
        except ValueError:
            return eid
    return eid


def fantasy(g):
    if any(g.get(k) is None for k in ("kills", "assists", "deaths", "cs")):
        return None
    return round(3 * g["kills"] + 2 * g["assists"] - g["deaths"] + 0.02 * g["cs"], 2)


def value_of(g, stat):
    return fantasy(g) if stat == "fantasy_points" else g.get(stat)


# ============================================================================================================ player base

# Keep the indexed lower bound at the caller. Check completion and the real
# game key before LIMIT so late corrections and remakes never displace games.
_PLAYED_JOIN = (" JOIN c_games g ON g.gid=p.gid AND g.sid=p.sid AND g.game_n=p.game_n ")
_FINAL = (" s.status='complete' AND coalesce(s.nullified,0)=0 AND coalesce(s.ff,0)=0 "
          " AND coalesce(g.remake,0)=0 AND coalesce(g.ff,0)=0 "
          " AND julianday(p.start_utc)+coalesce(g.length_s,0)/86400.0 < julianday('now') "
          " AND (g.start_utc IS NULL OR julianday(g.start_utc)+coalesce(g.length_s,0)/86400.0 < julianday('now')) ")
_PLAYER_SQL = ("SELECT p.gid, p.sid, p.game_n, p.start_utc, p.tid, p.opp_tid, p.side, p.role, p.champion, p.kills, p.deaths, "
               "p.assists, p.team_kills, p.gold, p.cs, p.damage, p.vision, p.win, s.best_of, s.status, s.ff, s.tournament, "
               "s.team1, s.team2, s.score1, s.score2, s.winner, g.remake, g.ff AS gff, g.length_s, g.team1 AS g_team1, "
               "g.team1_kills, g.team2_kills FROM c_player_games p JOIN c_series s ON s.sid = p.sid "
               + _PLAYED_JOIN + "WHERE p.pid = ? AND p.start_utc >= ? AND " + _FINAL + " ORDER BY p.start_utc DESC LIMIT ?")
_MATES_SQL = ("SELECT gid, sid, tid, pid, name_shown, role, kills, deaths, assists, cs, team_kills, damage FROM c_player_games "
              "WHERE sid = ?")


def _load_player(srv, pid, since):
    con = _open(srv)
    try:
        rows = [dict(r) for r in con.execute(_PLAYER_SQL, (pid, since, MAX_GAMES)).fetchall()]
        sids = []
        for r in rows:
            if r["sid"] not in sids:
                sids.append(r["sid"])
        mates = []
        for sid in sids[:MAX_SERIES]:
            mates += [dict(r) for r in con.execute(_MATES_SQL, (sid,)).fetchall()]
        names = {}
        for r in rows:
            for t in (r["opp_tid"], r["tid"]):
                if t and t not in names:
                    n = con.execute("SELECT label FROM entities WHERE eid = ?", (_canonical(con, t),)).fetchone()
                    names[t] = n[0] if n else None
        return rows, mates, names
    finally:
        con.close()


def build_player(pid, rows, mates, names, today=None):
    """Newest-first series of one player: {"id", "date", "event", "bo", "team", "opp", "result", "score", "games": [...]} with
    every counted game's stats, finish rank on the team, team kills, length, sides and champion."""
    now = datetime.now(timezone.utc)
    today = today or now.date()
    since = today - timedelta(days=DAYS)
    by_gid = {}
    for m in mates:
        by_gid.setdefault(m["gid"], []).append(m)
    series, order, invalid = {}, [], set()
    rosters = {}
    for r in rows:
        when = _stamp(r.get("start_utc"))
        tid, oid = r.get("tid"), r.get("opp_tid")
        sides = r.get("team1"), r.get("team2")
        length = rc.num(r.get("length_s")) if r.get("length_s") is not None else 0
        if (r.get("status") != "complete" or r.get("nullified") or r.get("ff") or r.get("gff") or r.get("remake")
                or type(r.get("game_n")) is not int or not 1 <= r["game_n"] <= 5 or not r.get("sid") or not r.get("gid")
                or (tid and tid == oid) or (all(sides) and (tid not in sides or oid not in sides))
                or when is None or length is None or not 0 <= length <= 86400 or not since <= when.date() <= today
                or (now - when).total_seconds() <= length or (when + timedelta(seconds=length)).date() > today):
            continue
        sid = r["sid"]
        if sid not in series:
            me1 = tid and r.get("team1") == tid
            own, opp = (r.get("score1"), r.get("score2")) if me1 else (r.get("score2"), r.get("score1"))
            if not tid or tid not in sides:
                own = opp = None
            series[sid] = {"id": sid, "date": when.date().isoformat(), "event": r.get("tournament"), "bo": r.get("best_of"),
                           "team": names.get(r.get("tid")), "team_id": r.get("tid"), "opp": names.get(r.get("opp_tid")),
                           "opp_id": r.get("opp_tid"), "maps_won": own, "maps_lost": opp,
                           "result": None if own is None or opp is None or own == opp else ("W" if own > opp else "L"),
                           "score": None if own is None or opp is None else f"{own}-{opp}", "games": {}}
            order.append(sid)
        if (r["game_n"] in series[sid]["games"] or series[sid]["team_id"] != tid or series[sid]["opp_id"] != oid):
            invalid.add(sid)
            continue
        stop = (when + timedelta(seconds=length)).isoformat()
        series[sid]["_ended"] = max(stop, series[sid].get("_ended", ""))
        team = [m for m in by_gid.get(r["gid"], ()) if tid and m.get("tid") == tid and m.get("sid") == sid]
        k = r.get("kills")
        finish = None
        tk = ok = None
        if tid and r.get("g_team1") in (tid, oid) and r.get("g_team1"):
            tk, ok = r.get("team1_kills"), r.get("team2_kills")
            if r["g_team1"] != tid:
                tk, ok = ok, tk
        if r.get("team_kills") is not None:
            tk = r["team_kills"] if tk is None or tk == r["team_kills"] else None
        if (len(team) == len({m.get("pid") for m in team}) == 5
                and all(m.get("pid") and type(m.get("kills")) is int and m["kills"] >= 0 for m in team)
                and any(m["pid"] == pid and m["kills"] == k for m in team)):
            finish = 1 + sum(m["kills"] > k for m in team)
            if tk and tk == sum(m["kills"] for m in team):
                rosters[sid, r["game_n"]] = (team, tk)
        series[sid]["games"][r["game_n"]] = {
            "n": r["game_n"], "champion": r.get("champion"), "side": r.get("side"), "role": r.get("role"), "win": r.get("win"),
            "kills": k, "deaths": r.get("deaths"), "assists": r.get("assists"), "cs": r.get("cs"), "gold": r.get("gold"),
            "damage": r.get("damage"), "vision": r.get("vision"), "team_kills": tk,
            "opp_kills": ok, "length_s": r.get("length_s"), "finish": finish,
            "long": r.get("length_s") is not None and r["length_s"] > LONG_GAME_S,
            "stomp": tk is not None and ok is not None and abs(tk - ok) >= STOMP_KILLS}
    out = []
    for sid in order[:MAX_SERIES]:
        if sid in invalid:
            continue
        s = series[sid]
        s["games"] = [s["games"][n] for n in sorted(s["games"])]
        out.append(s)
    mates_out = {}
    # A series can have a substitution. Only sum maps this player shared,
    # on the actual team, with a complete and consistent scoreboard.
    for s in out:
        for g in s["games"]:
            team, tk = rosters.get((s["id"], g["n"]), ((), None))
            for m in team:
                side = mates_out.setdefault(str(s["team_id"]), {})
                e = side.setdefault(str(m["pid"]), {"name": m.get("name_shown"), "role": m.get("role"),
                                                     "games": 0, "k": 0, "team_k": 0})
                e["games"] += 1
                e["k"] += m["kills"]
                e["team_k"] += tk
    return {"v": 1, "source": "LoL data center", "pid": pid, "as_of": today.isoformat(), "series": out, "mates": mates_out}


def player_base(srv, pid, today=None):
    today = today or date.today()
    since = (today - timedelta(days=DAYS)).isoformat()

    def read():
        rows, mates, names = (LOADER or _load_player)(srv, pid, since)
        return build_player(pid, rows, mates, names, today)
    return cache.fetch(("r1220-lol-player", pid, today), read, PLAYER_TTL)


def scope_value(games, stat, scope, bo=None, line_bo=None):
    """The series total on these games the way the line settles (workspace_lol.series_values), or None. bo = the past series'
    length; line_bo = tonight's line's series length (on a best-of-five line Maps 1-3 needs all three games played)."""
    want = SCOPE_GAMES.get(str(scope))
    if not want:
        return None
    gs = [g for g in games if type(g["n"]) is int and g["n"] in want]
    if sorted(g["n"] for g in gs) != list(range(1, len(gs) + 1)):
        return None
    try:
        bo, line_bo = int(bo or 3), int(line_bo or 3)
    except (ValueError, TypeError, OverflowError):
        return None
    if len(want) == 1 and not gs:
        return None
    if len(want) == 2 and len(gs) < 2:
        return None
    if len(want) == 3 and (len(gs) < 2 or (bo or 3) < 3):
        return None
    if len(want) == 3 and isinstance(line_bo, int) and line_bo >= 5 and len(gs) < 3:
        return None
    vals = [value_of(g, stat) for g in gs]
    if any(v is None for v in vals):
        return None
    t = sum(vals)
    return round(t, 2) if stat == "fantasy_points" else t


def _series_value(series, stat, scope, line_bo):
    """Two recorded games settle a three-map history only on a verified sweep.

    A third game actually played with a substitute, or missing from the source,
    cannot be treated as a sweep. Both history and opponent samples use this.
    """
    if scope == "123" and not any(g["n"] == 3 for g in series["games"]):
        score = series.get("maps_won", series.get("won")), series.get("maps_lost", series.get("lost"))
        if score not in ((2, 0), (0, 2)) or str(series.get("bo")) != "3":
            return None
    return scope_value(series["games"], stat, scope, series.get("bo"), line_bo)


def series_rows(base, scope, win_ps=None, line_bo=None):
    win_ps = win_ps or {}
    try:
        line_bo = int(line_bo) if line_bo is not None else None
    except (TypeError, ValueError):
        line_bo = None
    want = SCOPE_GAMES.get(str(scope), (1, 2))
    out = []
    for s in (base or {}).get("series") or ():
        r = dict(s)
        counted = [g for g in s["games"] if g["n"] in want]
        r["values"] = {f"{st}:{d}": _series_value(s, st, d, line_bo) for st in STATS for d in ("1", "12", "123")}
        r["maps_played"] = len(s["games"])
        r["high_round"] = any(g["long"] for g in counted)
        r["blowout"] = any(g["stomp"] for g in counted)
        lens = [g["length_s"] for g in counted if g.get("length_s")]
        r["rounds"] = round(sum(lens) / 60.0, 1) if lens and len(lens) == len(counted) else None    # minutes played (rounds filter)
        r["maps_counted"] = len(counted)
        r["counted_maps"] = [g.get("champion") for g in counted if g.get("champion")]   # the map filter matches a champion played
        r["win_p"] = (win_ps.get(s["id"]) or {}).get(s.get("team_id"))
        r["opp_rank"] = None
        r["tier"] = None
        r["env"] = None
        out.append(r)
    return out


def market_of(x):
    return f"{x.get('stat')}:{SCOPES.get(x.get('scope'), '12')}"


def _wire(r):
    return {"id": r["id"], "date": r["date"], "event": r.get("event"), "bo": r.get("bo"), "team": r.get("team"), "opp": r.get("opp"),
            "opp_rank": None, "tier": None, "env": None, "result": r.get("result"), "score": r.get("score"),
            "maps_won": r.get("maps_won"), "maps_lost": r.get("maps_lost"), "maps_played": r.get("maps_played"),
            "win_p": r.get("win_p"), "minutes": r.get("rounds"), "high_round": r.get("high_round"), "blowout": r.get("blowout"),
            "values": {k: v for k, v in r["values"].items() if v is not None},
            "games": [[g["n"], g.get("champion"), g.get("side"), g.get("win"), g.get("kills"), g.get("deaths"), g.get("assists"),
                       g.get("cs"), g.get("gold"), g.get("damage"), g.get("vision"), g.get("team_kills"), g.get("opp_kills"),
                       None if g.get("length_s") is None else round(g["length_s"] / 60.0, 1), g.get("finish")] for g in r["games"]]}


GAME_FIELDS = ("n", "champion", "side", "win", "kills", "deaths", "assists", "cs", "gold", "damage", "vision", "team_kills",
               "opp_kills", "minutes", "finish")


def gamelog(base, x, tonight=None, win_ps=None):
    scope = SCOPES.get(x.get("scope"), "12")
    rows = series_rows(base, scope, win_ps, x.get("bo"))
    doc = {"sport": "lol", "source": "LoL data center", "market": market_of(x), "markets": list(MARKETS), "line": rc.num(x.get("line")),
           "game_fields": list(GAME_FIELDS), "as_of": (base or {}).get("as_of"),
           "rules": {"high_round": LONG_RULE, "blowout": STOMP_RULE, "fantasy_points": FANTASY, "win_p": WIN_P_SOURCE,
                     "opp_rank": "No LoL team ranking is stored: opponent rank, tier and LAN/online are not available."},
           "coverage": {"series": len(rows), "with_price": sum(1 for r in rows if r.get("win_p") is not None), "with_rank": 0,
                        "with_tier": 0},
           "tonight_p": rc.rnd(tonight, 3), "series": [_wire(r) for r in rows]}
    return rc.budget(doc)


# ============================================================================================================ split

def split_chance(x, rows, kept, line, market):
    import line_chance
    base_line = x.get("fc_line") if x.get("fc_line") is not None else x.get("line")
    official = line_chance.lol_at(x.get("lam"), x.get("nb"), base_line, x.get("po"), x.get("pu"), base_line)
    if official is None:
        return {"available": False, "reason": "Grader's saved distribution for this line is not available."}
    try:
        line = float(line)
    except (TypeError, ValueError):
        return {"available": False, "reason": "No line."}
    games_all = [v for r in rows for v in [r["values"].get(market)] if v is not None]
    games_kept = [v for r in kept for v in [r["values"].get(market)] if v is not None]
    if not games_all:
        return {"available": False, "reason": "No past series on these games."}
    filtered = [r.get("id") for r in kept] != [r.get("id") for r in rows]
    if filtered and not games_kept:
        return {"available": False, "reason": "No games for this line in the filtered sample."}
    m_all = sum(games_all) / len(games_all)
    m_kept = (sum(games_kept) + SHRINK_GAMES * m_all) / (len(games_kept) + SHRINK_GAMES)
    ratio = m_kept / m_all if m_all > 0 else 1.0
    lam2 = float(x["lam"]) * ratio
    o, u, q = line_chance.nb_probs(lam2, float(x["nb"]), line)
    side = "over" if o >= u else "under"
    at_line = line_chance.lol_at(x.get("lam"), x.get("nb"), base_line, x.get("po"), x.get("pu"), line)
    po, pu = round(o, 3), round(u, 3)
    if not filtered:
        po, pu = round(at_line["p_over"], 3), round(at_line["p_under"], 3)
    maps = sum(int(r.get("maps_counted") or 0) for r in kept if r["values"].get(market) is not None)
    return {"available": True, "line": line, "side": side, "p_side": po if side == "over" else pu, "p_over": po, "p_under": pu,
            "p_push": round(q, 4), "projection": round(lam2, 1), "form_ratio": round(ratio, 4), "maps": maps,
            "thin": maps < rc.MIN_SPLIT_MAPS,
            "official": {"line": rc.num(base_line), "side": official["side"], "p_side": round(official["p_side"], 3),
                         "at_this_line": None if at_line is None else {"side": at_line["side"], "p_side": round(at_line["p_side"], 3)}},
            "basis": SPLIT_CHANCE_BASIS}


def split(base, x, q, tonight=None, win_ps=None):
    scope = SCOPES.get(x.get("scope"), "12")
    rows = series_rows(base, scope, win_ps, x.get("bo"))
    market = market_of(x)
    f = rc.parse_filters(q, MARKETS)
    for k in ("tier", "env", "rank_lo", "rank_hi"):      # not stored for LoL: a filter on them would empty the sample silently
        f.pop(k, None)
    kept = rc.apply_filters(rows, f, market)
    line = rc.num(q.get("line")) if rc.num(q.get("line")) is not None else rc.num(x.get("line"))
    slider = f.get("stat") or market
    games = SCOPE_GAMES[slider.split(":")[1]]
    out = rc.split_summary(rows, kept, slider, line if slider == market else rc.num(q.get("line")),
                           maps_of=lambda r: sum(g["n"] in games for g in r["games"]))
    out.update(sport="lol", market=market, slider_market=f.get("stat") or market, filters=dict(f),
               split_chance=split_chance(x, rows, kept if f else rows, line, market),
               tonight={"bo": [x.get("bo")] if x.get("bo") else None,
                        **({"winp_lo": max(0.0, round(tonight - rc.ODDS_BAND, 2)), "winp_hi": min(1.0, round(tonight + rc.ODDS_BAND, 2))}
                           if tonight is not None else {})},
               not_available=["tier", "env", "rank_lo", "rank_hi"],
               notes={"rounds_lo/rounds_hi": "minutes played on the counted games", "map": "a champion played in a counted game"})
    if f.get("stat") and f["stat"] != market:
        lv = rc.split_summary(rows, kept, market, line)
        out["line_market"] = {k: lv[k] for k in ("n", "avg", "median", "over", "under", "push", "maps", "thin")}
    return out


# ============================================================================================================ role

def role(base, x, tonight=None):
    scope = SCOPES.get(x.get("scope"), "12")
    rows = series_rows(base, scope, None, x.get("bo"))
    if x.get("team"):
        rows = [r for r in rows if r.get("team") and rc.norm(r["team"]) == rc.norm(x["team"])]
    market = market_of(x)
    games = [g for r in rows for g in r["games"]]
    # Each rate uses the games with both its numerator and denominator.
    kd_games = [g for g in games if g.get("kills") is not None and g.get("deaths") is not None]
    kda_games = [g for g in kd_games if g.get("assists") is not None]
    shared = [g for g in games if g.get("team_kills") and g.get("kills") is not None and 0 <= g["kills"] <= g["team_kills"]]
    assisted = [g for g in shared if g.get("assists") is not None and 0 <= g["assists"] <= g["team_kills"] - g["kills"]]
    k, d = sum(g["kills"] for g in kd_games), sum(g["deaths"] for g in kd_games)
    ka, deaths = sum(g["kills"] + g["assists"] for g in kda_games), sum(g["deaths"] for g in kda_games)
    kon, tk = sum(g["kills"] for g in shared), sum(g["team_kills"] for g in shared)
    kp, total = sum(g["kills"] + g["assists"] for g in assisted), sum(g["team_kills"] for g in assisted)
    mins = [(g["cs"], g["length_s"]) for g in games if g.get("cs") is not None and g.get("length_s")]
    roles = {}
    for g in games:
        if g.get("role"):
            roles[g["role"]] = roles.get(g["role"], 0) + 1
    main_role = max(roles.items(), key=lambda kv: kv[1])[0] if roles else None
    champs = {}
    for g in games:
        c = g.get("champion")
        v = value_of(g, x.get("stat"))
        if not c or v is None:
            continue
        e = champs.setdefault(c, {"games": 0, "total": 0.0, "won": 0})
        e["games"] += 1
        e["total"] += v
        e["won"] += int(bool(g.get("win")))
    team_id = rows[0].get("team_id") if rows else None
    lst = []
    for p, m in (((base or {}).get("mates") or {}).get(str(team_id)) or {}).items():
        if m["games"] < 3 or not m["team_k"]:
            continue
        lst.append({"name": m["name"], "role": m.get("role"), "games": m["games"], "share": round(m["k"] / m["team_k"], 3),
                    "kills_per_game": round(m["k"] / m["games"], 1), "me": str(p) == str((base or {}).get("pid"))})
    lst.sort(key=lambda e: (-e["share"], e["name"] or ""))
    spot = next((i + 1 for i, e in enumerate(lst) if e["me"]), None)
    wl = rc.wins_losses(rows, market, x.get("line"))
    recent_roles = [g.get("role") for r in rows[:3] for g in r["games"] if g.get("role")]
    return {"sport": "lol", "market": market, "line": rc.num(x.get("line")), "team_id": team_id, "games": len(games), "series": len(rows),
            "role": main_role, "roles": roles, "role_change": bool(recent_roles and main_role and any(r != main_role for r in recent_roles)),
            "spot": spot, "of": len(lst) or None, "kill_share": round(kon / tk, 3) if tk else None,
            "kill_participation": round(kp / total, 3) if total else None, "team_kill_share": lst,
            "finish": rc.finish_distribution([g.get("finish") for g in games if g.get("kills") is not None]),
            "wins_losses": wl, "tonight_p": rc.rnd(tonight, 3),
            "if_win_lose": {"p_win": rc.rnd(tonight, 3), "expected": rc.blend(wl["win"]["avg"], wl["loss"]["avg"], tonight),
                            "basis": "p x average in wins + (1 - p) x average in losses, tonight's market win chance"},
            "kda": round(ka / deaths, 2) if deaths else None, "kd": round(k / d, 2) if d else None,
            "cs_per_min": round(sum(c for c, _ in mins) / (sum(s for _, s in mins) / 60.0), 2) if mins else None,
            "champions": sorted(({"champion": c, "games": e["games"], "avg": round(e["total"] / e["games"], 1), "won": e["won"]}
                                 for c, e in champs.items()), key=lambda e: (-e["games"], e["champion"]))[:15],
            "stand_in": None}


# ============================================================================================================ league (defense + saved forecasts)

_DEF_SQL = ("SELECT p.opp_tid, p.role, COUNT(*), COUNT(DISTINCT p.gid), SUM(p.kills), SUM(p.deaths), SUM(p.assists), SUM(p.cs), "
            "SUM(CASE WHEN p.kills IS NOT NULL AND p.deaths IS NOT NULL AND p.assists IS NOT NULL AND p.cs IS NOT NULL THEN "
            "3 * p.kills + 2 * p.assists - p.deaths + 0.02 * p.cs END), "
            "SUM(CASE WHEN p.kills IS NOT NULL AND p.deaths IS NOT NULL AND p.assists IS NOT NULL AND p.cs IS NOT NULL THEN 1 END), "
            "COUNT(p.kills), COUNT(p.deaths), COUNT(p.assists), COUNT(p.cs) "
            "FROM c_player_games p JOIN c_series s ON s.sid = p.sid " + _PLAYED_JOIN +
            "WHERE p.start_utc >= ? AND " + _FINAL +
            "AND p.tid IN (s.team1,s.team2) AND p.opp_tid IN (s.team1,s.team2) AND p.tid<>p.opp_tid "
            "GROUP BY p.opp_tid, p.role")
_FC_SQL = """SELECT f.sid, f.tid, f.pid, f.stat, f.scope, f.line, f.odds_type, f.lambda, f.series_start, f.forecast_at,
        CASE WHEN json_valid(f.inputs) THEN CASE WHEN json_extract(f.inputs,'$.team_win.market.found')=1
          AND (json_extract(f.inputs,'$.team_win.market.retrieved_at') IS NULL
               OR julianday(json_extract(f.inputs,'$.team_win.market.retrieved_at')) <= julianday(f.forecast_at))
          THEN json_extract(f.inputs, '$.team_win.market.p') END END, f.quote_observed_at, f.platform,
        coalesce(s.first_game_utc, (SELECT min(g.start_utc) FROM c_games g WHERE g.sid=s.sid))
    FROM lol_forecasts f JOIN c_series s ON s.sid=f.sid
    WHERE f.series_start>=? AND s.status='complete' AND coalesce(s.ff,0)=0 AND coalesce(s.nullified,0)=0
      AND ((f.tid=s.team1 AND f.opp_tid=s.team2) OR (f.tid=s.team2 AND f.opp_tid=s.team1))
      AND f.tid<>f.opp_tid AND f.platform IN ('prizepicks','underdog') LIMIT 50001"""


def _stamp(value):
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (TypeError, AttributeError, ValueError, OverflowError):
        return None


def _latest(bucket, key, stamp, value):
    prior = bucket.get(key)
    if prior is None or stamp > prior[0]:
        bucket[key] = stamp, value
    elif stamp == prior[0] and value != prior[1]:
        bucket[key] = stamp, None  # conflicting observations without an ordering


def _load_league(srv, since):
    con = _open(srv)
    try:
        raw = [tuple(r) for r in con.execute(_DEF_SQL, (since,)).fetchall()]
        try:
            f = [tuple(r) for r in con.execute(_FC_SQL, (since,)).fetchall()]
            if len(f) > 50000:
                f = []  # a partial scan cannot prove which pregame call was last
        except Exception:                                # noqa: BLE001 - an older file without json1 / inputs: no prices, never a failure
            f = []
        canon = {t: _canonical(con, t) for t in {r[0] for r in raw}}
        d = merge_def_rows(raw, canon)
        names = {}
        for t in {r[0] for r in d}:
            n = con.execute("SELECT label FROM entities WHERE eid = ?", (t,)).fetchone()
            names[t] = n[0] if n else None
        return d, f, names
    finally:
        con.close()


def merge_def_rows(rows, canon):
    """Defense rows (opp_tid, role, player-games, games, kills, deaths, assists, cs, fantasy, fantasy n) with every merged team
    id followed to its surviving id (meta merged:<eid>) and summed per (surviving id, role): a merged team is ONE row, the one
    its name lookup finds. A game has one opponent id, so the games of two merged ids add up."""
    out, order = {}, []
    for r in rows:
        key = (canon.get(r[0], r[0]), r[1])
        if key not in out:
            out[key] = [key[0], key[1]] + [None] * (len(r) - 2)
            order.append(key)
        e = out[key]
        for i in range(2, len(r)):
            if r[i] is not None:
                e[i] = (e[i] or 0) + r[i]
    return [tuple(out[k]) for k in order]


def build_league(def_rows, fc_rows, names, today=None):
    today = today or date.today()
    now = datetime.now(timezone.utc)
    teams, by_role = {}, {}
    for opp, rl, pg, games, k, dd, a, cs, fp, fpn, *counts in def_rows:
        for key, tab in ((opp, teams), ((opp, rl or ""), by_role)):
            e = tab.setdefault(key, {"name": names.get(opp), "maps": 0, "player_maps": 0, "kills": 0, "kills_n": 0, "deaths": 0,
                                     "deaths_n": 0, "assists": 0, "assists_n": 0, "cs": 0, "cs_n": 0, "fantasy_points": 0.0,
                                     "fantasy_points_n": 0})
            e["maps"] = max(e["maps"], int(games or 0)) if tab is teams else int(games or 0)
            e["player_maps"] += int(pg or 0)
            for i, (st, v) in enumerate((("kills", k), ("deaths", dd), ("assists", a), ("cs", cs))):
                if v is not None:
                    e[st] += v
                    e[st + "_n"] += int((counts[i] if len(counts) == 4 else pg) or 0)
            if fp is not None:
                e["fantasy_points"] += fp
                e["fantasy_points_n"] += int(fpn or 0)
    table = rc.defense_table({str(t): e for t, e in teams.items()}, STATS)
    roles = {}
    for (opp, rl), e in by_role.items():
        roles.setdefault(rl, {})[str(opp)] = e
    role_tables = {rl: rc.defense_table(t, STATS) for rl, t in roles.items() if rl}
    win_ps, prices, fc = {}, {}, {}
    for row in fc_rows:
        if len(row) != 14:
            continue
        sid, tid, pid, stat, scope, line, ot, lam, start, at, mp, observed, book, first = row
        logged, scheduled, played = _stamp(at), _stamp(start), _stamp(first)
        if (not sid or not tid or book not in ("underdog", "prizepicks") or not logged or not scheduled or not played
                or logged >= min(scheduled, played) or played.date() > today or played >= now
                or (observed is not None and (not _stamp(observed) or _stamp(observed) > logged))):
            continue
        if type(mp) in (float, int) and 0 < mp < 1:
            _latest(prices, (sid, tid), logged, round(mp, 4))
        sc = SCOPES.get(scope, str(scope))
        if (pid and stat in STATS and sc in SCOPE_GAMES and ot == "standard"
                and rc.num(lam) is not None and rc.num(line) is not None):
            _latest(fc, (sid, pid, stat, sc, tid), logged, (line, round(float(lam), 2), book, at))
    for (sid, tid), (_, price) in prices.items():
        if price is not None:
            win_ps.setdefault(sid, {})[tid] = price
    return {"v": 2, "as_of": today.isoformat(), "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "defense": table, "by_role": role_tables, "win_ps": win_ps,
            "forecasts": [[*key, *value] for key, (_, value) in fc.items() if value], "rule": DEFENSE_RULE}


def _league_path(srv):
    return str(Path(srv.LOL_CENTER) / ".cache" / "research_lol_league.json") if getattr(srv, "LOL_CENTER", None) else None


def _league_refresh(srv):
    try:
        since = (date.today() - timedelta(days=DEF_DAYS)).isoformat()
        d, f, names = (LEAGUE_LOADER or _load_league)(srv, since)
        doc = build_league(d, f, names)
        with _LOCK:
            _LEAGUE.update(doc=doc, at=time.time(), running=False)
        p = _league_path(srv)
        if p and LEAGUE_LOADER is None:
            try:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                tmp = p + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(doc, fh, separators=(",", ":"))
                os.replace(tmp, p)
            except OSError:
                pass
    except Exception:                                    # noqa: BLE001 - keep the last good table; retry later
        with _LOCK:
            _LEAGUE.update(running=False, fail_at=time.time())


def league(srv, block=False):
    with _LOCK:
        doc, at, running, fail = _LEAGUE["doc"], _LEAGUE["at"], _LEAGUE["running"], _LEAGUE["fail_at"]
    if doc is None and not running:
        p = _league_path(srv)
        if p and LEAGUE_LOADER is None:
            try:
                with open(p, encoding="utf-8") as fh:
                    d = json.load(fh)
                if d.get("v") == 2 and d.get("as_of") and 0 <= (date.today() - date.fromisoformat(d["as_of"])).days <= 1:
                    with _LOCK:
                        _LEAGUE.update(doc=d, at=time.time() - LEAGUE_TTL / 2)
                    doc = d
            except (OSError, ValueError):
                pass
    stale = doc is None or time.time() - at > LEAGUE_TTL
    if stale and not running and time.time() - fail > LEAGUE_RETRY:
        with _LOCK:
            if _LEAGUE["running"]:
                return _LEAGUE["doc"]
            _LEAGUE["running"] = True
        if block:
            _league_refresh(srv)
        else:
            threading.Thread(target=_league_refresh, args=(srv,), name="research-lol-league", daemon=True).start()
    with _LOCK:
        return _LEAGUE["doc"]


def league_reset():
    with _LOCK:
        _LEAGUE.update(doc=None, at=0.0, running=False, fail_at=0.0)


def _team_key(lg, name):
    n = rc.norm(name)
    for k, t in ((lg or {}).get("defense", {}).get("teams") or {}).items():
        if rc.norm(t.get("name")) == n:
            return k
    return None


def defense_for(lg, opponent, stat, role_=None):
    k = _team_key(lg, opponent)
    if not k:
        return None
    t = lg["defense"]["teams"][k]
    out = {"team": t["name"], "team_id": k, "maps": t["maps"], "stat": stat, "stats": t["stats"], "focus": t["stats"].get(stat)}
    rt = ((lg.get("by_role") or {}).get(role_ or "") or {}).get("teams", {}).get(k)
    if rt:
        out["vs_role"] = {"role": role_, "maps": rt["maps"], "stats": rt["stats"], "focus": rt["stats"].get(stat)}
    return out


def rankings(lg, stat="kills", role_=None, limit=300):
    src = ((lg or {}).get("by_role") or {}).get(role_) if role_ else (lg or {}).get("defense")
    teams = (src or {}).get("teams") or {}
    rows = []
    for k, t in teams.items():
        s = (t.get("stats") or {}).get(stat) or {}
        if s.get("rank") is None:
            continue
        rows.append({"team": t["name"], "team_id": k, "maps": t["maps"], **s,
                     "spider": {st: (t["stats"].get(st) or {}).get("pct") for st in STATS}})
    rows.sort(key=lambda r: r["rank"])
    return {"sport": "lol", "stat": stat, "role": role_, "stats": list(STATS), "roles": sorted((lg or {}).get("by_role") or {}),
            "league": (src or {}).get("league"), "window_days": DEF_DAYS, "as_of": (lg or {}).get("as_of"), "rule": DEFENSE_RULE,
            "teams": rows[:limit]}


def softest_tonight(lg, board_rows, limit=25):
    out = []
    for book, rid, x, rec in board_rows:
        d = defense_for(lg, (x.get("member") or {}).get("opponent"), x.get("stat"))
        f = (d or {}).get("focus") or {}
        if f.get("pct") is None or f.get("rank") is None:
            continue
        sc = (rec or {}).get("scout") or {}
        out.append({"book": book, "id": rid, "player": x.get("name"), "team": x.get("team"), "opp": d["team"], "market": market_of(x),
                    "line": x.get("line"), "side": sc.get("side"), "p_side": sc.get("p_side"), "grade": sc.get("grade"),
                    "start": x.get("start"), "allowed": f.get("allowed"), "league": f.get("league"), "pct": f.get("pct"),
                    "rank": f.get("rank"), "of": f.get("of"), "label": f.get("label")})
    out.sort(key=lambda r: (-(r["pct"] or 0), r["player"] or ""))
    return out[:limit]


# ============================================================================================================ form

_TEAM_SERIES_SQL = ("SELECT sid, best_of, team1, team2, team1_name, team2_name, score1, score2, winner, ff, tournament, "
                    "COALESCE(first_game_utc, scheduled_utc) AS t FROM c_series WHERE (team1 = ? OR team2 = ?) AND status = 'complete' AND COALESCE(ff, 0) = 0 "
                    "AND coalesce(nullified,0)=0 AND julianday(coalesce(first_game_utc,scheduled_utc)) < julianday('now') "
                    "ORDER BY t DESC LIMIT 20")
_LINEUP_SQL = ("SELECT p.pid AS pid, MAX(p.name_shown) AS name_shown, MAX(p.role) AS role FROM c_player_games p "
               "JOIN c_series s ON s.sid=p.sid" + _PLAYED_JOIN +
               "WHERE p.sid = ? AND p.tid = ? AND " + _FINAL + " GROUP BY p.pid")


def _form_read(srv, tid):
    con = _open(srv)
    try:
        ser = [dict(r) for r in con.execute(_TEAM_SERIES_SQL, (tid, tid)).fetchall()]
        lineups = []
        for s in ser[:10]:
            lineups.append([dict(r) for r in con.execute(_LINEUP_SQL, (s["sid"], tid)).fetchall()])
        name = con.execute("SELECT label FROM entities WHERE eid = ?", (tid,)).fetchone()
        return {"team_id": tid, "name": name[0] if name else None, "series": ser, "lineups": lineups}
    finally:
        con.close()


def team_form(srv, tid, today=None):
    if not tid:
        return None
    raw = cache.fetch(("r1220-lol-form", tid), lambda: (FORM_LOADER or _form_read)(srv, tid), FORM_TTL)
    today = today or date.today()
    series = []
    for s in raw.get("series") or []:
        me1 = s.get("team1") == tid
        own, opp = (s.get("score1"), s.get("score2")) if me1 else (s.get("score2"), s.get("score1"))
        res = None if own is None or opp is None or own == opp else ("W" if own > opp else "L")
        series.append({"id": s.get("sid"), "date": str(s.get("t") or "")[:10] or None, "opp": s.get("team2_name") if me1 else s.get("team1_name"),
                       "score": None if own is None else f"{own}-{opp}", "result": res, "event": s.get("tournament"), "bo": s.get("best_of"),
                       "forfeit": bool(s.get("ff"))})
    streak = None
    if series and series[0]["result"]:
        n = 0
        for s in series:
            if s["result"] != series[0]["result"]:
                break
            n += 1
        streak = {"result": series[0]["result"], "n": n, "label": f"{series[0]['result']}{n}"}
    lineups = raw.get("lineups") or []
    count = {}
    for lu in lineups:
        for p in lu:
            count[p["pid"]] = count.get(p["pid"], 0) + 1
    roster = [{"id": p["pid"], "nickname": p.get("name_shown"), "role": p.get("role"),
               "stand_in": len(lineups) >= 5 and count.get(p["pid"], 0) < 3} for p in (lineups[0] if lineups else [])]
    last = series[0]["date"] if series else None
    wl = [s["result"] for s in series[:10] if s["result"]]
    return {"sport": "lol", "team": raw.get("name"), "team_id": tid, "rank": None, "streak": streak,
            "last10": {"won": wl.count("W"), "lost": wl.count("L")}, "series": series, "roster": roster,
            "stand_in": any(p["stand_in"] for p in roster),
            "stand_in_rule": "In the newest lineup but in fewer than 3 of the team's last 10 series (needs 5+ series).",
            "days_since_last": (today - date.fromisoformat(last)).days if last else None, "last_match": last}


# ============================================================================================================ similar

_OPP_SQL = ("SELECT p.sid, p.game_n, p.start_utc, p.pid, p.name_shown, p.tid, p.role, p.kills, p.deaths, p.assists, p.cs, p.win, "
            "s.best_of, s.team1, s.score1, s.score2, s.team1_name, s.team2_name FROM c_series s JOIN c_player_games p ON p.sid = s.sid "
            + _PLAYED_JOIN + "WHERE (s.team1 = ? OR s.team2 = ?) AND p.opp_tid = ? AND " + _FINAL +
            "AND p.tid IN (s.team1,s.team2) AND p.tid<>p.opp_tid "
            "AND p.start_utc >= ? "
            "ORDER BY p.start_utc DESC LIMIT 3000")


def _load_opp(srv, opp_tid, since):
    con = _open(srv)
    try:
        return [dict(r) for r in con.execute(_OPP_SQL, (opp_tid, opp_tid, opp_tid, since)).fetchall()]
    finally:
        con.close()


def opponent_rows(srv, opp_tid, today=None):
    now = datetime.now(timezone.utc)
    today = today or now.date()
    since = (today - timedelta(days=DEF_DAYS)).isoformat()
    rows = cache.fetch(("r1220-lol-opp", opp_tid, today), lambda: (OPP_LOADER or _load_opp)(srv, opp_tid, since), OPP_TTL)
    by = {}
    for r in rows:
        start = _stamp(r.get("start_utc"))
        if not start or start >= now or start.date() > today:
            continue
        k = (r["sid"], r["pid"])
        e = by.setdefault(k, {"id": r["sid"], "date": str(r["start_utc"])[:10], "player_id": r["pid"], "player": r.get("name_shown"),
                              "team": r.get("team1_name" if r.get("team1") == r.get("tid") else "team2_name"),
                              "team_id": r.get("tid"), "role": r.get("role"), "bo": r.get("best_of"), "games": [],
                              "won": (r["score1"] if r.get("team1") == r.get("tid") else r["score2"]),
                              "lost": (r["score2"] if r.get("team1") == r.get("tid") else r["score1"])})
        e["games"].append({"n": r["game_n"], "kills": r.get("kills"), "deaths": r.get("deaths"), "assists": r.get("assists"), "cs": r.get("cs")})
    return list(by.values())


def similar(x, opp_entries, lg, win_ps, tonight=None, role_=None):
    scope = SCOPES.get(x.get("scope"), "12")
    stat = x.get("stat")
    fc = {}
    for f in (lg or {}).get("forecasts") or ():
        if len(f) == 9:
            fc[tuple(f[:5])] = f[5:]
    by_series = {}
    for e in opp_entries:
        e = dict(e, games=sorted(e["games"], key=lambda g: g["n"]))
        by_series.setdefault(e["id"], []).append(e)
    rows, miss = [], []
    for sid, es in by_series.items():
        vals = {e["player_id"]: _series_value(e, stat, scope, x.get("bo")) for e in es}
        full_team = (len(vals) == len(es) == 5 and len({e.get("team_id") for e in es}) == 1 and es[0].get("team_id")
                     and all(v is not None for v in vals.values())
                     and len({tuple(g["n"] for g in e["games"] if g["n"] in SCOPE_GAMES[scope]) for e in es}) == 1)
        for e in es:
            v = vals.get(e["player_id"])
            spot = 1 + sum(other > v for other in vals.values()) if full_team else None
            verified = fc.get((sid, e["player_id"], stat, scope, e.get("team_id"))) if v is not None else None
            ln, lm, book, at = verified or (None, None, None, None)
            if lm is not None and v is not None:
                miss.append(v - lm)
            line = rc.num(ln)
            rows.append({"id": sid, "date": e["date"], "player": e["player"], "team": e.get("team"), "role": e.get("role"), "value": v, "spot": spot,
                         "win_p": ((win_ps or {}).get(sid) or {}).get(e.get("team_id")),
                         "result": None if e["won"] is None or e["lost"] is None or e["won"] == e["lost"] else ("W" if e["won"] > e["lost"] else "L"),
                         "line": line, "vs_line": None if line is None or v is None else ("over" if v > line else "under" if v < line else "push"),
                         "projection": rc.rnd(lm), "book": book, "at": at})
    rows.sort(key=lambda r: (r["date"] or "", r["id"]), reverse=True)
    lined = [r for r in rows if r["vs_line"] in ("over", "under")]
    return {"sport": "lol", "market": market_of(x), "opponent": (x.get("member") or {}).get("opponent"), "window_days": DEF_DAYS,
            "role": role_, "tonight_p": rc.rnd(tonight, 3), "rows": rows[:300],
            "vs_line": {"n": len(lined), "over": sum(1 for r in lined if r["vs_line"] == "over"),
                        "under": sum(1 for r in lined if r["vs_line"] == "under")},
            "model_vs_team": {"n": len(miss), "avg_miss": rc.rnd(rc.mean(miss), 2),
                              "direction": None if not miss else ("undershot" if rc.mean(miss) > 0 else "overshot" if rc.mean(miss) < 0 else "even"),
                              "basis": "actual - Grader projection, every saved standard-line forecast against this team (120 days)"},
            "coverage": {"series": len(by_series), "with_line": sum(1 for r in rows if r["line"] is not None),
                         "with_price": sum(1 for r in rows if r["win_p"] is not None)}}


# ============================================================================================================ odds / matchup

def tonight_of(x):
    """(market chance, Grader Elo chance) of the player's team tonight, from the row's own saved forecast inputs."""
    tw = (x.get("member") or {}).get("team_win") or {}
    mk = tw.get("market") or {}
    logged, start = _stamp(x.get("at")), _stamp(x.get("start"))
    p = rc.num(mk.get("p")) if mk.get("found") is True and logged and start and logged < start else None
    observed = _stamp(mk.get("retrieved_at"))
    if p is not None and (not 0 < p < 1 or logged > datetime.now(timezone.utc)
                          or (mk.get("retrieved_at") is not None and (not observed or observed > logged))):
        p = None
    return p, rc.num(tw.get("elo"))


def by_odds(base, x, tonight, win_ps):
    rows = series_rows(base, SCOPES.get(x.get("scope"), "12"), win_ps, x.get("bo"))
    out = rc.by_odds(rows, market_of(x), tonight)
    out.update(sport="lol", source=WIN_P_SOURCE)
    return out


def matchup(x, base, tonight, elo, win_ps):
    rows = series_rows(base, SCOPES.get(x.get("scope"), "12"), win_ps, x.get("bo"))
    rows = [r for r in rows if x.get("team") and rc.norm(r.get("team")) == rc.norm(x["team"])]
    bo = x.get("bo") or (x.get("member") or {}).get("best_of")
    try:
        bo = int(bo)
    except (TypeError, ValueError):
        bo = None
    p = tonight if tonight is not None else None
    return {"sport": "lol", "team": x.get("team"), "opp": (x.get("member") or {}).get("opponent"), "bo": bo,
            "moneyline": None if p is None else {"p_team": p, "source": "polymarket (saved with the forecast)"},
            "model_win": None if elo is None else {"p_team": elo, "source": "Grader Elo (saved with the forecast)"},
            "exact_score": {"available": False, "reason": "No book exact-score prices are stored."},
            "derived_scores": rc.series_scores(p, bo) if p is not None and bo in (1, 3, 5) else None,
            "record_at_odds": rc.odds_record(rows, p)}


def tonight_teams(srv, x, base):
    """(team id, opponent id) of tonight's series from c_series (primary key read, cached), or (None, None)."""
    sid = x.get("sid")
    if not sid:
        return None, None

    def read():
        if FORM_LOADER is not None:
            return {"team1": None, "team2": None}
        con = _open(srv)
        try:
            r = con.execute("SELECT team1, team2, team1_name, team2_name FROM c_series WHERE sid = ?", (sid,)).fetchone()
            if not r:
                return {"team1": None, "team2": None}
            return {"team1": _canonical(con, r[0]), "team2": _canonical(con, r[1]), "team1_name": r[2], "team2_name": r[3]}
        finally:
            con.close()
    s = cache.fetch(("r1220-lol-sid", sid), read, FORM_TTL)
    t1, t2 = s.get("team1"), s.get("team2")
    team, opponent = rc.norm(x.get("team")), rc.norm((x.get("member") or {}).get("opponent"))
    sides = rc.norm(s.get("team1_name")), rc.norm(s.get("team2_name"))
    if not t1 or not t2 or t1 == t2 or not team or not opponent or team == opponent:
        return None, None
    if sides == (team, opponent):
        return t1, t2
    if sides == (opponent, team):
        return t2, t1
    return None, None
