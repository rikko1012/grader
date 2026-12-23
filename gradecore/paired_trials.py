"""PG-04 chronological rivals. This module has no write or promotion path.

All predictions are made from immutable inputs with no result fields. No wholesale
time split, refitting on a displayed test batch, or filling book gaps with a model.
Timestamps are UTC epoch seconds. Only an Outcome with its own availability clock
may be passed to the fitter. The public worker does not import numpy via this file.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .market_snapshot import Reference, finite

VERSION = "pg-four-rivals-v1"
DAY = 86400
# No warm-up of 60 results / 15 matches (owner 2026-12-22): every fit below already starts from the live chance (ridge weights 8
# and 12), so a short history moves it a little. Two results from two matches are what a slope needs to exist at all.
MIN_ROWS = 2
MIN_EVENTS = 2


def valid_name(x):
    return isinstance(x, str) and bool(x.strip())


def probability(n):
    return finite(n) and 0 <= n <= 1


@dataclass(frozen=True)
class Cohort:
    sport: str
    stat: str
    scope: str
    platform: str
    variant: str
    version: str
    artifact: str
    route: str
    basis: str
    settlement: str
    population: str

    def __post_init__(self):
        if not all(valid_name(x) for x in vars(self).values()):
            raise ValueError("label every cohort field; use an explicit unknown for an unverified field")


@dataclass(frozen=True)
class Offer:
    cohort: Cohort
    key: str
    event: str
    player: str
    line: float
    start: float
    at: float
    known: float
    control: float
    # Optional independent probability. Never an already market-adjusted forecast.
    independent: float | None = None
    count_mean: float | None = None
    market: Reference | None = None

    def __post_init__(self):
        if not isinstance(self.cohort, Cohort) or not all(
            valid_name(x) for x in (self.key, self.event, self.player)
        ):
            raise ValueError("missing offer identity")
        if (
            not all(finite(x) for x in (self.line, self.start, self.at, self.known))
            or not 0 < self.known <= self.at < self.start
        ):
            raise ValueError("unknown, future or in-play inputs")
        if not probability(self.control) or (
            self.independent is not None and not probability(self.independent)
        ):
            raise ValueError("bad probability")
        if self.count_mean is not None and (
            not finite(self.count_mean) or self.count_mean < 0 or self.line < 0 or self.independent is None
        ):
            raise ValueError("no independent count mean")
        ref = self.market
        if ref is not None:
            c = self.cohort
            k = ref.key
            if (
                k.sport,
                k.event,
                k.player,
                k.stat,
                k.scope,
                k.line,
                k.basis,
                k.settlement,
                ref.target,
                ref.as_of,
            ) != (
                c.sport,
                self.event,
                self.player,
                c.stat,
                c.scope,
                self.line,
                c.variant,
                c.settlement,
                c.platform,
                self.at,
            ):
                raise ValueError("market identity or time mismatch")

    @property
    def token(self):
        return (self.cohort, self.key)

    @property
    def market_p(self):
        return None if self.market is None else self.market.p


@dataclass(frozen=True)
class Outcome:
    offer: Offer
    actual: float
    known: float

    def __post_init__(self):
        if not finite(self.actual) or not finite(self.known) or not self.offer.start < self.known:
            raise ValueError("invalid actual or missing result availability")
        if self.offer.count_mean is not None and (self.actual < 0 or not float(self.actual).is_integer()):
            raise ValueError("non-count outcome for count market")

    @property
    def decided(self):
        return self.actual != self.offer.line


@dataclass(frozen=True)
class Prediction:
    name: str
    p: float | None
    mu: float | None = None
    why: str | None = None
    prior_offers: int = 0
    prior_events: int = 0

    def __post_init__(self):
        if (
            (self.why is None and not probability(self.p))
            or (self.why is not None and self.p is not None)
            or (self.mu is not None and not finite(self.mu))
        ):
            raise ValueError("invalid rival prediction")


def logit(x):
    import numpy as np

    a = np.clip(x, 1e-9, 1 - 1e-9)
    return np.log(a) - np.log1p(-a)


def logistic(x):
    import numpy as np

    return 1 / (1 + np.exp(-np.clip(x, -60, 60)))


def standardize(x):
    import numpy as np

    center = x.mean(axis=0)
    scale = x.std(axis=0)
    scale = np.where(scale > 1e-9, scale, 1.0)
    return center, scale


def design(x, center, scale):
    import numpy as np

    return np.column_stack([np.ones(len(x)), (x - center) / scale])


def _offset_fit(x, y, offset):
    import numpy as np

    center, scale = standardize(x)
    X = design(x, center, scale)
    w = np.zeros(X.shape[1])
    reg = np.diag([8.0] + [12.0] * (len(w) - 1))

    # Convex penalized Bernoulli likelihood, damp Newton steps for high-leverage days.
    def obj(t):
        z = offset + X @ t
        return np.sum(np.logaddexp(0, z) - y * z) + 0.5 * (t @ reg @ t)

    for _ in range(50):
        a = logistic(offset + X @ w)
        grad = X.T @ (a - y) + reg @ w
        if np.max(abs(grad)) < 1e-7:
            break
        delta = np.linalg.solve((X.T * (a * (1 - a))) @ X + reg, grad)
        step = 1.0
        while step > 1e-8 and obj(w - step * delta) > obj(w):
            step *= 0.5
        if step <= 1e-8:
            break
        w -= step * delta
    if np.max(abs(X.T @ (logistic(offset + X @ w) - y) + reg @ w)) > 1e-5:
        return None
    return lambda z, o: logistic(o + design(z, center, scale) @ w)


def _convex_weight(stat, market, y):
    # p=(1-w)*stat+w*market, 0<=w<=1. One convex optimization on prior pairs only.
    import numpy as np

    low = 0.0
    high = 1.0
    for _ in range(48):
        w = (low + high) / 2
        p = np.clip(stat + w * (market - stat), 1e-12, 1 - 1e-12)
        derivative = np.sum((market - stat) * (p - y) / (p * (1 - p))) + 8 * (w - 0.5)
        if derivative < 0:
            low = w
        else:
            high = w
    return (low + high) * 0.5


def _residual(x, y):
    import numpy as np

    center, scale = standardize(x)
    X = design(x, center, scale)
    beta = np.linalg.solve(X.T @ X + np.diag([12.0] * X.shape[1]), X.T @ y)
    errors = np.sort(y - X @ beta)
    return lambda z: design(z, center, scale) @ beta, errors


def _empirical(errors, line, shift):
    import numpy as np

    # Prior count residuals shifted to today's line, then rounded half-up.
    # Count negatives are truncated to zero. All lines here are nonnegative.
    # A boundary belongs to the next count. Exact ties leave the decision denominator.
    mu = line + shift
    low = np.ceil(line) - 0.5 - mu
    high = np.floor(line) + 0.5 - mu
    loses = 0 if line == 0 else int(np.searchsorted(errors, low, side="left"))
    wins = len(errors) - int(np.searchsorted(errors, high, side="left"))
    return ((wins + 0.5) / (wins + loses + 1.0) if wins + loses else None), max(0.0, float(mu))


def _preparation(rows):
    return len(rows), len({r.offer.event for r in rows})


def _ready(size):
    return size[0] >= MIN_ROWS and size[1] >= MIN_EVENTS


def _priceable(o):
    return o.independent is not None and o.market_p is not None


def _residual_inputs(rows):
    import numpy as np

    return np.array([[o.line, o.count_mean - o.line] for o in rows], dtype=float)


def _market_inputs(rows):
    import numpy as np

    s = np.array([o.independent for o in rows])
    m = np.array([o.market_p for o in rows])
    return s, m, np.column_stack([logit(s) - logit(m), [o.line for o in rows]])


def _binary(rows):
    import numpy as np

    return np.array([float(t.actual > t.offer.line) for t in rows])


def _fit(history):
    import numpy as np

    size = _preparation(history)
    counts = [t for t in history if t.offer.count_mean is not None]
    pairs = [t for t in history if _priceable(t.offer)]
    nc = _preparation(counts)
    nm = _preparation(pairs)
    platt = hybrid = marketfit = location = None
    if _ready(size):
        z = logit([r.offer.control for r in history])
        platt = _offset_fit(z[:, None], _binary(history), z)
    if _ready(nc):
        residual = np.array([r.actual - r.offer.line for r in counts])
        null = np.sort(residual)
        avg = float(residual.mean())
        location, errors = _residual(_residual_inputs([r.offer for r in counts]), residual)
    if _ready(nm):
        s, m, x = _market_inputs([r.offer for r in pairs])
        y = _binary(pairs)
        hybrid = _convex_weight(s, m, y)
        marketfit = _offset_fit(x, y, logit(m))

    def predict(o):
        def pair(name, p, n, why=None, mu=None):
            if p is not None and not probability(float(p)):
                return Prediction(name, None, None, "invalid_output", *n)
            return Prediction(
                name,
                float(p) if p is not None else None,
                mu,
                None if p is not None else why or ("fit_failed" if _ready(n) else "warmup"),
                *n,
            )

        cause = None if o.market_p is not None else o.market.reason if o.market else "no_market"
        yield pair("statistical", o.independent, (0, 0), "no_independent")
        yield pair("market", o.market_p, (0, 0), cause)
        cal = None
        if platt is not None:
            c = logit([o.control])
            cal = platt(c[:, None], c)[0]
        yield pair("calibrated", cal, size)
        both = None
        hybrid_p = market_corr = None
        if _priceable(o) and hybrid is not None:
            s, m, x = _market_inputs([o])
            hybrid_p = ((1 - hybrid) * s + hybrid * m)[0]
            if marketfit is not None:
                market_corr = marketfit(x, logit(m))[0]
        elif not _priceable(o):
            both = cause or "no_independent"
        yield pair("hybrid", hybrid_p, nm, both)
        yield pair("market_residual", market_corr, nm, both)
        if o.count_mean is not None and location is not None:
            p0, mu0 = _empirical(null, o.line, 0)
            p1, mu1 = _empirical(errors, o.line, float(location(_residual_inputs([o]))[0]))
            yield pair("empirical_line", p0, nc, "no_decisions", max(0.0, mu0 + avg))
            yield pair("line_residual", p1, nc, "no_decisions", mu1)
        else:
            why = "missing_count_inputs" if o.count_mean is None else None
            yield pair("empirical_line", None, nc, why)
            yield pair("line_residual", None, nc, why)

    return predict


def replay(offers, outcomes):
    """Return exactly one dict per immutable offer, independent of its own eventual outcome."""
    lookup = {}
    seen = set()
    work = defaultdict(lambda: defaultdict(list))
    for o in offers:
        identity = (o.cohort, o.event, o.player, o.line)
        if o.token in lookup or identity in seen:
            raise ValueError("duplicate offer or repeated revision")
        lookup[o.token] = o
        seen.add(identity)
        work[o.cohort][int(o.at // DAY)].append(o)
    results = defaultdict(list)
    used = set()
    for r in outcomes:
        key = r.offer.token
        if key in used or lookup.get(key) != r.offer:
            raise ValueError("ambiguous, duplicate, or unmatched result")
        used.add(key)
        if r.decided:
            results[r.offer.cohort].append(r)
    for cohort, days in work.items():
        settled = sorted(results[cohort], key=lambda r: (r.known, r.offer.key))
        for day, batch in sorted(days.items()):
            cutoff = day * DAY
            events = {o.event for o in batch}
            past = []
            for r in settled:
                if r.known >= cutoff:
                    break
                if r.offer.event not in events:
                    past.append(r)
            fit = _fit(past)
            for o in sorted(batch, key=lambda o: o.key):
                yield o, {pred.name: pred for pred in fit(o)}
