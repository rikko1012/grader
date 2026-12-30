"""College football touchdowns, quarter and half lines, longest plays and kicking, from the same shrunk rates as cfb-yards-1. Pure formulas:
no network request, no file read at request time.

  touchdowns     expected number = volume x touchdowns a play (own total plus `m` plays of his role's average) x the opponent's touchdowns
                 allowed ^ g x exp(mis x mismatch). Result: negative binomial. Rushing and receiving expectations add up.
  first scorer   one chance of a first touchdown per game, shared out: a player's expectation over the game's, never less than the sum of
                 the listed players' expectations. The players of one game can therefore never add up to more than 100%.
  first quarter, first half    the full-game volume times one share per kind and period (shrunk all the way to the league's share); the
                 number of plays is negative binomial, zero possible, and the yards of n plays are a gamma moved left by n x d.
  longest play   the largest of n plays of that same size distribution.
  kicking        field goals and extra points are two negative binomials; points are 3 x one + the other.

Evidence (scripts/study_cfb_plays_1227.py, rules committed before the first result; settings from Sept 12 - Oct 31, tested once on
Nov 1 - Dec 26, 99% intervals grouped by game). PASSED and shown: anytime touchdown, first scorer, first-half receiving and rushing
touchdowns, first-half rushing yards. PASSED and still not shown, after an independent check on regular players: first-quarter catches (said
41%, came true 34%) and first-quarter rushing yards (46.0% and 39.7%). First-half rushing yards had 49.1% and 44.7%. FAILED and not shown: first-quarter touchdowns, first-half
throwing touchdowns, quarter and half passing and receiving yards, first-half catches, longest plays, kicking: no better than how often the
player passed such a line before, or not honest enough about the chance. Not proven against settled lines. Stakes stay 0U.
SPORTS_PROJ_CFBTD_1227=0 and SPORTS_PROJ_CFBPERIODS_1227=0 = the average again.
"""
from __future__ import annotations

import functools
import json
import math
import os
from pathlib import Path

from . import cfb_yards as cy
from .cfb_yards import GAMES, LEAST, Catches, _gamma_cdf

PARTS = {"td": ("SPORTS_PROJ_CFBTD_1227", "cfb-td-1", {("full_game", "rush_rec_td"), ("full_game", "first_td_scorer"),
                                                     ("first_half", "rec_td"), ("first_half", "rush_td")}),
         "span": ("SPORTS_PROJ_CFBPERIODS_1227", "cfb-span-1", {("first_half", "rush_yds")})}
# an average under this stays: for this one the study's regular players begin here, and under it the chance was no better than the player's
# own record. The touchdown lines were better for everyone.
USUAL = {("first_half", "rush_yds"): 8}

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
        return (self.n[0] if y >= 0 else 0.) + sum(p * _gamma_cdf(n * self.c, (y + n * self.d) / scale) for n, p in enumerate(self.n) if n and p > 1e-7)

    def at_most(self, y):
        return min(1., self._below(y + .5))

    def middle(self):
        lo, hi = -.5, max(15., 5 * self.mean)
        for _ in range(20):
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


@functools.lru_cache(maxsize=1)
def model():
    doc = json.loads(Path(__file__).with_name("cfb_plays_1227.json").read_text(encoding="utf-8"))
    if doc["version"] != "cfb-plays-1227":
        raise ValueError("cfb plays numbers")
    return doc


def enabled(part, env=None):
    return str((os.environ if env is None else env).get(PARTS[part][0], "1")).strip().lower() not in ("0", "false", "off", "no")


class Board(cy.Board):
    """One build's touchdown and period projections, from the same boxes as cfb-yards-1. A period never says more than the whole game."""
    name = "cfb_plays"

    def __init__(self, as_of):
        super().__init__(as_of)
        self.want = {k: part for part, (_, _, stats) in PARTS.items() if enabled(part) for k in stats}
        self.shares = {}

    def _whole(self, prop):
        pid, scope, stat = prop
        return (pid, "full_game", "rush_rec_td") if scope != "full_game" and stat.endswith("_td") else None

    def _wants(self, o):
        return (o.get("scope"), o["stat"]) in self.want and (o["stat"] != "first_td_scorer" or o.get("line") == .5)

    def _usual(self, row):
        o = row["offer"]
        return ((row.get("research_log") or {}).get("point") or {}).get("projection", 0) >= USUAL.get((o["scope"], o["stat"]), 0)

    def _person(self, proof, seen):
        number = lambda v: type(v) in (int, float) and math.isfinite(v)
        acts = [s for s, _ in seen if any(number(s.get(k)) for k in ("rush_att", "rec", "pass_att"))][:GAMES]
        return dict(super()._person(proof, seen), n=len(seen), own=str(proof.get("team_id") or ""),
                    kind={k: [(s[u], s[t]) for s, _ in seen if number(s.get(u)) and number(s.get(t))][:GAMES] for k, (u, t) in TD.items() if k != "pass"},
                    any={k: [(s.get(u) or 0, s.get(t) or 0) for s in acts] for k, (u, t) in TD.items() if k != "pass"})

    def _expected(self, p, kind, which):
        doc = model()
        f = doc[which][kind]
        allowed = doc["teams"].get(p["opp"], (1., 1., 1., 1.))[3 if kind == "rush" else 1]
        got = rate(p[which][kind], f["prior"].get(p["role"]) or f["prior"]["X"], f, allowed, p["mis"])
        return got and got[1]

    def _make(self, p, scope, stat):
        """(distribution, projection, games, whole-game distribution or None), or None."""
        doc = model()
        if p["n"] < LEAST:
            return None
        if scope == "full_game":
            parts = [self._expected(p, k, "any") for k in ("rush", "rec")]
            return None if None in parts else (Counts(nb(sum(parts), doc["any_r"])), sum(parts), len(p["any"]["rush"]), None)
        kind = "rec" if stat.startswith("rec") else "rush"
        if stat.endswith("_td"):
            m, whole = self._expected(p, kind, "kind"), self._get(p, "full_game", "rush_rec_td")
            if m is None or whole is None:
                return None
            m = min(m * doc["half"][kind]["s"], whole[1])
            return Counts(nb(m, doc["half"][kind]["r"])), m, len(p["kind"][kind]), whole
        power, f = cy.model(), doc["span"][f"{kind}:{scope}"]
        x = cy.component(kind, p["games"][kind], p["role"], p["opp"], power["fit"],
                         lambda t, side: power["teams"].get(t, (1., 0.))[0] if side == "rush" else 1., p["mis"])
        if x is None:
            return None
        dist = Counts(nb(x[0] * f["s"], f["r"])) if stat == "rec" else Span(x[0] * f["s"], x[1] / x[0] * f["y"], f["r"], f["c"], f["d"])
        whole = self._get(p, "first_half", stat)[0] if scope == "q1" and stat == "rush_yds" else cy.distribution(stat, {kind: x}, power["fit"])
        return dist, min(dist.middle(), whole.middle()), len(p["games"][kind]), whole

    def _get(self, p, scope, stat):
        if (scope, stat) not in p["made"]:
            p["made"][scope, stat] = self._make(p, scope, stat)
        return p["made"][scope, stat]

    @staticmethod
    def _typical(got, line):
        """The expected number, or where it lies across the line from the likelier side (0.6 at 0.5, no touchdown in most games) the middle
        game, as the board shows every other average (grade_every._fits)."""
        dist, mean = got[:2]
        return mean if (mean > line) == (cy.chances(dist, line)[0] > .5) else dist.middle()

    def _share(self, eid, pid):
        """Every listed player of the game counts, on whichever app he is listed."""
        if eid not in self.shares:
            doc, expected, p = model(), {}, None
            for x in self.rows:
                if x[1] == eid and x[4] == "first_td_scorer":
                    p = self.people[x[2], eid]
                    got = self._get(p, "full_game", "rush_rec_td")
                    if got:
                        expected[x[2]] = got[1]
            a, b = (doc["teams"].get(t, (1., 1., 1., 1.)) for t in (p["own"], p["opp"]))
            game = sum(doc["game"][k] * (a[i] * b[i + 1] + b[i] * a[i + 1]) for k, i in (("pass", 0), ("rush", 2)))
            self.shares[eid] = first_scorers(dict(sorted(expected.items())), game, doc["first"])
        return self.shares[eid].get(pid)

    def _packet(self, p, eid, pid, scope, stat, line):
        part, push = self.want[scope, stat], 0.
        if stat == "first_td_scorer":
            got, chance = self._get(p, "full_game", "rush_rec_td"), self._share(eid, pid)
            if chance is None:
                return None
            over = mid = math.floor(1e6 * min(chance, cy.chances(got[0], .5)[0])) / 1e6       # rounded down: the game's sum stays within 100%
        else:
            got = self._get(p, scope, stat)
            if not got or got[1] < .05 and part == "span":
                return None
            dist, mid, _, whole = got
            if part == "span":
                x = cy.shown(dist, line)
                over, push = min(x["p_over"], cy.shown(whole, line)["p_over"]), x["p_push"]
            else:
                over, _, push = cy.chances(dist, line)
                mid = self._typical(got, line)
                if whole:
                    over, mid = min(over, cy.chances(whole[0], line)[0]), min(mid, self._typical(whole, line))
                over = min(.999 * (1 - push), max(.001, over))
        over = round(over, 6)
        return {"model": PARTS[part][1], "at": self.as_of, "stat": stat, "scope": scope, "line": line, "projection": round(mid, 3 if part == "td" else 2),
                "games": got[2], "p_over": over, "p_under": round(1 - push - over, 6), "p_push": round(push, 6)}
