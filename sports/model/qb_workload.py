"""Research only. A QB's conditional full-role distribution is frozen before reading the prop.

Several early career/backup lines are outside sm-1's training population.
The hypothesis is about workload, not an assertion that a player will start.
"""

from __future__ import annotations

import json
import math
import os
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from forecast_feedback import opportunity as op

from . import receiving_volume as rv

REG_FILE = Path(__file__).resolve().parents[2] / "gradecore" / "NFL_QB_1215.json"
PROTOCOL = "879e392ed56857d3777d41a7468065812cf146b3bc579dc2e1ea0706e35fc504"
PLAN = json.loads(rv._check(REG_FILE, PROTOCOL))
REGISTERED = op.ts(PLAN["registered"])
VERSION = op.version(PLAN["series"], __file__, REG_FILE, rv.__file__)
HALF_LIFE = 365 * 86400
MAX_SECONDS = 1.25
MAX_ROWS = 12000
LIMIT = 900
FIELDS = rv.FIELDS + ("environment", "sides_offered", "promotional", "input_cutoff", "flags", "missing")


def enabled(at):
    return os.environ.get("SPORTS_SHADOW_NFL_QB", "1") == "1" and op.on("nfl") and op.ts(at) >= REGISTERED


def require(test, reason):
    if not test:
        raise rv.Missing(reason)


def _time(value):
    return rv._timestamp(value)


def _valid_count(x):
    return op.number(x) and x >= 0 and int(x) == x


@dataclass(frozen=True)
class Forecast:
    event: str
    player: str
    start: float
    at: float
    facts: dict
    cdf: tuple

    def chance(self, line):
        # Yards are integers. Equality is neither an Over nor an Under.
        import bisect

        scores, sums = self.cdf
        left = bisect.bisect_left(scores, line)
        right = bisect.bisect_right(scores, line)
        under, over = sums[left], sums[-1] - sums[right]
        require(under + over > 0, "zero_decision_mass")
        return over / (under + over), (sums[right] - sums[left]) / sums[-1]


class Trial:
    """One time-bounded read of existing box scores per forecast pass."""

    def __init__(self, db, at):
        self.at = cutoff = _time(at)
        require(cutoff >= REGISTERED, "not_registered")
        self.end = time.monotonic() + MAX_SECONDS
        self.ids = defaultdict(set)
        self.players = defaultdict(list)
        self.pool = []
        self.games = set()
        self.max_input = 0
        used = set()
        earliest = max(op.ts("2022-01-01T00:00:00Z"), cutoff - HALF_LIFE * 5)
        sql = """SELECT g.game_id, g.start_utc, g.observed_at, g.known_at, g.home, g.away,
                        p.player_id, p.espn_id, p.team, p.opp, p.pass_att, p.pass_yds, p.offense_pct
                 FROM games g JOIN nfl_pg p ON p.game_id=g.game_id
                 WHERE g.league='nfl' AND g.status='final' AND p.position='QB'
                   AND g.home_score IS NOT NULL AND g.away_score IS NOT NULL
                   AND g.start_utc>=? AND g.start_utc<?
                 ORDER BY g.start_utc, g.game_id, p.player_id LIMIT ?"""
        span = op.iso(earliest)[:10], op.iso(cutoff + 86400)[:10], MAX_ROWS + 1
        for i, entry in enumerate(db.execute(sql, span)):
            require(i < MAX_ROWS and time.monotonic() < self.end, "read_budget")
            game, start, obs, known, home, away, pid, eid, team, opp, att, yds, share = entry
            try:
                t = _time(start)
                last = max(t + 21600, _time(obs), _time(known))
            except rv.Missing:
                continue
            if (
                last > cutoff
                or t < earliest
                or not game
                or not pid
                or not team
                or not opp
                or team == opp
                or {home, away} != {team, opp}
                or not _valid_count(att)
                or not op.number(share)
                or not 0 <= share <= 1
            ):
                continue
            require((game, pid) not in used, "duplicate_participant")
            used.add((game, pid))
            self.games.add(game)
            self.max_input = max(self.max_input, last)
            if eid:
                self.ids[pid].add(str(eid))
            if share > 0 or att > 0:
                self.players[pid].append((t, att))
            if share >= 0.5 and att and op.number(yds) and int(yds) == yds:
                weight = 2 ** ((t - cutoff) / HALF_LIFE)
                self.pool.append((pid, team, opp, weight, att, yds))
        require(len(self.pool) >= 30, "short_league_history")
        self.attempts, self.ypa = self._priors()
        self.hash = op.digest(self.pool)
        self.schedule = {}
        # No schedule or participant ID is inferred from names or a sportsbook line.
        cur = db.execute(
            """SELECT game_id, espn_id, home, away, start_utc, observed_at
                            FROM games WHERE league='nfl' AND status='scheduled'
                            AND start_utc >= ? ORDER BY start_utc LIMIT 1025""",
            (op.iso(cutoff)[:10],),
        )
        for i, (gid, eid, home, away, start, obs) in enumerate(cur):
            require(i < 1024 and time.monotonic() < self.end, "schedule_budget")
            if eid:
                self.schedule[gid] = ("nfl:espn:" + str(eid), home, away, start, obs)

    def _priors(self):
        mass = math.fsum(w for _, _, _, w, _, _ in self.pool)
        att = math.fsum(w * a for _, _, _, w, a, _ in self.pool)
        yds = math.fsum(w * y for _, _, _, w, _, y in self.pool)
        require(yds > 0 and att > 0 and mass > 0, "no_league_volume")
        return att / mass, yds / att

    def predict(self, u, event):
        require(time.monotonic() < self.end, "forecast_budget")
        require(u.get("position") == "QB" and u.get("home") in (0, 1), "not_qb")
        game, pid = u["game_id"], u["player_id"]
        require(game in self.schedule and game not in self.games, "unverified_event")
        target, home, away, scheduled, observed = self.schedule[game]
        start = _time(event.start_utc)
        require(
            event.league == "nfl"
            and event.status == "scheduled"
            and target == event.event_id
            and _time(scheduled) == start == _time(u["start_utc"])
            and self.at < start,
            "different_fixture",
        )
        last = max(self.max_input, _time(observed), _time(event.known_at))
        for timestamp in ("observed_at", "source_updated_at"):
            if getattr(event, timestamp, None) is not None:
                last = max(last, _time(getattr(event, timestamp)))
        require(last <= self.at, "late_schedule")
        team, opponent = (home, away) if u["home"] else (away, home)
        require(
            team and opponent and team != opponent and (u["team"], u["opp"]) == (team, opponent),
            "different_teams",
        )
        require(len(self.ids[pid]) == 1, "unverified_player")
        eid = next(iter(self.ids[pid]))
        require(sum(eid in ids for ids in self.ids.values()) == 1, "ambiguous_player")
        recent = self.players[pid][-6:]
        require(recent, "no_history")
        attempts_l6 = math.fsum(a for t, a in recent) / len(recent)

        # Each component is trained on a primary workload, including the opponent allowance.
        def rates(index, value):
            rows = [r for r in self.pool if r[index] == value]
            count = math.fsum(w for _, _, _, w, _, _ in rows)
            attempts = math.fsum(w * a for _, _, _, w, a, _ in rows)
            yards = math.fsum(w * y for _, _, _, w, _, y in rows)
            return (
                (attempts + 8 * self.attempts) / (count + 8),
                (yards + 250 * self.ypa) / (attempts + 250),
                len(rows),
            )

        ta, _, tn = rates(1, team)
        oa, oy, on = rates(2, opponent)
        _, py, pn = rates(0, pid)
        require(tn and on, "no_team_history")
        attempts, efficiency = ta * oa / self.attempts, py * oy / self.ypa
        expected = attempts * efficiency
        require(0 < expected < 700 and 0 < attempts <= 95, "implausible_history")
        factor = expected / (self.attempts * self.ypa)
        mass = defaultdict(float)
        for _, _, _, weight, _, yards in self.pool:
            mass[round(yards * factor)] += weight
        scores, sums = tuple(sorted(mass)), [0.0]
        for score in scores:
            sums.append(sums[-1] + mass[score])
        facts = {
            "last_input": last,
            "history": self.hash,
            "sample": len(self.pool),
            "prior_full": pn,
            "recent": len(recent),
            "recent_attempts": attempts_l6,
            "attempts": attempts,
            "efficiency": efficiency,
            "point": expected,
        }
        require(time.monotonic() < self.end, "forecast_budget")
        return Forecast(target, "nfl:player:espn:" + eid, start, self.at, facts, (scores, tuple(sums)))


def prepare(rec, urow, event, res):
    """Cache the read once. Even a broken experiment must let the existing record through."""
    try:
        if not enabled(rec.forecast_at):
            return res
        if not hasattr(rec, "_qb_trial"):
            try:
                rec._qb_trial = Trial(rec.hcon, rec.forecast_at)
            except rv.Missing as exc:
                rec._qb_trial = str(exc)
            except Exception as exc:  # noqa: BLE001 - isolate a failed private trial from the parent
                rec._qb_trial = "setup:" + type(exc).__name__[:36]
        trial = rec._qb_trial
        item = trial if isinstance(trial, str) else trial.predict(urow, event)
    except rv.Missing as exc:
        item = str(exc)
    except Exception as exc:  # noqa: BLE001 - isolate a failed private trial from the parent
        item = "projection:" + type(exc).__name__[:36]
    return dict(res, _qb=item)


def eligible(row):
    return (
        row.get("sport") == "nfl"
        and row.get("stat") == "pass_yds"
        and row.get("period") == "full_game"
        and row.get("first_observation") is True
        and row.get("environment") == "production"
        and row.get("promotional") is False
        and row.get("platform") in ("prizepicks", "underdog")
        and (
            row.get("variant") == "standard"
            or (row["platform"] == "underdog" and row.get("variant") == "balanced")
        )
        and row.get("sides_offered") == ["over", "under"]
        and not set(row.get("flags", ())) & {"non_production", "one_sided_offer", "nonstandard_offer"}
    )


def _stamp(row):
    return {"protocol": PROTOCOL, "model": VERSION, "parent": op.digest([row.get(k) for k in FIELDS])}


def _control(row):
    require(
        eligible(row)
        and row["protocol"] == PLAN["parent"] == op.PROTOCOL
        and row["registration"] == op.REGISTERED
        and row["version"] == PLAN["control"]
        and row["candidate_version"] == PLAN["workload"],
        "different_control",
    )
    cutoff = _time(row["forecast_at"])
    require(
        REGISTERED <= cutoff <= _time(row["issued"]) < min(_time(row["start"]), _time(row["lock"]))
        and max(_time(row["known"]), _time(row["baseline_at"]), _time(row["input_cutoff"])) <= cutoff,
        "different_clock",
    )
    line = row["line"]
    require(
        op.number(line)
        and 0 < line <= 700
        and float(2 * line).is_integer()
        and row["quote"]["line"] == line
        and len(row["quote"]["sides"]) == 2
        and sorted(q["side"] for q in row["quote"]["sides"] if q["offered"] is True) == ["over", "under"],
        "invalid_line",
    )
    p, push = row["raw_baseline_over"], row["raw_baseline_push"]
    require(
        op.number(row["baseline"])
        and op.number(p)
        and 0 <= p <= 1
        and op.number(push)
        and 0 <= push < 1
        and (float(line).is_integer() or push == 0),
        "invalid_baseline",
    )


def annotate(row, frozen, base, offer):
    if not eligible(row) or not enabled(row["forecast_at"]):
        return None
    label = _stamp(row)
    try:
        _control(row)
        until = rv._identity(row, base, offer)
        require(
            offer.listed_time_kind == "start" and _time(offer.listed_start_utc) == _time(row["start"]),
            "different_quote_start",
        )
        if isinstance(frozen, str):
            raise rv.Missing(frozen)
        require(
            (frozen.event, frozen.player, frozen.at, frozen.start)
            == (row["event"], row["player"], _time(row["forecast_at"]), _time(row["start"])),
            "different_identity",
        )
        over, push = frozen.chance(row["line"])
        item = dict(label, until=until, over=over, push=push, **frozen.facts)
        require(len(op.encode(item)) < LIMIT, "record_bound")
        verify(row, item)
        return item
    except rv.Missing as exc:
        return dict(label, missing=str(exc)[:60])


def verify(row, item):
    expected = _stamp(row)
    require(eligible(row) and all(item.get(k) == v for k, v in expected.items()), "unverified_receipt")
    if "missing" in item:
        require(
            set(item) == set(expected) | {"missing"}
            and isinstance(item["missing"], str)
            and 0 < len(item["missing"]) <= 60,
            "estimate_on_missing",
        )
        return
    _control(row)
    names = {
        "last_input",
        "sample",
        "prior_full",
        "recent",
        "recent_attempts",
        "attempts",
        "efficiency",
        "point",
        "over",
        "push",
        "until",
    }
    require(
        set(item) == set(expected) | names | {"history"}
        and all(op.number(item[k]) for k in names)
        and isinstance(item["history"], str)
        and len(item["history"]) == 64,
        "incomplete_estimate",
    )
    require(
        0 < item["last_input"] <= _time(row["forecast_at"])
        and _time(row["issued"]) < item["until"] <= min(_time(row["start"]), _time(row["lock"])),
        "stale_estimate",
    )
    require(
        1 <= item["recent"] <= 6
        and 0 <= item["recent_attempts"] <= 100
        and 30 <= item["sample"] <= MAX_ROWS
        and 0 <= item["prior_full"] <= item["sample"]
        and all(type(item[k]) is int for k in ("recent", "sample", "prior_full"))
        and 0 < item["attempts"] <= 95
        and 0 < item["point"] < 700
        and math.isclose(item["point"], item["attempts"] * item["efficiency"], rel_tol=1e-10)
        and 0 <= item["over"] <= 1
        and 0 <= item["push"] < 1
        and (float(row["line"]).is_integer() or item["push"] == 0),
        "invalid_estimate",
    )
