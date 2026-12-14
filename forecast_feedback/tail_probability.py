"""Private, registered probability trials. Never determine public grades or units.

Probabilities in the common contract are ordered Over, Under, Push. The
decisive Over estimate is conditional on a non-push, separately from the
probability of the exact whole-number tie. One-sided, historical-only and
off-scope offers have no comparison here.
"""

from __future__ import annotations

from collections import defaultdict
import math
import os

from . import opportunity as op

REGISTERED = "2026-12-14T19:13:11Z"
PROTOCOL = "b4b029acd3e329b99e3317b36aa4eec00717e01197b5789587d3fadeef741797"
STATES = ("over", "under", "push")


class Missing(ValueError):
    pass


def _require(condition, reason):
    if not condition:
        raise Missing(reason)


def triple(data, prefix="p_"):
    return tuple(data.get(prefix + k) for k in STATES)


def _check(probs, line, *, tolerance=1e-8):
    over, under, push = probs
    _require(all(op.number(x) and 0 <= x <= 1 for x in probs), "invalid_probability")
    _require(
        abs(math.fsum(probs) - 1) <= tolerance and (float(line).is_integer() or push <= tolerance),
        "probability_mass",
    )
    _require(over + under > 0 and push < 1, "no_decisive_probability")
    return over / (over + under), push if float(line).is_integer() else 0.0


def _cap(p):
    return max(0.22, min(0.78, p))


def attach(row, native, method, calculate):
    """Safely append diagnostics to a new private point row before it is sealed."""
    if (
        os.environ.get("SCOUT_OPPORTUNITY_PROBABILITIES", "1") == "0"
        or op.ts(row["baseline_at"]) < op.ts(REGISTERED)
        or row.get("sides_offered") != ["over", "under"]
        or row.get("variant") not in ("standard", "balanced")
        or row.get("promotional")
        or row["version"].startswith("research:")
    ):
        return row
    data = dict(tail_protocol=PROTOCOL, tail_method=method)
    try:
        cs2 = row["sport"] == "cs2"
        _require(op.number(row["line"]) and row["line"] >= 0, "invalid_count_line")
        p, push = _check(native, row["line"], tolerance=0.000151 if cs2 else 0.000001)
        kills = cs2 and row["stat"] == "kills"
        data.update(raw_baseline_over=_cap(p) if kills else p, raw_baseline_push=push)
        if kills:
            data["uncapped_baseline_over"] = p
        _require(op.number(row["candidate"]), "point_abstained")
        values = calculate()
        q, tie = _check(values, row["line"])
        data.update(raw_candidate_over=_cap(q) if kills else q, raw_candidate_push=tie)
        if kills:
            data["uncapped_candidate_over"] = q
    except Missing as e:
        data["tail_missing"] = str(e)
    except (TypeError, AttributeError, KeyError, IndexError, ValueError, ArithmeticError):
        data["tail_missing"] = "invalid_distribution_input"
    if len(op.encode(dict(row, **data))) < 5900:
        row.update(data)
    return row


def from_counts(samples, line):
    n = len(samples)
    _require(n > 0, "no_draws")
    over = sum(int(v) for k, v in samples.items() if k > line)
    under = sum(int(v) for k, v in samples.items() if k < line)
    push = int(samples.get(line, 0))
    size = over + under + push
    _require(
        size > 0
        and all(
            op.number(k) and k >= 0 and int(k) == k and type(v) is int and v >= 0 for k, v in samples.items()
        ),
        "invalid_draws",
    )
    return over / size, under / size, push / size


def _at_line(mass, line):
    below = math.fsum(p for k, p in enumerate(mass) if k < line)
    above = math.fsum(p for k, p in enumerate(mass) if k > line)
    push = mass[int(line)] if float(line).is_integer() and 0 <= line < len(mass) else 0.0
    return min(1.0, above), min(1.0, below), push


def tilt(mass, target):
    """Minimum relative entropy update subject to a new expected count."""
    _require(
        1 <= len(mass) <= 4096
        and all(op.number(p) and 0 <= p <= 1 for p in mass)
        and abs(math.fsum(mass) - 1) <= 1e-7,
        "invalid_mass",
    )
    keep = [(k, math.log(p)) for k, p in enumerate(mass) if p > 0]
    left, right = keep[0][0], keep[-1][0]
    _require(op.number(target) and left <= target <= right, "outside_support")
    if target in (left, right):
        return [float(i == target) for i in range(len(mass))]
    lower, upper, t = -800.0, 800.0, 0.0
    for _ in range(48):
        logs = [logp + t * (k - target) for k, logp in keep]
        top = max(logs)
        weights = [math.exp(logp - top) for logp in logs]
        scale = math.fsum(weights)
        diff = math.fsum(w * (k - target) for (k, _), w in zip(keep, weights)) / scale
        if abs(diff) < 1e-8:
            out = [0.0] * len(mass)
            for (k, _), w in zip(keep, weights):
                out[k] = w / scale
            return out
        if diff > 0:
            upper = t
        else:
            lower = t
        var = math.fsum(w * (k - target - diff) ** 2 for (k, _), w in zip(keep, weights)) / scale
        step = t - diff / var if var > 1e-12 else math.inf
        # Keep a bracket when the mean lies near a support boundary.
        t = step if lower < step < upper and abs(step - t) < 8 else (lower + upper) * 0.5
    raise Missing("mean_not_attained")


def count_shift(f, target):
    mass, line = f["pmf"], f["line"]
    updated = tilt(mass, target)
    old = _at_line(mass, line)
    _require(
        all(abs(x - y) < 1e-7 for x, y in zip(old, triple(f["outcome_probs"], ""))), "baseline_pmf_mismatch"
    )
    return _at_line(updated, line)


def dispersion(counts, expected):
    """Excess count variance over Poisson, shrunk by eight prior observations."""
    n = len(counts)
    _require(
        n >= 3
        and n == len(expected)
        and all(op.number(x) and x >= 0 and int(x) == x for x in counts)
        and all(op.number(x) and x >= 0 for x in expected),
        "invalid_role_counts",
    )
    denom = math.fsum(m * m for m in expected)
    _require(denom > 0, "no_observed_rate")
    extra = math.fsum((x - m) ** 2 - x for x, m in zip(counts, expected))
    return n / (n + 8) * max(0.0, extra / denom)


def count(mu, alpha, line):
    """Gamma-Poisson mixture, with a numerically stable Poisson limit."""
    _require(
        op.number(mu)
        and 0 <= mu <= 500
        and op.number(alpha)
        and alpha >= 0
        and op.number(line)
        and 0 <= line <= 1500,
        "count_range",
    )
    if alpha < 1e-9:
        p = math.exp(-mu)
        q = mu
    else:
        p = math.exp(-math.log1p(alpha * mu) / alpha)
        q = mu / (1 + mu * alpha)
    under, tie = 0.0, 0.0
    for k in range(math.floor(line) + 1):
        if k < line:
            under += p
        else:
            tie = p
        p *= q * (1 + k * alpha) / (k + 1)
    return max(0.0, 1 - under - tie), min(1.0, under), min(1.0, tie)


def mixture(groups):
    z = math.fsum(v for v, _ in groups)
    _require(z > 0 and all(w >= 0 for w, p in groups), "empty_mixture")
    return tuple(min(1.0, math.fsum(v * p[i] for v, p in groups) / z) for i in range(3))


def league(counts, games, scope, bo, target, line):
    """Map-wise dispersion and both potential lengths of a best of three."""
    _require(len(counts) >= 5 and games > 0 and target > 0, "missing_role_history")
    alpha = dispersion(counts, [math.fsum(counts) / len(counts)] * len(counts))
    if scope == "123" and bo == 3:
        _require(2 <= games <= 3, "invalid_decider")
        lengths = [(3 - games, 2), (games - 2, 3)]
    else:
        _require(scope in ("1", "12", "123") and len(scope) == games and bo >= games, "invalid_scope")
        lengths = [(1, int(games))]
    return mixture([(w, count(n * target / games, alpha / n, line)) for w, n in lengths])


def soccer(observations, minutes_weights, target, line):
    """Keep the player's historical count and minute denominators paired."""
    goals = [r[2] for r in observations]
    minutes = [r[3] for r in observations]
    _require(
        target > 0 and min(minutes) > 0 and all(0 < m <= 90 and w > 0 for m, w in minutes_weights),
        "unknown_minute_exposure",
    )
    rate = sum(goals) / sum(minutes)
    alpha = dispersion(goals, [rate * m for m in minutes])
    expected = math.fsum(m * w for m, w in minutes_weights) / math.fsum(w for m, w in minutes_weights)
    return mixture([(w, count(target * m / expected, alpha, line)) for m, w in minutes_weights])


def dota(series, target, line):
    """Complete two-map totals only. Use one diffuse pseudo-series for tail support."""
    pairs = defaultdict(dict)
    for eid, position, team, x, weight in series:
        _require(position in (1, 2) and position not in pairs[eid], "duplicate_map")
        _require(
            team and op.number(weight) and weight > 0 and op.number(x) and x >= 0 and int(x) == x,
            "invalid_series",
        )
        pairs[eid][position] = (team, x, weight)
    totals = []
    for maps in pairs.values():
        if len(maps) == 2 and maps[1][0] == maps[2][0]:
            totals.append((int(maps[1][1] + maps[2][1]), math.sqrt(maps[1][2] * maps[2][2])))
    _require(len(totals) >= 6, "few_complete_series")
    _require(0 < target <= 300 and max(n for n, _ in totals) <= 600, "score_range")
    size = max(max(n for n, _ in totals) + 1, math.ceil(target + 12 * math.sqrt(target) + 24))
    mass = [math.exp(-target)]
    for k in range(1, size):
        mass.append(mass[-1] * target / k)
    scale = math.fsum(w for _, w in totals)
    for n, w in totals:
        mass[n] += w * len(totals) / scale
    z = math.fsum(mass)
    return _at_line(tilt([v / z for v in mass], target), line)


def normal(target, sigma, line):
    _require(op.number(sigma) and sigma > 0 and op.number(target) and target >= 0, "invalid_kills_scale")
    high, low = math.floor(line) + 0.5, math.ceil(line) - 0.5
    denom = sigma * math.sqrt(2)
    over = 0.5 * math.erfc((high - target) / denom)
    under = 0.5 * math.erfc((target - low) / denom)
    return over, under, max(0.0, 1 - over - under)
