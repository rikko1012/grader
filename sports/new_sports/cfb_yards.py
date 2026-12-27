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

Evidence (scripts/study_cfb_yards_1227.py, study_cfb_catches_1227.py: rules committed before each result). Settings from games before
Nov 1, tested on Nov 1 - Dec 26, regular players, error averaged over 300+ games, against the average members saw (history-p1):
  rushing yards              1,687 player games, missed by 28.2 instead of 30.2: -2.0 [-2.6, -1.4]
  receiving yards            2,507 player games, missed by 23.8 instead of 24.9: -1.1 [-1.7, -0.5] (second look, 99% interval)
  rushing + receiving yards    914 player games, missed by 34.7 instead of 37.5: -2.9 [-4.3, -1.5] (second look, 99% interval)
Catches (-0.02 [-0.04, 0.01]), passing yards (-0.3 [-2.7, 2.1]) and passing + rushing yards (-1.7 [-3.9, 0.6]) are no better than the average
and keep it. An average times one constant does as well for receiving yards; what it cannot give is a chance for a line. Not proven
against settled lines. Stakes stay 0U. SPORTS_PROJ_CFBYARDS_1227=0 = the average again.
"""
from __future__ import annotations

import functools
import json
import math
import os
import time
from datetime import timedelta
from pathlib import Path

VERSION = "cfb-yards-1"
KINDS = {"rec": ("rec", "rec_yds"), "rush": ("rush_att", "rush_yds"), "pass": ("pass_att", "pass_yds")}
PARTS = {"rec": ("rec",), "rec_yds": ("rec",), "rush_yds": ("rush",), "pass_yds": ("pass",),
         "rush_rec_yds": ("rush", "rec"), "pass_rush_yds": ("pass", "rush")}
ATTACHED = ("rush_yds", "rec_yds", "rush_rec_yds")                      # the stats that passed; the others keep the average
GAMES = 20
LEAST = 3
PULL = .46                                                               # = cfb_role.PULL: the shown log-odds are drawn to 50%
KNOWN_AFTER = timedelta(hours=24)                                        # a game counts from a day after its start, as in the study
FIELD = "sport_forecast"
SECONDS = .6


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


def shown(dist, line):
    """The member's chances: a push keeps its own chance, the decided rest is drawn to even."""
    over, under, push = chances(dist, line)
    p = min(.999, max(.001, over / max(1e-9, over + under)))
    z = PULL * math.log(p / (1 - p))
    p = (1 - push) / (1 + math.exp(-z))
    return {"p_over": round(p, 6), "p_under": round(1 - push - p, 6), "p_push": round(push, 6)}


def enabled(env=None):
    return str((os.environ if env is None else env).get("SPORTS_PROJ_CFBYARDS_1227", "1")).strip().lower() not in ("0", "false", "off", "no")


@functools.lru_cache(maxsize=1)
def model():
    doc = json.loads(Path(__file__).with_name("cfb_yards_1227.json").read_text(encoding="utf-8"))
    if doc["version"] != VERSION:
        raise ValueError("cfb yards numbers")
    return doc


class Board:
    """One build's projections. Reads nothing: the games are the ones the game log of the same row was just made from."""
    name = "cfb_yards"

    def __init__(self, as_of):
        from .identity import instant
        self.instant, self.as_of, self.people, self.found, self.spent = instant, as_of, {}, [], 0.

    def _seen(self, pid, eid, start, prior):
        """[(box numbers, opponent id)] of the games known a day before the start, newest first."""
        cut, seen, used = self.instant(start) - KNOWN_AFTER, [], set()
        for g in sorted(prior, key=lambda g: self.instant(g["start"]), reverse=True):
            c = g.get("context") or {}
            if (g.get("scope") != "full_game" or not c.get("completed") or c.get("did_not_play") or g["event_id"] == eid
                    or g["event_id"] in used or g.get("player_id") != pid or self.instant(g["start"]) > cut):
                continue
            used.add(g["event_id"])
            seen.append((g["stats"], str(c.get("opponent_id") or "")))
        return seen

    def _games(self, pid, eid, start, prior):
        """(role, {kind: games}): plain numbers, the boxes themselves are not kept."""
        seen = self._seen(pid, eid, start, prior)
        number = lambda v: type(v) in (int, float) and math.isfinite(v)
        return role([s for s, _ in seen]), {k: [(s[u], s[y], o) for s, o in seen if number(s.get(u)) and number(s.get(y))][:GAMES]
                                            for k, (u, y) in KINDS.items()}

    def add(self, row, proof, prior):
        """Before the row's log is stored. A row this cannot forecast keeps the average."""
        o = row["offer"]
        stat = o["stat"]
        if (stat not in ATTACHED or o.get("scope") != "full_game" or o.get("variant") != "standard" or "forecast" in row
                or self.spent >= SECONDS or type(o.get("line")) not in (int, float)):
            return
        began = time.perf_counter()
        try:
            pid, eid = proof["player_id"], proof["event_id"]
            if (pid, eid) not in self.people:
                self.people[pid, eid] = self._games(pid, eid, proof["source_start"], prior(pid)), {}
            (who, games), made = self.people[pid, eid]
            if stat not in made:
                doc = model()
                teams, fit = doc["teams"], doc["fit"]
                own, opp = teams.get(str(proof.get("team_id")), (1., 0.)), str(proof.get("opponent_id") or "")
                mismatch = own[1] - teams.get(opp, (1., 0.))[1] if opp in teams and str(proof.get("team_id")) in teams else 0.
                rating = lambda t, side: teams.get(t, (1., 0.))[0] if side == "rush" else 1.
                parts = {k: component(k, games[k], who, opp, fit, rating, mismatch) for k in PARTS[stat]}
                dist = distribution(stat, parts, fit)
                made[stat] = dist and (dist, round(dist.middle(), 2), min(len(games[k]) for k in PARTS[stat]))
            if made[stat]:
                dist, middle, n = made[stat]
                self.found.append((row, pid, eid, {"model": VERSION, "at": self.as_of, "stat": stat, "line": o["line"],
                                                   "projection": middle, "games": n, **shown(dist, o["line"])}))
        except (KeyError, TypeError, ValueError, ArithmeticError, OSError):
            pass
        finally:
            self.spent += time.perf_counter() - began

    def put(self, room, metrics=None):
        """After every log has its place. Only a row that carries its own log of the same player and game."""
        n = 0
        for row, pid, eid, packet in self.found:
            log = row.get("research_log") or {}
            cost = len(json.dumps(packet).encode()) + len(FIELD) + 6
            if (cost > room or (log.get("player_id"), log.get("event_id"), log.get("stat")) != (pid, eid, packet["stat"])
                    or log.get("scope", "full_game") != packet.get("scope", "full_game")):
                continue
            row[FIELD] = packet
            room -= cost
            n += 1
        if metrics is not None and self.found:
            metrics[self.name], metrics[self.name + "_ms"] = n, int(1000 * self.spent)
        return room
