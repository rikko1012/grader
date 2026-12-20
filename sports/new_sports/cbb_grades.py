"""cbb-1 (grades-cbb-1220): college basketball player-prop projection, NBA-style structure. Library only: NOT served.

Projection (same shape as the NBA / deployment-2 basketball family, fitted to college box scores):
  expected minutes   recency-weighted, winsorized minutes from the player's last games, mixed over starter / bench role
  component rates    per-minute pts / reb / ast / fg3m / stl / blk / tov, recency weighted per component and shrunk toward
                     the position's population rate (k = PRIOR_MIN minutes)
  opponent           each component rate x the opponent's allowed-per-minute vs the league (shrunk by OPP_K minutes)
  distribution       negative binomial on the summed count, variance = D x mean, D per stat from population residuals
Inputs are box-score rows in the history-store payload shape (sports.new_sports.store.history), newest first, already cut
to games that started before the forecast. Missing is never zero: a game counts only with minutes and every component.

Status (2026-12-20 walk-forward, cs2_scout_ops/logs/upgrade_1220/grades_cbb/REPORT.md): NOT shown to members. cbb-1 picked Under
on 81% of 1,310 real lines against a 50.7% over rate (Over/Under balance rule A8a: gap 31.5 points > 15), and the mean-scale
variant (C3) that passes balance did not beat the live chance where its scale applied (blocks 2-4: 49.7% vs 50.3%). CBB rows
keep the live ns-gp-1 "Model estimate" row. The member wiring (snapshot attach, Lean policy, web record) was removed; it is in
git history at 605108c75 for a later test on new lines. This module makes no request and nothing imports it at run time
except the study script and its unit tests.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone

VERSION = "cbb-1"
PARTS = {"points": ("pts",), "rebounds": ("reb",), "assists": ("ast",), "threes": ("fg3m",), "pra": ("pts", "reb", "ast"),
         "pr": ("pts", "reb"), "pa": ("pts", "ast"), "ra": ("reb", "ast"), "steals": ("stl",), "blocks": ("blk",),
         "stocks": ("stl", "blk"), "turnovers": ("tov",)}
COMPONENTS = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov")
HALF = {"ast": 8, "reb": 11, "tov": 9}            # recency half-life in games per component (deployment-2); others 16
HALF_DEFAULT = 16
MIN_GAMES = 5
WINDOW = 20
PRIOR_MIN = 80.0
OPP_K = 1600.0                                      # ~8 games of opposing minutes
OPP_CLAMP = (0.75, 1.33)
POP_DAYS = 120
GAP_S = 12 * 3600                                   # a game counts only when it started 12 h before the forecast
TAIL = 1e-12


def _t(v):
    d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def _pos(row):
    p = str(((row.get("context") or {}).get("position")) or "?")[:1].upper()
    return p if p in "GFC" else "?"


def usable(row):
    s = row.get("stats") or {}
    m = s.get("min")
    return _num(m) and 0 < m <= 70 and all(_num(s.get(c)) for c in COMPONENTS)


def fit_priors(rows, as_of, stats=tuple(PARTS)):
    """Population inputs from box rows that started before as_of - GAP_S and within POP_DAYS: per-position per-minute rates,
    league and per-opponent allowed per-minute rates, and the per-stat dispersion of player-level predictions.
    `rows` is a list, or a callable returning a fresh iterator (two streaming passes; rows are never all held in memory)."""
    src = rows if callable(rows) else (lambda: iter(rows))
    cut = _t(as_of) - timedelta(seconds=GAP_S)
    lo = cut - timedelta(days=POP_DAYS)

    def use():
        for r in src():
            if usable(r) and lo <= _t(r["start"]) < cut:
                yield r
    pos = defaultdict(lambda: defaultdict(float))
    opp = defaultdict(lambda: defaultdict(float))
    lg = defaultdict(float)
    ids = {}                                        # ESPN opponent team id -> the abbreviation the table is keyed by
    per = defaultdict(lambda: [0, 0.0] + [0.0] * len(COMPONENTS))   # player -> games, minutes, component totals
    n = 0
    for r in use():
        n += 1
        s, p = r["stats"], _pos(r)
        pos[p]["min"] += s["min"]
        lg["min"] += s["min"]
        o = str(r.get("opponent") or "")
        oid = (r.get("context") or {}).get("opponent_id")
        if oid is not None and o:
            ids[str(oid)] = o
        if o:
            opp[o]["min"] += s["min"]
        t = per[r.get("player_id")]
        t[0] += 1
        t[1] += s["min"]
        for k, c in enumerate(COMPONENTS):
            pos[p][c] += s[c]
            lg[c] += s[c]
            t[2 + k] += s[c]
            if o:
                opp[o][c] += s[c]
    if lg["min"] <= 0:
        return None
    league = {c: lg[c] / lg["min"] for c in COMPONENTS}
    position = {p: {c: (v[c] + 400.0 * league[c]) / (v["min"] + 400.0) for c in COMPONENTS} for p, v in pos.items()}
    opponent = {}
    for o, v in opp.items():
        f = {}
        for c in COMPONENTS:
            if league[c] > 0:
                f[c] = min(OPP_CLAMP[1], max(OPP_CLAMP[0], (v[c] + OPP_K * league[c]) / (v["min"] + OPP_K) / league[c]))
        opponent[o] = f
    # dispersion: method of moments on each player's own-average prediction (players with >= MIN_GAMES games)
    idx = {c: 2 + k for k, c in enumerate(COMPONENTS)}
    num, den = defaultdict(float), defaultdict(float)
    for r in use():
        t = per[r.get("player_id")]
        if t[0] < MIN_GAMES or t[1] <= 0:
            continue
        for st in stats:
            tot = sum(t[idx[c]] for c in PARTS[st])
            if tot <= 0:
                continue
            mu = r["stats"]["min"] * tot / t[1]
            if mu > 0:
                y = sum(r["stats"][c] for c in PARTS[st])
                num[st] += (y - mu) ** 2
                den[st] += mu
    disp = {st: (max(1.0001, num[st] / den[st]) if den[st] > 0 else 1.0001) for st in stats}
    return {"version": VERSION, "as_of": cut.isoformat(), "league": league, "position": position, "opponent": opponent,
            "ids": ids, "dispersion": disp, "rows": n}


def _w(i, half):
    return 2.0 ** (-i / half)


def project(history, stat, priors, *, opponent=None, as_of=None):
    """history: the player's box rows newest first. -> {"mean", "minutes", "games", "D", ...} or {"skip": reason}."""
    if stat not in PARTS or not priors:
        return {"skip": "stat_not_graded"}
    cut = _t(as_of) - timedelta(seconds=GAP_S) if as_of else None
    games = [r for r in history if usable(r) and (cut is None or _t(r["start"]) < cut)
             and not (r.get("context") or {}).get("ejected")][:WINDOW]
    if len(games) < MIN_GAMES:
        return {"skip": "insufficient_history", "games": len(games)}
    mins = [g["stats"]["min"] for g in games]
    # minutes: starter / bench mixture when the role is tagged on at least 4 recent games, else all games
    tagged = [(i, g) for i, g in enumerate(games[:12]) if type((g.get("context") or {}).get("starter")) is bool]

    def dur(items):
        vals = sorted(m for _, m in items)
        mid = vals[len(vals) // 2]
        spread = max(4.0, 2.5 * sorted(abs(m - mid) for _, m in items)[len(vals) // 2])
        ws = [(_w(i, 6), max(mid - spread, min(mid + spread, m))) for i, m in items]
        return sum(w * m for w, m in ws) / sum(w for w, _ in ws)
    if len(tagged) >= 4:
        p = sum(_w(i, 4) * int(g["context"]["starter"]) for i, g in tagged) / sum(_w(i, 4) for i, _ in tagged)
        minutes = 0.0
        for role, share in ((True, p), (False, 1 - p)):
            same = [(i, g["stats"]["min"]) for i, g in tagged if g["context"]["starter"] is role]
            if same and share > 0:
                minutes += share * dur(same)
            elif share > 0:
                minutes += share * dur([(i, g["stats"]["min"]) for i, g in tagged])
    else:
        p = None
        minutes = dur(list(enumerate(mins[:10])))
    pos = priors["position"].get(_pos(games[0])) or priors["league"]
    opp = priors["opponent"].get(str(opponent)) if opponent else None
    comps = {}
    for c in PARTS[stat]:
        h = HALF.get(c, HALF_DEFAULT)
        num = sum(_w(i, h) * g["stats"][c] for i, g in enumerate(games))
        den = sum(_w(i, h) * g["stats"]["min"] for i, g in enumerate(games))
        rate = (num + PRIOR_MIN * pos[c]) / (den + PRIOR_MIN)
        if opp and c in opp:
            rate *= opp[c]
        comps[c] = rate * minutes
    mean = sum(comps.values())
    return {"model": VERSION, "mean": mean, "minutes": minutes, "games": len(games), "start_share": p,
            "D": priors["dispersion"].get(stat, 1.0001), "opponent_used": bool(opp),
            "components": {k: round(v, 4) for k, v in comps.items()}}


def _nb_cdf_table(mean, d, upto):
    """P(Y <= k) for k = 0..upto, negative binomial with variance d x mean (Poisson when d ~ 1)."""
    out, acc = [], 0.0
    if d <= 1.0001:
        pk = math.exp(-mean)
        for k in range(upto + 1):
            if k:
                pk *= mean / k
            acc += pk
            out.append(min(1.0, acc))
        return out
    r, q = mean / (d - 1.0), 1.0 / d                  # success prob q, size r: mean r(1-q)/q = mean
    pk = q ** r
    for k in range(upto + 1):
        if k:
            pk *= (k - 1 + r) / k * (1 - q)
        acc += pk
        out.append(min(1.0, acc))
    return out


def chances(mean, d, line):
    """(p_over, p_under, p_push) at the line; sums to 1."""
    if not (_num(mean) and mean > 0 and _num(line)):
        return None
    fl = math.floor(line)
    cdf = _nb_cdf_table(mean, max(1.0001, d), int(fl))
    le = cdf[int(fl)]
    lt = cdf[int(fl) - 1] if fl >= 1 else 0.0
    if line == fl:
        p_over, p_push, p_under = 1 - le, le - lt, lt
    else:
        p_over, p_push, p_under = 1 - le, 0.0, le
    p_over, p_under, p_push = (max(0.0, v) for v in (p_over, p_under, p_push))
    s = p_over + p_under + p_push
    return p_over / s, p_under / s, p_push / s


def side_of(p_over, p_under):
    return "over" if p_over > p_under else "under" if p_under > p_over else None

