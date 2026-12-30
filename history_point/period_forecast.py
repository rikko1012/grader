"""sm-1p: a quarter or half as a share of the player's own full-game sm-1 forecast.

mean = scale x full-game mean x share. The half is the player's own share of his full games, the quarter his share of the half,
both pulled to his position's share. Chances come from a spread fitted on real period results (docs/projection-periods-1227.md):
"nb" a negative binomial, "gamma" a chance of nothing plus a gamma for the rest, "ratio" results divided by their mean.
Only the stats and periods that beat the average of the last 20 games in the locked test are in the fitted file, from the size of
average ("from") where they did.
Both services read it: sports sends the inputs, the website works out the row. No request, no file but the fitted numbers.
Switch: SPORTS_PROJ_PERIOD_1227: 1 = both leagues, nba or nfl = that one alone, 0 = off. Both services read it here.
"""
import json
import math
import os
from functools import lru_cache
from pathlib import Path

MODEL = "sm-1p"
FIT = Path(__file__).with_name("period_forecast_fit.json")
STATS = {"nfl": ("rec", "rec_yds"), "nba": ("points", "rebounds", "assists")}
PERIODS = {"q1": 1, "first_half": 0}                      # -> the place of that period's share
RESEARCH = "Period projection for research."
TEXT = "from the player\u2019s full-game forecast and usual share of this period."
PROVEN = False                                            # True once it won against real lines: lifts the letter ceiling (grade_every._no_better)


def on(sport=None):
    """The switch for one league; without a league: for any of them."""
    v = os.environ.get("SPORTS_PROJ_PERIOD_1227", "").strip().lower()
    return v in ("1", "true", "yes", "on") or v in STATS and sport in (None, v)


@lru_cache(maxsize=1)
def fitted():
    return json.loads(FIT.read_text(encoding="utf-8"))["parts"]


def _num(x):
    return type(x) in (int, float) and math.isfinite(x)


def part(sport, stat, period):
    return f"{sport}|{stat}|{period}"


def position(sport, role):
    role = str(role or "").upper()
    if sport == "nba":
        return "C" if role.startswith("C") else "F" if role.startswith(("F", "SF", "PF")) else "G" if role else None
    return role


def mean(sport, stat, period, role, full, sums):
    """full: the raw full-game mean. sums: the same finished games' (full game, first half, first quarter) totals. None = no number."""
    x = fitted().get(part(sport, stat, period))
    pos = position(sport, role)
    if (not x or pos not in x["share"] or not _num(full) or not max(.01, x.get("least", 0)) <= full < 1000
            or not isinstance(sums, (list, tuple)) or len(sums) != 3 or not all(map(_num, sums))):
        return None
    half, quarter = x["share"][pos]
    f, h, q = (max(0., v) for v in sums)
    if x["games"]:                                         # as many average games of the position weigh against his own
        k = x["games"] * full
        mine = (h + k * half) / (f + k)
        quarter = (q + k * half * quarter) / (h + k * half)
        half = mine
    share = min(1., half) * (min(1., quarter) if period == "q1" else 1.)
    return round(max(.02, min(1., share * x["scale"]) * full), 4)


def _gamma(a, x):
    """The regularised lower incomplete gamma function."""
    if x <= 0:
        return 0.
    front = math.exp(-x + a * math.log(x) - math.lgamma(a))
    if x < a + 1:
        t = s = 1 / a
        n = a
        while t > s * 1e-13:
            n += 1
            t *= x / n
            s += t
        return min(1., s * front)
    b, c = x + 1 - a, 1e30
    d = h = 1 / b
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2
        d = 1 / (an * d + b or 1e-300)
        c = b + an / c or 1e-300
        h *= d * c
        if abs(d * c - 1) < 1e-13:
            break
    return max(0., 1 - front * h)


@lru_cache(maxsize=16384)
def below(key, mu, k):
    """P(result <= k), k a whole number."""
    x = fitted()[key]
    if x["kind"] == "nb":
        if k < 0:
            return 0.
        r = 1 / x["alpha"]
        q = r / (r + mu)
        p = s = q ** r
        for i in range(k):
            p *= (i + r) / (i + 1) * (1 - q)
            s += p
        return min(1., s)
    if x["kind"] == "gamma":
        none = 1 / (1 + math.exp(-(x["none"][0] + x["none"][1] * math.log(mu))))
        if k < 1:
            return none * sum(w for v, w in x["loss"] if v <= k)
        got = max(.05, (mu - none * x["loss_mean"]) / (1 - none))
        return none + (1 - none) * _gamma(x["shape"], (k + .5) * x["shape"] / got)
    rows = x["ratios"][sum(mu >= e for e in x["edges"])]
    return sum(round(mu * r) <= k for r in rows) / len(rows)


def over(key, mu, line):
    """P(result over the line), a result on the line given back."""
    top = math.floor(line)
    under = below(key, mu, top - 1 if top == line else top)
    more = 1 - below(key, mu, top)
    return min(.995, max(.005, more / (more + under))) if more + under > 0 else .5


@lru_cache(maxsize=4096)
def typical(key, mu):
    """The number half of the games land above: it sits on the side of every pick made from the same spread."""
    k, was = -1, below(key, mu, -1)
    while was < .5 and k < 600:
        k += 1
        now = below(key, mu, k)
        if now >= .5:
            return max(0., k - .5 + (.5 - was) / (now - was))
        was = now
    return 0.


def block(part, mean):
    return {"model": fitted().get(part, {}).get("model", MODEL), "part": part, "mean": mean}


def read(block):
    """(part, mean) of a record's block, or None."""
    # A mean fitted with the old receiving scale must never use the new spread.
    if not isinstance(block, dict) or not isinstance(block.get("part"), str):
        return None
    fit = fitted().get(block["part"])
    if not fit or block.get("model") != fit.get("model", MODEL):
        return None
    mu = block.get("mean")
    return (block["part"], float(mu)) if _num(mu) and 0 < mu < 1000 else None


# a hold that says nothing about the player's role or availability: his full-game number still stands
OPEN = frozenset(("own_family_only", "cap", "gate", "l10_contra", "side", "price_old"))


def full_game(forecast, code):
    """What the website's board index keeps of a full-game forecast: its raw mean; 0 = this player's lines keep today's reading."""
    if not isinstance(forecast, dict) or forecast.get("m") != "sm-1":
        return None
    mu = forecast.get("mu")
    good = forecast.get("tp") == 1 and _num(mu) and mu > 0 and (not code or code in OPEN)
    return float(mu) if good else 0


def full_games(index):
    """{(event, player, stat): raw full-game mean} from the board's standard full-game lines. A hold on any of them leaves the player out."""
    out = {}
    for x in (index or {}).values():
        if isinstance(x, dict) and "pj" in x and not x.get("started"):
            key = x.get("e"), x.get("pid"), x.get("st")
            out[key] = min(out.get(key, x["pj"]), x["pj"])
    return {k: v for k, v in out.items() if v}


def usual(point, h=None):
    """Today's average, or None where it is withheld: no point, too few games, or games of another club only."""
    if (not isinstance(point, dict) or not _num(point.get("projection")) or type(point.get("n")) is not int or point["n"] < 3
            or point.get("previous_clubs_only") or (h or {}).get("prior_only")):
        return None
    return point["projection"]


def _new(sport, stat, period, role, full, sums, avg):
    x = fitted().get(part(sport, stat, period))
    return mean(sport, stat, period, role, full, sums) if x and avg is not None and avg >= x.get("from", 0) else None


def attach(rec, full, sums, other=None):
    """Give one period row its block. The row keeps its hold, its reading time stays empty and its stake 0U.
    other: today's average of the player's other period. A number that would put his first quarter above his first half is left out."""
    m, p, ev, sport = rec["market"], rec["player"], rec["event"], rec["sport"]
    stat, period = m["stat"], m["period"]
    if period not in PERIODS:
        return None
    game, avg, there = full.get((ev["id"], p["id"], stat)), usual(rec.get("point_estimate"), rec.get("history")), usual(other)
    mu = _new(sport, stat, period, p.get("role"), game, sums, avg)
    if mu is None:
        return None
    twin = "q1" if period == "first_half" else "first_half"
    if there is not None and _new(sport, stat, twin, p.get("role"), game, sums, there) is None:
        mine = typical(part(sport, stat, period), mu)
        if mine < there if period == "first_half" else mine > there:
            return None
    rec["scout"]["period_forecast"] = block(part(sport, stat, period), mu)
    return mu
