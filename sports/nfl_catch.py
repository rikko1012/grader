"""Recover a single completion filed as an opponent's fumble recovery.

Only the listed member detail can use these games. Do not alter ordinary
series, the play memo, a forecast, a fantasy score or settlement.
"""
from collections import defaultdict
import json
import time
import zlib

from history_point import nfl_catch as contract, nfl_ladder_periods as wire, offer_stats
from . import listed_stats as stats, research_periods
from .games import store


def _require(ok):
    if not ok:
        raise ValueError("completion receipts disagree")


def _whole(value):
    return stats.number(value) and value == int(value)


def _roles(play):
    roles = defaultdict(list)
    for item in json.loads(play["athletes"]):
        _require(wire._id(item["id"]))
        roles[item["role"]].append(item["id"])
    return roles


def _recover(plays, team, opp, roster, clubs):
    # Prove every catch against the receiving AND passing boxes. The
    # recovery's net and the difference of two totals never supply a gain.
    own = {pid: json.loads(r["stats"]) for pid, r in roster.items() if r["team_id"] == team}
    _require(team != opp and clubs[team]["opp"] == opp and clubs[opp]["opp"] == team
             and all(roster[p]["opp_id"] == opp for p in own))
    boxes = {p: stats.box("nfl", raw) for p, raw in own.items()}
    qb, = [p for p, b in boxes.items() if b.get("pass_att", 0) > 0]
    featured = [p for p in plays if p["type"] == "Fumble Recovery (Opponent)" and p["offense_id"] == team]
    hidden, = featured
    roles = _roles(hidden)
    target, = roles["receiver"]
    defender, = roles["recoverer"]
    caught, passer, totals = boxes[target], boxes[qb], clubs[team]["stats"]
    other = roster[defender]
    recovered = json.loads(other["stats"])["fumbles.fumblesRecovered"]
    _require(all(_whole(v) for v in (recovered, own[target]["fumbles.fumbles"], totals["fumblesLost"],
                                     totals["passingAttempts"], totals["completions"], totals["netPassingYards"],
                                     own[qb]["passing.sackYardsLost"], passer["pass_int"])))
    _require(len({qb, target, defender}) == 3 and roles["fumbler"] == [target]
             and roles["passer"] == [qb] and not roles["scorer"] and not roles["passDefender"]
             and not roles["returner"] and not roles["kicker"] and not roles["punter"]
             and hidden["period"] in (1, 2) and hidden["turnover"] == 1
             and not hidden["scoring"] and not hidden.get("scoring_type")
             and other["team_id"] == opp and other["opp_id"] == team
             and recovered == 1
             and own[target]["fumbles.fumbles"] == caught["fumbles_lost"] == totals["fumblesLost"] == 1
             and caught["rec"] == caught["targets"] == 1 and caught["rec_td"] == 0
             and caught["rec_yds"] == caught["longest_reception"])
    plays_by_receiver = defaultdict(list)
    log = []
    for p in plays:
        kind = p["type"]
        if p["offense_id"] != team and p["team_id"] != team:
            if kind in stats.RECEIVED or "Fumble" in (kind or ""):
                r = _roles(p)
                _require(target not in r["receiver"] and qb not in r["passer"])
            continue
        if p is not hidden and kind not in stats.RECEIVED:
            # Reject another claim on this player's sole catch. A later
            # self-recovery by the QB cannot contribute to this ledger.
            if kind in stats.THROWN or kind in stats.RAN or "Fumble" in (kind or "") or p.get("penalty"):
                r = _roles(p)
                _require(target not in r["receiver"] and target not in r["rusher"])
                if "Fumble" in kind and qb in r["passer"]:
                    _require(p["period"] > 2 and kind == "Fumble Recovery (Own)"
                             and r["passer"] == r["recoverer"] == r["fumbler"] == [qb])
            continue
        r = _roles(p)
        receiver, = r["receiver"]
        _require(r["passer"] == [qb] and receiver in boxes and receiver != qb
                 and not p["penalty"] and not r["penalized"] and not r["lateral"] and not r["rusher"]
                 and p["team_id"] == p["offense_id"] == team and p["defense_id"] == opp)
        td = int(kind == "Passing Touchdown")
        _require(p["scoring"] == td and r["scorer"] == ([receiver] if td else [])
                 and (td or not p.get("scoring_type")))
        gain = caught["rec_yds"] if p is hidden else p["yards"]
        _require(_whole(gain) and -99 <= gain <= 99)
        plays_by_receiver[receiver].append((gain, td))
        log.append((p["period"], int(gain), td))
    _require(set(plays_by_receiver) == {p for p, b in boxes.items() if b.get("rec", 0) > 0})
    for pid, catches in plays_by_receiver.items():
        b = boxes[pid]
        _require(b["rec"] == len(catches) and b["rec_yds"] == sum(g for g, _ in catches)
                 and b["rec_td"] == sum(t for _, t in catches) and b["longest_reception"] == max(g for g, _ in catches))
    _require(totals["passingAttempts"] == passer["pass_att"] >= len(log) + passer["pass_int"]
             and totals["completions"] == passer["pass_cmp"] == len(log)
             and passer["pass_yds"] == sum(gain for _, gain, _ in log)
             and passer["pass_td"] == sum(td for _, _, td in log)
             and totals["netPassingYards"] + own[qb]["passing.sackYardsLost"] == passer["pass_yds"])
    values = {}
    for scope in ("q1", "first_half"):
        period = [x for x in log if x[0] in stats.PERIODS[scope]]
        if period:
            values[qb, scope, "pass_yds"] = sum(x[1] for x in period)
            values[qb, scope, "pass_td"] = sum(x[2] for x in period)
    # Require the official all-team rushing ledger too before establishing
    # a combined TD count for the receiver on this exact first-half catch.
    if (_whole(totals.get("rushingAttempts")) and all(
            _whole(b.get("rush_att", 0)) and b.get("rush_att", 0) >= 0 for b in boxes.values())
            and totals["rushingAttempts"] == sum(b.get("rush_att", 0) for b in boxes.values())
            and not any(caught.get(k, 0) for k in ("rush_td", "rush_att", "rush_yds"))):
        values[target, "first_half", "rush_rec_td"] = 0
    return values


class Review:
    """Hold a handful of complete compressed games until ordinary work is done."""

    def __init__(self, books):
        self.rows = [(book, r) for book, rows in books.items() for r in contract.candidates(book, rows)]
        self.bound = defaultdict(set)
        self.logs = defaultdict(list)
        self.targets = {}
        self.pending = {}
        self.bytes = 0

    def bind(self, proof, previous):
        for book, r in self.rows:
            k = offer_stats.binding("nfl", r)
            pid = proof.get(k)
            if pid and k not in previous:
                group = pid, r[10], r[8]
                self.bound[pid].add(group)
                self.targets[contract.key(book, r)] = (group, k, r[5])

    def observe(self, g, roster, boxes, labels, extra, reader, start, ended, fetched, clubs):
        for pid in self.bound.keys() & boxes.keys():
            team, opp = roster[pid]["team_id"], roster[pid]["opp_id"]
            eid = g["event_id"]
            valid = (start < ended <= fetched and g["pbp_source"] == "full" and g["participants"] == 1
                     and 0 < (g["n_plays"] or 0) <= 1800)
            for group in self.bound[pid]:
                _, scope, stat = group
                series = self.logs[group]
                if len(series) >= wire.GAMES or not stats.number(boxes[pid].get(stat)):
                    continue
                value = extra.get(pid, {}).get(scope, {}).get(stat) if valid else None
                series.append([eid, start, fetched, labels[team], labels[opp], int(value) if _whole(value) else None])
                # Only review an absent latest qualifying game. Do not look
                # past a broken newest game or re-fetch a database page.
                if (len(series) != 1 or value is not None or not valid or (eid, team) in self.pending
                        or not isinstance(reader, research_periods.Packed) or len(self.pending) >= 6
                        or clubs.get(team, {}).get("stats", {}).get("fumblesLost") != 1):
                    continue
                size = len(reader.row["data"]) + len(reader.row["cols"]) + sum(len(r["stats"]) for r in roster.values())
                if self.bytes + size <= 600_000:
                    self.pending[eid, team] = (reader, g["n_plays"], opp, roster, clubs)
                    self.bytes += size

    def append(self, data, series, at, deadline, limit, team):
        stop = min(time.monotonic() + .06, deadline - .1)
        fixed, bag = {}, {}
        for key, (group, token, raw) in self.targets.items():
            log = self.logs[group]
            if token in series or not log or log[0][-1] is not None:
                continue
            if time.monotonic() >= stop:
                return data
            eid, _, _, club, _, _ = log[0]
            if team("nfl", raw) != team("nfl", club):
                continue
            if (eid, group) not in fixed:
                for (game, tid), (reader, n, oid, roster, clubs) in list(self.pending.items()):
                    if game != eid or roster[group[0]]["team_id"] != tid:
                        continue
                    self.pending.pop((game, tid))
                    try:
                        plays = store.plays(reader, "nfl", eid)
                        if stats.valid_plays(plays, n):
                            for k, val in _recover(plays, tid, oid, roster, clubs).items():
                                fixed[game, k] = val
                    except (*contract.INVALID, zlib.error):
                        pass
            if (eid, group) not in fixed:
                continue
            games, marks = [], []
            for i, (game, start, seen, own, other, value) in enumerate(log):
                if team("nfl", own) != team("nfl", raw):
                    break
                value = fixed[eid, group] if not i else value
                marks.append(value is not None)
                if value is not None:
                    games.append([game, start, seen, team("nfl", own), team("nfl", other), value])
            if games and marks[0] and marks[:3].count(False) <= 1:
                bag[key] = wire.pack(key, at, group[0], games)
        if 0 < len(bag) <= contract.LIMIT and time.monotonic() < stop:
            part = json.dumps({contract.FIELD: bag}, separators=(",", ":"), allow_nan=False).encode()
            if len(part) <= 32_000 and len(data) + len(part) - 1 <= limit and time.monotonic() < stop:
                return data[:-1] + b"," + part[1:]
        return data
