"""sm-1t: a player's rushing and receiving touchdowns, full game and first half, from his full-game sm-1 carries or receptions.

Expected touchdowns = forecast workload x his position's touchdown rate, moved toward his own touchdowns in the last 20 games (8 games' worth
of the position weigh against them), x the position's first-half share. Chances are negative binomial. The first quarter, passing touchdowns
and the first touchdown of the game did not pass (docs/projection-touchdowns-1227.md). Switch: SPORTS_PROJ_TD_1227.
"""
import json
import math
import os
from functools import lru_cache
from pathlib import Path

from .period_forecast import usual

MODEL = "sm-1t"
FIT = Path(__file__).with_name("td_forecast_fit.json")
STAT = "rush_rec_td"
WORK = {"RB": "rush_att", "WR": "rec", "TE": "rec"}         # the one full-game mean each position is read from; any other role: no number
STATS = {"nfl": ("rush_att", "rec")}
PROVEN = False                                            # True once it won against real lines: lifts the letter ceiling (grade_every._no_better)
RESEARCH = "Touchdown projection for research."
TEXT = "from the player\u2019s full-game workload forecast and his recent touchdowns."


def on(sport=None):
    return sport in (None, *STATS) and os.environ.get("SPORTS_PROJ_TD_1227", "").strip().lower() in ("1", "true", "yes", "on")


@lru_cache(maxsize=1)
def fitted():
    return json.loads(FIT.read_text(encoding="utf-8"))["parts"]


def _num(x):
    return type(x) in (int, float) and math.isfinite(x)


def mean(key, role, work, games):
    """games: his touchdowns in each of the last 20 full games. None = no number."""
    x = fitted().get(key)
    if (not x or role not in x["rate"] or not _num(work) or not x["least"][role] <= work < 100
            or not isinstance(games, (list, tuple)) or not 3 <= len(games) <= 20 or not all(_num(v) and 0 <= v <= 10 for v in games)):
        return None
    usual_rate, k = x["rate"][role] * work, x["games"]
    return usual_rate * (sum(games) + k) / (len(games) * usual_rate + k) * x["share"][role]


@lru_cache(maxsize=16384)
def below(key, mu, k):
    """P(at most k touchdowns)."""
    if k < 0:
        return 0.
    a = fitted()[key]["spread"]
    now = total = (1 + a * mu) ** (-1 / a)
    for i in range(1, k + 1):
        now *= (1 / a + i - 1) / i * a * mu / (1 + a * mu)
        total += now
    return min(1., total)


def over(key, mu, line):
    """P(over the line), a result on the line given back."""
    top = math.floor(line)
    under, more = below(key, mu, top - 1 if top == line else top), 1 - below(key, mu, top)
    return min(.995, max(.005, more / (more + under))) if more + under > 0 else .5


@lru_cache(maxsize=4096)
def typical(key, mu):
    was = 0.
    for k in range(20):
        now = below(key, mu, k)
        if now >= .5:
            return max(0., k - .5 + (.5 - was) / (now - was))
        was = now
    return 20.


def block(key, mu):
    return {"model": MODEL, "part": key, "mean": round(mu, 4)}


def read(b):
    """(part, mean) of a record's block, or None."""
    if not isinstance(b, dict) or b.get("model") != MODEL or b.get("part") not in fitted():
        return None
    mu = b.get("mean")
    return (b["part"], float(mu)) if _num(mu) and 0 < mu < 10 else None


def attach(rec, full, sums=None, other=None, games=None):
    """games: the player's last full games' touchdowns, newest first (workspace_listings)."""
    m, p, ev = rec["market"], rec["player"], rec["event"]
    if m["stat"] != STAT:
        return None
    key, role = f"{rec['sport']}|{STAT}|{m.get('period')}", str(p.get("role") or "").upper()
    x, avg = fitted().get(key), usual(rec.get("point_estimate"), rec.get("history"))
    if not x or avg is None or role not in WORK or "skip" in x and x["skip"][0] < avg <= x["skip"][1]:
        return None
    mu = mean(key, role, full.get((ev["id"], p["id"], WORK[role])), games)
    if mu is not None:
        rec["scout"]["period_forecast"] = block(key, mu)
    return mu
