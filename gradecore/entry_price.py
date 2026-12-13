"""PG-03. Price exactly one confirmed selection set, independently of letter bands.

Callers supply a trusted, time-bounded receipt, never a multiplier guess from the
client. Gross returns are integers in the entry currency's minor units. They already
include the returned stake and the platform's rounding and reversion rules. W/L/P/V
are win/loss/push/void from the chosen side's perspective. Unknown is never zero.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
from dataclasses import asdict, dataclass, replace
from typing import Optional

from . import payouts

VERSION = "entry-price-1"
OUTCOMES = "WLPV"
MAX_LEGS = 6


def fingerprint(data):
    raw = json.dumps(data, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def finite(n):
    return type(n) in (int, float) and math.isfinite(n)


def nonempty(text):
    return isinstance(text, str) and text.strip().casefold() not in {
        "",
        "unknown",
        "missing",
        "none",
        "null",
        "n/a",
        "unavailable",
        "unverified",
    }


@dataclass(frozen=True)
class Mass:
    """Exclusive probabilities. All four quantities must be known."""

    over: float
    under: float
    push: float
    void: float

    def __post_init__(self):
        ps = self.over, self.under, self.push, self.void
        if not all(finite(x) and 0 <= x <= 1 for x in ps) or abs(math.fsum(ps) - 1) > 1e-8:
            raise ValueError("invalid probability distribution")

    @classmethod
    def given_play(cls, over, under, push, void):
        """The conditional and unconditional scales must both be valid."""
        played = cls(over, under, push, 0)
        if not finite(void) or not 0 <= void <= 1:
            raise ValueError("unknown or invalid void risk")
        return cls(*(v * (1 - void) for v in (played.over, played.under, played.push)), void)

    def decided(self, side):
        total = self.over + self.under
        if not total or side not in ("over", "under"):
            return None
        return (self.over if side == "over" else self.under) / total

    def branches(self, side):
        chosen = self.over if side == "over" else self.under
        other = self.under if side == "over" else self.over
        return dict(zip(OUTCOMES, (chosen, other, self.push, self.void)))


@dataclass(frozen=True)
class Leg:
    # key includes platform, variant, line, side, revision and model/input versions
    key: str
    event: str
    player: str
    platform: str
    side: str
    variant: str
    mass: Optional[Mass]
    lock: float
    available: bool
    # Only an observed number is acceptable if the platform quotes a side modifier.
    modifier: Optional[float] = None


@dataclass(frozen=True)
class Terms:
    """Frozen payout evidence bound to this exact order of signed legs."""

    entry_id: str
    snapshot_id: str
    platform: str
    kind: str
    keys: tuple[str, ...]
    rules_hash: str
    observed: float
    expires: float
    cost: int
    returns: tuple[tuple[str, int], ...]
    verified: bool
    # A verified absence of pushes is different from unknown tie treatment.
    settlement_verified: bool
    # Set by the trusted joint-model registry, not the request.
    dependence: str = ""
    joint: tuple[tuple[str, float], ...] = ()
    # A joint fit for the same event must be separately approved.
    joint_version: str = ""


@dataclass(frozen=True)
class Price:
    version: str = VERSION
    status: str = "unpriced"
    entry_id: Optional[str] = None
    snapshot_id: Optional[str] = None
    rules_hash: Optional[str] = None
    terms_hash: Optional[str] = None
    price_hash: Optional[str] = None
    keys: tuple[str, ...] = ()
    reference_break_even: Optional[float] = None
    expected_return: Optional[float] = None
    valid_from: Optional[float] = None
    valid_until: Optional[float] = None
    reasons: tuple[str, ...] = ()

    def valid(self, key, now):
        return (
            self.status == "verified"
            and self.version == VERSION
            and not self.reasons
            and bool(self.price_hash and self.rules_hash and self.entry_id and self.snapshot_id)
            and finite(self.expected_return)
            and key in self.keys
            and finite(now)
            and finite(self.valid_from)
            and finite(self.valid_until)
            and self.valid_from <= now < self.valid_until
        )


def base_reference(platform, entry, n, *, standard, unmodified):
    """A published equal-chance reference only. Cannot authorize a recommendation."""
    if standard is not True or unmodified is not True or type(n) is not int or not 2 <= n <= MAX_LEGS:
        return None
    if not nonempty(entry) or platform not in ("prizepicks", "underdog"):
        return None
    return payouts.break_even(platform, entry, n, config=payouts.pickem_config())


def _check_legs(legs, platform, now):
    reasons = []
    if not 2 <= len(legs) <= MAX_LEGS or not finite(now):
        return ("invalid_scope",)
    if any(not isinstance(x, Leg) for x in legs):
        return ("invalid_leg",)
    for x in legs:
        if (
            not all(map(nonempty, (x.key, x.player, x.event, x.variant)))
            or x.platform != platform
            or x.side not in ("over", "under")
        ):
            reasons.append("identity")
        if x.available is not True:
            reasons.append("unavailable")
        if not finite(x.lock) or x.lock <= now:
            reasons.append("locked")
        if not isinstance(x.mass, Mass) or x.mass.decided(x.side) is None:
            reasons.append("missing_mass")
        if (platform == "underdog" or x.modifier is not None) and (not finite(x.modifier) or x.modifier <= 0):
            reasons.append("modifier_missing")
    if len({x.player for x in legs}) != len(legs) or len({x.key for x in legs}) != len(legs):
        reasons.append("duplicate_selection")
    return tuple(dict.fromkeys(reasons))


def _distribution(legs, terms):
    cols = [x.mass.branches(x.side) for x in legs]
    if terms.dependence == "independent" and not terms.joint:
        if len({x.event for x in legs}) != len(legs):
            return None, "same_event"
        support = [[(k, v) for k, v in c.items() if v > 0] for c in cols]
        return {
            "".join(b[0] for b in seq): math.prod(b[1] for b in seq) for seq in itertools.product(*support)
        }, None
    if terms.dependence != "joint" or not nonempty(terms.joint_version) or not terms.joint:
        return None, "dependence_unknown"
    joint = dict(terms.joint)
    if (
        len(joint) != len(terms.joint)
        or any(
            not finite(p)
            or not 0 <= p <= 1
            or not isinstance(k, str)
            or len(k) != len(legs)
            or set(k) - set(OUTCOMES)
            for k, p in joint.items()
        )
        or abs(math.fsum(joint.values()) - 1) > 1e-8
    ):
        return None, "joint_invalid"
    for i, col in enumerate(cols):
        for code, p in col.items():
            if abs(math.fsum(v for k, v in joint.items() if k[i] == code) - p) > 1e-8:
                return None, "joint_marginals"
    return {k: v for k, v in joint.items() if v > 0}, None


def price(legs, terms, now):
    """Check evidence before doing arithmetic. Never returns a partial or guessed EV."""
    try:
        return _price(tuple(legs), terms, now)
    except (TypeError, ValueError, ArithmeticError, AttributeError):
        return Price(reasons=("malformed_evidence",))


def _price(legs, terms, now):
    if not isinstance(terms, Terms):
        return Price(reasons=("no_payout_snapshot",))
    if not (
        2 <= len(legs) <= MAX_LEGS
        and isinstance(terms.returns, tuple)
        and isinstance(terms.joint, tuple)
        and len(terms.returns) <= 4 ** len(legs)
        and len(terms.joint) <= 4 ** len(legs)
    ):
        return Price(reasons=("invalid_scope",))
    reasons = list(_check_legs(legs, terms.platform, now))
    if not all(isinstance(x, Leg) for x in legs):
        return Price(reasons=("invalid_leg",))
    keys = tuple(x.key for x in legs)
    if terms.verified is not True or not all(map(nonempty, (terms.snapshot_id, terms.entry_id, terms.kind))):
        reasons.append("terms_unverified")
    if (
        terms.platform not in ("prizepicks", "underdog")
        or not isinstance(terms.keys, tuple)
        or terms.keys != keys
    ):
        reasons.append("selection_changed")
    if terms.settlement_verified is not True or not nonempty(terms.rules_hash):
        reasons.append("settlement_unknown")
    if (
        not all(map(finite, (terms.observed, terms.expires, now)))
        or not 0 < terms.observed <= now < terms.expires
    ):
        reasons.append("expired_or_future")
    if type(terms.cost) is not int or not 0 < terms.cost <= 10**12:
        reasons.append("cost_unknown")
    gross = dict(terms.returns)
    if len(gross) != len(terms.returns) or any(
        type(v) is not int
        or not 0 <= v <= 10**15
        or not isinstance(k, str)
        or len(k) != len(legs)
        or set(k) - set(OUTCOMES)
        for k, v in gross.items()
    ):
        reasons.append("invalid_returns")
    ref = base_reference(
        terms.platform,
        terms.kind,
        len(legs),
        standard=all(x.variant == "standard" for x in legs),
        unmodified=all(
            (x.modifier == 1 or (x.modifier is None and x.platform == "prizepicks")) for x in legs
        ),
    )
    proof = Price(
        terms_hash=fingerprint(asdict(terms)),
        entry_id=terms.entry_id,
        snapshot_id=terms.snapshot_id,
        rules_hash=terms.rules_hash,
        keys=keys,
        reference_break_even=ref,
        valid_from=terms.observed,
        price_hash=fingerprint([VERSION, asdict(terms), [asdict(x) for x in legs]]),
    )
    if reasons:
        return replace(proof, reasons=tuple(dict.fromkeys(reasons)))
    probs, problem = _distribution(legs, terms)
    if problem or not probs or probs.keys() - gross.keys():
        return replace(proof, reasons=(problem or "incomplete_return_matrix",))
    expected = math.fsum(prob * gross[outcome] for outcome, prob in probs.items()) / terms.cost - 1
    return replace(
        proof,
        status="verified",
        expected_return=expected,
        valid_until=min(terms.expires, *(x.lock for x in legs)),
    )


def reconcile(application, terms, outcome, actual_cost, actual_return):
    """Separate realized return from forecast EV. A receipt alone cannot fill a payout matrix."""
    if not isinstance(application, Price) or application.status != "verified" or not isinstance(terms, Terms):
        return None
    if application.entry_id != terms.entry_id or application.snapshot_id != terms.snapshot_id:
        return None
    if application.terms_hash != fingerprint(asdict(terms)) or not nonempty(outcome):
        return None
    if (
        type(actual_cost) is not int
        or type(actual_return) is not int
        or terms.cost != actual_cost
        or actual_cost <= 0
        or actual_return < 0
        or dict(terms.returns).get(outcome) != actual_return
    ):
        return None
    return actual_return / actual_cost - 1
