"""mw-1 (mlb-wnba-1220): MLB and WNBA player-prop projection + the shown-chance switch. Makes no network request.

Owner ask (2026-12-20, PLAN A5): MLB (hits, total bases, strikeouts, ...) and WNBA pipelines ready before their seasons, tabs
hidden until lines post, models trained on last season, walk-forward tested, letters only for passing markets.

What already exists and is NOT redone here (sports/new_sports, Codex 2026-12-10..17): collection (MLB StatsAPI, ESPN WNBA),
schedules + rosters (probable pitchers), PrizePicks capture for both sports and Underdog for WNBA, the ns-base-3 baseline
forecast + shadow receipts, the member snapshot / routes, settlement, and the per-sport member switches
SCOUT_NEWSPORT_MEMBER_MLB / _WNBA (default OFF; the web tab shows only while the switch is on AND the snapshot has rows -
workspace_newsports.visible, so the tab stays hidden until lines post).

What this module adds (switches SPORTS_MLB / SPORTS_WNBA, default ON, "0" = rollback to the ns-base-3 / ns-gp-1 rows as today;
they never turn a sport on - member publishing stays SCOUT_NEWSPORT_MEMBER_<SPORT>):
  1. in_season(): spring training, WBC, WNBA preseason and All-Star games never feed mw-1 (the collector stores them).
  2. project(): starts-only, recency-weighted per-exposure rate shrunk to the role prior, opponent factor (MLB hitters: the
     opposing probable starter's hits / ER allowed per batter faced; MLB pitchers: the opposing lineup's K / hits / walks /
     runs per PA; WNBA: the opponent's allowed per minute), MLB park factor, count distribution from the frozen ns-base-3
     helpers (forecast.per_unit_pmf: binomial / negative binomial over the player's recent exposures).
  3. SHOWN: the markets where mw-1's chance beat ns-base-3's on the 2026 walk-forward test (protocol
     cs2_scout_ops/logs/upgrade_1220/mlb_wnba/PROTOCOL.md sha 46c4932c). On those rows the member sees mw-1's chance through the
     shared policy, which without a letter authority reads "Model estimate" (gradecore.new_sports_policy.grade) - never a
     letter, stake or slip leg. Letters stay the runbook's ns-gp-1 gate on real lines; none can pass before MLB / WNBA lines
     are captured, and mw-1 rows need their own letter authority first (PLAN.md A5 follow-up: score mw1-shown.db).
  4. Hitter markets were tested on rows where the hitter STARTED (PROTOCOL 'Rows scored'); a pre-lineup line also settles on a
     pinch appearance. The REPORT.md sensitivity (review finding 7) keeps the hitter markets only for regular starters
     (regular_starter); other hitters keep ns-base-3. Pitcher-hand split (hand_split): research beside the chance, weight 0.
"""
from __future__ import annotations

import math
import os
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from . import forecast as base

VERSION = "mw-1"
SPORTS = ("mlb", "wnba")
FLAG = {"mlb": "SPORTS_MLB", "wnba": "SPORTS_WNBA"}

# Season starts. A game before its season's opening never feeds mw-1 (spring training / preseason). Years missing here use
# the env override SPORTS_<SPORT>_OPENING (YYYY-MM-DD) or the default month-day below. 2027 dates are the usual windows:
# set the env when the league publishes its schedule if they differ.
OPENING = {"mlb": {2026: "2026-03-25", 2027: "2027-03-25"}, "wnba": {2026: "2026-05-08", 2027: "2027-05-07"}}
DEFAULT_OPENING = {"mlb": "03-25", "wnba": "05-07"}
# 2026 spring training / WBC gamePks (regular 822xxx-825xxx, postseason 849xxx). Per year: another year's ranges are unknown
# until its schedule exists, so other years rely on the opening date alone.
MLB_SPRING_PK = {2026: (830000, 840000)}

MARKETS = {
    "mlb": {"hits": ("hits",), "total_bases": ("total_bases",), "hits_runs_rbi": ("hits", "runs", "rbi"),
            "runs": ("runs",), "rbi": ("rbi",), "home_runs": ("home_runs",),
            "pitcher_strikeouts": ("pitcher_strikeouts",), "hits_allowed": ("hits_allowed",),
            "earned_runs": ("earned_runs",), "walks_allowed": ("walks_allowed",), "pitcher_outs": ("pitcher_outs",)},
    "wnba": {"points": ("pts",), "rebounds": ("reb",), "assists": ("ast",), "threes": ("fg3m",),
             "pra": ("pts", "reb", "ast"), "pr": ("pts", "reb"), "pa": ("pts", "ast"), "ra": ("reb", "ast")},
}
PITCHER = {"pitcher_strikeouts", "hits_allowed", "earned_runs", "walks_allowed", "pitcher_outs"}
BINOMIAL = {"hits", "home_runs", "pitcher_strikeouts", "hits_allowed", "walks_allowed"}
# MLB opponent table: which allowed rate moves which market
SP_ALLOWED = {"hits": "hits_allowed", "total_bases": "hits_allowed", "hits_runs_rbi": "hits_allowed",
              "home_runs": "hits_allowed", "runs": "earned_runs", "rbi": "earned_runs"}
LINEUP = {"pitcher_strikeouts": "batter_strikeouts", "hits_allowed": "hits", "walks_allowed": "batter_walks",
          "earned_runs": "runs"}

MIN_GAMES = 5
GAP_S = 12 * 3600                          # an input game must have started 12 h before the forecast (= ns-base-3 replay)
POP_DAYS = 400
HIST_MAX = 120
EXPOSURES = {"hitter": 15, "pitcher": 10, "wnba": 10}
K_SP, K_TEAM, K_PARK, K_OPP_MIN = 300.0, 1500.0, 3000.0, 2000.0
# Hyper-parameters: chosen on the fit window only (PROTOCOL.md). Filled from the study's fit-window choice.
PARAMS = {   # the fit-window choice (cs2_scout_ops/logs/upgrade_1220/mlb_wnba/work/fit_<sport>.json)
    "hitter": {"H": float("inf"), "k": 600.0, "a": 1.0, "park": 1.0},
    "pitcher": {"H": 8.0, "k": 100.0, "a": 1.0, "park": 1.0},
    "wnba": {"H": float("inf"), "k": 60.0, "a": 1.0, "park": 0.0},
}

# Decided by the walk-forward test (REPORT.md beside PROTOCOL.md). Letters: none here - they stay the runbook's ns-gp-1 gate
# (a genuine real-line evaluation artifact for the exact cohort), and no MLB / WNBA line has ever been captured.
SHOWN = {                                                  # markets whose shown chance is mw-1 (else ns-base-3 stays)
    # REPORT.md: game-grouped RPS CI below 0 vs ns-base-3, proxy log loss and ECE no worse, each side >= 50% (n >= 200)
    "mlb": frozenset({"hits", "hits_runs_rbi", "runs", "rbi", "home_runs", "pitcher_strikeouts", "hits_allowed"}),
    "wnba": frozenset({"assists", "pa", "pr", "pra"}),
}


def on(sport, env=None):
    env = os.environ if env is None else env
    return sport in FLAG and (env.get(FLAG[sport]) or "1").strip() != "0"


def _t(v):
    d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _start(row):
    """The row's start as an aware datetime (a caller may pre-parse it into '_st')."""
    st = row.get("_st")
    return st if isinstance(st, datetime) else _t(row["start"])


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def opening(sport, year, env=None):
    env = os.environ if env is None else env
    o = (env.get("SPORTS_" + sport.upper() + "_OPENING") or "").strip()
    if o[:4] == str(year):
        return o[:10]
    return OPENING[sport].get(year) or f"{year}-{DEFAULT_OPENING[sport]}"


def in_season(sport, row, env=None):
    """False for spring training / WBC (MLB) and preseason (WNBA) games. All-Star squads are dropped by team_games()."""
    try:
        st = _start(row)
    except (KeyError, TypeError, ValueError):
        return False
    if st.date().isoformat() < opening(sport, st.year, env):
        return False
    if sport == "mlb":
        try:
            pk = int(str(row.get("event_id", "")).rsplit(":", 1)[-1])
        except ValueError:
            return False
        lo, hi = MLB_SPRING_PK.get(st.year, (0, 0))
        if lo <= pk < hi:
            return False
    return True


def role(sport, stat):
    return "wnba" if sport == "wnba" else ("pitcher" if stat in PITCHER else "hitter")


def exposure_of(sport, stat, row):
    """The exposure of a usable game of this role, else None (missing is never zero; non-starts are not this role)."""
    s, c = row.get("stats") or {}, row.get("context") or {}
    if c.get("did_not_play") or c.get("participation") == "did_not_play" or c.get("completed") is False:
        return None
    r = role(sport, stat)
    if r == "wnba":
        e = s.get("min")
        return float(e) if _num(e) and e > 0 else None
    if r == "pitcher":
        e = s.get("batters_faced")
        return float(e) if c.get("pitcher_started") is True and _num(e) and e > 0 else None
    slot = str(c.get("batting_order") or "")
    e = s.get("plate_appearances")
    return float(e) if len(slot) == 3 and slot.endswith("00") and slot[0] in "123456789" and _num(e) and e > 0 else None


def target_of(sport, stat, row):
    vals = [(row.get("stats") or {}).get(p) for p in MARKETS[sport][stat]]
    return float(sum(vals)) if all(_num(v) for v in vals) else None


def usable(sport, stat, row):
    e = exposure_of(sport, stat, row)
    y = target_of(sport, stat, row) if e is not None else None
    return None if y is None else (y, e)


# ---------------------------------------------------------------- tables (population as of a time)

def latest(rows):
    """Latest copy per (event, player, scope) by observed time (the store keeps every revision)."""
    out = {}
    for r in rows:
        k = (r.get("event_id"), r.get("player_id"), r.get("scope", "full_game"))
        if k not in out or str(r.get("observed_at") or "") >= str(out[k].get("observed_at") or ""):
            out[k] = r
    return list(out.values())


def team_games(rows):
    g = defaultdict(set)
    for r in rows:
        g[str(r.get("team"))].add(r.get("event_id"))
    return {t: len(v) for t, v in g.items()}


def tables(sport, rows, at, env=None, min_team_games=3, deadline=None, clock=None):
    """Every population table mw-1 reads, from in-season full-game rows that started GAP_S before `at` (and within POP_DAYS).
    rows: history payload dicts, or a callable returning a FRESH iterable of them (read twice: team counts, then one
    streaming pass of sums - no row is kept, so a season of MLB rows never sits in memory). -> dict (JSON-safe)."""
    src = rows if callable(rows) else (lambda: rows)
    cut = _t(at) - timedelta(seconds=GAP_S)
    low = cut - timedelta(days=POP_DAYS)
    if deadline is not None:
        import time
        clock = clock or time.monotonic

    def eligible():
        for i, r in enumerate(src()):
            if deadline is not None and i % 2000 == 0 and clock() > deadline:
                raise TimeoutError("mw-1 table refit ran out of build time")
            if r.get("scope", "full_game") == "full_game" and in_season(sport, r, env) and low <= _start(r) <= cut:
                yield r

    events, home_of = defaultdict(set), {}
    for r in eligible():
        events[str(r.get("team"))].add(r.get("event_id"))
        if (r.get("context") or {}).get("home") is True:
            home_of[r["event_id"]] = str(r.get("team"))
    tg = {k: len(v) for k, v in events.items()}
    del events
    stats = list(MARKETS[sport])
    grp_sums = {s: defaultdict(lambda: [0, 0.0, 0.0]) for s in stats}           # group -> [n, sum y, sum e]
    moments = {s: defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0.0, 0.0]) for s in stats}   # player -> n, y, e, yy, ye, ee
    sp, team, park = defaultdict(lambda: defaultdict(float)), defaultdict(lambda: defaultdict(float)), defaultdict(
        lambda: defaultdict(float))
    allowed, lg = defaultdict(lambda: defaultdict(float)), defaultdict(float)
    sp_of = {}                                          # "<event>|<team>" -> that team's starting pitcher (hand split, weight 0)
    n_rows = 0
    for r in eligible():
        if tg.get(str(r.get("team")), 0) < min_team_games or tg.get(str(r.get("opponent")), 0) < min_team_games:
            continue
        n_rows += 1
        for stat in stats:
            u = usable(sport, stat, r)
            if u is None:
                continue
            y, e = u
            grp = (r.get("context") or {}).get("position") if sport == "wnba" else role(sport, stat)
            for g in (str(grp), "*"):
                a = grp_sums[stat][g]
                a[0] += 1
                a[1] += y
                a[2] += e
            m = moments[stat][r["player_id"]]
            m[0] += 1
            m[1] += y
            m[2] += e
            m[3] += y * y
            m[4] += y * e
            m[5] += e * e
        s, c = r.get("stats") or {}, r.get("context") or {}
        if sport == "mlb":
            if c.get("pitcher_started") is True:
                sp_of[f"{r.get('event_id')}|{r.get('team')}"] = r["player_id"]
            if c.get("pitcher_started") is True and _num(s.get("batters_faced")) and s["batters_faced"] > 0:
                d = sp[r["player_id"]]
                d["bf"] += s["batters_faced"]
                for f in ("hits_allowed", "earned_runs"):
                    if _num(s.get(f)):
                        d[f] += s[f]
                        lg["sp_" + f] += s[f]
                lg["sp_bf"] += s["batters_faced"]
            pa = s.get("plate_appearances")
            if _num(pa) and pa > 0:
                d = team[str(r.get("team"))]
                d["pa"] += pa
                lg["pa"] += pa
                hp = park[home_of.get(r["event_id"], "?")]
                hp["pa"] += pa
                for f in ("batter_strikeouts", "hits", "batter_walks", "runs", "total_bases", "rbi", "home_runs"):
                    if _num(s.get(f)):
                        d[f] += s[f]
                        lg[f] += s[f]
                        hp[f] += s[f]
        else:
            mins = s.get("min")
            if _num(mins) and mins > 0:
                d = allowed[str(r.get("opponent"))]
                d["min"] += mins
                lg["min"] += mins
                for f in ("pts", "reb", "ast", "fg3m"):
                    if _num(s.get(f)):
                        d[f] += s[f]
                        lg[f] += s[f]
    out = {"version": VERSION, "sport": sport, "at": _t(at).isoformat(), "rows": n_rows, "prior": {}, "disp": {}}
    for stat in stats:
        for g, (n, sy, se) in grp_sums[stat].items():
            if n >= 50 and se > 0:
                out["prior"][f"{stat}|{g}"] = sy / se
        num = den = 0.0
        for n, sy, se, syy, sye, see in moments[stat].values():
            if n < MIN_GAMES or se <= 0:
                continue
            rp = sy / se
            if rp <= 0:
                continue
            # sum over the player's games of (y - e rp)^2, and of e rp (= the old per-game loop, expanded)
            num += max(0.0, syy - 2 * rp * sye + rp * rp * see)
            den += rp * se
        out["disp"][stat] = max(1.0, num / den) if den > 0 else 1.0
    if sport == "mlb":
        out["sp"] = {k: dict(v) for k, v in sp.items()}
        out["team"] = {k: dict(v) for k, v in team.items()}
        out["park"] = {k: dict(v) for k, v in park.items() if k != "?"}
        out["sp_of"] = sp_of
    else:
        out["allowed"] = {k: dict(v) for k, v in allowed.items()}
    out["lg"] = dict(lg)
    return out


def _ratio(num, den, lg_rate, k):
    if not lg_rate or lg_rate <= 0:
        return 1.0
    return ((num + k * lg_rate) / (den + k)) / lg_rate


def opponent_factor(sport, stat, tab, *, opp_team=None, opp_sp=None):
    """Multiplicative opponent factor (shrunk; 1.0 when unknown)."""
    lg = tab.get("lg") or {}
    if sport == "wnba":
        d = (tab.get("allowed") or {}).get(str(opp_team))
        if not d or not lg.get("min"):
            return 1.0
        comps = MARKETS["wnba"][stat]
        lr = sum(lg.get(c, 0.0) for c in comps) / lg["min"]
        return _ratio(sum(d.get(c, 0.0) for c in comps), d.get("min", 0.0), lr, K_OPP_MIN)
    if stat in PITCHER:
        f = LINEUP.get(stat)
        d = (tab.get("team") or {}).get(str(opp_team))
        if not f or not d or not lg.get("pa"):
            return 1.0
        return _ratio(d.get(f, 0.0), d.get("pa", 0.0), lg.get(f, 0.0) / lg["pa"], K_TEAM)
    f = SP_ALLOWED.get(stat)
    d = (tab.get("sp") or {}).get(str(opp_sp)) if opp_sp else None
    if not f or not d or not lg.get("sp_bf"):
        return 1.0
    return _ratio(d.get(f, 0.0), d.get("bf", 0.0), lg.get("sp_" + f, 0.0) / lg["sp_bf"], K_SP)


PARK_FIELD = {"hits": ("hits",), "total_bases": ("total_bases",), "hits_runs_rbi": ("hits", "runs", "rbi"),
              "runs": ("runs",), "rbi": ("rbi",), "home_runs": ("home_runs",), "pitcher_strikeouts": ("batter_strikeouts",),
              "hits_allowed": ("hits",), "earned_runs": ("runs",), "walks_allowed": ("batter_walks",)}


def park_factor(stat, tab, home_team):
    lg, d = tab.get("lg") or {}, (tab.get("park") or {}).get(str(home_team))
    fs = PARK_FIELD.get(stat)
    if not fs or not d or not lg.get("pa"):
        return 1.0
    return _ratio(sum(d.get(f, 0.0) for f in fs), d.get("pa", 0.0), sum(lg.get(f, 0.0) for f in fs) / lg["pa"], K_PARK)


# ---------------------------------------------------------------- the projection

def project(sport, stat, history, tab, *, at, opp_team=None, opp_sp=None, home_team=None, params=None, env=None):
    """history: this player's rows (any order, any revision). -> {"mean", "pmf", "games", "rate", "factor"} or None
    (thin history / unsupported). Only in-season usable games that started GAP_S before `at` count."""
    if sport not in MARKETS or stat not in MARKETS[sport]:
        return None
    r = role(sport, stat)
    p = dict(PARAMS[r], **(params or {}))
    cut = _t(at) - timedelta(seconds=GAP_S)
    low = cut - timedelta(days=POP_DAYS)
    clubs = tab.get("allowed") if sport == "wnba" and tab.get("allowed") else None   # review 8: All-Star squads fail the team cut
    games = sorted((g for g in latest(history) if g.get("scope", "full_game") == "full_game" and in_season(sport, g, env)
                    and low <= _start(g) <= cut and (clubs is None or (str(g.get("team")) in clubs
                                                                        and str(g.get("opponent")) in clubs))),
                   key=_start, reverse=True)
    # A recent absence or a partial box may carry a different position.
    # Only the games contributing to this market can choose its role prior.
    used = [(g, u) for g in games if (u := usable(sport, stat, g)) is not None][:HIST_MAX]
    us = [u for _, u in used]
    if len(us) < MIN_GAMES:
        return None
    pos = (used[0][0].get("context") or {}).get("position") if sport == "wnba" else r
    prior = (tab.get("prior") or {}).get(f"{stat}|{pos}") or (tab.get("prior") or {}).get(f"{stat}|*")
    if prior is None:
        return None
    H = p["H"]
    num = den = 0.0
    for i, (y, e) in enumerate(us):
        w = 1.0 if not math.isfinite(H) else 0.5 ** (i / H)
        num += w * y
        den += w * e
    rate = (num + p["k"] * prior) / (den + p["k"])
    f_opp = opponent_factor(sport, stat, tab, opp_team=opp_team, opp_sp=opp_sp) ** p["a"]
    f_park = park_factor(stat, tab, home_team) ** p["park"] if sport == "mlb" and home_team is not None else 1.0
    rate *= f_opp * f_park
    kind = "binomial" if stat in BINOMIAL else "count"
    if kind == "binomial":
        rate = min(rate, 0.95)
    ex = [e for _, e in us[:EXPOSURES[r]]]
    disp = (tab.get("disp") or {}).get(stat, 1.0)
    pmf = base.trim(base.per_unit_pmf(kind, rate, ex, disp))
    return {"mean": rate * sum(ex) / len(ex), "pmf": pmf, "games": len(us), "rate": rate, "factor": f_opp * f_park,
            "f_opp": f_opp, "f_park": f_park}


REGULAR_DAYS, REGULAR_STARTS = 14, 10


def regular_starter(sport, history, at, env=None):
    """Review 7 (REPORT.md sensitivity, defined before it was computed): an MLB hitter is a regular starter with
    >= REGULAR_STARTS starts in the REGULAR_DAYS before the forecast (games that began GAP_S before it). The hitter markets
    were tested on starts; on regular starters they still beat ns-base-3 with every settled appearance counted (a pinch /
    bench appearance settles the line too), on all hitters with >= 5 starts hits and hits+runs+RBIs did not. A non-regular
    hitter keeps the ns-base-3 row. Pitcher and WNBA markets: always True."""
    if sport != "mlb":
        return True
    hi = _t(at) - timedelta(seconds=GAP_S)
    lo = _t(at) - timedelta(days=REGULAR_DAYS)
    n = 0
    for g in latest(history):
        if g.get("scope", "full_game") == "full_game" and in_season(sport, g, env) and lo <= _start(g) <= hi \
                and exposure_of(sport, "hits", g) is not None:
            n += 1
    return n >= REGULAR_STARTS


def throws_of(sport_dir):
    """pitcher id -> throwing hand (L / R) from the official active rosters the collector keeps (<sport>/rosters/*.json,
    MLB StatsAPI roster read with hydrate=person). Absent hands stay absent."""
    import json
    from pathlib import Path
    out = {}
    for p in sorted((Path(sport_dir) / "rosters").glob("*.json"))[:200]:
        try:
            for pl in json.loads(p.read_text(encoding="utf-8")).get("players") or []:
                h = (pl.get("context") or {}).get("throws")
                if pl.get("role") in ("P", "TWP") and h in ("L", "R") and isinstance(pl.get("id"), str):
                    out[pl["id"]] = h
        except (OSError, ValueError, AttributeError):
            continue
    return out


def hand_split(sport, stat, history, tab, *, at, env=None):
    """Research only (weight 0 - it never moves the chance; no walk-forward test has scored it): an MLB hitter's per-game
    average of `stat` in starts against right- and left-handed starting pitchers, over the same in-season window the
    projection reads. Games whose opposing starter's hand is unknown are left out (never guessed). -> {"R": {"games", "avg"},
    "L": {...}} with the known hands only, or None."""
    if sport != "mlb" or stat not in MARKETS["mlb"] or role(sport, stat) != "hitter":
        return None
    sp_of, throws = tab.get("sp_of") or {}, tab.get("throws") or {}
    if not sp_of or not throws:
        return None
    cut = _t(at) - timedelta(seconds=GAP_S)
    low = cut - timedelta(days=POP_DAYS)
    agg = {"R": [0, 0.0], "L": [0, 0.0]}
    for g in latest(history):
        if g.get("scope", "full_game") != "full_game" or not in_season(sport, g, env) or not low <= _start(g) <= cut:
            continue
        u = usable(sport, stat, g)
        h = throws.get(sp_of.get(f"{g.get('event_id')}|{g.get('opponent')}")) if u is not None else None
        if h in agg:
            agg[h][0] += 1
            agg[h][1] += u[0]
    out = {h: {"games": n, "avg": round(sy / n, 3)} for h, (n, sy) in agg.items() if n > 0}
    return out or None


def chances(pmf, line):
    return base.at_line(pmf, float(line))


# ---------------------------------------------------------------- serving: the member snapshot builder calls attach()

TABLES_FILE = "mw1-tables.json"
PROJ_FILE = "mw1-proj.json"        # the member job is a fresh process every 60 s: the reuse cache lives beside the tables
PROJ_VERSION = VERSION + "/p4"     # role prior from appearances, population filtered by import time
PROJ_KEYS = ("mean", "pmf", "games", "f_opp", "f_park", "split", "regular")
PROJ_TTL_S = 1800                  # a player's projection for one game is reused for 30 min across builds
PROJ_MAX = 20000
SHOWN_DB = "mw1-shown.db"          # append-only: the first mw-1 chance shown per (forecast, offer revision, line)
SHOWN_MAX_BYTES = 64 * 1024 * 1024


def _load_proj(sport_dir, now):
    import json
    from pathlib import Path
    try:
        doc = json.loads((Path(sport_dir) / PROJ_FILE).read_text(encoding="utf-8"))
        if doc.get("version") != PROJ_VERSION:
            return {}
        t = now.timestamp()
        return {k: (v[0], v[1]) for k, v in doc.get("entries", {}).items() if 0 <= t - v[0] <= PROJ_TTL_S}
    except (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError):
        return {}


def _tmp(p):
    """A per-process temp name beside `p` (the manual CLI refit may run while the member job writes)."""
    return p.with_name(f"{p.name}.{os.getpid()}.tmp")


def _save_proj(sport_dir, proj, now):
    import json
    from pathlib import Path
    t = now.timestamp()
    keep = sorted(((k, v) for k, v in proj.items() if 0 <= t - v[0] <= PROJ_TTL_S), key=lambda kv: kv[1][0])[-PROJ_MAX:]
    p = Path(sport_dir) / PROJ_FILE
    tmp = _tmp(p)
    tmp.write_text(json.dumps({"version": PROJ_VERSION, "entries": {k: [v[0], v[1]] for k, v in keep}},
                              separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, p)


def record_shown(sport_dir, items, db=SHOWN_DB, model=VERSION):
    """Append-only record of the mw-1 chance a member saw: one row per (forecast receipt id, offer revision, line), first
    sighting kept (INSERT OR IGNORE). Joined later to the settlement receipts by forecast id, it is what the frozen real-line
    rule (PROTOCOL.md) scores for the SHOWN markets. Stops adding at SHOWN_MAX_BYTES (counted, never prunes)."""
    import sqlite3
    from contextlib import closing
    from pathlib import Path
    path = Path(sport_dir) / db
    if path.exists() and path.stat().st_size >= SHOWN_MAX_BYTES:
        return -1
    with closing(sqlite3.connect(path, timeout=2)) as con, con:
        con.execute("CREATE TABLE IF NOT EXISTS shown (forecast_id TEXT NOT NULL, revision TEXT NOT NULL, offer_id TEXT NOT NULL, "
                    "platform TEXT, stat TEXT NOT NULL, line REAL NOT NULL, p_over REAL, p_under REAL, p_push REAL, "
                    "projection REAL, base_p_over REAL, base_p_under REAL, first_seen TEXT NOT NULL, model TEXT NOT NULL, "
                    "PRIMARY KEY (forecast_id, revision, line))")
        before = con.total_changes
        con.executemany("INSERT OR IGNORE INTO shown VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        [(*x, model) for x in items])
        return con.total_changes - before
TABLES_MAX_AGE_S = 6 * 3600
TABLES_STALE_MAX_S = 24 * 3600
REFIT_BUDGET_S = 120.0             # default budget of refit() by hand (the member job passes its own deadline: job_deadline)
REFIT_COOLDOWN_S = 900             # after an unfinished refit (timeout OR killed), wait 15 min x 2^(attempts-1), <= 6 h
REFIT_COOLDOWN_MAX_S = 6 * 3600
REFIT_EST_S = 30.0                 # a refit's expected length before one has been measured (this PC: 17 s forced-archive MLB)
REFIT_EST_X = 1.25                 # start only when 1.25 x the last measured refit fits before the deadline
JOB_KILL_S = 90                    # scheduler new-sports-member timeout_s (sports/scheduler.py); the kill is a failed run
JOB_KILL_MARGIN_S = 20             # interpreter start before main() + exit + an over-long archive open
MAX_SECONDS = 8.0
STORE_FIELDS = ("pts", "reb", "ast", "fg3m", "min", "plate_appearances", "batters_faced", "hits", "total_bases", "runs",
                "rbi", "home_runs", "batter_strikeouts", "batter_walks", "pitcher_strikeouts", "hits_allowed",
                "earned_runs", "walks_allowed", "pitcher_outs")


_ROWS_SQL = ("SELECT event, player, start, observed, payload FROM (SELECT event, player, start, observed, payload, "
             "ROW_NUMBER() OVER (PARTITION BY event, player ORDER BY observed DESC, rowid DESC) AS rn FROM observations "
             "WHERE sport=? AND scope='full_game' AND start>=? AND observed<=?{}) WHERE rn=1")


def _rows_on(con, sport, since, until):
    """-> a callable returning a fresh generator over the latest copy (as of `until`) per (event, player) of the sport's
    full-game rows that started at or after `since`, compact (only the fields mw-1 reads), on an open connection."""
    import json

    from . import physical_history
    where, params = physical_history.imported_by(con, until)

    def gen():
        for ev, pl, st, obs, payload in con.execute(_ROWS_SQL.format(where), (sport, since, until or "9999", *params)):
            try:
                r = json.loads(payload)
            except ValueError:
                continue
            s, c = r.get("stats") or {}, r.get("context") or {}
            if c.get("did_not_play") or c.get("participation") == "did_not_play" or c.get("completed") is False:
                continue
            yield {"event_id": ev, "player_id": pl, "start": st, "scope": "full_game",
                   "team": r.get("team"), "opponent": r.get("opponent"),
                   "stats": {k: s[k] for k in STORE_FIELDS if k in s},
                   "context": {k: c[k] for k in ("position", "batting_order", "pitcher_started", "home") if k in c}}
    return gen


@contextmanager
def rows_view(path, sport, since, until=None):
    """ONE source_archive.view (live + sealed archive segments, as forecast.population_rows reads them) for a whole refit:
    the segment check + union copy is paid once, and both tables() passes read the same snapshot. Yields (rows, con)."""
    from . import source_archive
    with source_archive.view(path, "history", "sport=? AND start>=?", (sport, since), start_from=since) as con:
        yield _rows_on(con, sport, since, until), con


def store_rows(path, sport, since, until=None):
    """-> a callable returning a fresh generator over the rows of rows_view, opening its own view per call (read-only; the
    store ranks revisions, so superseded copies are never parsed). refit uses rows_view (one open)."""
    def gen():
        with rows_view(path, sport, since, until) as (rows, _con):
            yield from rows()
    return gen


def tables_cached(sport_dir, sport, now, counts, env=None, refit=True, deadline=None, clock=None):
    """mw-1's population tables, refitted at most every TABLES_MAX_AGE_S from the history store and kept beside it. A refit
    reads the season twice (~20 s for a full MLB season, a few MB of Python memory); refit=False (too little build time
    left) keeps a file up to TABLES_STALE_MAX_S old, else None (the build keeps its ns-base-3 rows)."""
    import json
    from pathlib import Path
    p = Path(sport_dir) / TABLES_FILE
    stale = None
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        age = (now - _t(doc["built_at"])).total_seconds()
        if (doc.get("version") == VERSION and doc.get("sport") == sport and doc.get("cutoff") == 1
                and 0 <= age <= TABLES_STALE_MAX_S):
            if age <= TABLES_MAX_AGE_S or not refit:
                return doc
            stale = doc
    except (OSError, ValueError, KeyError, TypeError):
        pass
    hist = Path(sport_dir) / "history.db"
    if not hist.is_file() or not refit:
        if not refit:
            counts["mw1_refit_deferred"] = 1
        return stale
    import time
    clock = clock or time.monotonic
    t_start = clock()
    if deadline is not None and t_start > deadline:     # review 1: never open the archive union after the deadline
        counts["mw1_refit_timeout"] = 1
        return stale
    since = (now - timedelta(days=POP_DAYS + 1)).isoformat()
    try:
        with rows_view(hist, sport, since, now.isoformat()) as (rows, con):
            counts["mw1_open_s"] = round(clock() - t_start, 2)
            if deadline is not None:
                # review 1: the window query itself stops at the deadline (sqlite3 aborts with 'interrupted')
                con.set_progress_handler(lambda: 1 if clock() > deadline else 0, 20000)
            try:
                doc = tables(sport, rows, now.isoformat(), env, deadline=deadline, clock=clock)
            except sqlite3.OperationalError:
                if deadline is not None and clock() > deadline:
                    raise TimeoutError("mw-1 table refit ran out of build time") from None
                raise
            finally:
                if deadline is not None:
                    con.set_progress_handler(None, 0)
    except TimeoutError:
        counts["mw1_refit_timeout"] = 1
        return stale                                    # the last file (<= TABLES_STALE_MAX_S old) or None
    if not doc.get("prior"):
        return None
    if sport == "mlb":
        doc["throws"] = throws_of(sport_dir)            # hand split (research, weight 0)
    doc["built_at"] = now.isoformat()
    doc["cutoff"] = 1
    doc["refit_s"] = round(clock() - t_start, 2)        # sizes the next start (refit: REFIT_EST_X x this must fit)
    tmp = _tmp(p)
    tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, p)
    counts["mw1_tables_refit"] = doc["rows"]
    return doc


def _receipt_identities(path, fids):
    """forecast receipt id -> its identity proof (team_id / opponent_id), one read-only pass, live store only."""
    import json
    import sqlite3
    from contextlib import closing
    from pathlib import Path
    out = {}
    if not fids or not Path(path).is_file():
        return out
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
        con.execute("PRAGMA busy_timeout=500")
        ids = list(fids)
        for i in range(0, len(ids), 400):
            part = ids[i:i + 400]
            for fid, ident in con.execute("SELECT id, json_extract(payload,'$.identity') FROM forecasts WHERE id IN (" +
                                          ",".join("?" for _ in part) + ")", part):
                try:
                    out[fid] = json.loads(ident) if ident else {}
                except ValueError:
                    continue
    return out


def matchup(sport, sport_dir, ident, now, detail=False, *, include_starter=False):
    """(opp_team, opp_sp, home_team) in history-row terms, from the receipt's identity and the pregame event facts.
    Unknown parts are None. The fourth item for detail is the opposing probable's name.
    The member worker also requests the fifth item, the player's own club's probable starter."""
    out = _matchup(sport, sport_dir, ident, now)
    return out if include_starter else out[:4] if detail else out[:3]


def _same_schedule(sport, ident, ev, now):
    """Check the schedule known at the build against the receipt's two clubs and start."""
    team, opp = ident.get("team_id"), ident.get("opponent_id")
    teams = ev.get("teams") or []
    try:
        if (ev.get("id") != ident.get("event_id") or ev.get("sport", sport) != sport
                or ev.get("status", "scheduled") != "scheduled"
                or not team or not opp or str(team) == str(opp) or len(teams) != 2
                or {str(t["id"]) for t in teams} != {str(team), str(opp)}):
            return False
        starts = {_t(at) for at in (ident.get("source_start"), ev.get("start")) if at}
        return len(starts) == 1 and next(iter(starts)) > now
    except (TypeError, ValueError, KeyError):
        return False


def _matchup(sport, sport_dir, ident, now):
    from . import facts
    team, opp = ident.get("team_id"), ident.get("opponent_id")
    try:
        ev = (facts.as_of(sport_dir, sport, "event", ident.get("event_id"), now.isoformat()) or {}).get("facts") or {}
    except Exception:                                   # noqa: BLE001 - research input only; a bad read never blocks a row
        ev = {}
    teams = ev.get("teams") or []
    # A game can be postponed or reassigned after the receipt was issued.
    # An absent optional MLB fact leaves the verified opposing club intact.
    # A conflicting schedule fact invalidates the matchup for both leagues.
    if ev and not _same_schedule(sport, ident, ev, now):
        return (None,) * 5
    if sport == "wnba":
        tag = next((t.get("history_tag") for t in teams if str(t.get("id")) == str(opp)), None)
        return tag, None, None, None, None
    if len(teams) != 2:
        return opp, None, None, None, None
    side = "away" if str(teams[0].get("id")) == str(team) else "home" if str(teams[1].get("id")) == str(team) else None
    pp = ((ev.get("context") or {}).get("probable_pitchers") or {})
    raw = (pp.get({"away": "home", "home": "away"}.get(side)) or {}) if side else {}
    sp = raw.get("id")
    name = raw.get("fullName") if sp and isinstance(raw.get("fullName"), str) else None
    own = (pp.get(side) or {}).get("id") if side else None
    return opp, (f"mlb:mlb:{sp}" if sp else None), teams[1].get("id"), name, (f"mlb:mlb:{own}" if own else None)


def attach(root, sport, doc, now, env=None, room=10 ** 9, seconds=60.0, counts=None, clock=None):
    """Background only (sports.new_sports.member.build, after the rows are fitted; `seconds` = the build time left). For MLB /
    WNBA under SPORTS_<SPORT>, on
    SHOWN markets only: the row's shown chance becomes mw-1's (the ns-base-3 receipt's numbers move to forecast.base; the receipt
    id / version stay, so the join proof is unchanged) and the shared policy is re-derived from it with every letter / stake /
    slip removed (an ns-gp-1 letter authority was evaluated on the receipt model's chances, never on mw-1's). Letters on other
    markets stay ns-gp-1's alone (a genuine real-line artifact for the exact cohort; none can exist before lines post).
    A row the time / byte budget does not reach, or with too little history, keeps its ns-base-3 row. Never raises."""
    import time
    from pathlib import Path
    from . import member, store
    counts = doc.setdefault("counts", {}) if counts is None else counts
    clock = clock or time.monotonic
    if sport not in SPORTS or not on(sport, env) or doc.get("sport") != sport:
        return 0
    t0 = clock()
    want = [r for r in doc.get("rows") or [] if r.get("forecast") and (r.get("offer") or {}).get("stat") in SHOWN[sport]
            and (r.get("offer") or {}).get("scope") == "full_game" and (r.get("offer") or {}).get("variant") == "standard"]
    if not want:
        return 0
    root = Path(root)
    sport_dir = root / sport
    try:
        tab = tables_cached(sport_dir, sport, now, counts, env, refit=False)     # refit = its own job (refit() below)
        idents = _receipt_identities(root / member.FORECAST_DB, {r["forecast"]["id"] for r in want})
    except Exception as exc:                            # noqa: BLE001 - mw-1 is optional; the ns-base-3 rows stand
        counts["mw1_unavailable"] = type(exc).__name__
        return 0
    if not tab:
        counts["mw1_unavailable"] = "no_tables"
        return 0
    hist = sport_dir / "history.db"
    seconds = min(MAX_SECONDS, max(0.0, seconds - (clock() - t0)))      # the projection loop's own share
    t0 = clock()
    done = skipped = no_matchup = 0
    at = now.isoformat()
    proj = _load_proj(sport_dir, now)
    shown = []
    clubs = tab.get("allowed") if sport == "wnba" else tab.get("team")
    clubs = clubs if isinstance(clubs, dict) else {}
    out_scope = no_club = not_regular = 0
    mcache = {}
    with store.history_batch() as read:
        cache = {}
        for row in want:
            if clock() - t0 > seconds or room < 512:
                counts["mw1_limited"] = 1
                break
            f, o = row["forecast"], row["offer"]
            ident = idents.get(f["id"]) or {}
            pid = ident.get("player_id")
            # review 3: only games inside what the walk-forward test scored - no spring training / WBC / preseason (the
            # receipt's own event id and start), and a club opponent present in the tables (never an All-Star squad)
            if not in_season(sport, {"start": ident.get("source_start") or o.get("start"),
                                     "event_id": ident.get("event_id")}, env):
                out_scope += 1
                continue
            try:
                mk = (ident.get("event_id"), str(ident.get("team_id")), str(ident.get("opponent_id")),
                      ident.get("source_start"))
                if mk not in mcache:                    # review 2: one schedule-facts read per (event, team), not per row
                    mcache[mk] = matchup(sport, sport_dir, ident, now, include_starter=True)
                opp_team, opp_sp, home, sp_name, own_sp = mcache[mk]
                # Pitching rates and exposure were fitted on starts only.
                # Re-read the schedule before considering a cached projection.
                if sport == "mlb" and o["stat"] in PITCHER and own_sp and own_sp != pid:
                    counts["mw1_pitcher_changed"] = counts.get("mw1_pitcher_changed", 0) + 1
                    continue
                if opp_team is None or str(opp_team) not in clubs:
                    no_club += 1
                    continue
                if sport == "mlb" and (home is None or (o["stat"] not in PITCHER and opp_sp is None)):
                    no_matchup += 1                     # served with factor 1.0 for the missing part
                key = "|".join(map(str, (pid, o["stat"], opp_team, opp_sp, home, tab.get("built_at"),
                                         ident.get("event_id"))))
                hit = proj.get(key)
                if (hit is not None and 0 <= now.timestamp() - hit[0] <= PROJ_TTL_S
                        and (hit[1] is None or all(k in hit[1] for k in PROJ_KEYS))):
                    pr = hit[1]
                else:
                    if pid not in cache:
                        cache[pid] = read(hist, sport, pid, 200, as_of=at)
                    pr = project(sport, o["stat"], cache[pid], tab, at=at, opp_team=opp_team, opp_sp=opp_sp,
                                 home_team=home, env=env)
                    pr = pr and {"mean": pr["mean"], "pmf": [round(v, 12) for v in pr["pmf"]], "games": pr["games"],
                                 "f_opp": round(pr["f_opp"], 4), "f_park": round(pr["f_park"], 4),
                                 "split": hand_split(sport, o["stat"], cache[pid], tab, at=at, env=env),
                                 "regular": o["stat"] in PITCHER or regular_starter(sport, cache[pid], at, env)}
                    proj[key] = (now.timestamp(), pr)
                ch = chances(pr["pmf"], float(o["line"])) if pr else None
            except Exception:                           # noqa: BLE001 - one bad history never blocks the rest
                ch = None
            if ch is None:
                skipped += 1
                continue
            if not pr["regular"]:                       # review 7: a hitter who is not a regular starter keeps ns-base-3
                not_regular += 1
                continue
            # review 6: the matchup that moved the chance, for the card (unknown parts are omitted, never 0 / placeholder)
            mu = {"opp_factor": pr["f_opp"]} if sport == "wnba" or o["stat"] in PITCHER or opp_sp else {}
            if sport == "wnba":
                mu["opp"] = str(opp_team)
            else:
                if opp_sp and o["stat"] not in PITCHER:
                    mu["opp_sp"] = opp_sp
                    if sp_name:
                        mu["opp_sp_name"] = sp_name[:60]
                    hand = (tab.get("throws") or {}).get(opp_sp)
                    if hand in ("L", "R"):
                        mu["opp_sp_throws"] = hand
                if pr.get("split"):
                    mu["split"] = pr["split"]               # weight 0: research beside the chance, never in it
                if home is not None:
                    mu.update(park_factor=pr["f_park"], home_team=str(home))
            new_f = dict(f, p_over=ch["over"], p_under=ch["under"], p_push=ch["push"], projection=round(pr["mean"], 4),
                         sample=pr["games"], shown_model=VERSION, matchup=mu,           # review 5: mw-1's own sample
                         base={k: f.get(k) for k in ("p_over", "p_under", "p_push", "projection", "sample")})
            pol = member._policy(sport, o, {"outcome_probs": {"over": ch["over"], "under": ch["under"], "push": ch["push"]},
                                            "version": f["version"], "artifact_sha256": f["artifact_sha256"],
                                            "identity": ident}, env)
            if pol is None:
                skipped += 1
                continue
            if pol.get("letters"):
                # any letter authority (ns-gp-1 artifact) was evaluated on the receipt model's chances, not mw-1's
                pol = member._withheld(pol)
            # measured growth of the row (the snapshot is canonical JSON: member._canon)
            cost = (len(member._canon(new_f)) + len(member._canon(pol)) - len(member._canon(f))
                    - len(member._canon(row.get("policy"))) + 8)
            if cost > room:
                counts["mw1_limited"] = 1
                break
            row["forecast"], row["policy"] = new_f, pol
            room -= max(0, cost)
            done += 1
            shown.append((f["id"], str(o.get("revision") or ""), str(o.get("offer_id")), o.get("platform"), o["stat"],
                          float(o["line"]), ch["over"], ch["under"], ch["push"], round(pr["mean"], 4), f.get("p_over"),
                          f.get("p_under"), at))
    try:
        _save_proj(sport_dir, proj, now)
        if shown:
            counts["mw1_shown_new"] = record_shown(sport_dir, shown)
    except Exception as exc:                            # noqa: BLE001 - bookkeeping never blocks the board
        counts["mw1_record_unavailable"] = type(exc).__name__
    if no_matchup:
        counts["mw1_no_matchup"] = no_matchup
    if out_scope:
        counts["mw1_out_of_season"] = out_scope
    if no_club:
        counts["mw1_no_club_opponent"] = no_club
    if not_regular:
        counts["mw1_not_regular"] = not_regular
    counts["mw1"] = done
    if skipped:
        counts["mw1_skipped"] = skipped
    counts["mw1_ms"] = round(1000 * (clock() - t0))
    return done


# ---------------------------------------------------------------- the table refit (after publication, never inside a build)

def job_deadline(started, env=None):
    """The monotonic time by which the member job's refit must have stopped: the scheduler kills new-sports-member at its
    timeout (90 s; a kill is a failed run whatever was printed), so the refit ends JOB_KILL_MARGIN_S before it. An env
    override (SPORTS_JOB_NEW_SPORTS_MEMBER_TIMEOUT_S) can only shorten it."""
    env = os.environ if env is None else env
    kill = JOB_KILL_S
    try:
        kill = min(kill, float(env.get("SPORTS_JOB_NEW_SPORTS_MEMBER_TIMEOUT_S") or kill))
    except ValueError:
        pass
    return started + kill - JOB_KILL_MARGIN_S


def _fresh(d, sport, now):
    """(fresh, last measured refit seconds) of <sport>/mw1-tables.json."""
    import json
    try:
        doc = json.loads((d / TABLES_FILE).read_text(encoding="utf-8"))
        if doc.get("version") != VERSION or doc.get("sport") != sport or doc.get("cutoff") != 1:
            return False, None
        age = (now - _t(doc["built_at"])).total_seconds()
        est = doc.get("refit_s")
        return 0 <= age <= TABLES_MAX_AGE_S, (float(est) if _num(est) else None)
    except (OSError, ValueError, KeyError, TypeError):
        return False, None


def refit(root, now=None, env=None, budget_s=REFIT_BUDGET_S, clock=None, sports=None, deadline=None):
    """Per switched-on sport with a history store, rebuild <sport>/mw1-tables.json when it is older than TABLES_MAX_AGE_S. Run
    by the member job right after the boards are written, with `deadline` = job_deadline (member.main; only for sports whose
    member switch is on and whose board has rows), or by hand (python -m sports.new_sports.mlbwnba; budget_s).
    Review 1 (2026-12-20) - a refit can never push the job into its scheduler kill:
      * it starts only when REFIT_EST_X x the last measured refit (REFIT_EST_S before the first) fits before the deadline
        ('deferred' otherwise: nothing written), the archive union opens once per sport and never after the deadline, and
        the row loop + the SQLite query stop at the deadline (the old file stays);
      * an attempt marker is written BEFORE the refit and removed only on success, so a killed run also cools down
        (15 min x 2^(attempts-1), <= 6 h);
      * after a timeout no other sport starts this run."""
    import json
    import time
    from datetime import datetime, timezone
    from pathlib import Path
    env = os.environ if env is None else env
    clock = clock or time.monotonic
    now = now or datetime.now(timezone.utc)
    deadline = clock() + budget_s if deadline is None else deadline
    out = {}
    stop = False
    for sport in sports or SPORTS:
        d = Path(root) / sport
        if not on(sport, env) or not (d / "history.db").is_file():
            out[sport] = "off" if not on(sport, env) else "no_history"
            continue
        if stop:
            out[sport] = "deferred"
            continue
        fresh, est = _fresh(d, sport, now)
        if fresh:
            out[sport] = "fresh"
            continue
        mark = d / "mw1-refit-timeout.json"
        attempts = 0
        try:
            m = json.loads(mark.read_text(encoding="utf-8"))
            attempts = max(1, int(m.get("attempts") or 1))
            wait = min(REFIT_COOLDOWN_MAX_S, REFIT_COOLDOWN_S * 2 ** (attempts - 1))
            if 0 <= (now - _t(m["at"])).total_seconds() < wait:
                out[sport] = "cooldown"
                continue
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            attempts = 0
        if clock() + REFIT_EST_X * (est or REFIT_EST_S) > deadline:
            out[sport] = "deferred"                     # would not finish before the deadline: try on a later run
            continue
        mark.write_text(json.dumps({"at": now.isoformat(), "attempts": attempts + 1, "version": VERSION}), encoding="utf-8")
        counts = {}
        tab = tables_cached(d, sport, now, counts, env, refit=True, deadline=deadline, clock=clock)
        if counts.get("mw1_refit_timeout"):
            out[sport] = "timeout"                      # the marker stays: cool down
            stop = True
        elif tab:
            mark.unlink(missing_ok=True)
            out[sport] = "refit" if counts.get("mw1_tables_refit") else "fresh"
        else:
            out[sport] = "no_rows"                      # the marker stays: an empty store is not re-read every run
    return out


def main(argv=None):
    import argparse
    import json
    p = argparse.ArgumentParser(prog="python -m sports.new_sports.mlbwnba")
    p.add_argument("--root", default=None)
    a = p.parse_args(argv)
    from . import member
    root = a.root or member._default_root()
    try:
        print(json.dumps({"job": "mw1-tables", "version": VERSION, "sports": refit(root)}, sort_keys=True))
        return 0
    except Exception as exc:                            # noqa: BLE001 - reported; the board never waits on this job
        print(json.dumps({"job": "mw1-tables", "error": type(exc).__name__, "message": str(exc)[:200]}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
