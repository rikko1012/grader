"""cfb-yards-1: college football yards and receptions, volume times yards a play. No network request, no file read at request time.

ns-base-3 counts events and cannot forecast yards, and receptions were left out of it, so these lines showed only the average of a
player's last games. Here every line of one player and one stat, on every app, is read from one distribution:

  volume      catches, carries or attempts a game: his own games, recent ones counting more, plus `k` games of the average of his role.
  a play      yards per catch, carry or attempt: his own total over his own plays, plus `m` plays of that average.
  opponent    yards the opponent gives up against what its opponents usually gain, shrunk, raised to a fitted power, split between
              volume (gu) and yards a play (gr). His own past games are put on the same scale (adj). mis: how one-sided the game is.
  result      yards: a gamma moved left by `s` (many small games, a few big ones, losses possible), with variance a*volume + b*mean^2.
              catches: 1 + negative binomial. A box score lists a receiver only when he caught a ball, so 0 catches cannot be learned.
  projection  the middle of that distribution: half of the games above it. An average sits higher, because of the few big games.

cfb-usage-form-1 (Dec 17) moved the average itself by a ridge on usage counts, and lost to the plain average for catches. This one keeps
no regression on results: it shrinks two rates and states the whole distribution, and the projection is its middle.
"""
from __future__ import annotations

import math

VERSION = "cfb-yards-1"
KINDS = {"rec": ("rec", "rec_yds"), "rush": ("rush_att", "rush_yds"), "pass": ("pass_att", "pass_yds")}
PARTS = {"rec": ("rec",), "rec_yds": ("rec",), "rush_yds": ("rush",), "pass_yds": ("pass",),
         "rush_rec_yds": ("rush", "rec"), "pass_rush_yds": ("pass", "rush")}
GAMES = 20
LEAST = 3


def role(seen):
    """QB, RB or WR from the box scores of his last games (the stored ones carry no position). seen: stat dicts, newest first."""
    seen = seen[:GAMES]
    throws, runs, catches = (sum(k in s for s in seen) for k in ("pass_att", "rush_att", "rec"))
    if throws and throws >= .5 * len(seen) and throws >= catches:
        return "QB"
    more = sum(s.get("rush_att", 0) for s in seen) >= sum(s.get("rec", 0) for s in seen)
    return "RB" if runs and runs >= .5 * catches and more else "WR"


def component(kind, games, who, opponent, fit, rating, mismatch=0.):
    """(volume, mean yards, variance, shift) of one kind in the coming game, or None. games: newest first (volume, yards, opponent id);
    who: role()."""
    f = fit[kind]
    games = games[:GAMES]
    if len(games) < LEAST:
        return None
    vol0, per0 = f["prior"].get(who) or f["prior"]["X"]
    side = "rush" if kind == "rush" else "pass"
    sw = su = sy = 0.
    for i, (u, y, opp) in enumerate(games):
        w = 2. ** (-i / f["h"])
        o = rating(opp, side) if f["adj"] else 1.
        sw, su, sy = sw + w, su + w * u / o ** f["gu"], sy + w * y / o ** (f["gu"] + f["gr"])
    o = rating(opponent, side)
    vol = (su + f["k"] * vol0) / (sw + f["k"]) * o ** f["gu"] * math.exp(f["mis"] * mismatch)
    per = (sy + f["m"] * per0) / (su + f["m"]) * o ** f["gr"]
    mean = vol * per
    return vol, mean, f["a"] * vol + f["b"] * mean * mean, f["s"]


def _gamma_cdf(k, x):
    """Regularised lower incomplete gamma P(k, x)."""
    if x <= 0:
        return 0.
    lead = math.exp(k * math.log(x) - x - math.lgamma(k))
    if x < k + 1:
        term = total = 1. / k
        n = k
        while term > total * 1e-12:
            n += 1
            term *= x / n
            total += term
        return min(1., lead * total)
    b = x + 1 - k
    c, d = 1e300, 1. / b
    h = d
    for i in range(1, 500):
        an = -i * (i - k)
        b += 2
        d = 1. / (an * d + b or 1e-300)
        c = b + an / c or 1e-300
        step = c * d
        h *= step
        if abs(step - 1) < 1e-12:
            break
    return max(0., 1. - lead * h)


class Yards:
    """Yards as a moved gamma. at_most(y): P(result <= y) for a whole number y."""
    __slots__ = ("shape", "scale", "shift", "mean")

    def __init__(self, mean, variance, shift):
        wide = max(mean + shift, .5)
        self.mean, self.shift = mean, shift
        self.shape, self.scale = wide * wide / variance, variance / wide

    def at_most(self, y):
        return _gamma_cdf(self.shape, (y + .5 + self.shift) / self.scale)

    def middle(self):
        lo, hi = -self.shift, max(20., 4 * (self.mean + self.shift))
        for _ in range(40):
            y = (lo + hi) / 2
            if _gamma_cdf(self.shape, (y + self.shift) / self.scale) < .5:
                lo = y
            else:
                hi = y
        return max(0., (lo + hi) / 2)


class Catches:
    """1 + negative binomial: a receiver in the box score has at least one."""
    __slots__ = ("m", "r")

    def __init__(self, volume, r):
        self.m, self.r = max(volume - 1, .02), r

    def at_most(self, y):
        if y < 1:
            return 0.
        q = self.r / (self.r + self.m)
        p = total = q ** self.r
        for k in range(int(y) - 1):
            p *= (k + self.r) / (k + 1) * (1 - q)
            total += p
        return min(1., total)

    def middle(self):
        """Read between whole numbers, so that 3.4 and 3.6 catches a game are not both 3."""
        y, below = 1, 0.
        while y < 60:
            now = self.at_most(y)
            if now >= .5:
                return y - .5 + (.5 - below) / (now - below)
            y, below = y + 1, now
        return float(y)


def distribution(stat, parts, fit):
    """The one distribution of a stat from its components ({kind: component}), or None where a part is missing."""
    have = [parts.get(k) for k in PARTS[stat]]
    if any(p is None for p in have):
        return None
    if stat == "rec":
        return Catches(have[0][0], fit["rec"]["r"])
    return Yards(sum(p[1] for p in have), sum(p[2] for p in have), sum(p[3] for p in have))


def chances(dist, line):
    """(over, under, push): they add to 1, and over never rises with the line."""
    whole = float(line) == math.floor(line)
    under = dist.at_most(math.floor(line) - (1 if whole else 0))
    top = dist.at_most(math.floor(line))
    return 1. - top, under, max(0., top - under)
