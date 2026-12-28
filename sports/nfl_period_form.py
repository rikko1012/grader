"""Review a few missing NFL period observations after the ordinary pass.

No network or second database walk. Keep a small number of compressed logs
from that same read and discard them after the optional publication step.
"""
from collections import defaultdict
import json
import time
import zlib

from history_point import nfl_ladder_periods as wire, nfl_period_form as form, offer_stats
from . import listed_stats as scores, research_periods
from .games import store

PACKED_LIMIT = 600_000
WIRE_LIMIT = 64_000
BUDGET = .075


def _roles(play):
    out = defaultdict(list)
    for p in json.loads(play["athletes"]):
        out[p["role"]].append(p["id"])
    return out


def _require(check):
    if not check:
        raise ValueError("period evidence disagrees")


def _touchdowns(plays, pid, team, opp, box):
    """Yardage can be ambiguous after a fumble. Count only scored TD plays."""
    observed = False
    count = [0, 0]
    early = 0
    for p in plays:
        kind = p["type"] or ""
        scored = kind in ("Passing Touchdown", "Rushing Touchdown")
        if not scored and ("Touchdown" in kind or str(p.get("scoring_type")).lower() == "touchdown"):
            scorer = _roles(p)["scorer"]
            _require(len(scorer) == 1 and pid not in scorer)
        if kind not in (*scores.RAN, *scores.RECEIVED):
            continue
        roles = _roles(p)
        slot = int(kind in scores.RECEIVED)
        who = roles["receiver" if slot else "rusher"]
        if not scored:
            _require(p["scoring"] == 0 and not roles["scorer"] and not p.get("scoring_type"))
        elif p["offense_id"] == team or pid in roles["scorer"] or pid in who:
            _require(p["scoring"] == 1 and not p["penalty"] and len(who) == 1
                     and roles["scorer"] == who and not roles["lateral"] and not roles["penalized"])
        if pid not in who:
            continue
        _require(who == [pid] and p["team_id"] == p["offense_id"] == team and p["defense_id"] == opp)
        if p["period"] <= 2 and not p["penalty"] and not roles["penalized"] and not roles["lateral"]:
            observed = True
        if scored:
            count[slot] += 1
            early += p["period"] <= 2
    _require(observed and all(scores.number(box[k]) and 0 <= box[k] == int(box[k]) for k in
                              ("rush_att", "rec", "rush_td", "rec_td", "rush_rec_td"))
             and [box["rush_td"], box["rec_td"]] == count
             and sum(count) == box["rush_rec_td"] and count[0] <= box["rush_att"]
             and count[1] <= box["rec"] and box["rush_att"] + box["rec"] > 0)
    return {"first_half": (early, None)}


def _passer(plays, pid, team, opp, box, witnesses, prior):
    """One ordinary pick and one pick returned, fumbled and lost by a defender.

    The terminal play's net yards are never used. Both defenders and the
    offensive recoverer must independently reconcile with this final box.
    """
    passes, caught, picks, hidden = [], [], [], []
    other_returns = set()
    for p in plays:
        kind = p["type"]
        if kind not in scores.THROWN and "Fumble" not in (kind or ""):
            continue
        roles = _roles(p)
        if pid not in roles["passer"]:
            if "Interception" in kind or "Fumble" in kind:
                other_returns.update(roles["passDefender"] + roles["returner"])
            continue
        _require(roles["passer"] == [pid] and p["team_id"] == p["offense_id"] == team
                 and p["defense_id"] == opp and not p["penalty"] and not roles["penalized"])
        passes.append(p)
        if kind in scores.RECEIVED:
            caught.append(p)
        elif kind != "Pass Incompletion":
            _require(kind in ("Fumble Recovery (Opponent)", "Pass Interception Return")
                     and not p["scoring"] and not p.get("scoring_type")
                     and not any(roles[k] for k in ("scorer", "kicker", "punter", "rusher", "receiver", "lateral")))
            defender, = roles["passDefender"]
            _require(roles["returner"] == [defender] and witnesses[defender][:3] == (opp, team, 1))
            picks.append(defender)
            if kind == "Fumble Recovery (Opponent)":
                recoverer, = roles["recoverer"]
                _require(roles["fumbler"] == [defender] and witnesses[defender][3] == 1
                         and witnesses[recoverer][:2] == (team, opp) and witnesses[recoverer][4] == 1
                         and len({pid, defender, recoverer}) == 3)
                hidden.append(p["play_id"])
    _require(len(hidden) == 1 and len(set(picks)) == len(picks) == box["pass_int"] == 2
             and other_returns.isdisjoint(picks)
             and len(passes) == box["pass_att"] and len(caught) == box["pass_cmp"]
             and sum(p["yards"] for p in caught) == box["pass_yds"]
             and sum(p["type"] == "Passing Touchdown" for p in caught) == box["pass_td"])
    scoring = [dict(p, type="Pass Interception Return") if p["play_id"] == hidden[0] else p for p in plays]
    split = scores.football(scoring, {pid: box})[pid]
    valid = {s: split[s] for s in ("q1", "first_half") if split.get(s) and split[s] == prior.get(s)}
    scores.football_scores(scoring, {pid: box}, {pid: valid}, parts=True)
    return {s: (d[offer_stats.PP_NFL], d["_parts"]) for s, d in valid.items()
            if s != "full_game" and offer_stats.PP_NFL in d}


class Review:
    def __init__(self, rows):
        bad = wire.conflicts(rows)
        self.rows = [r for r in rows if form.eligible(r) and wire.unique(r, bad)]
        self.bound = defaultdict(list)
        self.logs = defaultdict(list)
        self.pending = {}
        self.bytes = 0

    def bind(self, proof, previous):
        if len(self.rows) > form.LIMIT:
            return
        owners = defaultdict(set)
        for r in self.rows:
            k = offer_stats.binding("nfl", r)
            if k in proof and k not in previous:
                pid = proof[k]
                owners[pid].add((r[1], r[2], *r[4:8]))
                self.bound[pid].append((form.key(r), r))
        for pid, slots in owners.items():
            if len(slots) != 1:
                self.bound.pop(pid)

    def observe(self, g, roster, boxes, labels, extra, added, reader, start, ended, fetched):
        for pid in self.bound.keys() & boxes.keys():
            actor, box = roster[pid], boxes[pid]
            team, opp = actor["team_id"], actor["opp_id"]
            club, opponent = labels[team], labels[opp]
            prior = extra.get(pid, {})
            for k, r in self.bound[pid]:
                stat, scope = r[8], r[10]
                log = self.logs[k]
                if len(log) >= wire.GAMES:
                    continue
                eid = g["event_id"]
                head = [eid, start, added.get((pid, scope), fetched), club, opponent]
                sample = [head, None]
                log.append(sample)
                if not (start < ended <= fetched and g["pbp_source"] == "full" and g["participants"] == 1
                        and 0 < (g["n_plays"] or 0) <= 1800):
                    continue
                d = prior.get(scope, {})
                if scores.number(d.get(stat)):
                    sample[1] = (d[stat], d.get("_parts") if r[7] == "QB" else None)
                    continue
                if (len(log) > 3 or not isinstance(reader, research_periods.Packed)
                        or (r[7] == "QB" and (box.get("pass_int") != 2 or not d
                                               or stat in prior.get("full_game", {})))
                        or (r[7] == "RB" and "rush_rec_td" not in box)):
                    continue
                if (pid, eid) in self.pending:
                    continue
                size = len(reader.row["data"]) + len(reader.row["cols"])
                if self.bytes + size > PACKED_LIMIT or len(self.pending) >= 12:
                    continue
                witnesses = {}
                if r[7] == "QB":
                    for player, raw in roster.items():
                        facts = json.loads(raw["stats"])
                        if facts.get("interceptions.interceptions") or facts.get("fumbles.fumblesRecovered"):
                            values = [facts.get(t) for t in ("interceptions.interceptions",
                                      "fumbles.fumblesLost", "fumbles.fumblesRecovered")]
                            if all(v is None or scores.number(v) and v == int(v) >= 0 for v in values):
                                witnesses[player] = (raw["team_id"], raw["opp_id"], *values)
                self.pending[pid, eid] = (reader, g["n_plays"], team, opp, box, witnesses, prior)
                self.bytes += size

    def append(self, data, series, at, deadline, limit, team):
        """An optional review must never replace or delay the normal series."""
        stop = min(deadline - .10, time.monotonic() + BUDGET)
        fixed, bag = {}, {}
        for pid, rows in self.bound.items():
            for k, r in rows:
                if offer_stats.binding("nfl", r) in series:
                    continue
                log = self.logs[k]
                club, scope = team("nfl", r[5]), r[10]
                games, marks, changed = [], [], False
                for head, value in log:
                    if time.monotonic() >= stop:
                        return data
                    if team("nfl", head[3]) != club:
                        break
                    tag = pid, head[0]
                    if value is None and tag in self.pending:
                        if tag not in fixed:
                            reader, n, tid, oid, box, witnesses, prior = self.pending[tag]
                            fixed[tag] = {}
                            try:
                                plays = store.plays(reader, "nfl", head[0])
                                if scores.valid_plays(plays, n):
                                    fixed[tag] = (_passer(plays, pid, tid, oid, box, witnesses, prior) if r[7] == "QB"
                                                  else _touchdowns(plays, pid, tid, oid, box))
                            except (*form.INVALID, zlib.error):
                                pass
                        value = fixed[tag].get(scope)
                        changed |= value is not None
                    if value and r[7] == "QB":
                        counts = value[1]
                        if not counts or not all(scores.number(x) and x == int(x) for x in counts):
                            games.clear()
                            break
                        value = value[0], list(map(int, counts))
                    marks.append(value is not None)
                    if value:
                        games.append([*head[:3], club, team("nfl", head[4]), *value])
                if changed and len(games) >= 3 and marks[0] and marks[:3].count(False) <= 1:
                    bag[k] = wire.pack(k, at, pid, games)
        if bag and time.monotonic() < stop:
            tail = json.dumps({form.FIELD: bag}, separators=(",", ":"), allow_nan=False).encode()
            if len(tail) <= WIRE_LIMIT and len(data) + len(tail) - 1 <= limit and time.monotonic() < stop:
                return data[:-1] + b"," + tail[1:]
        return data
