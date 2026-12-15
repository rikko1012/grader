"""Private BO3 Brier projection of three simultaneous native marginals.
No data source, pricing model, player history or outcome dependency.
"""

from __future__ import annotations

import math
from itertools import combinations

import numpy as np

REGISTERED = "2026-12-15T06:57:00Z"
PROTOCOL = "18289f5b0c9a65da028302ecb0db4f0b69c5530a509a1bb4bccff94924801058"
SCORES = ((2, 0), (2, 1), (0, 2), (1, 2))
MARKETS = {"sets_won": ("Sets Won", (0.5, 1.5)), "sets_played": ("Sets Played", (2.5,))}
# 0, 1 or 2 wins by the first player, then the second, then match length 2 or 3.
MATRIX = np.array(
    [[a == k for a, b in SCORES] for k in range(3)]
    + [[b == k for a, b in SCORES] for k in range(3)]
    + [[a + b == k for a, b in SCORES] for k in (2, 3)],
    dtype=float,
)
EPS = 1e-10


def _finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def _marginal(x, stat):
    if (
        x.get("stat") != stat
        or x.get("scope") != "full_game"
        or x.get("line") not in MARKETS[stat][1]
        or not all(_finite(x.get(k)) for k in ("p_over", "p_under", "p_push", "projection"))
        or x["p_push"] != 0
        or not 0 <= x["p_over"] <= 1
        or not 0 <= x["p_under"] <= 1
        or abs(x["p_over"] + x["p_under"] - 1) > EPS
    ):
        raise ValueError("unsupported market or invalid native probabilities")
    p, mean = x["p_over"], x["projection"]
    if stat == "sets_played":
        if abs(mean - 2 - p) > EPS:
            raise ValueError("incompatible total mean")
        return (1 - p, p)
    two = mean - p if x["line"] == 0.5 else p
    one = mean - 2 * two
    zero = 1 - one - two
    if min(zero, one, two) < -EPS:
        raise ValueError("incompatible player mean")
    return zero, one, two


def _project(native):
    """Every minimizer is stationary on its positive support. Check all 15 faces."""
    best = None
    for n in range(1, 5):
        for cols in combinations(range(4), n):
            sub = MATRIX[:, cols]
            kkt = np.ones((n + 1, n + 1))
            kkt[:n, :n] = sub.T @ sub
            kkt[-1, -1] = 0
            weights = np.linalg.solve(kkt, np.append(sub.T @ native, 1))[:n]
            if weights.min() < -EPS:
                continue
            # Numerical zeros on the boundary. No probability floor.
            q = np.zeros(4)
            q[list(cols)] = np.maximum(weights, 0)
            q /= q.sum()
            err = MATRIX @ q - native
            loss = float(err @ err)
            if best is None or loss < best[0]:
                best = loss, q
    return best


def reconcile(a, b, total):
    """Player order is supplied by a verified canonical pair. Third line is the match total."""
    native = np.array((*_marginal(a, "sets_won"), *_marginal(b, "sets_won"), *_marginal(total, "sets_played")))
    loss, q = _project(native)
    prices = []
    for idx, x in enumerate((a, b, total)):
        values = [score[idx] if idx < 2 else sum(score) for score in SCORES]
        over = math.fsum(float(w) for v, w in zip(values, q) if v > x["line"])
        under = math.fsum(float(w) for v, w in zip(values, q) if v < x["line"])
        prices.append(
            {
                "p_over": over,
                "p_under": under,
                "p_push": 0.0,
                "projection": math.fsum(v * float(w) for v, w in zip(values, q)),
            }
        )
    return {
        "score_mass": q.tolist(),
        "prices": prices,
        "distance_squared": loss,
        "original_third": total["p_over"],
        "implied_third": 1 - float(native[0]) - float(native[3]),
    }
