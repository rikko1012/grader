"""PG-05A2: offline integer rivals; no live reader or release logic.

The threshold becomes an input to the challenger, never to the independent
control. Estimate and freeze a count distribution ONCE per main quote. A
different threshold reads the same curve. A reference to a team moneyline
is never substituted for a player probability.
"""

from collections import defaultdict
from dataclasses import dataclass
import math

from .market_snapshot import finite
from .paired_trials import DAY, MIN_EVENTS, MIN_ROWS, Offer, Outcome, design, standardize, valid_name


@dataclass(frozen=True)
class MatchPrice:
    """Exact pregame, two-way decimal odds for a team in the target series."""

    event: str
    team: str
    bookmaker: str
    win_model: str
    raw_win: float
    win_price: float
    loss_price: float
    checked: float
    available: float
    independent_at: float
    market_free: bool
    exchange: bool = False
    liquid: bool = False
    settlement_verified: bool = False

    def difference(self, row, team):
        values = (
            self.raw_win,
            self.win_price,
            self.loss_price,
            self.checked,
            self.available,
            self.independent_at,
        )
        if (
            not all(finite(x) for x in values)
            or self.event != row.event
            or self.team != team
            or not all(valid_name(x) for x in (self.bookmaker, self.team, self.win_model))
            or self.market_free is not True
            or self.settlement_verified is not True
            or self.bookmaker.casefold() == row.cohort.platform.casefold()
            or not 0 < self.raw_win < 1
            or min(self.win_price, self.loss_price) <= 1
            or not 0 < self.independent_at <= row.at
            or not 0 < self.checked <= self.available <= row.at
            or row.at - self.checked > (300 if self.exchange else 1800)
            or type(self.exchange) is not bool
            or self.exchange
            and self.liquid is not True
        ):
            return None
        mass = 1 / self.win_price + 1 / self.loss_price
        if not 1 - 1e-12 <= mass <= 1.10 + 1e-12:
            return None
        return (1 / self.win_price) / mass - self.raw_win


@dataclass(frozen=True)
class Anchor:
    row: Offer
    maps: int
    rank: int
    concentration: float
    known: float
    team: str | None = None
    price: MatchPrice | None = None

    def __post_init__(self):
        o = self.row
        if (
            not isinstance(o, Offer)
            or o.cohort.sport != "cs2"
            or o.cohort.stat not in ("kills", "hs")
            or o.cohort.scope not in ("maps1_2", "12")
            or o.cohort.route not in ("perf-cm2", "perf-cm3")
            or o.cohort.variant != "standard"
            or o.independent is None
            or o.count_mean is None
            or o.line > 1000
            or o.count_mean > 1000
            or type(self.maps) is not int
            or self.maps < 1
            or type(self.rank) is not int
            or self.rank not in range(1, 7)
            or not finite(self.concentration)
            or not 0 < self.concentration <= 1
            or not finite(self.known)
            or not 0 < self.known <= o.at
            or self.price is not None
            and not isinstance(self.price, MatchPrice)
        ):
            raise ValueError("missing exact, pregame cm-2 anchor or context")

    def features(self, market=False):
        values = (self.row.count_mean - self.row.line, math.log1p(self.maps), self.rank, self.concentration)
        if market:
            delta = self.price.difference(self.row, self.team) if self.price else None
            return (*values, delta) if delta is not None else None
        return values


@dataclass(frozen=True)
class Distribution:
    probabilities: tuple

    def __post_init__(self):
        if (
            not self.probabilities
            or not isinstance(self.probabilities, tuple)
            or any(not finite(x) or x < 0 for x in self.probabilities)
            or not math.isclose(math.fsum(self.probabilities), 1, abs_tol=1e-12, rel_tol=0)
        ):
            raise ValueError("invalid count probabilities")

    @property
    def mean(self):
        return math.fsum(i * x for i, x in enumerate(self.probabilities))

    def split(self, line):
        """Unconditional on a tie, conditional on the player completing the period."""
        if not finite(line) or line < 0:
            raise ValueError("invalid line")
        z = self.probabilities
        if line > len(z) - 1:
            return (0.0, 1.0, 0.0)
        over = math.fsum(z[math.floor(line) + 1 :])
        under = math.fsum(z[: math.ceil(line)])
        tie = z[int(line)] if int(line) == line else 0.0
        return (over, under, tie)

    def over(self, line):
        a, b, _ = self.split(line)
        return a / (a + b) if a + b else None


def lattice(samples):
    """Split a fractional observation between its two adjacent counts without rounding bias."""
    import numpy as np

    vals = np.asarray(samples, dtype=float)
    if vals.ndim != 1 or not len(vals) or not np.isfinite(vals).all() or vals.max() > 10000:
        raise ValueError("unexpected response")
    z = np.maximum(0, vals)
    lo = np.floor(z).astype(int)
    f = z - lo
    p = np.bincount(lo, 1 - f, minlength=int(lo.max()) + 2) + np.bincount(lo + 1, f)
    p = p / p.sum()
    return Distribution(tuple(p.tolist()))


def _learn(examples, market):
    import numpy as np

    decided = [a for a, r in examples if r.decided]
    if len(decided) < MIN_ROWS or len({a.row.event for a in decided}) < MIN_EVENTS:
        return None
    target = np.array([r.actual - a.row.line for a, r in examples], dtype=float)
    z = np.asarray([a.features(market) for a, r in examples], dtype=float)
    center, scale = standardize(z)
    x = design(z, center, scale)
    project = np.linalg.solve(x.T @ x + np.diag([12.0] * x.shape[1]), x.T)
    coef = project @ target
    errors = target - x @ coef
    amp = project @ np.log1p(np.abs(errors))

    def width(matrix):
        return np.exp(np.clip(matrix @ amp - amp[0], -math.log(2), math.log(2)))

    noise = errors / width(x)
    noise -= noise.mean()

    def predict(a):
        design_row = design(np.asarray([a.features(market)], dtype=float), center, scale)
        location = a.row.line + (design_row @ coef)[0]
        return lattice(location + width(design_row)[0] * noise)

    return predict, lambda a: lattice(a.row.line + target)


def replay(anchors, outcomes):
    """Yield anchor, empirical distribution B, residual C, residual D (or None).

    Training groups never mix publishers or fit versions. The paired D comparison
    takes place on its own fully priced subset. Alternate thresholds are never
    accepted as extra training examples.
    """
    samples = defaultdict(lambda: defaultdict(list))
    labels = {}
    seen = set()
    registry = {}
    for a in anchors:
        o = a.row
        identity = (o.cohort, o.event, o.player)
        if o.token in registry or identity in seen:
            raise ValueError("only one primary anchor per subject and offer family")
        registry[o.token] = o
        seen.add(identity)
        samples[o.cohort][int(o.at // DAY)].append(a)
    for r in outcomes:
        if not isinstance(r, Outcome) or r.offer.token in labels or registry.get(r.offer.token) != r.offer:
            raise ValueError("mismatched or duplicate outcome")
        labels[r.offer.token] = r
    for days in samples.values():
        history = []
        for day, today in sorted(days.items()):
            hold = {a.row.event for a in today}
            training = [(a, r) for a, r in history if r.known < DAY * day and a.row.event not in hold]
            fit = _learn(training, False)
            priced = _learn([(a, r) for a, r in training if a.features(True) is not None], True)
            for a in sorted(today, key=lambda a: a.row.key):
                yield (
                    a,
                    fit[1](a) if fit else None,
                    fit[0](a) if fit else None,
                    (priced[0](a) if priced and a.features(True) is not None else None),
                )
                if a.row.token in labels:
                    history.append((a, labels[a.row.token]))
