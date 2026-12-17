"""History-only, factored shot and workload estimator for pregame evaluation."""

import re
from math import fsum, isfinite, sqrt
from statistics import median

from . import forecast as fc

BASKETBALL = ["points", "rebounds", "assists", "threes", "pra", "pa", "pr", "ra"]
SPECS = {
    "wnba": BASKETBALL,
    "cbb": BASKETBALL,
    "nhl": ["shots_on_goal", "goals", "points", "assists", "saves"],
    "cfb": ["pass_att", "pass_cmp", "rush_att"],
    "mlb": ["hits", "pitcher_strikeouts", "hits_allowed"],
}


def start_role(sp, m, r):
    c = r["context"]
    if sp == "mlb":
        slot = str(c.get("batting_order") or "")
        return (
            c.get("pitcher_started")
            if m in fc.MLB_PITCHER
            else (bool(re.fullmatch("[1-9]00", slot)) if slot else None)
        )
    if sp == "nhl" and m == "saves":
        return c.get("goalie_started")
    return c.get("starter")


def mean(x):
    return fsum(x) / len(x) if x else 0.0


def sd(x):
    m = mean(x)
    return sqrt(mean([(i - m) ** 2 for i in x]))


def design(sp, m, rows):
    # (prior row, sum of target, opportunity, prior starter state) newest first.
    if len(rows) < 5:
        return
    rows = rows[:40]
    p = [x[1] for x in rows]
    v = [x[2] for x in rows]
    club = rows[0][0].get("team")
    tenure = next((i for i, x in enumerate(rows) if x[0].get("team") != club), len(rows))
    stable = rows[:tenure]
    a = [r for r in rows if r[3] is True]
    s = [r for r in rows if r[3] is False]
    x = [len(rows) / 40, tenure / len(rows), min(1, tenure / 8)]

    def add(window):
        y = mean([r[1] for r in window])
        e = mean([r[2] for r in window])
        x.extend(
            (
                y,
                e,
                y / e if e > 0 else 0,
                mean([int(r[3] is True) for r in window]),
                mean([int(r[3] is None) for r in window]),
            )
        )

    for w in (1, 3, 6, 10, 20, 40):
        add(rows[:w])
    add(stable[:10])
    add(a[:10])
    add(s[:10])
    x.extend(
        [
            sd(p[:10]),
            sd(v[:10]),
            median(p[:10]),
            median(v[:10]),
            mean(v[:4]) - mean(v[4:12]),
            min(v[:5]),
            max(v[:5]),
        ]
    )
    for n in (5, 10, 20, 40):
        rate = fsum(p[:n]) / fsum(v[:n])
        x.extend([rate * mean(v[:w]) for w in (1, 4, 10)])
        x.extend([rate * mean([r[2] for r in a[:6]]), rate * mean([r[2] for r in stable[:6]])])
    if sp in ("wnba", "cbb"):
        extra = ("fga", "fg3a", "fta", "pts", "reb", "ast", "oreb", "tov", "fouls")
    elif sp == "nhl":
        extra = (
            ("shots_against", "goals_allowed", "minutes")
            if m == "saves"
            else (
                "shots_on_goal",
                "power_play_minutes",
                "minutes",
                "blocked_shots",
                "hits",
                "goals",
                "assists",
            )
        )
    elif sp == "mlb":
        extra = (
            ("pitch_count", "batters_faced", "hits_allowed", "pitcher_strikeouts")
            if m in fc.MLB_PITCHER
            else ("plate_appearances", "batter_walks", "batter_strikeouts", "total_bases", "hits")
        )
    else:
        extra = ("pass_att", "rush_att", "pass_cmp")
    for f in extra:
        values = [r[0]["stats"].get(f) for r in rows[:12]]
        have = [float(q) for q in values if type(q) in (int, float) and isfinite(q)]
        x.extend((mean(have[:4]), mean(have), len(have) / len(values)))
    if sp == "mlb" and m not in fc.MLB_PITCHER:
        x.append(mean([float(r[0]["context"]["batting_order"]) / 100 for r in a[:7]]))
    return x


def outcome(sp, m, r):
    field, _ = fc.exposure_field(sp, m)
    u = fc._usable(sp, m, field, r)
    if u is not None:
        return r, u[0], u[1], start_role(sp, m, r)


def membership(sp, m, r):
    return (sp != "mlb" and (sp != "nhl" or m != "saves")) or start_role(sp, m, r) is True


def estimate(x, model):
    if not model or not x or len(x) != len(model["b"]):
        return None
    # Winsorize future covariates at observed training extrema.
    z = [max(a, min(v, b)) for v, a, b in zip(x, model["lo"], model["hi"])]
    value = model["base"] + fsum(b * (a - t) for a, t, b in zip(z, model["centers"], model["b"]))
    return max(0.0, value) if isfinite(value) else None
