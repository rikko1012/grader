"""Opponent-specific, outcome-conditioned position shares in pregame MOBA forecasts.

The existing exposure model supplies duration, pace, champion/hero mix, and
player share in wins and losses. This isolated comparison asks which positions
received those opportunities against *this* defense. The adjustment uses a
role's share of available events, never the raw count or a prop's threshold.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import math

from . import esports_trial_1217 as plan
from . import moba_exposure as model
from . import opportunity as op, tail_probability as tail
from .moba_exposure import Missing, require

# The opposing Dota lane as projected from a verified five-position lineup.
LANE = {"1": ("3", "4"), "2": ("2",), "3": ("1", "5"), "4": ("1", "5"), "5": ("3", "4")}
ROLES = {"dota": set(LANE), "lol": {"support", "top", "jungle", "mid", "bot"}}


@dataclass(frozen=True)
class Line:
    pid: str
    kills: int
    assists: int
    deaths: int

    def value(self, stat):
        return self.kills + self.assists if stat == "kills_assists" else getattr(self, stat)


def lineup(sport, people):
    """A missing or duplicated position cannot be interpreted as zero production."""
    require(len(people) == 10, "partial_box")
    groups = defaultdict(dict)
    ids = set()
    for p in people:
        require(p.get("player_id") and p.get("team_id"), "unidentified_player")
        pid, team, role = (str(p[key]) for key in ("player_id", "team_id", "role"))
        stats = [p.get(k) for k in ("kills", "assists", "deaths")]
        require(pid not in ids and role in ROLES[sport] and role not in groups[team], "ambiguous_role")
        require(all(map(model.count, stats)), "missing_player_total")
        groups[team][role] = Line(pid, *stats)
        ids.add(pid)
    require(len(groups) == 2 and all(set(side) == ROLES[sport] for side in groups.values()), "partial_box")
    return groups


def _view(game, sides, sport):
    """Validate totals against the same verified team view used for exposure."""
    if set(sides) != {game.team, game.opponent}:
        return False
    for reverse, club in enumerate((game.team, game.opponent)):
        rows = sides[club].values()
        k = game.events("kills", reverse)
        if sum(p.kills for p in rows) != k or any(p.kills + p.assists > k for p in rows):
            return False
        if sport == "dota" and sum(p.deaths for p in rows) != game.events("deaths", reverse):
            return False
    return True


def _sample(index, target, history, defenders):
    """One observation per team per eligible map. Direct H2H stays in the
    control, but is excluded from the new signal to avoid counting it twice.
    """
    t = target
    roles = LANE[t.role] if t.sport == "dota" else ()
    if roles:
        require(set(defenders) == set(roles) and len(set(defenders.values())) == len(roles), "missing_lane")
    rows = []
    for club in (t.opponent, t.team):
        for g, _ in model._sample(index.teams[club], t):
            if g.opponent in (t.team, t.opponent) or g.gid not in history:
                continue
            sides, patch = history[g.gid]
            if not _view(g, sides, t.sport):
                continue
            # Both samples are visiting positions facing an observed team.
            # Against the player's club is the local competition reference.
            actor = sides[g.opponent][t.role]
            events = g.events(t.stat, True)
            value = actor.value(t.stat)
            if actor.pid == t.pid or not 0 < events or not 0 <= value <= events:
                continue
            match = g.team == t.opponent
            if match and roles and not all(sides[g.team][role].pid == defenders[role] for role in roles):
                continue
            rows.append((g.started, g.gid, actor.pid, match, 1 - g.won, value, events, model._weight(g, t), patch))
    # Only historical patches. Do not look at a future fixture's patch field.
    rows.sort(reverse=True)
    require(len(set(x[1] for x in rows)) == len(rows), "duplicate_history")
    patch = next((r[-1] for r in rows if r[-1]), None)
    require(sum(r[3] for r in rows) >= 4 and sum(not r[3] for r in rows) >= 4, "thin_positional_history")
    return rows, patch


def _factor(rows, patch, outcome):
    """Compare role participation, not raw opponent kills. A 120-opportunity
    prior pulls thin samples back to the contemporaneous competition rate.
    """
    def aggregate(match):
        clusters = defaultdict(lambda: [0., 0.])
        n = 0
        for _, _, actor, vs, result, value, events, weight, prior in rows:
            if result == outcome and vs == match:
                n += 1
                w = weight * (1.25 if patch and prior == patch else 1.)
                clusters[actor][0] += w * value
                clusters[actor][1] += w * events
        if len(clusters) < 2:
            return 0., 0., 0
        # The same high-volume player facing one club many times is not
        # independent evidence for each kill. Estimate overdispersion across
        # distinct visiting players, and use effective event counts.
        num = math.fsum(a for a, _ in clusters.values())
        den = math.fsum(b for _, b in clusters.values())
        pooled = (num + .5) / (den + 1.)
        chi2 = math.fsum((a - b * pooled) ** 2 / (b * pooled * (1 - pooled)) for a, b in clusters.values())
        scale = max(1., chi2 / (len(clusters) - 1))
        return num / scale, den / scale, n

    a, n, count = aggregate(False)
    b, m, opposed = aggregate(True)
    if min(count, opposed) < 2 or min(n, m) <= 0:
        return 1., 0
    prior = (a + .5) / (n + 1.)
    # Shrink in both directions when the reference itself has limited support.
    adjusted = (b + 120. * prior) / (m + 120.)
    log_odds = math.log(adjusted / (1 - adjusted)) - math.log(prior / (1 - prior))
    return math.exp(log_odds * n / (n + 120.)), opposed


def project(index, target, history, *, defenders=None, strength=None):
    control, distribution, source = model.project(index, target, strength)
    details = control["evidence"]
    rows, patch = _sample(index, target, history, defenders or {})
    p = details["map_win"]
    states, volume = {}, 0.
    for result, label in enumerate(("loss", "win")):
        state = details["states"][label]
        factor, count = _factor(rows, patch, result)
        share = state["share"]
        revised = share * factor / (1. - share + share * factor)
        mu = revised * state["minutes"] * state["per_minute"]
        states[label] = dict(rate_ratio=round(factor, 6), maps=count, share=round(revised, 6), mean=round(mu, 6))
        volume += mu * (p if result else 1 - p)
    require(any(x["maps"] for x in states.values()), "unsupported_outcome_strata")
    result = op.estimate(
        volume * details["games"], registration=plan.PROTOCOL, control_exposure=control["candidate"],
        role=target.role, role_maps=details["role_games"], controls=sum(not x[3] for x in rows),
        opponents=sum(x[3] for x in rows), patch=patch, defenders=defenders, states=states,
        map_win=p, win_source=source, games=details["games"], strength=details["strength"],
        role_sample=op.digest(rows), history=details["input_hash"], history_at=details["history_at"],
    )
    return result, distribution


@lru_cache(maxsize=2)
def version(sport):
    if sport == "dota":
        from . import dota_exposure as adapter, dota_duration as first, dota_matchup as worker
    else:
        from lol.center import map_exposure as adapter, role_pressure as first
        from . import moba_league as worker
    return plan.version(sport, "position-share-1", __file__, model.__file__, adapter.__file__, first.__file__,
                        worker.__file__, tail.__file__) + "+" + adapter.VERSION


def relative(result, baseline):
    """Apply *only* the counter-lane increment. Preserve the native player's
    calibrated pace, playing time and projected role when the factor is neutral.
    """
    ev = result["evidence"]
    before = ev["control_exposure"]
    after = result["candidate"]
    require(op.number(baseline) and min(before, after, baseline) > 0, "invalid_exposure")
    return op.estimate(baseline * (after / before), **ev, position_exposure=after)


def relative_tails(sport, line, native, evidence, dist):
    """Apply the position-induced likelihood ratio to native Over/Under/Push.
    No artificial probability for any outcome with no native support.
    """
    def probs(target):
        if sport == "dota":
            return tail.dota(dist, target, line)
        return tail.league(**dist, target=target, line=line)

    initial = probs(evidence["control_exposure"])
    shifted = probs(evidence["position_exposure"])
    for p in (initial, shifted, native):
        tail._check(p, line)
    adjusted = []
    for mass, before, after in zip(native, initial, shifted):
        if before == 0 and (after or mass):
            raise tail.Missing("unsupported_likelihood_ratio")
        adjusted.append(mass * after / before if before else 0.)
    z = math.fsum(adjusted)
    if not z > 0 or not math.isfinite(z):
        raise tail.Missing("invalid_likelihood_ratio")
    return tuple(v / z for v in adjusted)


def row(seed, native, calculate, extra):
    """The original selection, price, stake and model version remain untouched."""
    require(seed["variant"] in ("standard", "balanced") and seed["sides_offered"] == ["over", "under"]
            and not seed.get("promotional") and not seed["version"].startswith("research:")
            and plan.START <= op.ts(seed["baseline_at"]) == op.ts(seed["known"]), "invalid_seed")
    try:
        result, dist = calculate()
        result = relative(result, seed["baseline"])
    except Missing as err:
        result, dist = op.skip(str(err), registration=plan.PROTOCOL), None
    result["evidence"].update(extra)
    require(len(op.encode(result)) <= 2048, "oversized_evidence")
    data = {k: seed[k] for k in (*op.IDENTITY, "protocol", "version", "line", "baseline", "baseline_at",
                                  "known", "start", "ref", "variant", "sides_offered", "quote_at")}
    if "locator" in seed:
        data["locator"] = seed["locator"]
    sport = seed["sport"]
    data.update(result, candidate_version=version(sport))

    control = tail.triple(native)
    # League stores three independently rounded four-decimal masses. Only
    # normalize error demonstrably within the sum of the rounding intervals.
    if sport == "lol" and all(op.number(p) and round(p, 4) == p and 0 <= p <= 1 for p in control):
        z = math.fsum(control)
        if 1e-6 < abs(z - 1) <= .000151 and seed.get("tail_missing") == "probability_mass":
            data["rounded_control_mass"] = z
            control = tuple(v / z for v in control)

    def tails():
        return relative_tails(sport, data["line"], control, data["evidence"], dist)

    tail.attach(data, control, "counter_lane_" + sport, tails)
    if seed.get("tail_protocol") == tail.PROTOCOL and "rounded_control_mass" not in data:
        for k in ("raw_baseline_over", "raw_baseline_push"):
            require(data.get(k) == seed.get(k), "different_probability_control")
    return data
