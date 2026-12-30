"""nhl-first-1 and nhl-shots1p-1: the first goal of a game and first-period shots, which ns-base-3 does not forecast. From the box scores and
verified period facts the game log of the same row was just made from: no read, no network request, no file.

  ice time       a mean of his last 20 games, half as heavy every 3 games, drawn a quarter of a game to his position's average.
  events         ice time x events a minute. Events a minute: his last 40 games, half as heavy every 80, plus 400 minutes at his position's rate.
  first goal     one chance of a first goal a game, shared out by expected goals: his over the game's 6.2, or over the sum of the listed skaters
                 where that is higher. The skaters of one game never add up to more than 100%.
  shots          first period: negative binomial around the expected number.

Evidence: scripts/study_nhl_plays_1227.py (rules before the result, settings from Feb 1 - Nov 14 2026, one look at Nov 15 - Dec 26) and
scripts/check_nhl_plays_1227.py for exactly this form, which knows no opponent (branch claude/proj-nhl-study-1227). Stakes stay 0U.
SPORTS_PROJ_NHLFIRST_1227=0 and SPORTS_PROJ_NHL1P_1227=0 = the average again.
"""
from __future__ import annotations

import json
import math
import os
import time
from datetime import timedelta

PARTS = {("full_game", "first_goal_scorer"): ("SPORTS_PROJ_NHLFIRST_1227", "nhl-first-1"),
         ("first_period", "shots_on_goal"): ("SPORTS_PROJ_NHL1P_1227", "nhl-shots1p-1")}
FIELD = "sport_forecast"
POSITION = {"C": "C", "L": "W", "R": "W", "D": "D"}
MINUTES = {"C": 15.327, "W": 15.012, "D": 19.247}                        # a position's averages, games before Nov 15 2026
GOALS = {"C": .01344, "W": .015623, "D": .004062}                        # a minute
SHOTS = {"C": .033968, "W": .037055, "D": .021149}                       # a minute of the whole game, taken in the first period
GAME = 6.2                                                               # goals a game
SPREAD = 8                                                               # of first-period shots
GAMES, LEAST = 40, 5
KNOWN_AFTER = timedelta(hours=6)                                         # a game counts from 6 h after its start, as in the study
PEOPLE = 800                                                             # skaters a build forecasts at most: whole games, first start first


def enabled(key, env=None):
    return str((os.environ if env is None else env).get(PARTS[key][0], "1")).strip().lower() not in ("0", "false", "off", "no")


def _decay(values, h):
    w = [2. ** (-i / h) for i in range(len(values))]
    return sum(a * b for a, b in zip(w, values)), sum(w)


def minutes(played, pos):
    """Expected ice time. played: newest first."""
    s, n = _decay(played[:20], 3)
    return (s + .25 * MINUTES[pos]) / (n + .25)


def events(games, toi, rate):
    """games: newest first (minutes, events)."""
    y, _ = _decay([g[1] for g in games[:GAMES]], 80)
    m, _ = _decay([g[0] for g in games[:GAMES]], 80)
    return toi * (y + 400 * rate) / (m + 400)


def shot_chances(mean, top=30):
    q = SPREAD / (SPREAD + mean)
    p, out = q ** SPREAD, []
    for k in range(top):
        out.append(p)
        p *= (k + SPREAD) / (k + 1) * (1 - q)
    return out


def middle(chances):
    """The middle game, read between whole numbers."""
    below = 0.
    for y, x in enumerate(chances):
        if below + x >= .5:
            return max(0., y - .5 + (.5 - below) / x)
        below += x
    return float(len(chances) - 1)


def picked(packet, sides):
    """The chance of the side a row picks: the likelier one, or the only one offered."""
    got = {k: packet["p_" + k] for k in ("over", "under")}
    return max(v for k, v in got.items() if k in sides) if any(k in sides for k in got) else max(got.values())


class Board:
    """One build's projections. add() keeps rows, put() takes whole games in one fixed order: the same rows and games always give the same
    readings, however slow the machine is."""

    def __init__(self, as_of):
        from .identity import instant
        self.instant, self.as_of, self.people, self.rows, self.spent = instant, as_of, {}, [], 0.
        self.want = {k for k in PARTS if enabled(k)}

    def _skater(self, proof, boxes):
        """(position, [(event, minutes, goals)] newest first, preseason left out) or None."""
        cut, seen, used, pos = self.instant(proof["source_start"]) - KNOWN_AFTER, [], set(), None
        for g in sorted(boxes, key=lambda g: self.instant(g["start"]), reverse=True):
            c, s, eid = g.get("context") or {}, g.get("stats") or {}, g["event_id"]
            if (g.get("scope") != "full_game" or g.get("player_id") != proof["player_id"] or eid == proof["event_id"] or eid in used
                    or c.get("role") != "skater" or not c.get("completed") or c.get("did_not_play") or self.instant(g["start"]) > cut
                    or eid.rsplit(":", 1)[-1][4:6] == "01" or not all(type(s.get(k)) in (int, float) and math.isfinite(s[k]) for k in ("minutes", "goals"))
                    or s["minutes"] <= 0):
                continue
            used.add(eid)
            pos = pos or POSITION.get(c.get("position"))
            seen.append((eid, s["minutes"], s["goals"]))
        return (pos, seen[:GAMES]) if pos and len(seen) >= LEAST else None

    def add(self, row, proof, boxes, values):
        """After the row got its log. boxes: his full games; values: the verified facts of this very stat ({event_id, value}). A row this cannot
        forecast, and one without its own link to this skater and game, keeps what it has."""
        o, link = row["offer"], row.get("link") or {}
        key, line = (o.get("scope"), o.get("stat")), o.get("line")
        if (key not in self.want or o.get("variant") != "standard" or "forecast" in row or row.get("price_ladder_only") or type(line) not in (int, float)
                or line < 0 or line % 1 != .5 or key[1] == "first_goal_scorer" and line != .5):
            return
        began = time.perf_counter()
        try:
            who = pid, eid = proof["player_id"], proof["event_id"]
            if (link.get("player_id"), link.get("event_id")) != who:
                return
            if who not in self.people:
                self.people[who] = self._skater(proof, boxes(pid))
            shots = {g["event_id"]: g["value"] for g in values} if key[1] == "shots_on_goal" else None
            if self.people[who]:
                self.rows.append((self.instant(proof["source_start"]).timestamp(), eid, pid, *key, line, str(row.get("row_id")), len(self.rows), row, shots))
        except (KeyError, TypeError, ValueError, ArithmeticError, OSError):
            pass
        finally:
            self.spent += time.perf_counter() - began

    def _first(self, rows):
        """{skater: chance of the first goal} for one game: every listed skater counts, on whichever app."""
        mean = {}
        for x in rows:
            if x[4] == "first_goal_scorer" and x[2] not in mean:
                pos, seen = self.people[x[2], x[1]]
                mean[x[2]] = events([g[1:] for g in seen], minutes([g[1] for g in seen], pos), GOALS[pos])
        whole = max(GAME, sum(mean[p] for p in sorted(mean)))
        return {p: math.floor(1e6 * m / whole * (1 - math.exp(-whole))) / 1e6 for p, m in mean.items()}

    def _packet(self, x, first):
        _, eid, pid, scope, stat, line, _, _, _, shots = x
        pos, seen = self.people[pid, eid]
        if stat == "first_goal_scorer":
            over = mid = first[pid]
            n = len(seen)
        else:
            games = [(m, shots[e]) for e, m, _ in seen if e in shots]
            if len(games) < LEAST:
                return None
            n, mean = len(games), events(games, minutes([g[1] for g in seen], pos), SHOTS[pos])
            p = shot_chances(mean)
            over = 1 - sum(p[:math.floor(line) + 1])
            mid = mean if (mean > line) == (over > .5) else middle(p)      # an average across the line from the pick: the middle game
        over = round(min(.999, max(.001, over)), 6) if stat != "first_goal_scorer" else over
        return {"model": PARTS[scope, stat][1], "at": self.as_of, "stat": stat, "scope": scope, "line": line, "projection": round(mid, 3), "games": n,
                "p_over": over, "p_under": round(1 - over, 6), "p_push": 0.}

    def put(self, room, metrics=None, rows=()):
        """After every log has its place. Only a row that carries its own log of the same skater and game. rows: the whole board; a first period
        that says more shots than ns-base-3 says for the whole game stays away. Each packet names the highest chance of a pick over all standard
        lines of its prop: the web side withholds a whole prop that says more than an unproven part may (workspace_points.UNPROVEN_LIMIT)."""
        began, made, games, taken, whole = time.perf_counter(), 0, {}, 0, {}
        for r in rows:
            if "forecast" in r and (r["offer"].get("scope"), r["offer"].get("stat")) == ("full_game", "shots_on_goal"):
                who, mid = r.get("identity") or {}, (r["forecast"] or {}).get("projection")
                if type(mid) in (int, float):
                    who = who.get("player_id"), who.get("event_id")
                    whole[who] = min(mid, whole.get(who, mid))
        for x in sorted(self.rows, key=lambda x: x[:8]):
            games.setdefault((x[0], x[1]), []).append(x)
        for rows in games.values():
            taken += len({x[2] for x in rows})
            if taken > PEOPLE:                              # this game and all later ones wait together
                break
            first, ready, top = self._first(rows), [], {}
            for x in rows:
                row, log = x[8], x[8].get("research_log") or {}
                if (log.get("player_id"), log.get("event_id"), log.get("scope"), log.get("stat")) != (x[2], x[1], x[3], x[4]):
                    continue
                packet = self._packet(x, first)
                if packet and not (x[4] == "shots_on_goal" and packet["projection"] > whole.get((x[2], x[1]), math.inf)):
                    prop = x[2], x[3], x[4]
                    top[prop] = max(top.get(prop, 0.), picked(packet, row["offer"].get("sides") or ()))
                    ready.append((row, packet, prop))
            for row, packet, prop in ready:
                packet["top"] = round(top[prop], 6)
                cost = len(json.dumps(packet).encode()) + len(FIELD) + 6
                if cost <= room:
                    row[FIELD] = packet
                    room -= cost
                    made += 1
        self.spent += time.perf_counter() - began
        if metrics is not None and self.rows:
            metrics["nhl_plays"], metrics["nhl_plays_ms"] = made, int(1000 * self.spent)
        return room
