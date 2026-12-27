"""sm-1l: a player's longest rush from his full-game sm-1 carries and rushing yards.

The number of carries is negative binomial around the forecast, each carry an independent draw from the yards a carry of his position,
stretched a little toward his own forecast yards a carry (docs/projection-longest-1227.md). Longest reception and longest completion did
not beat today's number in the locked test, so they are not in the fitted file. Running backs from a forecast of 6 carries only: quarterbacks
showed no gain. Switch: SPORTS_PROJ_LONGEST_1227, off unless set: with the live model
file the smaller miss is not certain.
"""
import json
import math
import os
from functools import lru_cache
from pathlib import Path

from .period_forecast import usual

MODEL = "sm-1l"
FIT = Path(__file__).with_name("longest_forecast_fit.json")
NEEDS = {"longest_rush": ("rush_yds", "rush_att")}           # the two full-game means it is read from: yards, plays
STATS = {"nfl": ("rush_yds", "rush_att")}
PROVEN = False                                            # True once it won against real lines: lifts the letter ceiling (grade_every._no_better)
RESEARCH = "Longest play projection for research."
TEXT = "from the player\u2019s full-game carries and rushing yards forecast."


def on(sport=None):
    return sport in (None, *STATS) and os.environ.get("SPORTS_PROJ_LONGEST_1227", "").strip().lower() in ("1", "true", "yes", "on")


@lru_cache(maxsize=1)
def fitted():
    return json.loads(FIT.read_text(encoding="utf-8"))["parts"]


def _num(x):
    return type(x) in (int, float) and math.isfinite(x)


def _play(x, yards):
    """The share of the position's carries that gain at most this many yards."""
    t, i = x["table"], yards - x["first"]
    if i <= 0:
        return t[0] if i == 0 else 0.
    j = int(i)
    return 1. if j >= len(t) - 1 else t[j] + (t[j + 1] - t[j]) * (i - j)


@lru_cache(maxsize=16384)
def below(key, mu, k):
    """P(longest <= k), k a whole number of yards. mu = (yards, plays)."""
    x = fitted()[key]
    if k < 0:
        return 0.
    yards, plays = mu
    stretch = min(3., max(.3, yards / plays / x["yards"])) ** x["pull"]
    return (1 + x["spread"] * x["scale"] * plays * (1 - _play(x, (k + .5) / stretch))) ** (-1 / x["spread"])


def over(key, mu, line):
    """P(over the line), a result on the line given back."""
    top = math.floor(line)
    under, more = below(key, mu, top - 1 if top == line else top), 1 - below(key, mu, top)
    return min(.995, max(.005, more / (more + under))) if more + under > 0 else .5


@lru_cache(maxsize=4096)
def typical(key, mu):
    was = 0.
    for k in range(150):
        now = below(key, mu, k)
        if now >= .5:
            return max(0., k - .5 + (.5 - was) / (now - was))
        was = now
    return 150.


def block(key, mu):
    return {"model": MODEL, "part": key, "mean": list(mu)}


def read(b):
    """(part, (yards, plays)) of a record's block, or None."""
    if not isinstance(b, dict) or b.get("model") != MODEL or b.get("part") not in fitted():
        return None
    mu = b.get("mean")
    ok = isinstance(mu, (list, tuple)) and len(mu) == 2 and all(map(_num, mu)) and 0 < mu[0] < 1000 and fitted()[b["part"]]["least"] <= mu[1] < 100
    return (b["part"], (float(mu[0]), float(mu[1]))) if ok else None


def attach(rec, full, sums=None, other=None):
    m, p, ev = rec["market"], rec["player"], rec["event"]
    if m.get("period") != "full_game" or m["stat"] not in NEEDS:
        return None
    if usual(rec.get("point_estimate"), rec.get("history")) is None:
        return None
    b = block(f"{rec['sport']}|{m['stat']}|{str(p.get('role') or '').upper()}", [full.get((ev["id"], p["id"], s)) for s in NEEDS[m["stat"]]])
    if read(b):
        rec["scout"]["period_forecast"] = b
        return b["mean"]
