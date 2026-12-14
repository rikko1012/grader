"""Event-balanced point-residual and probability experiments.

Membership is determined by the caller's exact dated offer cohort. No grade,
record or stake code calls these trials. At most one response per player and
event is used. An entire roster gets one vote, just like a single-player event.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import math

REGISTERED = "2026-12-14T19:31:16Z"
PROTOCOL = "3a8e83607624ce3718437ec025501efca53d5a55f01bb210fc247019a73742ae"
DAY = 86400
MAX_AGE = 56 * DAY
MAX_ROWS = 2048
TRAIN_PLAYERS, TRAIN_EVENTS = 60, 15


def finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def digest(item):
    packed = json.dumps(item, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(packed.encode()).hexdigest()


def stamp(event):
    return digest(str(event))[:20]


def logit(p):
    z = max(0.001, min(0.999, p))
    return math.log(z) - math.log1p(-z)


@dataclass(frozen=True)
class Example:
    cohort: str
    event: str
    player: str
    offer: str
    issued: float
    start: float
    settled: float
    line: float
    point: float | None
    over: float | None
    actual: float

    def valid(self):
        return (
            all(isinstance(v, str) and v.strip() for v in (self.cohort, self.event, self.player, self.offer))
            and all(finite(v) for v in (self.issued, self.start, self.settled, self.line, self.actual))
            and 0 < self.issued < self.start < self.settled
            and (self.point is None or finite(self.point))
            and (self.over is None or (finite(self.over) and 0 <= self.over <= 1))
        )


def distinct(history, cohort, before, exclude=()):
    """Resolve an as-of replay without later corrections, ties or schedule drift leaking in."""
    selected = {}
    omitted = set(exclude)
    for r in history:
        if (
            r.cohort != cohort
            or r.event in omitted
            or not r.valid()
            or not before - MAX_AGE <= r.start < r.settled < before
        ):
            continue
        k = r.event, r.player
        prev = selected.get(k)
        if prev is None or (r.issued, r.offer) < (prev.issued, prev.offer):
            selected[k] = r
        elif (r.issued, r.offer) == (prev.issued, prev.offer):
            if (prev.line, prev.point, prev.over, prev.start) != (r.line, r.point, r.over, r.start):
                raise ValueError("ambiguous original offer")
            if r.settled == prev.settled and r.actual != prev.actual:
                raise ValueError("conflicting outcomes")
            if r.settled > prev.settled:
                selected[k] = r
    return sorted(selected.values(), key=lambda r: (-r.settled, r.event, r.player, r.offer))[:MAX_ROWS]


def _terms(history, probability):
    rows = [
        r
        for r in history
        if (
            r.over is not None and r.line != r.actual
            if probability
            else r.point is not None and min(r.line, r.point, r.actual) >= 0 and float(r.actual).is_integer()
        )
    ]
    count = Counter(r.event for r in rows)
    state = dict(offers=len(rows), events=len(count))
    if len(rows) < TRAIN_PLAYERS or len(count) < TRAIN_EVENTS:
        return state
    import numpy as np

    weights = np.array([1 / count[r.event] for r in rows], dtype=float)
    if probability:
        offset = np.array([logit(r.over) for r in rows])
        raw = np.column_stack((offset, [r.line for r in rows]))
    else:
        raw = np.array([[r.line, r.point - r.line] for r in rows], dtype=float)
    center = np.average(raw, axis=0, weights=weights)
    scale = np.sqrt(np.average((raw - center) ** 2, axis=0, weights=weights))
    scale = np.where(scale < 1e-9, 1.0, scale)
    design = np.column_stack((np.ones(len(rows)), np.clip((raw - center) / scale, -4, 4)))
    if probability:
        y = np.array([float(r.actual > r.line) for r in rows])
        beta = _correct_log_odds(design, y, offset, weights)
        if beta is None:
            return dict(state, reason="convergence")
    else:
        error = np.array([r.actual - r.point for r in rows])
        gram = (design.T * weights) @ design + np.diag([30.0, 12.0, 12.0])
        beta = np.linalg.solve(gram, design.T @ (weights * error))
    if not all(np.isfinite(x).all() for x in [center, scale, beta]):
        return dict(state, reason="numerical")
    return dict(state, center=center.tolist(), scale=scale.tolist(), coef=beta.tolist())


def _correct_log_odds(x, y, offset, weights):
    import numpy as np

    penalty = np.diag([8.0, 12.0, 12.0])

    def obj(beta):
        z = offset + x @ beta
        return float(weights @ (np.logaddexp(0, z) - y * z) + 0.5 * (beta @ penalty @ beta))

    beta = np.zeros(3)
    for _ in range(32):
        p = 1 / (1 + np.exp(-np.clip(offset + x @ beta, -50, 50)))
        gradient = x.T @ (weights * (p - y)) + penalty @ beta
        if np.max(np.abs(gradient)) <= 1e-7:
            return beta
        step = np.linalg.solve((x.T * (weights * p * (1 - p))) @ x + penalty, gradient)
        previous = obj(beta)
        for _ in range(20):
            if obj(beta - step) <= previous:
                beta -= step
                break
            step *= 0.5
        else:
            return None
    return None


def fit(history, cohort, day, exclude=()):
    if not finite(day) or day <= 0 or day % DAY:
        raise ValueError("UTC midnight required")
    history = distinct(history, cohort, day, exclude)
    return dict(
        cohort=cohort,
        day=day,
        protocol=PROTOCOL,
        source=digest([vars(r) for r in history]),
        members=sorted({stamp(r.event) for r in history}),
        point=_terms(history, False),
        probability=_terms(history, True),
    )


def _effect(model, a, b):
    intercept, w1, w2 = model["coef"]
    first, second = (max(-4, min(4, (v - c) / s)) for v, c, s in zip((a, b), model["center"], model["scale"]))
    return intercept + w1 * first + w2 * second


def estimate(model, *, cohort, event, issued, line, point, over, cap=False):
    if (
        model["cohort"] != cohort
        or model["protocol"] != PROTOCOL
        or not finite(issued)
        or not model["day"] <= issued < model["day"] + DAY
        or not finite(line)
        or (over is not None and (not finite(over) or not 0 <= over <= 1))
        or (point is not None and not finite(point))
    ):
        raise ValueError("wrong model cohort, time or inputs")
    if stamp(event) in model["members"]:
        return dict(reason="same_event")
    result = dict(source=model["source"])
    location, panel = model["point"], model["probability"]
    for key, m in (("point", location), ("probability", panel)):
        result[key + "_sample"] = [m["offers"], m["events"]]
    if point is not None and min(line, point) >= 0 and "coef" in location:
        result["point"] = max(0.0, point + _effect(location, line, point - line))
    if over is not None and "coef" in panel:
        z = logit(over)
        p = 1 / (1 + math.exp(-max(-50, min(50, z + _effect(panel, z, line)))))
        result["over"] = max(0.22, min(0.78, p)) if cap else p
    if "point" not in result and "over" not in result:
        result["reason"] = panel.get("reason") or location.get("reason") or "warmup"
    return result
