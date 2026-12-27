"""College football touchdowns, quarter and half lines, longest plays and kicking, from the same shrunk rates as cfb-yards-1. Pure formulas:
no network request, no file. Not connected to any board until a stat has passed scripts/study_cfb_plays_1227.py.

  touchdowns     expected number = volume x touchdowns a play (own total plus `m` plays of his role's average) x the opponent's touchdowns
                 allowed ^ g x exp(mis x mismatch). Result: negative binomial. Rushing and receiving expectations add up.
  first scorer   one chance of a first touchdown per game, shared out: a player's expectation over the game's, never less than the sum of
                 the listed players' expectations. The players of one game can therefore never add up to more than 100%.
  first quarter, first half    the full-game volume times one share per kind and period (shrunk all the way to the league's share); the
                 number of plays is negative binomial, zero possible, and the yards of n plays are a gamma moved left by n x d.
  longest play   the largest of n plays of that same size distribution.
  kicking        field goals and extra points are two negative binomials; points are 3 x one + the other.
"""
import math

from .cfb_yards import GAMES, LEAST, Catches, _gamma_cdf

TD = {"rush": ("rush_att", "rush_td"), "rec": ("rec", "rec_td"), "pass": ("pass_att", "pass_td")}


def rate(games, prior, f, allowed=1., mismatch=0.):
    """(plays a game, touchdowns expected). games: newest first (plays, touchdowns)."""
    games = games[:GAMES]
    if len(games) < LEAST:
        return None
    v0, t0 = prior
    sw = su = st = 0.
    for i, (u, t) in enumerate(games):
        w = 2. ** (-i / f["h"])
        sw, su, st = sw + w, su + w * u, st + w * t
    vol = (su + f["k"] * v0) / (sw + f["k"])
    return vol, vol * (st + f["m"] * t0) / (su + f["m"]) * allowed ** f["g"] * math.exp(f["mis"] * mismatch)


def nb(mean, r, top=60):
    """Chances of 0, 1, 2 ... of a negative binomial."""
    mean = max(mean, 1e-6)
    q = r / (r + mean)
    p, out = q ** r, []
    for k in range(top):
        out.append(p)
        p *= (k + r) / (k + 1) * (1 - q)
    return out


def first_scorers(expected, game, offence):
    """{player: chance of the game's first touchdown}. expected: {player: his expectation}; game: the game's; offence: the share of first
    touchdowns that a runner or receiver scores."""
    whole = max(game, sum(expected.values()), 1e-9)
    some = (1 - math.exp(-whole)) * offence
    return {p: x / whole * some for p, x in expected.items()}


class Counts:
    """A count with given chances."""
    __slots__ = ("p", "mean")

    def __init__(self, p):
        self.p, self.mean = p, sum(i * x for i, x in enumerate(p))

    def at_most(self, y):
        return min(1., sum(self.p[:int(y) + 1])) if y >= 0 else 0.

    def middle(self):
        """Read between whole numbers."""
        below = 0.
        for y, x in enumerate(self.p):
            if below + x >= .5:
                return max(0., y - .5 + (.5 - below) / x)
            below += x
        return float(len(self.p) - 1)


class Span:
    """Yards of a quarter or a half: a random number of plays, each of the same kind of size."""
    __slots__ = ("n", "per", "c", "d", "mean")

    def __init__(self, plays, per, r, c, d):
        self.n, self.per, self.c, self.d, self.mean = nb(plays, r, 45), max(per, .3), c, d, plays * max(per, .3)

    def _below(self, y):
        scale = (self.per + self.d) / self.c
        return (self.n[0] if y >= 0 else 0.) + sum(p * _gamma_cdf(n * self.c, (y + n * self.d) / scale) for n, p in enumerate(self.n) if n and p > 1e-9)

    def at_most(self, y):
        return min(1., self._below(y + .5))

    def middle(self):
        lo, hi = -.5, max(15., 5 * self.mean)
        for _ in range(36):
            y = (lo + hi) / 2
            if self._below(y) < .5:
                lo = y
            else:
                hi = y
        return max(0., (lo + hi) / 2)


class Longest:
    """The longest of at least one play."""
    __slots__ = ("n", "per", "c", "d", "mean")

    def __init__(self, volume, per, r, c, d):
        x = Catches(volume, r)
        self.n, self.per, self.c, self.d, self.mean = nb(x.m, x.r, 45), max(per, .3), c, d, None

    def _below(self, y):
        f = _gamma_cdf(self.c, (y + self.d) / ((self.per + self.d) / self.c))
        return sum(p * f ** (n + 1) for n, p in enumerate(self.n))

    def at_most(self, y):
        return min(1., self._below(y + .5))

    def middle(self):
        lo, hi = -self.d, 120.
        for _ in range(36):
            y = (lo + hi) / 2
            if self._below(y) < .5:
                lo = y
            else:
                hi = y
        return max(0., (lo + hi) / 2)


def kicks(games, prior, f, mismatch=0.):
    """(field goals, extra points) expected. games: newest first (field goals, extra points)."""
    games = games[:GAMES]
    if len(games) < LEAST:
        return None
    w = [2. ** (-i / f["h"]) for i in range(len(games))]
    fg, xp = [(sum(a * g[j] for a, g in zip(w, games)) + f["k"] * prior[j]) / (sum(w) + f["k"]) for j in (0, 1)]
    return fg * math.exp(f["mf"] * mismatch), xp * math.exp(f["mx"] * mismatch)


def points(fg, xp, r):
    a, b = nb(fg, r[0], 12), nb(xp, r[1], 25)
    out = [0.] * (3 * len(a) + len(b))
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            out[3 * i + j] += x * y
    return out
