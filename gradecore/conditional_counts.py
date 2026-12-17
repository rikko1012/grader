"""A single distribution of realized counts, learned independently of entry prices.

The player produced one total even if both pick'em apps published it ten
times.  Learn once from that performance. Evaluate each offer separately.
No published record, letter or betting rule is written by this module.
"""
from collections import Counter
import math

from . import line_feedback as lf

REGISTERED = "2026-12-17T13:24:50Z"
PROTOCOL = "9188adcd544eba7134f03408d2ae0c463022031607ed1a9bfdcd9e562ff42371"
KERNELS = 64
WINDOW = 6 * 3600


def route(row):
    """Only nonnegative unit-count markets. Never infer the support from results."""
    fields = [row[k] for k in ("sport", "stat", "period", "version")]
    sport, stat, period, _ = fields
    if not all(isinstance(k, str) and k.strip() for k in fields):
        return
    if (stat.startswith("fantasy") or "yards" in stat or "yds" in stat or
            stat.endswith(("_pct", "_rate", "_score", "_minutes"))):
        return
    if sport == "tennis" and stat not in ("aces", "double_faults", "breakpoints_won"):
        # Games, sets and tiebreaks require a legal score path.
        return
    if sport not in ("nba", "nfl", "cbb", "cfb", "mlb", "wnba", "nhl",
                     "cs2", "dota", "lol", "valorant", "cod", "soccer", "tennis"):
        return
    return lf.digest([PROTOCOL, *fields])


def _design(line, point):
    return (1., max(-2., min(2., math.log((1. + line) / 8.))),
            max(-2., min(2., (point - line) / math.sqrt(1. + line))))


def _centroids(x, w):
    """Equal-probability cells, conserving total weight and the first moment."""
    import numpy as np
    order = np.argsort(x, kind="stable")
    cdf = np.cumsum(w[order])
    area = np.cumsum(x[order] * w[order])
    grid = np.linspace(0., cdf[-1], KERNELS + 1)
    knots = np.interp(grid, np.r_[0., cdf], np.r_[0., area])
    return np.diff(knots) * KERNELS / cdf[-1]


def fit(samples, group, day):
    """Called after the worker's signed settlement and event-clock checks."""
    if not lf.finite(day) or day <= 0 or day % WINDOW:
        raise ValueError("UTC six-hour boundary required")
    by_player = {}
    conflicts = set()
    for row in samples:
        if (row.cohort != group or not row.valid() or row.point is None
                or not day - lf.MAX_AGE <= row.start < row.settled < day):
            continue
        key = row.event, row.player
        prev = by_player.get(key)
        if prev and (prev.actual != row.actual or prev.start != row.start):
            # Multiple book settlements can disagree on how a stat was counted.
            # Never use either value as the truth in that case.
            conflicts.add(key)
        if prev is None or (row.issued, row.offer) < (prev.issued, prev.offer):
            by_player[key] = row
    eligible = (r for k, r in by_player.items() if k not in conflicts)
    rows = sorted(eligible, key=lambda r: (-r.settled, r.event, r.player, r.offer))[:lf.MAX_ROWS]
    counts = Counter(r.event for r in rows)
    meta = dict(n=len(rows), events=len(counts), conflict=len(conflicts))
    if len(rows) < lf.TRAIN_PLAYERS or len(counts) < lf.TRAIN_EVENTS:
        return dict(meta, reason="pending_history")
    if any(min(r.actual, r.line, r.point) < 0 or not float(r.actual).is_integer()
           or not float(2 * r.line).is_integer() for r in rows):
        return dict(meta, reason="non_count")

    import numpy as np
    x = np.asarray([_design(r.line, r.point) for r in rows])
    y = np.asarray([(r.actual - r.line) / math.sqrt(1 + r.line) for r in rows])
    weight = np.asarray([1. / counts[r.event] for r in rows])
    # Equal event budget, bounded influence of any isolated extreme residual
    # on location. Keep the full observed tail in the predictive distribution.
    prior = np.array([0., 0., .5])
    penalty = np.diag([24., 16., 10.])
    robust = weight * np.minimum(1., 3. / np.maximum(np.abs(y - x @ prior), 1e-8))
    event_ids = {e: i for i, e in enumerate(sorted(counts))}
    idx = [event_ids[r.event] for r in rows]
    gram = np.zeros((len(counts), 3, 3))
    rhs = np.zeros((len(counts), 3))
    np.add.at(gram, idx, x[:, :, None] * x[:, None, :] * robust[:, None, None])
    np.add.at(rhs, idx, x * (y * robust)[:, None])
    a = penalty + gram.sum(axis=0)
    b = penalty @ prior + rhs.sum(axis=0)
    beta = np.linalg.solve(a, b)
    # Cross-fit residuals. No teammate or other offer in the held-out event
    # can contribute to its fitted center. Shape works with NumPy 1 and 2.
    loo = np.linalg.solve(a - gram, (b - rhs)[:, :, None])[:, :, 0]
    resid = y - (x * loo[idx]).sum(axis=1)
    std = math.sqrt(float(np.average((resid - np.average(resid, weights=weight))**2,
                                     weights=weight)))
    if not math.isfinite(std) or std < 1e-6 or not np.isfinite(beta).all():
        return dict(meta, reason="degenerate")
    centers = _centroids(resid, weight)
    # The location regression already fits the intercept.
    centers -= centers.mean()
    return dict(meta, group=group, day=day, source=lf.digest([vars(r) for r in rows]),
                members=sorted(lf.stamp(e) for e in counts), coef=beta.tolist(),
                noise=centers.tolist(), width=.60 * std * len(counts)**(-.20))


def _area(value):
    """Integral of max(0, floor(x)) from 0 to value."""
    if value <= 1:
        return 0.
    k = math.floor(value)
    return k * (value - (k + 1) * .5)


def distribution(centers, half_width, line):
    """Censor below 0, round to integers and integrate each uniform exactly."""
    lower = math.floor(line) + .5
    upper = math.ceil(line) - .5
    width = 2 * half_width
    mean = over = under = 0.
    for m in centers:
        lo, hi = m - half_width, m + half_width
        mean += _area(hi + .5) - _area(lo + .5)
        over += max(0., min(width, hi - lower))
        if line > 0:
            under += max(0., min(width, upper - lo))
    den = width * len(centers)
    return mean / den, over / den, under / den


def predict(model, group, event, at, line, base, *, cap=False):
    if not model or model.get("reason"):
        return dict(reason=(model or {}).get("reason", "no_history"))
    if (model["group"] != group or not lf.finite(at) or not model["day"] <= at < model["day"] + WINDOW
            or not lf.finite(line) or not lf.finite(base) or min(line, base) < 0
            or not float(2 * line).is_integer()):
        raise ValueError("group, clock or count mismatch")
    if lf.stamp(event) in model["members"]:
        return dict(reason="same_event")
    scale = math.sqrt(1. + line)
    z = sum(a*b for a, b in zip(model["coef"], _design(line, base)))
    centers = [line + scale * (z + e) for e in model["noise"]]
    point, po, pu = distribution(centers, max(.5, scale * model["width"]), line)
    if not all(lf.finite(x) for x in (point, po, pu)) or min(po, pu) < 1e-6:
        return dict(reason="degenerate_tail")
    over = po / (po + pu)
    return dict(point=round(point, 6), over=round(max(.22, min(.78, over)) if cap else over, 7),
                push=round(max(0., 1. - po - pu), 7), source=model["source"])
