"""Matrix-free Newton step for the shadow tennis model (numpy only).

Exactly three nonzeros per training row: population, server and receiver.
Use the same penalties, pseudo observation, loss and stopping tolerance as
the small-cohort reference. If the linear solve fails, abstain.
"""

import math
import numpy as np


def _solve(matvec, diag, g):
    if not np.isfinite(diag).all() or np.min(diag) <= 0:
        raise ValueError("unusable tennis curvature")
    x = np.zeros_like(g)
    r = g.copy()
    p = r / diag
    rz = float(r @ p)
    tol = 1e-11 * (1 + np.linalg.norm(g))
    for _ in range(min(768, 2 * len(g))):
        hp = matvec(p)
        v = float(p @ hp)
        if not math.isfinite(v) or v <= 0:
            break
        alpha = rz / v
        x += alpha * p
        r -= alpha * hp
        if np.linalg.norm(r) <= tol:
            if np.linalg.norm(matvec(x) - g) <= 10 * tol:
                return x
            break
        z = r / diag
        nxt = float(r @ z)
        p = z + (nxt / rz) * p
        rz = nxt
    raise ValueError("no stable tennis linear solution")


def coefficients(server, receiver, player_count, successes, trials, ridge):
    y, n = np.asarray(successes, float), np.asarray(trials, float)
    b = np.zeros(1 + 2 * player_count)
    b[0] = math.log((y.sum() + 0.5) / (n.sum() - y.sum() + 0.5))
    pen = np.full_like(b, ridge)
    pen[0] = 0.0

    def predict(x):
        return x[0] + x[server] + x[receiver]

    def reduce_points(v):
        return np.concatenate(
            (
                [v.sum()],
                np.bincount(server - 1, weights=v, minlength=player_count),
                np.bincount(receiver - 1 - player_count, weights=v, minlength=player_count),
            )
        )

    def loss(x):
        z = predict(x)
        return float(
            np.sum(n * np.logaddexp(0, z) - y * z)
            + 0.5 * np.sum(pen * x * x)
            + np.logaddexp(0, x[0])
            - 0.5 * x[0]
        )

    for _ in range(100):
        p = 1 / (1 + np.exp(-np.clip(predict(b), -40, 40)))
        pop = 1 / (1 + math.exp(-float(np.clip(b[0], -40, 40))))
        grad = reduce_points(n * p - y) + pen * b
        grad[0] += pop - 0.5
        if np.max(np.abs(grad)) < 1e-6 * (1 + n.sum()):
            return b.tolist()
        w = n * p * (1 - p)
        adj = pen.copy()
        adj[0] = pop * (1 - pop)

        def hessian(x):
            return reduce_points(w * predict(x)) + adj * x

        step = _solve(hessian, reduce_points(w) + adj, grad)
        old = loss(b)
        scale = 1.0
        while scale > 1e-9 and loss(b - scale * step) > old:
            scale *= 0.5
        if scale <= 1e-9:
            break
        b -= scale * step
    raise ValueError("tennis point fitting failed")
