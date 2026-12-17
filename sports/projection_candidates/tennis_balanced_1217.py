"""Private singles forecast. No line, native mean or member recommendation is an input.

One draw of latent service strength is shared for an entire match. Integrate over
the resulting legal games, sets, tiebreaks, return breaks and server changes
exactly at each quadrature node. No independent fits to correlated markets.
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from forecast_feedback import opportunity as op

from . import tennis_matchup as rules

MARKETS = {**rules.MARKETS, "full_game": rules.MARKETS["full_game"] | {"breakpoints_won"}}
SURFACES = {"Hard", "Clay", "Grass", "Carpet"}


def _weights(bags, event, court, before):
    """Opponent history is already reversed. A past meeting must agree in BOTH views."""
    cutoff = op.ts(before)

    def valid(proof):
        return not proof or (proof[0] in SURFACES and op.ts(proof[1]) <= cutoff and proof[2])

    if not valid(court) or any(
        key == event or not cutoff - 365 * 86400 <= v[0] < v[1] <= cutoff or not valid(v[2])
        for bag in bags for key, v in bag.items()
    ):
        return op.skip("unavailable_history")
    left, right = bags
    shared = set(left) & set(right)
    if any(left[k][0] != right[k][0] or left[k][2:4] != right[k][2:4] for k in shared):
        return op.skip("conflicting_head_to_head")
    # Half-life 120 days. A verified match on this surface is worth twice an
    # otherwise equivalent match. Never pretend an unknown court is a match.
    same = [{k for k, v in b.items() if court and v[2] and v[2][0] == court[0]} for b in bags]
    weights = {}
    exposure = []
    for bag, here in zip(bags, same):
        raw = {
            k: 0.5 ** ((cutoff - v[0]) / (120 * 86400)) * (0.5 if here and k not in here else 1.0)
            for k, v in sorted(bag.items())
        }
        n = math.fsum(raw.values())
        exposure.append(n)
        # A player with forty matches should not drown out one with six.
        # After four weighted matches, additional evidence has diminishing influence.
        for k, v in raw.items():
            weights[k] = max(weights.get(k, 0), v / (4 + n))
    rows = {**left, **right}
    ordered = sorted(rows)
    w = np.asarray([weights[k] for k in ordered])
    w /= w.sum()
    effective = min(1 / float(w @ w), 2 * min(exposure))
    return {
        "w": w, "n": effective, "values": [rows[k][3] for k in ordered],
        "proof": {
            "used_matches": list(map(len, bags)), "court_matches": list(map(len, same)),
            "unique_matches": len(rows), "direct_meetings": len(shared),
            "effective_matches": round(effective, 4), "target_court": court,
            "history_hash": op.digest(bags),
            "latest_stat": op.iso(max(v[1] for b in bags for v in b.values())),
        },
    }


@lru_cache(maxsize=1)
def _quadrature():
    # Integrate over the two correlated latent service rates with a fixed rule.
    x, w = np.polynomial.hermite.hermgauss(5)
    return np.asarray([(a, b) for a in x for b in x]) * math.sqrt(2), np.outer(w, w).ravel() / math.pi


def _service_points(values, w, n):
    counts = np.asarray(values, dtype=float).reshape(len(w), 2, 2)
    trials = counts.sum(axis=2)
    if (counts < 0).any() or (trials <= 0).any() or not np.all(counts == np.floor(counts)):
        raise ValueError("invalid service sample")
    rates = (counts[:, :, 0] + 0.5) / (trials + 1)
    mean = w @ rates
    # Regress the serving advantage toward parity, not the overall court speed.
    center = mean.mean() + (mean - mean.mean()) * n / (n + 4)
    # Separate between-match variation from finite point-count noise. The
    # new match shares conditions and skill uncertainty across all its sets.
    noise = np.diag(w @ (rates * (1 - rates) / (trials + 2)))
    residuals = rates - mean
    between = residuals.T @ (residuals * w[:, None]) - noise
    eigen, axes = np.linalg.eigh(between)
    cov = (axes * np.maximum(0, eigen)) @ axes.T + noise / n
    # Symmetric square root keeps the quadrature equivariant to exchanging players.
    slope = center * (1 - center)
    eigen, axes = np.linalg.eigh(cov / np.outer(slope, slope))
    root = (axes * np.sqrt(np.maximum(0, eigen))) @ axes.T
    z, weights = _quadrature()
    logits = np.log(center / (1 - center)) + z @ root
    points = 1 / (1 + np.exp(-np.clip(logits, -30, 30)))
    return points[:, 0], points[:, 1], weights


def _set(a, b):
    """Set score and marginal break counts for either starting server, conditional on skill."""
    win = (rules._hold(a), 1 - rules._hold(b))
    tie = rules._tiebreak(a, b)
    support = {score: i for i, score in enumerate(rules.SCORES)}
    final = np.zeros((2, 14, 2, 7, len(a)))
    for first in range(2):
        initial = np.zeros((2, 7, len(a)))
        initial[:, 0] = 1
        states = {(0, 0): initial}
        for played in range(13):
            server = (first + played) % 2
            nxt = {}
            for (x, y), mass in states.items():
                p = tie if played == 12 else win[server]
                for winner, score, chance in ((0, (x + 1, y), p), (1, (x, y + 1), 1 - p)):
                    if score in support:
                        dest = final[first, support[score]]
                    else:
                        if score not in nxt:
                            nxt[score] = np.zeros_like(mass)
                        dest = nxt[score]
                    # Winning the tiebreak never awards a break of serve.
                    if winner != server and played != 12:
                        dest[winner, 1:] += mass[winner, :-1] * chance
                        dest[server] += mass[server] * chance
                    else:
                        dest += mass * chance
            states = nxt
        if states:
            raise ValueError("unfinished set")
    return final


def _breaks(final, weights, parity):
    """Convolve the break counts, carrying the next server across sets."""
    partitions = {}
    for first in range(2):
        for i in range(14):
            key = (first, int(i >= 7), first ^ int(parity[i]))
            if key not in partitions:
                partitions[key] = np.zeros_like(final[0, 0])
            partitions[key] += final[first, i]
    # Team A and B both receive the same mass. Each tracker counts its own breaks.
    out = np.zeros((2, 19, len(weights)))
    start = np.zeros_like(out)
    start[:, 0] = 0.5
    paths = {(0, 0, 0): start, (0, 0, 1): start}
    for k in range(3):
        nxt = {}
        size = k * 6 + 1
        for (x, y, first), mass in paths.items():
            for winner in range(2):
                for last in range(2):
                    scores = (x + int(winner == 0), y + winner, last)
                    if 2 in scores[:2]:
                        dest = out
                    else:
                        if scores not in nxt:
                            nxt[scores] = np.zeros_like(out)
                        dest = nxt[scores]
                    for breaks in range(7):
                        dest[:, breaks:breaks + size] += (
                            mass[:, :size] * partitions[first, winner, last][:, breaks, None, :]
                        )
        paths = nxt
    return out @ weights


def _service(values, w, n):
    a, b, weights = _service_points(values, w, n)
    final = _set(a, b)
    scores = final[:, :, 0].sum(axis=2)
    (i, j, k), games = rules._paths()
    parity = np.asarray([sum(score) % 2 for score in rules.SCORES])
    mass = np.zeros(len(i))
    for first in range(2):
        second = first ^ parity[i]
        third = second ^ parity[j]
        dist = scores[first, i] * scores[second, j]
        dist *= np.where((k >= 0)[:, None], scores[third, k], 1.0)
        mass += 0.5 * np.einsum("ij,j->i", dist, weights)
    return games, mass, _breaks(final, weights, parity), {
        "serve_point_win": [round(float(weights @ x), 5) for x in (a, b)],
        "hold_probability": [round(float(weights @ rules._hold(x)), 5) for x in (a, b)],
    }


def _sets(values, w, n):
    # No reliable serve counts. Integrate uncertainty in the legal first-set
    # scores without manufacturing service points or opportunities for breaks.
    alpha = np.full(14, 0.5)
    for value, weight in zip(values, w):
        alpha[rules.SCORES.index(value)] += weight * n
    size = alpha.sum()
    (i, j, k), games = rules._paths()
    mass = (alpha[i] / size) * ((alpha[j] + (i == j)) / (size + 1))
    mass *= np.where(k < 0, 1.0, (alpha[k] + (k == i) + (k == j)) / (size + 2))
    return games, mass, None, {}


def distribution(pair, people, event, court, before):
    """One forecast for both players. Use service/return evidence only when both have it."""
    if len(pair) != 2 or len(people) != 2 or len(set(people)) != 2:
        return op.skip("singles_only")
    arm = "service" if all(p.get("service") for p in pair) else "sets"
    bags = [p.get(arm, {}) for p in pair]
    details = {"players": people, "input_cutoff": before, "arm": arm}
    if not all(bags):
        return op.skip("missing_two_sided_history", **details)
    fit = _weights(bags, event, court, before)
    if "missing" in fit:
        return fit
    calculate = _service if arm == "service" else _sets
    games, mass, breaks, proof = calculate(fit["values"], fit["w"], fit["n"])
    totals = games.sum(axis=1)
    sets = (games > games[:, :, ::-1]).sum(axis=1)
    shared = {
        ("full_game", "games_played"): totals.sum(axis=1),
        ("full_game", "sets_played"): sets.sum(axis=1),
        ("full_game", "tie_breakers_played"): (games.sum(axis=2) == 13).sum(axis=1),
        ("set1", "games_played"): games[:, 0].sum(axis=1),
    }
    margins = {}
    for i, player in enumerate(people):
        values = {
            **shared,
            ("full_game", "games_won"): totals[:, i],
            ("full_game", "sets_won"): sets[:, i],
            ("set1", "games_won"): games[:, 0, i],
        }
        for key, counts in values.items():
            margins[player, *key] = np.bincount(counts, weights=mass).tolist()
        if breaks is not None:
            margins[player, "full_game", "breakpoints_won"] = breaks[i].tolist()
    if any(min(v) < 0 or not math.isclose(math.fsum(v), 1, abs_tol=1e-9) for v in margins.values()):
        raise ValueError("invalid match mass")
    return {"event": event, "margins": margins, "evidence": {**details, **fit["proof"], **proof}}


def project(f, result):
    if (f["stat"] == "breakpoints_won" and "missing" not in result
            and result["evidence"]["arm"] != "service"):
        return op.skip("missing_both_service_histories", **result["evidence"]), None
    return rules.project(f, result)
