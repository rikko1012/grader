"""Opt-in, research-only covariance scenarios and same-game Gaussian copulas.

A game contributes one complete, dated box score known before the research
cutoff. Reapply the specified thresholds to the common observations. These
counts do not say which lines were offered or what a future entry will pay.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
from itertools import combinations
import math
import os
import statistics

CORR_VERSION = "aligned-gaussian-2"
_TRAP_RHO = -0.10  # Legacy diagnostic convention. No selection effect.
_NORMAL = statistics.NormalDist()
COMBO_COMPONENTS = {
    ("nba", "pra"): ("points", "rebounds", "assists"),
    ("nba", "pr"): ("points", "rebounds"),
    ("nba", "pa"): ("points", "assists"),
    ("nba", "ra"): ("rebounds", "assists"),
    ("nba", "stocks"): ("steals", "blocks"),
    ("nfl", "rush_rec_yds"): ("rush_yds", "rec_yds"),
    ("nfl", "pass_rush_yds"): ("pass_yds", "rush_yds"),
}
# Restrict the arithmetic to explicitly supported integer outcomes.
_STATS = {
    "nba": {"points", "rebounds", "assists", "steals", "blocks", "threes", "turnovers"},
    "nfl": {"pass_att", "pass_cmp", "pass_td", "pass_int", "pass_yds", "rush_att",
            "rush_yds", "rec_yds", "rec", "targets"},
    "cs2": {"kills", "hs"},
}
_PERIODS = {"nba": {"full_game"}, "nfl": {"full_game"}, "cs2": {"map1", "maps12", "maps13"}}


def enabled():
    return os.environ.get("SPORTS_CORRELATION_ENGINE", "").strip().lower() in {"1", "true", "yes", "on"}


def _result(reason, **fields):
    return dict(correlation_version=CORR_VERSION, available=reason is None, reason=reason,
                model_available=False, model_reason=reason or "missing_or_invalid_inputs",
                research_only=True, display_gradable=False, autobuild_eligible=False, stake_allowed=False,
                projection_mean=None, p_over=None, p_under=None, p_push=None,
                p_independent=None, p_correlated=None, lift_pct=None, has_negative_trap=None,
                **fields)


def _time(value):
    try:
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if isinstance(value, datetime) and value.utcoffset() is not None:
            return value.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        pass
    return None


def _id(value):
    return isinstance(value, str) and value and value.strip() == value


def _belongs(sport, key):
    """Keep opaque IDs. Refuse explicit cross-sport joins."""
    if not (_id(key) and key.isprintable() and len(key) <= 256):
        return False
    prefix, sep, tail = key.partition(":")
    return (not sep or (bool(tail.strip()) and (prefix.casefold() == sport or
            prefix.casefold() not in {"nba", "nfl", "soccer", "tennis", "nhl", "wnba", "mlb",
                                      "cbb", "cfb", "cs2", "lol", "dota", "dota2", "val", "valorant", "cod"})))


def _valid_leg(leg):
    if not isinstance(leg, dict) or not all(_id(leg.get(k)) for k in (
            "event_id", "sport", "period", "player_id", "team_id", "stat")):
        return False
    sp, stat, line = leg["sport"], leg["stat"], leg.get("line")
    return (leg["period"] in _PERIODS.get(sp, ())
            and leg.get("scope", leg["period"]) == leg["period"]
            and all(_belongs(sp, leg[k]) for k in ("player_id", "team_id", "event_id"))
            and (stat in _STATS[sp] or (sp, stat) in COMBO_COMPONENTS)
            and type(line) in (float, int) and -1e6 < line < 1e6 and (2 * line) % 1 == 0
            and (line >= 0 or stat.endswith("_yds"))
            and _time(leg.get("start_utc")) is not None)


def _values(game, legs, components):
    """Extract all requested outcomes from one final. Never splice partial records."""
    players = game.get("players")
    if not isinstance(players, list):
        return None
    by_player = {}
    for p in players:
        if not isinstance(p, dict) or not _id(p.get("player_id")) or p["player_id"] in by_player:
            return None
        by_player[p["player_id"]] = p
    values = []
    for leg in legs:
        p = by_player.get(leg["player_id"])
        if (not p or p.get("played") is not True or p.get("team_id") != leg["team_id"]
                or any(p.get(k, game[k]) != game[k] for k in ("event_id", "sport", "period"))
                or p.get("scope", game["period"]) != game["period"]):
            return None
        stats = p.get("stats")
        if not isinstance(stats, dict):
            return None
        names = COMBO_COMPONENTS.get((leg["sport"], leg["stat"]), (leg["stat"],))
        parts = tuple(stats.get(k) for k in names)
        if any(type(v) is not int or abs(v) >= 1_000_000 or (v < 0 and not k.endswith("_yds"))
               for k, v in zip(names, parts)):
            return None
        if len(parts) > 1 and leg["stat"] in stats:
            total = stats[leg["stat"]]
            if type(total) is not int or total != sum(parts):
                return None
        if components:
            return parts
        values.append(sum(parts))
    return tuple(values)


def _align(legs, observations, as_of, *, components=False):
    """Return a refusal or a complete-case matrix, one row per historical event."""
    cutoff = _time(as_of)
    if not cutoff or not all(_valid_leg(l) for l in legs):
        return _result("missing_identity_scope_or_clock"), None
    first = legs[0]
    start = _time(first["start_utc"])
    if start <= cutoff:
        return _result("target_not_pregame"), None
    for leg in legs:
        if (leg.get("status", "scheduled") != "scheduled"
                or leg.get("availability", "open") != "open"
                or any(leg.get(k) for k in ("hold", "started", "closed", "withheld", "chance_withheld"))
                or any(k in leg and (not _time(leg[k]) or _time(leg[k]) <= cutoff)
                       for k in ("lock_utc", "listed_start_utc", "expires_at"))):
            return _result("closed_or_held_target"), None
        if "known_at" in leg or "observed_at" in leg:
            seen = _time(leg.get("observed_at"))
            known = _time(leg.get("known_at", leg.get("observed_at")))
            if not seen or not known or not seen <= known <= cutoff:
                return _result("late_target_receipt"), None
    if (any(any(l[k] != first[k] for k in ("sport", "period", "event_id"))
            or _time(l["start_utc"]) != start for l in legs)
            or len({l["player_id"] for l in legs}) != len(legs)
            or len({l["team_id"] for l in legs}) > 2):
        return _result("incompatible_targets"), None
    if not isinstance(observations, (list, tuple)) or not observations:
        return _result("missing_dated_observations"), None

    games, conflicts = {}, set()
    for g in observations:
        if (not isinstance(g, dict) or g.get("sport") != first["sport"]
                or g.get("period") != first["period"] or not _id(g.get("event_id"))
                or g["event_id"] == first["event_id"]):
            continue
        observed = _time(g.get("observed_at"))
        known = _time(g.get("known_at", g.get("observed_at")))
        if observed is None or known is None or not observed <= known < cutoff:
            continue  # An update unknown at the cutoff cannot affect inclusion.
        event = g["event_id"]
        began, ended = _time(g.get("start_utc")), _time(g.get("final_at"))
        if (g.get("status") != "final" or not _id(g.get("source"))
                or not _belongs(first["sport"], event) or g.get("scope", first["period"]) != first["period"]
                or not began or not ended or not began < ended <= observed):
            conflicts.add(event)
            continue
        values = _values(g, legs, components)
        signature = (began, ended, values)
        if values is None or games.setdefault(event, signature) != signature:
            conflicts.add(event)

    rows = [(key, *games[key]) for key in sorted(games) if key not in conflicts]
    # Two IDs for a player's same scheduled instant cannot be counted as two games.
    starts = Counter(row[1] for row in rows)
    rows = [r for r in rows if starts[r[1]] == 1]
    evidence = dict(n_games=len(rows), event_ids=[r[0] for r in rows], as_of=cutoff.isoformat())
    if len(rows) < 2:
        return _result("fewer_than_two_complete_games", **evidence), None
    return _result(None, **evidence), [row[-1] for row in rows]


def combo_joint_projection(sport, combo_stat, component_means, line, component_vars=None,
                           *, target=None, observations=None, as_of=None):
    """Estimate covariance from complete games. Means are external scenarios.

    Supplied variances rescale the measured covariance by its correlations.
    Without supplied variances use the measured covariance directly.
    """
    if not enabled():
        return _result("disabled")
    if (not _valid_leg(target) or target["sport"] != sport or target["stat"] != combo_stat
            or type(line) not in (int, float) or target["line"] != line
            or (sport, combo_stat) not in COMBO_COMPONENTS):
        return _result("missing_or_mismatched_combo_target")
    result, rows = _align([target], observations, as_of, components=True)
    if rows is None:
        return result
    totals = [sum(row) for row in rows]
    columns = list(zip(*rows))
    parts = COMBO_COMPONENTS[sport, combo_stat]
    result.update(sport=sport, stat=combo_stat, components=list(parts), line=line,
                  observed_mean=statistics.mean(totals),
                  independent_variance=sum(statistics.variance(col) for col in columns),
                  joint_variance=statistics.variance(totals),
                  covariance=[dict(a=parts[i], b=parts[j], value=statistics.covariance(columns[i], columns[j]))
                              for i, j in combinations(range(len(parts)), 2)],
                  counts=dict(over=sum(t > line for t in totals), under=sum(t < line for t in totals),
                              push=totals.count(line)))
    result.update(observed_joint_variance=result["joint_variance"],
                  observed_independent_variance=result["independent_variance"],
                  observed_covariance=result["covariance"])
    if (not isinstance(component_means, dict) or set(component_means) != set(parts)
            or any(type(m) not in (int, float) or not -1e6 < m < 1e6
                   or (sport == "nba" and m < 0) for m in component_means.values())):
        return result
    if len(rows) <= len(parts):
        result["model_reason"] = "insufficient_complete_games"
        return result
    if component_vars is not None:
        if (not isinstance(component_vars, dict) or set(component_vars) != set(parts)
                or any(type(v) not in (float, int) or not 0 < v < 1e12 for v in component_vars.values())):
            return result
        observed = {k: statistics.variance(col) for k, col in zip(parts, columns)}
        if not all(observed.values()):
            result["model_reason"] = "undefined_component_correlation"
            return result
        scales = {k: math.sqrt(component_vars[k] / observed[k]) for k in parts}
        covariance = [dict(c, value=c["value"] * scales[c["a"]] * scales[c["b"]])
                      for c in result["covariance"]]
        independent = math.fsum(component_vars.values())
        result.update(independent_variance=independent, covariance=covariance,
                      joint_variance=independent + 2 * math.fsum(c["value"] for c in covariance))
    if result["joint_variance"] <= 1e-12 * result["independent_variance"]:
        result["model_reason"] = "degenerate_sum"
        return result
    mean = math.fsum(component_means.values())
    sd = math.sqrt(result["joint_variance"])
    # Model integer settlement by rounding a Gaussian, censoring counts at zero.
    # The supplied mean is the latent location, not the censored expectation.
    pad = 0.5 if line % 1 == 0 else 0
    under = 0.0 if sport == "nba" and line == 0 else _NORMAL.cdf((line - pad - mean) / sd)
    over = _NORMAL.cdf((mean - line - pad) / sd)
    result.update(model_available=True, model_reason=None, method="rounded_gaussian",
                  variance_basis="rescaled" if component_vars is not None else "sample",
                  projection_mean=mean, p_under=under, p_over=over,
                  p_push=max(0.0, 1 - under - over) if pad else 0.0)
    return result


def correlated_slip_prob(legs, *, observations=None, as_of=None):
    """Estimate all-win probability, without pricing pushes, voids or payouts.

    Every joint count uses the very same games, including pushes in the
    denominator. Pairwise phi is descriptive and uses only decided pairs.
    """
    if not enabled():
        return _result("disabled")
    if (not isinstance(legs, (tuple, list)) or not 2 <= len(legs) <= 6
            or not all(isinstance(l, dict) and l.get("side") in ("over", "under") for l in legs)):
        return _result("invalid_legs")
    result, rows = _align(legs, observations, as_of)
    if rows is None:
        return result

    def outcome(value, leg):
        if value == leg["line"]:
            return None
        return int((value > leg["line"]) == (leg["side"] == "over"))

    outcomes = [tuple(outcome(v, l) for v, l in zip(row, legs)) for row in rows]
    pairs = []
    for i, j in combinations(range(len(legs)), 2):
        decided = [(r[i], r[j]) for r in outcomes if r[i] is not None and r[j] is not None]
        a, b = [v[0] for v in decided], [v[1] for v in decided]
        phi = statistics.correlation(a, b) if len(set(a)) == len(set(b)) == 2 else None
        pairs.append(dict(leg_a=i, leg_b=j, decided=len(decided),
                          both_hit=sum(x*y for x, y in decided), phi=phi))
    all_hits = sum(all(row) for row in outcomes)
    result.update(all_hit_games=all_hits, games_with_push=sum(None in r for r in outcomes),
                  observed_all_hit_fraction=all_hits / len(rows),
                  leg_hits=[col.count(1) for col in zip(*outcomes)], pair_correlations=pairs)
    _fit_copula(result, rows, legs)
    return result


def lookup_pair_correlation(leg_a, leg_b, *, observations=None, as_of=None):
    """Historical binary phi. The latent model coefficient is pair_correlations[].rho."""
    study = correlated_slip_prob([leg_a, leg_b], observations=observations, as_of=as_of)
    return study["pair_correlations"][0]["phi"] if study["available"] else None

@lru_cache(maxsize=4)
def _quadrature(order):
    import numpy as np
    x, weights = np.polynomial.legendre.leggauss(order)
    return (x + 1) / 2, weights / 2


def _cdf_batch(z, corr, order):
    """Plackett reduction for a batch of standard Gaussian CDFs.

    Differentiate the CDF along I + t*(R-I). For each pair the derivative
    is its density at both thresholds times the conditional CDF of all
    remaining dimensions. Integrate once, recursing in dimension n-2.
    """
    import numpy as np
    n = z.shape[-1]
    marginals = np.fromiter((_NORMAL.cdf(v) for v in z.flat), dtype=float,
                            count=z.size).reshape(z.shape)
    total = marginals.prod(axis=-1)
    if n == 1:
        return total
    u, weights = _quadrature(order)
    if n == 2:
        # Integrate in angle instead of rho to remove the singular prefactor.
        angle = np.arcsin(corr[..., 0, 1])
        r = np.sin(angle[..., None] * u)
        x, y = z[..., 0, None], z[..., 1, None]
        exponent = -0.25 * ((x-y)**2 / (1-r) + (x+y)**2 / (1+r))
        return total + angle * (np.exp(exponent) @ weights) / math.tau

    # Put more nodes near t=1 for strong conditional dependence.
    t = u * (2-u)
    w = weights * (2-2*u)
    eye = np.eye(n - 2)
    for i, j in combinations(range(n), 2):
        rho = corr[..., i, j]
        if not np.any(rho):
            continue
        keep = [k for k in range(n) if k not in (i,j)]
        r = rho[..., None] * t
        d = 1 - r*r
        x, y = z[..., i, None], z[..., j, None]
        density = np.exp(-0.25 * ((x-y)**2 / (1-r) + (x+y)**2 / (1+r))) / (math.tau*np.sqrt(d))
        a = t[:, None] * corr[..., keep, i][..., None, :]
        b = t[:, None] * corr[..., keep, j][..., None, :]
        beta_a = (a - r[..., None]*b) / d[..., None]
        beta_b = (b - r[..., None]*a) / d[..., None]
        residual = z[..., keep][..., None, :] - beta_a*x[..., None] - beta_b*y[..., None]
        block = corr[..., keep, :][..., keep]
        cov = (eye + t[:, None, None] * (block[..., None, :, :] - eye)
               - beta_a[..., :, None] * a[..., None, :]
               - beta_b[..., :, None] * b[..., None, :])
        sd = np.sqrt(cov.diagonal(axis1=-2,axis2=-1))
        conditional = cov / (sd[..., :, None] * sd[..., None, :])
        joint = _cdf_batch(residual / sd, conditional, order)
        total = total + rho * ((density * joint) @ w)
    return total


def _gaussian_joint(probabilities, matrix):
    """Deterministic Gaussian copula CDF for 2..6 legs, no matrix repair.

    Singular pairs have analytical limits. Higher-dimensional singular or
    ill-conditioned matrices and unresolved quadrature are unsupported.
    """
    import numpy as np
    n = len(probabilities)
    if not 2 <= n <= 6 or any(type(p) not in (int,float) or not 0 < p < 1 for p in probabilities):
        raise ValueError("invalid_probabilities")
    raw = np.asarray(matrix)
    if raw.shape != (n,n) or raw.dtype.kind not in "fiu":
        raise ValueError("invalid_matrix")
    r = raw.astype(float)
    if (not np.isfinite(r).all() or not np.allclose(r, r.T, rtol=0, atol=1e-13)
            or not np.all(r.diagonal() == 1) or (abs(r) > 1).any()):
        raise ValueError("invalid_matrix")
    lo, hi = max(0., math.fsum(probabilities) - n + 1), min(probabilities)
    if n == 2:
        rho = float(r[0,1])
        if abs(rho) == 1:
            return hi if rho == 1 else lo
        if probabilities[0] == probabilities[1] == .5:
            return .25 + math.asin(rho) / math.tau
    elif np.linalg.eigvalsh(r)[0] <= 1e-8:
        raise ValueError("singular_or_non_psd_matrix")
    z = np.array([_NORMAL.inv_cdf(p) for p in probabilities])
    prev = None
    with np.errstate(invalid="raise", divide="raise", over="raise", under="ignore"):
        for order in (8,16,32,64) if n == 2 else (8,16,32):
            p = float(_cdf_batch(z, r, order))
            if prev is not None and math.isclose(prev, p, rel_tol=1e-8, abs_tol=1e-12):
                if not lo - 1e-12 <= p <= hi + 1e-12:
                    raise ValueError("probability_bound_failure")
                return min(hi, max(lo, p))
            prev = p
    raise ValueError("unresolved_quadrature")


def _normal_scores(values):
    """Midranks map each block of ties to the center of its probability mass."""
    counts = Counter(values)
    scores, prior = {}, 0
    for value, count in sorted(counts.items()):
        scores[value] = _NORMAL.inv_cdf((prior + count/2) / len(values))
        prior += count
    return [scores[x] for x in values]


def _marginal(leg):
    p, push = leg.get("p_win"), leg.get("p_push", 0.)
    return (leg.get("p_basis", "unconditional") == "unconditional"
            and type(p) in (int, float) and 0 < p < 1
            and type(push) in (int, float) and 0 <= push < 1 and p+push <= 1
            and (not push or leg["line"] % 1 == 0))


def _fit_copula(result, rows, legs):
    if not all(_marginal(l) for l in legs):
        return
    n = len(legs)
    if len(rows) <= n:
        result["model_reason"] = "insufficient_complete_games"
        return
    columns = list(zip(*rows))
    if any(len(set(c)) < 2 for c in columns):
        result["model_reason"] = "constant_outcome"
        return
    scores = [_normal_scores(c) for c in columns]
    matrix = [[1.0]*n for _ in legs]
    probabilities = [l["p_win"] for l in legs]
    pairs = []
    try:
        for pair in result["pair_correlations"]:
            i, j = pair["leg_a"], pair["leg_b"]
            rho = statistics.correlation(scores[i], scores[j])
            if legs[i]["side"] != legs[j]["side"]:
                rho = -rho
            # Only absorb roundoff in the dot product of normalized vectors.
            rho = min(1., max(-1.,rho))
            matrix[i][j] = matrix[j][i] = rho
            a, b = probabilities[i], probabilities[j]
            both = _gaussian_joint([a,b], [[1.,rho],[rho,1.]])
            pairs.append(dict(pair, rho=rho, p_joint=both, pair_ratio=both/(a*b),
                              negative_trap=rho <= _TRAP_RHO))

        # Canonical order makes numeric reductions invariant to input order.
        order = sorted(range(n), key=lambda i: legs[i]["player_id"])
        def joint(indices):
            return _gaussian_joint([probabilities[i] for i in indices],
                                   [[matrix[i][j] for j in indices] for i in indices])

        p = pairs[0]["p_joint"] if n == 2 else joint(order)
        if n >= 3:
            bounds = [p0["p_joint"] for p0 in pairs]
            if n >= 4:
                bounds.extend(joint(idx) for idx in combinations(order,n-1))
            if p > min(bounds) + 1e-12:
                raise ValueError("subset_bound_failure")
            p = min(p, min(bounds))
        independent = math.prod(probabilities[i] for i in order)
        lift = 100*(p / independent - 1)
        if not math.isfinite(lift) or any(not math.isfinite(k["pair_ratio"]) for k in pairs):
            raise ValueError("unresolved_probability_ratio")
    except ImportError:
        result["model_reason"] = "numpy_unavailable"
        return
    except (ArithmeticError, ValueError) as exc:
        result["model_reason"] = str(exc)
        return
    result.update(model_available=True, model_reason=None, method="gaussian_normal_scores",
                  p_correlated=p, p_independent=independent, lift_pct=lift,
                  pair_correlations=pairs, negative_trap_threshold=_TRAP_RHO,
                  has_negative_trap=any(pair["negative_trap"] for pair in pairs))
