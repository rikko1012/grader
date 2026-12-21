"""nhl-g1 (grades-nhl-1220): an NHL count projection for skater shots on goal, goals, assists, points, hits, blocked shots and
goalie saves. Pure functions over completed box rows; no I/O, no network, nothing here grades or publishes.

Model (every constant below is frozen with gradecore/nhl_grades_protocol_1220.md):
  skater stat   mean = expected TOI x per-minute rate x opponent allowance
                expected TOI  = decayed mean of the last TOI_GAMES minutes (weight TOI_DECAY ** age)
                rate          = (decayed stat + K[stat] x population rate) / (decayed minutes + K[stat]) over the last RATE_GAMES
                                games; population rate = the forward (F) or defence (D) group's stat per minute
                allowance     = what the opponent conceded to that group per minute over its last OPP_GAMES games, shrunk with
                                OPP_PRIOR_MIN minutes of the population rate, divided by the population rate, clipped to OPP_CLIP
  goalie saves  mean = expected shots against x save rate
                shots against = opponent shots for per game x own team shots against per game / league shots per game, each
                                team side shrunk with SA_PRIOR_GAMES games of the league mean
                save rate     = (saves + SV_PRIOR x league save rate) / (shots against + SV_PRIOR) over the goalie's last
                                GOALIE_GAMES games with at least GOALIE_MIN_MINUTES minutes
  count         negative binomial with the stat's population dispersion D (variance = D x mean), Poisson when D <= 1.
Missing is never zero: a game counts only when the stat and the minutes are both recorded. Too little history -> None.
Inputs are only rows the caller passes; the caller enforces availability (a row is an input only when it started at least
AVAILABLE_AFTER_H hours before the forecast time).
"""
from __future__ import annotations

import math
from bisect import bisect_left
from collections import defaultdict

VERSION = "nhl-g1"
SKATER_STATS = ("shots_on_goal", "goals", "assists", "points", "hits", "blocked_shots")
GOALIE_STATS = ("saves",)
STATS = SKATER_STATS + GOALIE_STATS
MIN_GAMES = 5
TOI_GAMES, TOI_DECAY = 10, 0.85
RATE_GAMES, RATE_DECAY = 40, 0.97
K = {"shots_on_goal": 150.0, "hits": 150.0, "blocked_shots": 150.0, "goals": 400.0, "assists": 400.0, "points": 400.0}
OPP_GAMES, OPP_PRIOR_MIN, OPP_CLIP = 20, 1500.0, (0.8, 1.25)
SA_PRIOR_GAMES = 10.0
GOALIE_GAMES, GOALIE_MIN_MINUTES, SV_PRIOR = 40, 40.0, 400.0
POP_DAYS = 400
AVAILABLE_AFTER_H = 6
TAIL = 1e-12


def group(pos):
    return "D" if str(pos or "").upper().startswith("D") else "F"


def _f(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


class Box:
    """Completed box rows indexed for as-of reads. row = {player, event, t (epoch s), team, opp, role, pos, stats{...}}."""

    def __init__(self, rows):
        self.by_player = defaultdict(list)
        self.games = {}                                   # event -> {team: {"skaters": [...], "goalies": [...]}}
        for r in rows:
            mins = _f((r.get("stats") or {}).get("minutes"))
            if not mins or mins <= 0:
                continue
            self.by_player[r["player"]].append(r)
            g = self.games.setdefault(r["event"], {"t": r["t"], "teams": defaultdict(lambda: {"skaters": [], "goalies": []})})
            g["teams"][str(r["team"])]["goalies" if r.get("role") == "goalie" else "skaters"].append(r)
        for v in self.by_player.values():
            v.sort(key=lambda r: r["t"])
        self.player_t = {p: [r["t"] for r in v] for p, v in self.by_player.items()}
        self.team_games = defaultdict(list)                # team -> [(t, event)]
        for ev, g in self.games.items():
            for team in g["teams"]:
                self.team_games[team].append((g["t"], ev))
        for v in self.team_games.values():
            v.sort()
        self.team_t = {k: [t for t, _ in v] for k, v in self.team_games.items()}

    def player_before(self, player, t, n):
        ts = self.player_t.get(player) or []
        i = bisect_left(ts, t)
        return self.by_player[player][max(0, i - n):i][::-1]          # newest first

    def team_events_before(self, team, t, n):
        ts = self.team_t.get(str(team)) or []
        i = bisect_left(ts, t)
        return [ev for _, ev in self.team_games[str(team)][max(0, i - n):i]]


def population(box, cutoff_t):
    """Group rates, dispersions and league shot / save means from games that started in (cutoff - POP_DAYS, cutoff)."""
    lo = cutoff_t - POP_DAYS * 86400
    num, den = defaultdict(float), defaultdict(float)
    per_player = defaultdict(lambda: defaultdict(list))
    sa_tot = sv_tot = 0.0
    team_games = 0
    shots_for = 0.0
    for ev, g in box.games.items():
        if not lo <= g["t"] < cutoff_t:
            continue
        for team, side in g["teams"].items():
            team_games += 1
            for r in side["skaters"]:
                st, mins = r["stats"], _f(r["stats"].get("minutes"))
                gr = group(r.get("pos"))
                sog = _f(st.get("shots_on_goal"))
                if sog is not None:
                    shots_for += sog
                for s in SKATER_STATS:
                    y = _f(st.get(s))
                    if y is None:
                        continue
                    num[(gr, s)] += y
                    den[(gr, s)] += mins
                    per_player[s][r["player"]].append((y, mins))
            for r in side["goalies"]:
                sa, sv = _f(r["stats"].get("shots_against")), _f(r["stats"].get("saves"))
                if sa is not None and sv is not None and (_f(r["stats"].get("minutes")) or 0) >= GOALIE_MIN_MINUTES:
                    sa_tot += sa
                    sv_tot += sv
                    per_player["saves"][r["player"]].append((sv, 1.0))      # per game: shots against vary too
    rate = {k: num[k] / den[k] for k in num if den[k] > 0}
    disp = {}
    for s, players in per_player.items():
        a = b = 0.0
        for v in players.values():
            if len(v) < 10:
                continue
            ty, te = sum(y for y, _ in v), sum(e for _, e in v)
            if te <= 0:
                continue
            a += sum((y - e * ty / te) ** 2 for y, e in v) * len(v) / (len(v) - 1)
            b += ty
        disp[s] = max(1.0, a / b) if b > 0 else 1.0
    return {"rate": rate, "disp": disp, "cutoff_t": cutoff_t,
            "shots_pg": shots_for / team_games if team_games else None,
            "sv_rate": sv_tot / sa_tot if sa_tot > 0 else None}


def _allowance(box, pop, opp, gr, stat, t):
    """Opponent `opp`'s conceded `stat` per minute to group `gr` over its last OPP_GAMES games before t, as a ratio."""
    base = pop["rate"].get((gr, stat))
    if not base:
        return 1.0
    y = m = 0.0
    for ev in box.team_events_before(opp, t, OPP_GAMES):
        for team, side in box.games[ev]["teams"].items():
            if team == str(opp):
                continue
            for r in side["skaters"]:
                if group(r.get("pos")) != gr:
                    continue
                v, mins = _f(r["stats"].get(stat)), _f(r["stats"].get("minutes"))
                if v is None or not mins:
                    continue
                y += v
                m += mins
    f = ((y + OPP_PRIOR_MIN * base) / (m + OPP_PRIOR_MIN)) / base
    return min(OPP_CLIP[1], max(OPP_CLIP[0], f))


def _team_shots(box, team, t, against):
    """Mean shots on goal per game FOR (against=False) or AGAINST (True) `team` over its last OPP_GAMES games, (sum, games)."""
    tot = n = 0
    for ev in box.team_events_before(team, t, OPP_GAMES):
        shooters = [side for tm, side in box.games[ev]["teams"].items() if (tm == str(team)) != against]
        if len(shooters) != 1:
            continue                                     # the other side is missing from the box: not a usable game
        vals = [_f(r["stats"].get("shots_on_goal")) for r in shooters[0]["skaters"]]
        if not vals or any(v is None for v in vals):
            continue
        tot += sum(vals)
        n += 1
    return tot, n


def mean_for(box, pop, player, stat, t, opp, team=None):
    """-> (mean, detail) or (None, reason). t = forecast time (epoch s); only rows started AVAILABLE_AFTER_H h before count."""
    t_in = t - AVAILABLE_AFTER_H * 3600
    if stat in SKATER_STATS:
        games = [r for r in box.player_before(player, t_in, RATE_GAMES)
                 if r.get("role") != "goalie" and _f(r["stats"].get(stat)) is not None]
        if len(games) < MIN_GAMES:
            return None, "insufficient_history"
        gr = group(games[0].get("pos"))
        base = pop["rate"].get((gr, stat))
        if base is None:
            return None, "no_population"
        w_t = [TOI_DECAY ** i for i in range(min(TOI_GAMES, len(games)))]
        toi = sum(w * _f(r["stats"]["minutes"]) for w, r in zip(w_t, games)) / sum(w_t)
        wy = wm = 0.0
        for i, r in enumerate(games):
            w = RATE_DECAY ** i
            wy += w * _f(r["stats"][stat])
            wm += w * _f(r["stats"]["minutes"])
        rate = (wy + K[stat] * base) / (wm + K[stat])
        allow = _allowance(box, pop, opp, gr, stat, t_in) if opp is not None else 1.0
        return toi * rate * allow, {"games": len(games), "toi": round(toi, 3), "rate": rate, "allowance": round(allow, 4),
                                    "group": gr}
    if stat == "saves":
        games = [r for r in box.player_before(player, t_in, GOALIE_GAMES * 2)
                 if r.get("role") == "goalie" and (_f(r["stats"].get("minutes")) or 0) >= GOALIE_MIN_MINUTES
                 and _f(r["stats"].get("saves")) is not None and _f(r["stats"].get("shots_against")) is not None][:GOALIE_GAMES]
        if len(games) < MIN_GAMES or not pop.get("shots_pg") or not pop.get("sv_rate"):
            return None, "insufficient_history"
        league = pop["shots_pg"]
        team = team if team is not None else games[0]["team"]
        f_sum, f_n = _team_shots(box, opp, t_in, against=False) if opp is not None else (0, 0)
        a_sum, a_n = _team_shots(box, team, t_in, against=True)
        opp_sf = (f_sum + SA_PRIOR_GAMES * league) / (f_n + SA_PRIOR_GAMES)
        own_sa = (a_sum + SA_PRIOR_GAMES * league) / (a_n + SA_PRIOR_GAMES)
        sa = opp_sf * own_sa / league
        sv = sum(_f(r["stats"]["saves"]) for r in games)
        sh = sum(_f(r["stats"]["shots_against"]) for r in games)
        rate = (sv + SV_PRIOR * pop["sv_rate"]) / (sh + SV_PRIOR)
        return sa * rate, {"games": len(games), "shots_against": round(sa, 3), "save_rate": round(rate, 4)}
    return None, "unsupported_stat"


def _nb_cdf(k, mu, d):
    """P(Y <= k) for a negative binomial with mean mu and variance d * mu (Poisson when d <= 1)."""
    if k < 0:
        return 0.0
    if mu <= 0:
        return 1.0
    if d <= 1.0 + 1e-9:
        term = math.exp(-mu)
        s = term
        for i in range(1, int(k) + 1):
            term *= mu / i
            s += term
        return min(1.0, s)
    r = mu / (d - 1.0)
    p = r / (r + mu)
    term = p ** r
    s = term
    for i in range(1, int(k) + 1):
        term *= (i - 1 + r) / i * (1 - p)
        s += term
    return min(1.0, s)


def chances(mu, d, line):
    """-> (p_over, p_under, p_push) at `line` for a count with mean mu and dispersion d; they sum to 1."""
    line = float(line)
    whole = abs(line - round(line)) < 1e-9
    if whole:
        k = int(round(line))
        below, at = _nb_cdf(k - 1, mu, d), _nb_cdf(k, mu, d)
        p_under, p_push = below, at - below
    else:
        k = math.floor(line)
        p_under, p_push = _nb_cdf(k, mu, d), 0.0
    p_under = min(1.0, max(0.0, p_under))
    p_push = min(1.0 - p_under, max(0.0, p_push))
    return 1.0 - p_under - p_push, p_under, p_push


def forecast(box, pop, player, stat, line, t, opp, team=None):
    """One line: {'version','mean','p_over','p_under','p_push','detail'} or {'version','status': reason}."""
    mu, detail = mean_for(box, pop, player, stat, t, opp, team)
    if mu is None:
        return {"version": VERSION, "status": detail}
    d = pop["disp"].get(stat, 1.0)
    po, pu, pp = chances(mu, d, line)
    return {"version": VERSION, "mean": mu, "p_over": po, "p_under": pu, "p_push": pp, "dispersion": d, "detail": detail}
