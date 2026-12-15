"""Separate private map exposure forecasts on freshly sealed regular comparators.

The two workers provide verified historical maps, player records and source
observations. The point model never sees the offered threshold or a result.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import time
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import astuple, dataclass
from pathlib import Path

from . import opportunity as op
from . import tail_probability as tail

PROTOCOL = "ecc52087ad52c27bbd20818ec58796037fb188c76e08dc0faec27b9d87c1c60b"
FILE = Path(__file__).resolve().parents[1] / "gradecore" / "MOBA_EXPOSURE_1215.json"
DURATION_FILE = FILE.with_name("MOBA_DURATION_1215.json")
DURATION_PROTOCOL = "f281628c3f68a28f5b2ec55ba8279fb975206e334b63c73228807800e24c2571"
PARENTS = {"dota": "dota-duration-role-1@", "lol": "lol-role-pressure-1@"}
STATS = {"kills", "deaths", "assists", "kills_assists"}
WINDOW = 183 * 86400


class Missing(ValueError):
    """A required point-in-time input could not be verified."""


def require(condition, reason):
    if not condition:
        raise Missing(reason)


def stamp(value):
    try:
        return op.ts(value)
    except (ValueError, TypeError, OverflowError, OSError):
        raise Missing("unknown_clock") from None


def count(x):
    return op.number(x) and x >= 0 and float(x).is_integer()


def _registration():
    body = FILE.read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(body).hexdigest() == PROTOCOL, "changed_protocol")
    data = json.loads(body)
    require(
        data["parent"] == op.PROTOCOL and data["probability"] == tail.PROTOCOL and data["release"] is False,
        "changed_parent",
    )
    rules = DURATION_FILE.read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(rules).hexdigest() == DURATION_PROTOCOL, "changed_duration")
    duration = json.loads(rules)
    require(duration["parent"] == PROTOCOL and duration["release"] is False, "changed_parent")
    return data, duration


PLAN, DURATION = _registration()
START = max(stamp(PLAN["registered"]), stamp(DURATION["registered"]))


def version(sport, *files):
    return op.version(
        sport + "-" + PLAN["series"], FILE, DURATION_FILE, __file__, op.__file__, tail.__file__, *files
    )


def enabled(sport):
    return bool(
        os.getenv("RENDER_SERVICE_ID")
        and op.on(sport)
        and os.getenv("SCOUT_MOBA_EXPOSURE", "1") == "1"
        and os.getenv("SCOUT_MOBA_EXPOSURE_" + sport.upper(), "1") == "1"
    )


@dataclass(frozen=True)
class Game:
    gid: str
    series: str
    number: int
    team: str
    opponent: str
    started: float
    observed: float
    minutes: float
    won: int
    kills: int
    allowed: int
    deaths: int
    against: int

    def events(self, stat, reverse=False):
        if stat == "deaths":
            return self.against if reverse else self.deaths
        return self.allowed if reverse else self.kills


@dataclass(frozen=True)
class Player:
    game: Game
    pid: str
    role: str
    pick: str | None
    kills: int
    assists: int
    deaths: int

    def value(self, stat):
        if stat == "kills_assists":
            return self.kills + self.assists
        return getattr(self, stat)


class Index:
    def __init__(self):
        self.teams = defaultdict(list)
        self.players = defaultdict(list)
        self.issues = Counter()

    def add_player(self, game, pid, role, pick, data):
        k, a, d = (data.get(col) for col in ("kills", "assists", "deaths"))
        if not pid or not role or not all(count(x) for x in (k, a, d)) or k + a > game.kills:
            self.issues["invalid_player_counts"] += 1
            return
        item = Player(
            game, str(pid), role, str(pick).strip() or None if pick else None, int(k), int(a), int(d)
        )
        self.players[item.pid].append(item)


@dataclass(frozen=True)
class Target:
    sport: str
    series: str
    team: str
    opponent: str
    pid: str
    role: str
    stat: str
    scope: str
    bo: int
    at: float
    history_at: float


def _sample(rows, t, player=False):
    valid = []
    for item in rows:
        g = item.game if player else item
        if g.series == t.series or not t.at - WINDOW <= g.started < g.observed <= t.history_at:
            continue
        if t.sport == "lol" and (
            int(g.started // 86400) > int(t.at // 86400) - 2 or g.started + 60 * g.minutes > t.at - 86400
        ):
            continue
        if player and item.role != t.role:
            continue
        valid.append((g, item))
    valid.sort(key=lambda r: (r[0].started, r[0].number, r[0].gid), reverse=True)
    require(
        len({g.gid for g, _ in valid}) == len(valid) == len({(g.series, g.number) for g, _ in valid}),
        "duplicate_history",
    )
    return valid[: 48 if player else 40]


def _weight(g, t):
    return 2 ** ((g.started - t.at) / (45 * 86400))


def _games(index, t):
    clubs = {}
    for side, club in enumerate((t.team, t.opponent)):
        recent = _sample(index.teams.get(club, ()), t)
        require(len(recent) >= 4, "short_team_history")
        for g, _ in recent:
            require(g.team == club and g.team != g.opponent, "different_team")
            # For a direct meeting the opponent view must describe the
            # same result, minutes, exposure and observation. Give it one vote.
            teams = (g.opponent, g.team) if side else (g.team, g.opponent)
            item = (
                g.gid,
                teams,
                int(g.won != side),
                g.events(t.stat, side),
                g.minutes,
                _weight(g, t),
                g.observed,
            )
            require(clubs.setdefault((g.series, g.number), item) == item, "conflicting_team_history")
    rows = list(clubs.values())
    require(len({x[0] for x in rows}) == len(rows), "duplicate_history")
    return rows


def _pace(rows, outcome):
    weight = math.fsum(r[5] for r in rows)
    time_all = math.fsum(r[4] * r[5] for r in rows)
    events_all = math.fsum(r[3] * r[5] for r in rows)
    require(weight > 0 and time_all > 0 and events_all > 0, "no_opportunities")
    # A weighted arithmetic time forecast here would cancel the rate
    # denominator. Predict a typical game using registered log minutes.
    log_mean = math.fsum(math.log(r[4]) * r[5] for r in rows) / weight
    prior_minutes = 8 * math.exp(log_mean)
    use = [r for r in rows if r[2] == outcome]
    total_minutes = prior_minutes + math.fsum(r[4] * r[5] for r in use)
    events = prior_minutes * events_all / time_all + math.fsum(r[3] * r[5] for r in use)
    log_duration = (8 * log_mean + math.fsum(math.log(r[4]) * r[5] for r in use)) / (
        8 + math.fsum(r[5] for r in use)
    )
    return math.exp(log_duration), events / total_minutes


def _share(rows, picks, outcome):
    def ratio(part, prior, n=80):
        return (math.fsum(x[2] * x[4] for x in part) + n * prior) / (
            math.fsum(x[3] * x[4] for x in part) + n
        )

    require(any(r[3] for r in rows), "no_player_opportunities")
    state = [r for r in rows if r[0] == outcome]
    share = ratio(state, ratio(rows, 0, 0))
    size = sum(picks.values())
    if size < 5:
        return share
    return (
        math.fsum(n * ratio([r for r in state if r[1] == pick], share) for pick, n in picks.items()) / size
    )


def project(index, t, strength=None):
    """Compute the mean before the prop threshold is read by a distribution adapter."""
    require(
        t.team != t.opponent and t.at >= START and t.history_at <= t.at and t.stat in STATS, "ineligible"
    )
    require(t.scope in ("1", "12", "123") and len(t.scope) <= t.bo, "bad_format")
    teams = _games(index, t)
    own = _sample(index.players.get(t.pid, ()), t, True)
    current = sum(g.team == t.team for g, _ in own)
    require(len(own) >= 5 and current >= 2, "short_role_history")
    if t.sport == "dota":
        require(strength is None and t.scope == "12", "unsupported_dota_inputs")
        p = (4 + math.fsum(r[2] * r[5] for r in teams)) / (8 + math.fsum(r[5] for r in teams))
        source = "verified_map_form"
        quote = {}
    else:
        require(t.sport == "lol" and t.bo in (1, 3, 5) and strength is not None, "missing_strength")
        p, source, quote = strength
    require(op.number(p) and 0 < p < 1, "invalid_strength")
    rows = []
    for g, player in own:
        require(player.pid == t.pid, "different_player")
        require(player.value(t.stat) <= g.events(t.stat), "unreconciled_exposure")
        weight = _weight(g, t)
        if g.team != t.team:
            weight *= 0.7 if t.sport == "dota" else 0.55
        rows.append((g.won, player.pick, player.value(t.stat), g.events(t.stat), weight, g))
    picks = Counter(x[1] for x in rows[:12] if x[1])
    means = []
    states = {}
    for result, name in enumerate(("loss", "win")):
        minutes, rate = _pace(teams, result)
        share = _share(rows, picks, result)
        require(0 <= share <= 1, "invalid_participation")
        mu = minutes * rate * share
        means.append(mu)
        states[name] = {
            "minutes": round(minutes, 5),
            "per_minute": round(rate, 7),
            "share": round(share, 7),
            "mean": round(mu, 7),
            "observations": sum(r[2] == result for r in teams),
        }
    games = 2 + 2 * p * (1 - p) if t.scope == "123" and t.bo == 3 else len(t.scope)
    point = games * ((1 - p) * means[0] + p * means[1])
    details = op.estimate(
        point,
        role=t.role,
        role_games=len(rows),
        current_club=current,
        team_maps=len(teams),
        picks=len(picks),
        pick_history=sum(picks.values()),
        win_source=source,
        map_win=round(p, 8),
        strength=quote,
        games=games,
        states=states,
        history_at=op.iso(t.history_at),
        latest_observed=op.iso(max(max(r[6] for r in teams), max(g.observed for g, _ in own))),
        input_hash=op.digest([astuple(t), teams, [astuple(item) for _, item in own], strength]),
    )
    if t.sport == "dota":
        distribution = [(g.series, g.number, g.team, value, weight) for _, _, value, _, weight, g in rows]
    else:
        distribution = {"counts": [r[2] for r in rows], "games": games, "scope": t.scope, "bo": t.bo}
    return details, distribution, source


def lookup(con, sport, ref, at, now):
    """Only use a first comparison just saved from this exact source record."""
    found = []
    captured = set()
    if stamp(at) < START:
        return None
    for key, body, receipt, sealed in con.execute(
        "SELECT k,body,receipt,sealed FROM pairs INDEXED BY by_ref WHERE ref=? AND sport=? ORDER BY sealed LIMIT 6",
        (ref, sport),
    ):
        data = op.verified(body, receipt)
        (row,) = data["forecasts"]
        require(
            row["sport"] == sport
            and op.identity(row) == key
            and row["ref"] == ref
            and data["sealed"] == op.iso(sealed),
            "parent_identity",
        )
        if row.get("exposure_protocol") == PROTOCOL:
            captured.add(row["exposure_parent"])
        if not row["candidate_version"].startswith(PARENTS[sport]):
            continue
        if (
            row["environment"] != "production"
            or row.get("variant") not in ("standard", "balanced")
            or row.get("sides_offered") != ["over", "under"]
            or row.get("promotional")
            or row["version"].startswith("research:")
            or row.get("single_protocol")
            or row.get("stat") not in STATS
            or row.get("platform") not in ("prizepicks", "underdog")
            or row["baseline_at"] != op.iso(stamp(at))
            or row["known"] != row["baseline_at"]
            or not stamp(row["quote_at"]) <= stamp(at) <= sealed <= now < op._deadline(row)
        ):
            continue
        found.append((row, receipt))
    require(len(found) <= 1, "ambiguous_parent")
    return found[0] if found and found[0][1] not in captured else None


def comparison(parent, receipt, code, native, calculate, default="verified_map_form"):
    """Retain identity and controls, isolate the new point and probability version."""
    row = {
        key: parent[key]
        for key in (
            *op.IDENTITY,
            "protocol",
            "version",
            "line",
            "baseline",
            "baseline_at",
            "known",
            "start",
            "ref",
            "variant",
            "sides_offered",
            "quote_at",
        )
    }
    if "locator" in parent:
        row["locator"] = parent["locator"]
    try:
        result, dist, regime = calculate()
    except Missing as exc:
        result, dist, regime = op.skip(str(exc)), None, default
    row.update(
        result,
        candidate_version="+".join((code, parent["candidate_version"], regime)),
        exposure_protocol=PROTOCOL,
        exposure_duration=DURATION_PROTOCOL,
        exposure_parent=receipt,
    )
    is_dota = row["sport"] == "dota"
    method = "paired_two_maps" if is_dota else "role_map_mixture"

    def chance():
        if is_dota:
            return tail.dota(dist, row["candidate"], row["line"])
        return tail.league(**dist, target=row["candidate"], line=row["line"])

    if parent.get("tail_protocol") == tail.PROTOCOL:
        tail.attach(row, tail.triple(native), method, chance)
        for key in ("raw_baseline_over", "raw_baseline_push"):
            require(row.get(key) == parent.get(key), "different_probability_control")
    require(len(op.encode(row)) <= 5900, "oversize")
    return row


def run(folder, sport, items, build, *, clock=time.time, budget=0.6):
    """Only the current worker's newly saved records. Reuse result refs and timing witnesses."""
    if not items or not enabled(sport) or clock() < START or not (Path(folder) / op.FILE).is_file():
        return {}
    stop = time.monotonic() + budget
    results, issues = [], Counter()
    with closing(op.reader(folder)) as con:
        for i, item in enumerate(items):
            if time.monotonic() >= stop:
                issues["budget"] += len(items) - i
                break
            try:
                row = build(con, item, clock())
                if row:
                    results.append(row)
                else:
                    issues["no_current_parent"] += 1
            except Missing as exc:
                issues[str(exc)] += 1
            except (KeyError, TypeError, ValueError, OverflowError, ArithmeticError) as exc:
                issues[type(exc).__name__] += 1
    return dict(op.write(folder, results, clock=clock), excluded=dict(issues))
