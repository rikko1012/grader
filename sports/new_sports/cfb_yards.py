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
ATTACHED = ("rush_yds", "rec_yds")                                      # the stats that passed; the others keep the average
USUAL = 20                                                               # an average under this stays: there it was the closer number (rushing by .82 yards, receiving by .36)
GAMES = 20
LEAST = 3
PULL = .46                                                               # = cfb_role.PULL: the shown log-odds are drawn to 50%
KNOWN_AFTER = timedelta(hours=24)                                        # a game counts from a day after its start, as in the study
FIELD = "sport_forecast"
PEOPLE = 600                                                             # players a build forecasts at most (200 on Dec 27): whole games, first start first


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


def picked(packet, sides):
    """The chance of the side a row picks: the likelier one, or the only one offered."""
    decided = 1 - packet["p_push"]
    got = {k: packet["p_" + k] / decided for k in ("over", "under")}
    return max(v for k, v in got.items() if k in sides) if any(k in sides for k in got) else max(got.values())


def with_top(made, whole=lambda prop: None):
    """made: [(prop, packet, sides)]. Each packet learns the highest chance of a pick over all standard lines of its prop, on whichever app:
    the web side withholds a whole prop that says more than an unproven part may (workspace_points.UNPROVEN_LIMIT).
    whole: the prop a period is a part of. Where that one keeps the average the period does too, or it could say more than its game."""
    top = {}
    for prop, packet, sides in made:
        top[prop] = max(top.get(prop, 0.), picked(packet, sides))
    for prop, packet, _ in made:
        packet["top"] = round(max(top[prop], top.get(whole(prop), 0.)), 6)


class Board:
    """One build's projections. Reads nothing: the games are the ones the game log of the same row was just made from. No clock decides
    what gets one: add() only keeps the rows, put() takes whole games in one fixed order up to PEOPLE players. So the same rows and boxes
    always give the same readings, on a slow machine as on a fast one."""
    name = "cfb_yards"

    def __init__(self, as_of):
        from .identity import instant
        self.instant, self.as_of, self.people, self.rows, self.spent = instant, as_of, {}, [], 0.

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

    def _person(self, proof, seen):
        """What the formulas need of one player: plain numbers, the boxes themselves are not kept."""
        number = lambda v: type(v) in (int, float) and math.isfinite(v)
        teams, own, opp = model()["teams"], str(proof.get("team_id") or ""), str(proof.get("opponent_id") or "")
        return {"role": role([s for s, _ in seen]), "opp": opp, "made": {},
                "mis": teams[own][1] - teams[opp][1] if own in teams and opp in teams else 0.,
                "games": {k: [(s[u], s[y], o) for s, o in seen if number(s.get(u)) and number(s.get(y))][:GAMES] for k, (u, y) in KINDS.items()}}

    def _whole(self, prop):
        return None

    def _wants(self, o):
        return o.get("scope") == "full_game" and o["stat"] in ATTACHED

    def _usual(self, row):
        """The average is one this forecast beat."""
        return ((row.get("research_log") or {}).get("point") or {}).get("projection", 0) >= USUAL

    def add(self, row, proof, prior):
        """After the row got its log. A row this cannot forecast keeps the average."""
        o = row["offer"]
        if not self._wants(o) or not self._usual(row) or o.get("variant") != "standard" or "forecast" in row or type(o.get("line")) not in (int, float):
            return
        began = time.perf_counter()
        try:
            key = pid, eid = proof["player_id"], proof["event_id"]
            if key not in self.people:
                self.people[key] = self._person(proof, self._seen(pid, eid, proof["source_start"], prior(pid)))
            self.rows.append((self.instant(proof["source_start"]).timestamp(), eid, pid, o["scope"], o["stat"], o["line"], str(row.get("row_id")), len(self.rows), row))
        except (KeyError, TypeError, ValueError, ArithmeticError, OSError):
            pass
        finally:
            self.spent += time.perf_counter() - began

    def _packet(self, p, eid, pid, scope, stat, line):
        """The row's numbers, or None."""
        if stat not in p["made"]:
            doc = model()
            rating = lambda t, side: doc["teams"].get(t, (1., 0.))[0] if side == "rush" else 1.
            parts = {k: component(k, p["games"][k], p["role"], p["opp"], doc["fit"], rating, p["mis"]) for k in PARTS[stat]}
            dist = distribution(stat, parts, doc["fit"])
            p["made"][stat] = dist and (dist, round(dist.middle(), 2), min(len(p["games"][k]) for k in PARTS[stat]))
        if not p["made"][stat]:
            return None
        dist, middle, n = p["made"][stat]
        return {"model": VERSION, "at": self.as_of, "stat": stat, "line": line, "projection": middle, "games": n, **shown(dist, line)}

    def put(self, room, metrics=None):
        """After every log has its place. Only a row that carries its own log of the same player and game."""
        began, n, games, taken = time.perf_counter(), 0, {}, 0
        for x in sorted(self.rows, key=lambda x: x[:8]):
            games.setdefault((x[0], x[1]), []).append(x)
        for (_, eid), rows in games.items():
            taken += len({x[2] for x in rows})
            if taken > PEOPLE:                              # this game and all later ones wait together
                break
            made = []
            for _, _, pid, scope, stat, line, _, _, row in rows:
                try:
                    packet = self._packet(self.people[pid, eid], eid, pid, scope, stat, line)
                except (KeyError, TypeError, ValueError, ArithmeticError, OSError):
                    packet = None
                log = row.get("research_log") or {}
                if not packet or ((log.get("player_id"), log.get("event_id"), log.get("stat"), log.get("scope", "full_game")) != (pid, eid, stat, scope)):
                    continue
                made.append(((pid, scope, stat), packet, row))
            with_top([(prop, packet, row["offer"].get("sides") or ()) for prop, packet, row in made], self._whole)
            for _, packet, row in made:
                cost = len(json.dumps(packet).encode()) + len(FIELD) + 6
                if cost <= room:
                    row[FIELD] = packet
                    room -= cost
                    n += 1
        self.spent += time.perf_counter() - began
        if metrics is not None and self.rows:
            metrics[self.name], metrics[self.name + "_ms"] = n, int(1000 * self.spent)
        return room
