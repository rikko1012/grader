"""PG-05. Isolated feature tests. Offline only. No promotion or member writes.

One incremental feature on top of the same control calibration, tested on
identical prior outcomes and identical holdout offers. No money or grades.
"""

from collections import defaultdict
from dataclasses import dataclass

from .market_snapshot import finite
from .paired_trials import DAY, MIN_ROWS, MIN_EVENTS, Offer, Outcome, logit, _offset_fit, valid_name


@dataclass(frozen=True)
class Signal:
    name: str
    value: float
    available: float
    source: str

    def __post_init__(self):
        if not (
            valid_name(self.name)
            and valid_name(self.source)
            and finite(self.value)
            and finite(self.available)
            and self.available > 0
        ):
            raise ValueError("supply a finite dated pregame measurement with provenance")


@dataclass(frozen=True)
class Pair:
    signal: str
    plain: float | None
    extra: float | None
    prior_rows: int
    prior_events: int
    reason: str | None = None


def trial(rows, outcomes, requested):
    """Yield (offer, Pair) for every requested factor on every row.

    Each row is an immutable offer and an iterable of Signal. Missing,
    unverifiable and unusable factors abstain. Keep delayed outcomes
    out of training until the first complete UTC day after availability.
    """
    import numpy as np

    requested = tuple(requested)
    if not requested or len(set(requested)) != len(requested) or not all(map(valid_name, requested)):
        raise ValueError("specify distinct named tests")
    cases = defaultdict(lambda: defaultdict(list))
    index = {}
    labels = {}
    seen = set()
    values = {}
    for o, facts in rows:
        if not isinstance(o, Offer):
            raise ValueError("invalid offer")
        identity = o.cohort, o.event, o.player, o.line
        if identity in seen or o.token in index:
            raise ValueError("resolve revisions before replay")
        seen.add(identity)
        index[o.token] = o
        cases[o.cohort][int(o.at // DAY)].append(o)
        values[o.token] = {}
        for f in facts:
            if not isinstance(f, Signal) or f.available > o.at or f.name in values[o.token]:
                raise ValueError("late or duplicate evidence")
            values[o.token][f.name] = f.value

    for r in outcomes:
        if not isinstance(r, Outcome) or r.offer.token in labels or index.get(r.offer.token) != r.offer:
            raise ValueError("missing, ambiguous or duplicate outcome")
        labels[r.offer.token] = r
    for cohort, days in cases.items():
        history = []
        for day, ds in sorted(days.items()):
            hold = {o.event for o in ds}
            usable = [r for r in history if r.known < day * DAY and r.offer.event not in hold]
            today = sorted(ds, key=lambda o: o.key)
            for factor in requested:
                batch = []
                for o in today:
                    if factor in values[o.token]:
                        batch.append(o)
                    else:
                        yield o, Pair(factor, None, None, 0, 0, "missing_feature")
                if not batch:
                    continue
                rows_valid = [r for r in usable if factor in values[r.offer.token]]
                size = len(rows_valid), len({r.offer.event for r in rows_valid})
                reason = None
                if size[0] < MIN_ROWS or size[1] < MIN_EVENTS:
                    reason = "prior_sample"
                else:
                    x = np.asarray([values[r.offer.token][factor] for r in rows_valid], dtype=float)
                    if x.std() <= 1e-9:
                        reason = "constant_history"
                    else:
                        logits = logit([r.offer.control for r in rows_valid])
                        y = np.asarray([float(r.actual > r.offer.line) for r in rows_valid])
                        basic = _offset_fit(logits[:, None], y, logits)
                        extra = _offset_fit(np.column_stack((logits, x)), y, logits)
                        if basic is None or extra is None:
                            reason = "nonconvergence"
                if reason:
                    for o in batch:
                        yield o, Pair(factor, None, None, *size, reason)
                    continue
                zz = logit([o.control for o in batch])
                xx = np.asarray([values[o.token][factor] for o in batch])
                pa = basic(zz[:, None], zz)
                pb = extra(np.column_stack((zz, xx)), zz)
                for o, a, b in zip(batch, pa, pb):
                    if not (np.isfinite(a) and np.isfinite(b)):
                        yield o, Pair(factor, None, None, *size, "nonfinite")
                    else:
                        yield o, Pair(factor, float(a), float(b), *size)
            for o in today:
                r = labels.get(o.token)
                if r and r.decided:
                    history.append(r)
