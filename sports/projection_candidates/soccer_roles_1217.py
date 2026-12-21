"""Private football trial. Distinguish an actual starter from a long appearance.

Fit only the player's own regulation box scores. An appearance without a minute
total may inform its exact, verified starter/substitute group as a whole match.
It never contributes a made-up minute, zero or per-minute rate.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import NamedTuple

from forecast_feedback import opportunity as op, tail_probability as tail

from .. import expansion_forecasts as rates, expansion_scope as scope, expansion_stats as components, soccer_combined
from . import opportunity_soccer as pitch

ESPN = {
    "shots", "shots_on_target", "goals", "assists", "saves", "fouls",
    "fouls_suffered", "yellow_cards", "red_cards",
}
FOTMOB = {
    "passes_attempted", "tackles", "crosses", "clearances", "attempted_dribbles",
    "chances_created", "touches", "touches_opposition_box", "interceptions", "corners_taken",
}
MARKETS = ESPN | FOTMOB | set(soccer_combined.PARTS)


class Appearance(NamedTuple):
    played: float
    event: str
    count: int
    minutes: int | None
    role: str | None
    rematch: bool
    proof: str
    position: str = "U"


def _inputs(f):
    stat = f["stat"]
    if stat in soccer_combined.PARTS:
        _, parts = soccer_combined.PARTS[stat]
        if (stat in components.SETTLED and f.get("component_model") == stat
                and f.get("model_version") == components.VERSION
                and (stat != "cards" or 0 <= f["line"] < components.CARDS_MAX_LINE)
                and components.MODELS.get(stat) == ("soccer", "count_sum", dict.fromkeys(parts, 1))):
            return parts
    elif stat in ESPN | FOTMOB and not f.get("component_model"):
        return (stat,)
    return ()


def verified_scope(f):
    """Mirror the native total and recorded ET assumption in a distinct trial."""
    if f.get("history_scope") != "regulation" or f.get("scope") not in ("regulation", "full_game"):
        return None
    rule = f.get("scope_rule") or {}
    platform = f["platform"]
    settle = f.get("settlement_scope", "regulation")
    if rule and (rule.get("version") != scope.VERSION or rule.get("extra_time") not in ("none", "possible")
                 or scope.settlement(platform, rule["extra_time"], f) != settle):
        return None
    if settle == "regulation" and not f.get("extra_time"):
        return "regulation"
    # Never extrapolate 90-minute rates through extra time. Preserve only the
    # model's own *explicit* frozen zero-share assumption, tagged separately.
    extra = f.get("extra_time") or {}
    if (settle == "regulation_plus_extra_time" and f["scope"] == "full_game"
            and rule.get("extra_time") == "possible" and op.number(extra.get("p"))
            and 0 <= extra["p"] == rule.get("p_extra_time") < 1
            and extra.get("share_of_regulation_rate") == scope.ET_SHARE == 0
            and extra.get("settlement_rule") == "expansion_scope.PLATFORM_RULES:" + platform
            and f.get("settle_scopes") == ["full_game", "regulation"]):
        return "native_zero_share"
    return None


def _clock(r, cutoff):
    if not r.observed_at or not r.known_at:
        return False
    stamps = [op.ts(r.observed_at), op.ts(r.known_at)]
    if r.source_updated_at:
        stamps.append(op.ts(r.source_updated_at))
    return max(stamps) <= cutoff


def _only(records):
    """Do not pick one provider or one row out of a conflict."""
    return records[0] if len(records) == 1 else None


def _role(rows, identity, key, cutoff):
    r = _only(rows)
    if (r and r.kind == "starter" and r.subject_id == identity["player_id"] and r.event_id == key
            and r.status == "source_listed" and r.source == "espn" and r.league == "soccer"
            and _clock(r, cutoff) and (not r.as_of or op.ts(r.as_of) <= cutoff)):
        return {"yes": "start", "no": "bench"}.get(r.present)
    return None


def _value(r, identity, event, name, played, cutoff):
    if (r and r.league == "soccer" and r.event_id == event and r.stat == name
            and r.participant_id == identity["player_id"] and r.participant_type == "player"
            and r.source == ("espn" if name in ESPN else "fotmob") and r.source_ref
            and (r.source != "espn" or str(r.source_ref) == event.split(":")[-1])
            and r.scope == "regulation" and r.includes_overtime == "no"
            and r.participation == "played" and r.final is True and _clock(r, cutoff)
            and played < min(op.ts(r.known_at), op.ts(r.observed_at))
            and r.unit == ("minutes" if name == "minutes" else "count")
            and op.number(r.value) and r.value >= 0 and float(r.value).is_integer()
            and (name != "minutes" or 1 <= r.value <= 90)):
        return int(r.value)
    return None


def _clubs(match, e, pid, before):
    """Require a dated roster, stable exact club IDs, and final fixture agreement."""
    pair = pitch.opponent(match, pid)
    if not pair or {e.home_team_id, e.away_team_id} != set(pair):
        return None
    person = _only([p for p in match["players"] if p.get("id") == pid])
    if not person:
        return None
    stamp = (person.get("identity_known_at") if person.get("identity_source") == "espn_team_roster"
             else match.get("summary_checked_at") if not person.get("identity_source") else None)
    if stamp and op.ts(stamp) <= before and match.get("event_id") == e.event_id:
        return pair
    return None


def sample(f, game, target, catalog, stats, contexts, event):
    """Build a complete, single-competition as-of sample, conditional on playing."""
    ident, parts, cutoff = f["identity"], _inputs(f), op.ts(f["made_at"])
    code, pid, eid = ident["competition"], ident["player_id"], ident["event_id"]
    if (not parts or not pitch._espn_event(eid, code) or game.get("event_id") != eid
            or game.get("competition") != code or not target or target.event_id != eid
            or target.status != "scheduled" or target.league != "soccer" or target.start_source != "espn"
            or not _clock(target, cutoff) or not cutoff < op.ts(target.start_utc) == op.ts(f["start"])
            or op.ts(game["start"]) != op.ts(f["start"])):
        return [], None, None
    roster = _clubs(game, target, pid, cutoff)
    starter, positions = defaultdict(list), defaultdict(list)
    for r in contexts:
        if r.kind == "starter" and r.subject_id == pid:
            starter[r.event_id].append(r)
        if r.kind == "role" and r.subject_id == pid:
            positions[r.event_id].append(r)
    role = _role(starter[eid], ident, eid, cutoff)
    line_proof = op.digest(starter[eid][0].to_dict()) if role else None
    if starter[eid] and not role:
        return [], None, None
    return history(f, catalog, stats, starter, event, roster, positions), role, line_proof


def history(f, catalog, stats, starter, event, roster, positions):
    """Complete, deduplicated history before this baseline, independently of target metadata."""
    ident, parts, cutoff = f["identity"], _inputs(f), op.ts(f["made_at"])
    code, pid, eid = ident["competition"], ident["player_id"], ident["event_id"]
    columns = defaultdict(lambda: defaultdict(list))
    for r in stats:
        if (r.scope == "regulation" and r.event_id != eid and r.stat in (*parts, "minutes")
                and pitch._espn_event(r.event_id, code)):
            columns[r.event_id][r.stat].append(r)
    rows = []
    for key, box in columns.items():
        if not all(name in box for name in parts):
            continue
        e = event(key)
        if (not e or e.status != "final" or e.event_id != key or e.league != "soccer"
                or e.start_source != "espn" or not e.start_utc or not _clock(e, cutoff)):
            continue
        date = op.ts(e.start_utc)
        if not cutoff - 365 * 86400 <= date < min(op.ts(e.known_at), op.ts(e.observed_at)):
            continue
        values = {name: _value(_only(records), ident, key, name, date, cutoff)
                  for name, records in box.items()}
        if None in values.values():
            continue
        past = _role(starter[key], ident, key, cutoff)
        minutes = values.get("minutes")
        if (not minutes and not past) or (starter[key] and not past):
            continue
        same = bool(roster and roster == _clubs(catalog.get(key, {}), e, pid, cutoff))
        proof = [e.to_dict(), [box[k][0].to_dict() for k in sorted(box)]]
        if past:
            proof.append(starter[key][0].to_dict())
        position = "U"
        r = _only(positions.get(key, []))
        if (r and r.status == "source_listed" and r.present == "yes" and r.league == "soccer"
                and r.subject_id == pid and r.kind == "role" and r.event_id == key and r.source == "espn"
                and _clock(r, cutoff) and (not r.as_of or op.ts(r.as_of) <= cutoff)):
            position = rates.position_group(r.detail)
            proof.append(r.to_dict())
        rows.append(Appearance(date, key, sum(values[k] for k in parts), minutes, past, same,
                               op.digest(proof), position))
    return sorted(rows, reverse=True)[:20]


def _prior(stat, chosen):
    """Use the pre-existing position rates from the closed pre-September training window."""
    if rates.THIN_TIERS.get(stat) == "passed":
        reference, strength = rates.THIN_PRIOR[stat], rates.THIN_K[stat]
    elif rates.THIN2_TIERS.get(stat) == "passed":
        reference, strength = rates.THIN2_PRIOR[stat], rates.THIN2_K[stat]
    else:
        return 0, 0.0
    exposure = math.fsum(w for _, w in chosen)
    target = math.fsum(reference.get(r.position, reference["U"])[0] * w for r, w in chosen) / exposure
    # The prior was measured for players with fewer than five appearances.
    # Keep its strength there, then reduce it as the player's sample grows.
    return strength * min(1, (rates.MIN_GAMES - 1) / len(chosen)), target


def project(f, rows, role=None, line_proof=None):
    """Mixture of verified workload regimes with count and exposure uncertainty."""
    policy = verified_scope(f)
    if not policy or not _inputs(f):
        return op.skip("unsupported_market_or_period"), None
    details = {
        "input_cutoff": f["made_at"], "settlement_scope": f.get("settlement_scope", "regulation"),
        "extra_time_rule": policy, "lineup": role or "unconfirmed", "lineup_hash": line_proof,
        "history_hash": op.digest(rows), "appearances": len(rows),
    }
    if policy == "native_zero_share":
        details["native_extra_time"] = f["extra_time"]
    if len(rows) < 3:
        return op.skip("insufficient_appearances", **details), None
    if role and (role not in ("start", "bench") or not line_proof):
        return op.skip("unverified_lineup", **details), None
    # Never let an inferred role displace a known one. Retain all minutes when
    # the new lineup is unknown. Recent appearances move time on the pitch.
    chosen = [
        (r, 1 + 0.5 ** (i / 6))
        for i, r in enumerate(rows) if role is None or r.role == role
    ]
    details.update(role_matches=len(chosen), opponent_matches=sum(r.rematch for r, _ in chosen))
    if len(chosen) < 3:
        return op.skip("insufficient_verified_role", **details), None
    volume = math.fsum(w for _, w in chosen)
    measured = [(r, w) for r, w in chosen if r.minutes is not None]
    details.update(measured=len(measured), minutes=sum(r.minutes for r, _ in measured))
    if measured and details["minutes"] < 90:
        return op.skip("insufficient_minutes", **details), None
    groups = defaultdict(list)
    for r, w in chosen:
        if r.minutes is None and not r.role:
            return op.skip("unidentified_exposure", **details), None
        groups[r.role, r.minutes is not None].append((r, w))
    # One prior for the whole player. A separate half event per role and
    # missing-minute category biases goals and assists upward for rotated players.
    strength, position_rate = _prior(f["stat"], chosen)
    prior_count = strength * position_rate if strength else 0.5
    details.update(position_rate=round(position_rate, 5) if strength else None, prior_games=strength)
    total_minutes = math.fsum(r.minutes * w for r, w in measured)
    predictions, counts = [], []
    for (_, per_minute), group in groups.items():
        # Rates use the longer window. Future exposure uses the more recent
        # minute distribution. Weighting both identically cancels the effect
        # of a minutes change on the projected mean.
        share = len(group) / len(chosen)
        # A direct rematch informs the RATE once, even for players who
        # always play 90 minutes. Do not also upweight exposure or raise
        # the effective number of games for that same appearance.
        weights = [1.25 if r.rematch else 1 for r, _ in group]
        norm = len(group) / math.fsum(weights)
        total = norm * math.fsum(w * (r.minutes if per_minute else 1) for (r, _), w in zip(group, weights))
        shape = norm * math.fsum(w * r.count for (r, _), w in zip(group, weights)) + share * prior_count
        rate = shape / (total * (1 + strength / len(chosen)))
        for r, w in group:
            counts.append(r.count)
            predictions.append((w, rate * (r.minutes if per_minute else 1), shape))
    mean = math.fsum(w * m for w, m, _ in predictions) / volume
    # The uncertain rate belongs to each role. Pooling its denominator over
    # every role would make a rare substitute as certain as a regular starter.
    heterogeneity = tail.dispersion(counts, [m for _, m, _ in predictions])
    triple = tail.mixture([
        (w, tail.count(m, max(heterogeneity, 1 / shape), f["line"])) for w, m, shape in predictions
    ])
    details.update(
        starts=sum(r.role == "start" for r, _ in chosen),
        subs=sum(r.role == "bench" for r, _ in chosen),
        expected_minutes=round(total_minutes / volume, 3) if len(measured) == len(chosen) else None,
        measured_weight=round(math.fsum(w for _, w in measured) / volume, 4),
        exposure_groups=len(groups), dispersion=round(heterogeneity, 5),
    )
    return op.estimate(mean, **details), triple
