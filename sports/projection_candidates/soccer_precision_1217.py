"""Pregame-only soccer experiment. Consume a native forecast, the exact verified
rows from soccer_roles_1217.sample, and its as-of raw StatObservation page.
No direct database, price, grade or settlement writes. Never infer a missing zero.
"""
from collections import defaultdict
from math import fsum

from forecast_feedback import opportunity as op, tail_probability as tail
from sports import expansion_forecasts as rates
from sports.projection_candidates import soccer_roles_1217 as roles

VERSION = "soccer-chance-creation-1217"
NATIVE = "expansion-count-predictive-v1.1"
FEATURE = {"goals": "xg", "assists": "xa", "shots_on_target": "shots"}


def _sample(f, history, lineup, proof):
    """Additional checks on already validated historical role observations."""
    ident = f["identity"]
    cutoff = op.ts(f["made_at"])
    rows = [r for r in history if not lineup or r.role == lineup]
    if (f["sport"] != "soccer" or f["model_version"] != NATIVE
            or f["platform"] not in {"underdog", "prizepicks"} or not f["offer_revision"]
            or roles.verified_scope(f) != "regulation" or f["scope"] != "full_game"
            or f.get("component_model") or f.get("ga_prior") or f.get("prior_shrink")
            or cutoff >= op.ts(f["start"]) or not op.number(f["line"]) or f["line"] < 0
            or (lineup is not None and (lineup not in {"start","bench"} or not proof))
            or len(rows) < 3 or len({r.event for r in rows}) != len(rows)
            or any(r.event == ident["event_id"] or r.played >= cutoff or not r.proof
                   or not roles.pitch._espn_event(r.event, ident["competition"]) for r in rows)):
        return []
    return rows


def _auxiliary(f, rows, page, name):
    """Same event, player, period, source and issue clock as the verified appearance."""
    ident, cutoff = f["identity"], op.ts(f["made_at"])
    events = {r.event: r for r in rows}
    facts = {}
    for z in page:
        if z.stat != name or z.event_id not in events or z.scope != "regulation":
            continue
        if z.participant_id != ident["player_id"] or not roles._clock(z, cutoff):
            continue
        played = events[z.event_id].played
        if (z.league != "soccer" or z.includes_overtime != "no" or z.participant_type != "player"
                or z.final is not True or z.participation != "played" or z.unit != "count"
                or z.source != ("espn" if name == "shots" else "fotmob") or not z.source_ref
                or played >= min(op.ts(z.observed_at), op.ts(z.known_at))
                or not op.number(z.value) or z.value < 0 or z.event_id in facts):
            return None
        if name == "shots" and roles._value(z, ident, z.event_id, name, played, cutoff) is None:
            return None
        facts[z.event_id] = z
    return facts


def _prior(stat, rows):
    table = rates.THIN_PRIOR[stat]
    mu = fsum(table.get(r.position, table["U"])[0] for r in rows) / len(rows)
    return rates.THIN_K[stat], mu


def _distribution(f, rows, mu, uncertainty, **evidence):
    # Preserve Poisson variance plus rate uncertainty or observed excess dispersion,
    # whichever is larger. Do not inflate a tail by treating xG as realized goals.
    extra = tail.dispersion([r.count for r in rows], [mu] * len(rows))
    alpha = max(uncertainty, extra)
    result = op.estimate(mu, input_cutoff=f["made_at"], history_hash=op.digest(rows),
                         appearances=len(rows), alpha=round(alpha, 7), **evidence)
    return result, tail.count(mu, alpha, f["line"])


def project(f, history, lineup, proof, page, *, prior_only=False):
    """Independent count mean. The offered line enters only at the CDF."""
    stat = f["stat"]
    if stat not in FEATURE or rates.THIN_TIERS.get(stat) != "passed":
        return op.skip("unsupported_market"), None
    rows = _sample(f, history, lineup, proof)
    if not rows:
        return op.skip("unsupported_or_unverified_exposure"), None
    facts = {} if prior_only else _auxiliary(f, rows, page, FEATURE[stat])
    if facts is None:
        return op.skip("conflicting_source_observation"), None
    k, prior = _prior(stat, rows)
    if stat == "shots_on_target" and not prior_only:
        if len(facts) != len(rows) or any(facts[r.event].value < r.count for r in rows):
            return op.skip("impossible_or_missing_shot_attempts"), None
        # Poisson shot opportunities thinned by uncertain conversion. The beta
        # prior recovers the positional on-target rate at the prior shot count.
        attempts = fsum(x.value for x in facts.values())
        k_shots, shot_rate = _prior("shots", rows)
        opportunities = attempts + k_shots * shot_rate
        exposure = attempts + k * shot_rate
        p = (fsum(r.count for r in rows) + k * prior) / exposure
        mu = opportunities / (len(rows) + k_shots) * p
        beta_cv2 = (1-p) / (p * (exposure+1))
        uncertainty = (1+beta_cv2) / opportunities + beta_cv2
    else:
        # One signal per game. If xG/xA is not recorded, use the official
        # count from the same appearance, never a missing-as-zero substitution.
        shape = k * prior + fsum(facts[r.event].value if r.event in facts else r.count for r in rows)
        mu, uncertainty = shape / (len(rows)+k), 1/shape
    stamp = op.digest([facts[k].to_dict() for k in sorted(facts)])
    return _distribution(f, rows, mu, uncertainty, prior_games=k, prior_mean=round(prior,6),
                         feature="prior_only" if prior_only else FEATURE[stat], measured=len(facts),
                         input_hash=stamp, lineup=lineup or "unknown", lineup_hash=proof)


# Distinct research control. A single slope per native version, app, period
# and stat. No market chance, price or EV is inferred from a posted number.
def cohort(f):
    return f["model_version"], f["platform"], f["scope"], f["stat"]


def slope(f, previous, block_start):
    """Previous contains at most one as-of reviewed result per canonical offer.
    Each item is (native_forecast, exact_review). A future revision can never
    enter an earlier issue. Refuse a repeated identity rather than counting it twice.
    """
    cutoff, before = op.ts(f["made_at"]), op.ts(block_start)
    if before > op.ts(f["start"]):
        return None
    events, lines, ids, receipts = defaultdict(list), set(), set(), []
    for old, result in previous:
        event = old["identity"]["event_id"]
        if (cohort(old) != cohort(f) or event == f["identity"]["event_id"]
                or op.ts(old["start"]) >= before or not op.ts(old["made_at"]) < op.ts(old["start"])
                or not op.ts(old["start"]) < op.ts(result["known_at"]) < cutoff
                or old["sport"] != "soccer" or roles.verified_scope(old) != "regulation"
                or old.get("component_model") or old.get("prior_shrink") or old.get("ga_prior")
                or not old["offer_revision"] or old["id"] != result["id"] or not result["review_id"]):
            continue
        y, base, line = result["actual"], old["projection"], old["line"]
        if (not all(op.number(v) and v >= 0 for v in (y,base,line)) or int(y) != y
                or result["outcome"] != ("over" if y>line else "under" if y<line else "push")):
            continue
        key = event, old["identity"]["player_id"]
        if key in ids:
            return None
        ids.add(key)
        lines.add(line)
        receipts.append((old["id"], old["offer_revision"], result["review_id"], result["known_at"]))
        gap = line - base
        events[event].append((gap*(y-base), gap*gap))
    if len(events) < 2 or len(lines) < 2:
        return None
    terms = [(fsum(a for a,_ in values)/len(values), fsum(b for _,b in values)/len(values))
             for values in events.values()]
    den = fsum(b for _,b in terms)
    if den <= 0:
        return None
    raw = fsum(a for a,_ in terms) / den
    n = len(terms)
    noise = n/(n-1) * fsum((a-raw*b)**2 for a,b in terms) / (den*den)
    # The admissible model is a convex interpolation, never an extrapolation.
    beta = min(1., raw*raw*raw/(raw*raw+noise)) if raw > 0 else 0.
    return beta, n, len(ids), op.digest(sorted(receipts))


def residual(f, history, lineup, proof, previous, block_start):
    if f["stat"] in FEATURE or f["stat"] not in roles.ESPN | roles.FOTMOB:
        return op.skip("unsupported_volume_market"), None
    rows = _sample(f, history, lineup, proof)
    if not rows or not op.number(f["projection"]) or f["projection"] <= 0:
        return op.skip("unsupported_or_unverified_exposure"), None
    model = slope(f, previous, block_start)
    if not model or model[0] == 0:
        return op.skip("no_positive_prior_weight"), None
    beta, events, count, stamp = model
    mu = (1-beta) * f["projection"] + beta * f["line"]
    if mu <= 0:
        return op.skip("no_count_support"), None
    return _distribution(f, rows, mu, 1/(len(rows)*mu), training_hash=stamp,
                         training_events=events, training_offers=count, beta=round(beta,7),
                         block_start=block_start, feature="previous_volume_error")
