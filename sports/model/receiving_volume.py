"""Private NFL receiving-yard trial. No market, offer or result enters the forecast.

Use the signed volume model's targets once. Model completions and then the
sum of gains on those catches. The line only reads the frozen distribution.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from forecast_feedback import opportunity as op

from . import dists

HERE = Path(__file__).resolve().parent
REG_FILE = HERE.parents[1] / "gradecore" / "NFL_RECEIVING_1215.json"
PROTOCOL = "a88e36d43b816810605fe90ad40df46798b5918493a355f0fc2c82892d15b8f0"
ROLES = ("WR", "TE", "RB", "FB")
MAX_SECONDS = 2.5


class Missing(ValueError):
    """Reason to leave this comparison unpriced."""


def _require(test, why):
    if not test:
        raise Missing(why)


def _check(path, expected):
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    _require(hashlib.sha256(raw).hexdigest() == expected, "unregistered_source")
    return raw


PLAN = json.loads(_check(REG_FILE, PROTOCOL))
VERSION = op.version(PLAN["series"], __file__, REG_FILE)
REGISTERED = op.ts(PLAN["registered"])


def enabled(at):
    return (
        os.environ.get("SPORTS_SHADOW_NFL_RECEIVING", "1") == "1"
        and op.on("nfl")
        and op.ts(at) >= REGISTERED
    )


def _timestamp(x):
    try:
        t = op.ts(x)
    except (TypeError, ValueError, OverflowError, OSError):
        raise Missing("unknown_clock") from None
    _require(t > 0, "unknown_clock")
    return t


def _count(x):
    return op.number(x) and x >= 0 and float(x).is_integer()


@dataclass(frozen=True)
class Appearance:
    game: str
    kickoff: float
    available: float
    player: str
    espn: str
    team: str
    opponent: str
    position: str
    targets: int
    catches: int
    yards: int
    snaps: int


class History:
    """One read per NFL pass. Only completed games available at the cut."""

    def __init__(self, db, at):
        self.own = defaultdict(list)
        self.singles = defaultdict(list)
        self.late = []
        sql = """SELECT g.game_id, g.start_utc, g.known_at, g.observed_at, g.home, g.away,
                        p.player_id, p.espn_id, p.team, p.opp, p.position, p.targets, p.rec,
                        p.rec_yds, p.offense_snaps
                 FROM games g JOIN nfl_pg p ON p.game_id = g.game_id
                 WHERE g.league='nfl' AND g.status='final' AND g.start_utc>=? AND g.start_utc<?
                 AND p.position IN ('WR','TE','RB','FB')
                 ORDER BY g.start_utc, g.game_id, p.player_id"""
        # Day boundaries broaden the indexed scan. Exact seconds are checked below.
        bounds = op.iso(at - 401 * 86400)[:10], op.iso(at + 86400)[:10]
        bad_games = set()
        for (
            game,
            start,
            known,
            observed,
            home,
            away,
            pid,
            eid,
            team,
            opp,
            pos,
            t,
            r,
            y,
            snaps,
        ) in db.execute(sql, bounds):
            ts = _timestamp(start)
            if ts + 6 * 3600 > at or ts < at - 400 * 86400:
                continue
            try:
                available = max(ts + 6 * 3600, _timestamp(known), _timestamp(observed))
            except Missing:
                available = math.inf
            if available > at:
                # Do not inherit an otherwise eligible team/role feature
                # from the volume model if this box arrived after the cut.
                if game not in bad_games:
                    self.late.append((ts, home, away))
                    bad_games.add(game)
                continue
            if not (
                game
                and pid
                and eid
                and team
                and opp
                and team != opp
                and {team, opp} == {home, away}
                and _count(snaps)
                and snaps > 0
                and _count(t)
                and _count(r)
                and r <= t
                and op.number(y)
                and float(y).is_integer()
                and (r or y == 0)
            ):
                continue
            item = Appearance(
                game, ts, available, pid, str(eid), team, opp, pos, int(t), int(r), int(y), int(snaps)
            )
            self.own[pid].append(item)
            if r == 1 and -99 <= y <= 99:
                self.singles[pos].append(item)

    def sample(self, game, start, team, opp, pid, eid, pos):
        floor = start - 400 * 86400
        clubs = {team, opp}
        _require(
            not any(ts >= floor and clubs.intersection((a, b)) for ts, a, b in self.late),
            "volume_box_clock",
        )
        rows = [
            x
            for x in self.own.get(pid, ())
            if x.game != game and floor <= x.kickoff < start and x.team == team and x.position == pos
        ][-12:]
        _require(len(rows) >= 2, "role_history_short")
        _require(
            all(x.espn == eid for x in rows) and len({x.game for x in rows}) == len(rows),
            "ambiguous_player",
        )
        pool = [
            x
            for x in self.singles.get(pos, ())
            if x.game != game
            and floor <= x.kickoff < start
            and x.player != pid
            and x.espn != eid
            and x.team not in clubs
            and x.opponent not in clubs
        ]
        _require(len(pool) >= 30, "role_shape_short")
        return rows, pool


def _single_gain(histogram, mean):
    """Minimum relative entropy reweighting on signed, observed gain values."""
    values = np.asarray(sorted(histogram), dtype=int)
    _require(len(values) > 1 and -99 <= values[0] < mean < values[-1] <= 99, "unattainable_efficiency")
    counts = np.asarray([histogram[x] for x in values], dtype=float)
    _require(np.isfinite(counts).all() and (counts > 0).all(), "invalid_shape")
    logs = np.log(counts)
    left, right = -80.0, 80.0
    for _ in range(56):
        theta = (left + right) / 2
        weights = logs + theta * values
        weights = np.exp(weights - weights.max())
        weights /= weights.sum()
        fitted = float(weights @ values)
        if fitted < mean:
            left = theta
        else:
            right = theta
    _require(abs(fitted - mean) < 1e-8, "unattainable_efficiency")
    return int(values[0]), np.bincount(values - values[0], weights=weights)


def distribution(histogram, ypc, catch_mean, alpha):
    """Sum gains k times before folding the final tails to the yard grid."""
    _require(op.number(catch_mean) and catch_mean > 0 and op.number(alpha) and alpha > 0, "invalid_volume")
    origin, gain = _single_gain(histogram, ypc)
    first, counts = dists.grid("rec")
    mass = dists.negbin(np.array([catch_mean]), alpha, first, counts)[0]
    low, grid = dists.grid("rec_yds")
    out = np.zeros(len(grid))
    out[-low] = mass[0]
    gains = np.ones(1)
    for n, p in enumerate(mass[1:], 1):
        gains = np.convolve(gains, gain)
        bins = np.clip(n * origin + np.arange(len(gains)) - low, 0, len(out) - 1)
        out += p * np.bincount(bins, weights=gains, minlength=len(out))
    _require(np.isfinite(out).all() and out.min() >= 0 and abs(out.sum() - 1) <= 1e-9, "invalid_mass")
    out /= out.sum()
    _require(out[-low] + 1e-12 >= mass[0], "missing_zero_mass")
    out.flags.writeable = False
    return out, float(mass[0]), float(mass @ counts)


@dataclass(frozen=True)
class Projection:
    event: str
    player: str
    start: float
    cutoff: float
    pmf: np.ndarray
    facts: dict


class Trial:
    """Scoped to one worker pass. Never perform a provider read or update the history."""

    def __init__(self, db, at, artifact):
        started = time.monotonic()
        self.cutoff = _timestamp(at)
        _require(self.cutoff >= REGISTERED and op.PROTOCOL == PLAN["parent"], "outside_registration")
        for rel, sha in PLAN["source_sha256_lf"].items():
            _check(HERE / rel, sha)
        pinned = json.loads((HERE / "artifacts" / "rvs2_nfl.json").read_bytes())
        _require(
            artifact == pinned
            and PLAN["volume"] == pinned["model_version"] + ":" + pinned["sha"]
            and _timestamp(pinned["fitted_at"]) <= self.cutoff,
            "changed_volume",
        )
        self.params = pinned["params"]
        self.history = History(db, self.cutoff)
        self.elapsed = time.monotonic() - started

    def predict(self, urow, event, volume):
        if self.elapsed >= MAX_SECONDS:
            return "time_budget"
        started = time.monotonic()
        try:
            return self._predict(urow, event, volume)
        except Missing as exc:
            return str(exc)
        finally:
            self.elapsed += time.monotonic() - started

    def _predict(self, urow, event, volume):
        at = self.cutoff
        start = _timestamp(event.start_utc)
        _require(
            event.league == "nfl"
            and event.status == "scheduled"
            and _timestamp(event.known_at) <= at < start
            and (not getattr(event, "observed_at", None) or _timestamp(event.observed_at) <= at)
            and _timestamp(urow["start_utc"]) == start,
            "event_clock",
        )
        _require(volume.get("ok") is True, "volume_abstained")
        _require(_timestamp(volume["box_known_at"]) <= at, "future_box")
        team, opp, pid = urow["team"], urow["opp"], urow["player_id"]
        _require(team and opp and team != opp and pid, "incomplete_role")
        comp = volume["components"]
        team_info, share = comp["team_volume"], comp["share"]
        _require(type(team_info["line_missing"]) is bool, "ambiguous_game_line")
        script = not team_info["line_missing"]
        if script:
            _require(_timestamp(volume.get("line_at")) <= at, "future_game_line")
            _require(
                all(op.number(team_info[k]) for k in ("team_spread", "implied_total")), "invalid_game_line"
            )
        else:
            _require(
                volume.get("line_at") is None
                and team_info["team_spread"] is None
                and team_info["implied_total"] is None,
                "ambiguous_game_line",
            )
        state = share["availability"]["state"]
        _require(
            (state, share["basis"])
            in (("known", "rotation_state_known"), ("unknown", "own_appearances_unconditional")),
            "unknown_report_basis",
        )
        for stamp in (volume.get("availability_observed_at"), share["availability"].get("report_read_at")):
            _require(stamp is None or _timestamp(stamp) <= at, "future_availability")
        _require(state != "known" or volume.get("availability_observed_at"), "missing_availability_clock")
        for out in share["teammates_out"]:
            _require(state == "known" and _timestamp(out["observed_at"]) <= at, "future_availability")
        people = [p for p in share["rotation"] if p["player_id"] == pid]
        _require(len(people) == 1 and people[0]["espn_id"], "ambiguous_player")
        pos, eid = people[0]["pos"], str(people[0]["espn_id"])
        _require(pos in ROLES, "unrecognized_position")
        _require(sum(str(p["espn_id"]) == eid for p in share["rotation"]) == 1, "ambiguous_player")
        targets = comp["efficiency"]["expected_targets"]
        _require(targets != 0, "no_target_opportunity")
        _require(
            share["of"] == "team_targets"
            and all(
                (op.number(x) or isinstance(x, np.floating)) and math.isfinite(x) and x > 0
                for x in (share["after"], team_info["targets"], targets)
            )
            and share["after"] <= 1
            and math.isclose(targets, team_info["targets"] * share["after"], rel_tol=1e-10),
            "unreconciled_targets",
        )
        targets = float(targets)
        own, pool = self.history.sample(urow["game_id"], start, team, opp, pid, eid, pos)
        t, r, y, snaps = (sum(getattr(x, k) for x in own) for k in ("targets", "catches", "yards", "snaps"))
        prior = self.params["priors"]
        c = prior["catch"][pos]
        catch_rate = (r + 20 * c) / (t + 20)
        ypc = (y + 30 * prior["ypt"][pos]) / (r + 30 * c)
        expected = targets * catch_rate * self.params["level"]["rec"]
        hist = Counter(x.yards for x in pool)
        pmf, p0, catches = distribution(hist, ypc, expected, self.params["dispersion"]["rec"]["alpha"])
        low, grid = dists.grid("rec_yds")
        facts = {
            "role": pos,
            "appearances": len(own),
            "snaps": snaps,
            "targets": t,
            "receptions": r,
            "yards": y,
            "single_games": len(pool),
            "expected_targets": targets,
            "catch_rate": catch_rate,
            "yards_per_catch": ypc,
            "catch_mean": catches,
            "no_catch": p0,
            "zero_yards": float(pmf[-low]),
            "point": float(pmf @ grid),
            "game_line": script,
            "availability": state,
            "latest_history": max(x.available for x in (*own, *pool)),
            "input_hash": op.digest(
                [sorted(hist.items()), [vars(x) for x in own], team_info, share["after"]]
            ),
            "pmf_hash": op.digest([low, pmf.round(14).tolist()]),
        }
        return Projection(event.event_id, "nfl:player:espn:" + eid, start, at, pmf, facts)


# Bind the extra forecast to the exact immutable controls and source quote.
# Other independent studies on the same receipt are outside this signature.
FIELDS = op.IDENTITY + (
    "version",
    "candidate_version",
    "components_sha",
    "baseline_forecast_id",
    "offer_record_id",
    "protocol",
    "registration",
    "first_observation",
    "issued",
    "forecast_at",
    "baseline_at",
    "known",
    "start",
    "lock",
    "quote",
    "line",
    "variant",
    "baseline",
    "candidate",
    "raw_baseline_over",
    "raw_baseline_push",
    "raw_candidate_over",
    "raw_candidate_push",
)


def _population(row):
    return (
        row.get("sport") == "nfl"
        and row.get("period") == "full_game"
        and row.get("stat") == "rec_yds"
        and row.get("first_observation") is True
        and row.get("environment") == "production"
        and row.get("platform") in ("prizepicks", "underdog")
        and (
            row.get("variant") == "standard"
            or (row["platform"] == "underdog" and row.get("variant") == "balanced")
        )
        and row.get("promotional") is False
        and row.get("sides_offered") == ["over", "under"]
        and not set(row.get("flags", ())) & {"one_sided_offer", "nonstandard_offer", "non_production"}
    )


def _controls(row):
    _require(_population(row), "wrong_population")
    _require(
        row["protocol"] == PLAN["parent"] == op.PROTOCOL
        and row["registration"] == op.REGISTERED
        and row["version"] == PLAN["control"]
        and row["candidate_version"] == PLAN["volume"],
        "changed_parent",
    )
    _require(
        all(
            str(row.get(key) or "").strip().lower() not in ("", "none", "null", "unknown")
            for key in op.IDENTITY + ("baseline_forecast_id", "offer_record_id", "components_sha")
        ),
        "missing_identity",
    )
    _require(
        row["quote"]["line"] == row["line"]
        and op.number(row["line"])
        and sorted(q["side"] for q in row["quote"]["sides"] if q["offered"] is True) == ["over", "under"],
        "wrong_quote",
    )
    cutoff = _timestamp(row["forecast_at"])
    issued = _timestamp(row["issued"])
    _require(
        REGISTERED <= cutoff <= issued < min(_timestamp(row["lock"]), _timestamp(row["start"]))
        and max(_timestamp(row["known"]), _timestamp(row["baseline_at"])) <= cutoff,
        "parent_clock",
    )
    _require(not row.get("missing") and not row.get("point_only"), "volume_abstained")
    for model in ("baseline", "candidate"):
        over, push = row.get("raw_" + model + "_over"), row.get("raw_" + model + "_push")
        _require(
            op.number(row[model])
            and op.number(over)
            and op.number(push)
            and 0 <= over <= 1
            and 0 <= push < 1
            and (float(row["line"]).is_integer() or push == 0),
            "missing_control",
        )


def _identity(row, base, offer):
    for obj in (base, offer):
        _require(
            (obj.league, obj.event_id, obj.player_id, obj.stat, obj.scope, obj.line)
            == (row["sport"], row["event"], row["player"], row["stat"], row["period"], row["line"]),
            "different_target",
        )
    _require(
        base.model_version == "sm-1"
        and "statistical_only" in base.reason_codes
        and not any(code.startswith(("pmf_cap:", "cal-mi", "mi-1", "tw-1")) for code in base.reason_codes)
        and tuple(base.offer_snapshot_ids) == tuple(base.input_snapshot_ids) == (row["offer_record_id"],)
        and base.forecast_id == row["baseline_forecast_id"]
        and base.artifact_version == row["version"],
        "mixed_control",
    )
    _require(
        offer.availability == "open"
        and not offer.promotional
        and str(offer.offer_id) == row["offer"]
        and offer.platform == row["platform"]
        and offer.variant == row["variant"],
        "wrong_quote",
    )
    _require(
        max(_timestamp(offer.observed_at), _timestamp(offer.known_at)) <= _timestamp(row["forecast_at"])
        and (
            not offer.source_updated_at
            or _timestamp(offer.source_updated_at) <= _timestamp(row["forecast_at"])
        ),
        "future_quote",
    )
    until = min(_timestamp(row["start"]), _timestamp(row["lock"]))
    if offer.listed_time_kind == "start":
        until = min(until, _timestamp(offer.listed_start_utc))
    _require(_timestamp(row["issued"]) < until, "expired_quote")
    return until


def annotate(row, projection, base, offer):
    """Called only after the parent refresh decision. No historical backfill."""
    if not _population(row) or not enabled(row["forecast_at"]):
        return None
    stamp = {"protocol": PROTOCOL, "model": VERSION, "parent": op.digest([row.get(k) for k in FIELDS])}
    try:
        _controls(row)
        until = _identity(row, base, offer)
        if isinstance(projection, str):
            raise Missing(projection)
        _require(
            projection.event == row["event"]
            and projection.player == row["player"]
            and projection.start == _timestamp(row["start"])
            and projection.cutoff == _timestamp(row["forecast_at"]),
            "different_target",
        )
        low, grid = dists.grid("rec_yds")
        _require(low < row["line"] < grid[-1], "outside_grid")
        po, pu, pp = dists.line_probs(projection.pmf, low, row["line"])
        _require(po + pu > 0 and pp < 1, "no_decision")
        out = dict(stamp, until=until, over=po / (po + pu), push=pp, **projection.facts)
        verify(row, out)
        return out
    except Missing as exc:
        return dict(stamp, missing=str(exc))


def verify(row, item):
    """Verify the signed parent and reject any chance on an abstention."""
    _require(
        _population(row)
        and _timestamp(row["forecast_at"]) >= REGISTERED
        and item["protocol"] == PROTOCOL
        and item["model"] == VERSION
        and item["parent"] == op.digest([row.get(k) for k in FIELDS]),
        "unmatched_receipt",
    )
    if "missing" in item:
        _require(
            set(item) == {"protocol", "model", "parent", "missing"}
            and isinstance(item["missing"], str)
            and bool(item["missing"]),
            "invalid_abstention",
        )
        return
    _controls(row)
    _require(
        op.number(item["until"])
        and _timestamp(row["issued"])
        < item["until"]
        <= min(_timestamp(row["start"]), _timestamp(row["lock"]))
        and op.number(item["latest_history"])
        and 0 < item["latest_history"] <= _timestamp(row["forecast_at"]),
        "invalid_receiving_clock",
    )
    _require(
        item["availability"] in ("known", "unknown")
        and type(item["game_line"]) is bool
        and item["role"] in ROLES
        and 2 <= item["appearances"] <= 12
        and item["single_games"] >= 30
        and item["snaps"] > 0
        and item["targets"] >= item["receptions"] >= 0
        and 0 < item["catch_rate"] <= 1
        and item["expected_targets"] > 0
        and len(item["input_hash"]) == len(item["pmf_hash"]) == 64,
        "invalid_receiving_inputs",
    )
    _require(
        op.number(item["point"])
        and all(
            op.number(item[k]) and 0 <= item[k] <= 1 for k in ("over", "push", "zero_yards", "no_catch")
        )
        and item["zero_yards"] + 1e-12 >= item["no_catch"]
        and item["push"] < 1
        and (float(row["line"]).is_integer() or item["push"] == 0),
        "invalid_receiving_mass",
    )
