"""Optional price-free NFL ladder histories from the existing final-game pass.

Hold a bounded number of already-fetched packed play logs only until the
ordinary forecast, fantasy and pair work finishes. No disk or network reads.
"""
from collections import defaultdict
import json
import time

from history_point import nfl_ladder_periods as contract, offer_stats
from . import listed_stats as stats, research_periods
from .games import store

PACKED_LIMIT = 2_000_000
WIRE_LIMIT = 64_000
RESERVE = .35
BUDGET = .15


def _throws(plays, pid, team, opponent, totals, completed):
    # No net yards from a fumble, accepted penalty or missing passer.
    passed = []
    for p in plays:
        kind = p["type"]
        if kind not in stats.THROWN and "Fumble" not in (kind or ""):
            continue
        ids = [str(r.get("id") or "") for r in json.loads(p["athletes"] or "[]") if r.get("role") == "passer"]
        if kind in stats.THROWN and (len(ids) != 1 or not ids[0]):
            return
        if pid not in ids:
            continue
        y = p.get("yards")
        if (kind not in stats.THROWN or p.get("penalty") or not stats.number(y) or int(y) != y
                or p.get("team_id") != team or p.get("offense_id") != team or p.get("defense_id") != opponent):
            return
        passed.append((p["period"], kind, y))
    if not passed:
        return
    caught = [(q, k, y) for q, k, y in passed if k in stats.RECEIVED]
    picks = ("Pass Interception Return", "Interception Return Touchdown")
    actual = (len(passed), len(caught), sum(y for _, _, y in caught),
              sum(k == "Passing Touchdown" for _, k, _ in caught), sum(k in picks for _, k, _ in passed))
    q1 = [k for q, k, _ in passed if q == 1]
    if (q1 and all(stats.number(v) for v in totals) and actual == totals
            and stats.number(completed) and completed == sum(k in stats.RECEIVED for k in q1)):
        return {"pass_att": len(q1), "pass_int": sum(k in picks for k in q1)}


def _kicks(box, full):
    # The private FG ledger requires role, every made distance, both
    # attempts and makes to agree with the box, and actual half usage.
    ledger = full.get("_fg")
    if not ledger or not stats.number(box.get("fg_att")) or box["fg_att"] <= 0:
        return
    distances, halves, ot = ledger
    if (len(halves) == 2 and type(halves[0]) is int and 0 <= halves[0] <= len(distances)
            and all(type(y) is int and 10 <= y <= 85 for y in distances)
            and len(distances) == box.get("field_goals") <= box["fg_att"]):
        return {"field_goals": halves[0]}


class Samples:
    def __init__(self, rows, bad):
        self.targets = [r for r in rows if contract.accepts(r) and contract.unique(r, bad)]
        self.bound = defaultdict(list)
        self.logs = defaultdict(list)
        self.retained = 0

    def bind(self, proof, previous):
        owners = defaultdict(set)
        for r in self.targets:
            key = offer_stats.binding("nfl", r)
            pid = proof.get(key)
            if not pid or key in previous:
                continue
            owners[pid].add(tuple(r[1:8]))
            self.bound[pid].append(r)
        for pid, keys in owners.items():
            if len(keys) != 1:
                self.bound.pop(pid, None)

    def _discard(self, pid):
        # Never publish a truncated walk. Release only this player's charges,
        # even when another player holds the very same packed game.
        self.bound.pop(pid)
        for _, info in self.logs.pop(pid):
            if isinstance(info, tuple):
                row = info[0].row
                self.retained -= len(row["data"]) + len(row["cols"])

    def observe(self, g, roster, boxes, labels, extra, reader, start, ended, fetched):
        for pid in self.bound.keys() & roster.keys():
            sample = self.logs[pid]
            if len(sample) >= contract.GAMES:
                continue
            actor, box = roster[pid], boxes.get(pid, {})
            own, opp = labels[actor["team_id"]], labels[actor["opp_id"]]
            row = [g["event_id"], start, fetched, own, opp]
            item = [row, None]
            sample.append(item)
            eligible = (start < ended <= fetched and g["pbp_source"] == "full" and g["participants"] == 1
                        and 0 < (g["n_plays"] or 0) <= 1800)
            doc = extra.get(pid, {}) if eligible else {}
            if self.bound[pid][0][7] == "K":
                if eligible:
                    item[1] = _kicks(box, doc.get("full_game", {}))
                continue
            complete = doc.get("q1", {}).get("pass_cmp")
            if not stats.number(complete) or not isinstance(reader, research_periods.Packed):
                # append rejects a missing newest game or two gaps in the first
                # three. Neither can be repaired by storing any older games.
                if len(sample) <= 3 and (len(sample) == 1 or any(v is None for _, v in sample[:-1])):
                    self._discard(pid)
                continue
            size = len(reader.row["data"]) + len(reader.row["cols"])
            if self.retained + size > PACKED_LIMIT:
                self._discard(pid)
                continue
            self.retained += size
            totals = tuple(box.get(k) for k in ("pass_att", "pass_cmp", "pass_yds", "pass_td", "pass_int"))
            item[1] = reader, g["n_plays"], actor["team_id"], actor["opp_id"], totals, complete

    def append(self, data, series, at, deadline, limit, team, metrics):
        end = min(deadline - RESERVE, time.monotonic() + BUDGET)
        bag = {}
        # Close one athlete at a time. Never publish a partial game walk.
        for pid in sorted(self.bound, key=lambda p: self.bound[p][0][7] != "K"):
            if time.monotonic() >= end:
                metrics["ladder_period_budget"] = True
                break
            rows = self.bound[pid]
            club = team("nfl", rows[0][5])
            marks, games = [], []
            for row, info in self.logs.get(pid, ()):
                if time.monotonic() >= end:
                    break
                if row[3] != club:
                    info = None
                elif isinstance(info, tuple):
                    reader, n, tid, oid, totals, completed = info
                    plays = store.plays(reader, "nfl", row[0])
                    info = (_throws(plays, pid, tid, oid, totals, completed)
                            if stats.valid_plays(plays, n) else None)
                marks.append(bool(info))
                if info:
                    games.append((row, info))
                elif not marks[0] or marks[:3].count(False) >= 2:
                    # Older games cannot repair a missing latest game or two
                    # gaps in the first three. Spend no more time unpacking them.
                    games.clear()
                    break
            if time.monotonic() >= end:
                metrics["ladder_period_budget"] = True
                break
            if not games:
                continue
            for r in rows:
                if offer_stats.binding("nfl", r) in series:
                    continue
                k = contract.key(r)
                bag[k] = contract.pack(k, at, pid, [[*row, info[r[8]]] for row, info in games])
        if bag and time.monotonic() < deadline - .05:
            tail = json.dumps({contract.FIELD: bag}, separators=(",", ":"), allow_nan=False).encode()
            if len(tail) <= WIRE_LIMIT and len(data) + len(tail) - 1 <= limit:
                metrics["ladder_period_ready"] = len(bag)
                return data[:-1] + b"," + tail[1:]
        return data


def candidates(lg, photo, metrics):
    n = metrics.get("ladder_photo_rows", 0)
    if lg == "nfl" and n and contract.enabled() and n <= len(photo):
        trial = Samples(photo[-n:], contract.conflicts(photo))
        if 0 < len(trial.targets) <= contract.LIMIT:
            return trial
