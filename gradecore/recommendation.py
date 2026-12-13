"""PG-02. One immutable evaluation of an offer, before any presentation logic.

No DB, network, or ambient time. Persist only trusted server inputs. Never deserialize
a member-posted decision as authority. Tracking a receipt is independent of eligibility.
"""

from __future__ import annotations
from dataclasses import asdict, dataclass
from typing import Optional

from .entry_price import Mass, Leg, Price, fingerprint, finite, nonempty

VERSION = "pg-decision-1"


@dataclass(frozen=True)
class Identity:
    sport: str
    event: str
    player: str
    stat: str
    period: str
    platform: str
    variant: str
    offer: str
    revision: str
    line: float
    offered: tuple[str, ...]
    observed: float
    expires: float
    start: float
    rules_hash: str
    modifier: Optional[float] = None
    team: Optional[str] = None


@dataclass(frozen=True)
class Forecast:
    version: str
    route: str
    input_hash: str
    artifact: str
    calibration_hash: str
    policy_hash: str
    as_of: float
    forecast_at: float
    projection: Optional[float]
    side: Optional[str]
    grade: Optional[str]
    basis: str
    units: Optional[float]
    mass: Optional[Mass] = None
    raw: Optional[Mass] = None
    history_n: Optional[int] = None
    display_grade: Optional[str] = None
    release: str = "unknown"
    blockers: tuple[str, ...] = ()
    quote_ids: tuple[str, ...] = ()
    families: tuple[str, ...] = ()
    fair_probability: Optional[float] = None
    news_revision: Optional[str] = None


@dataclass(frozen=True)
class Decision:
    decision_id: str
    parent_decision_id: Optional[str]
    identity: Identity
    forecast: Forecast
    price: Price
    final: float
    displayed: Optional[float]
    reasons: tuple[str, ...]
    status: str
    confidence: str
    available: bool
    version: str = VERSION

    @property
    def eligible(self):
        return self.final > 0 and not self.reasons

    def summary(self):
        return dict(
            decision_id=self.decision_id,
            version=self.version,
            parent_decision_id=self.parent_decision_id,
            hold_codes=self.reasons,
            primary_reason=next(iter(self.reasons), None),
            grade=self.forecast.display_grade or self.forecast.grade,
            units_model=self.forecast.units,
            units_final=self.final,
            shown=self.displayed,
            eligible=self.eligible,
            value=self.status,
            confidence=self.confidence,
            price_status=self.price.status,
            entry_ev=self.price.expected_return if self.status != "unknown" else None,
        )


def _seal(data):
    if isinstance(data, dict):
        return {k: _seal(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [_seal(x) for x in data]
    if isinstance(data, float) and not finite(data):
        return {"nonfinite": str(data)}
    return data


def leg(offer, model):
    """Any price-sensitive change invalidates an earlier combination."""
    key = fingerprint(_seal([VERSION, asdict(offer), asdict(model)]))
    return Leg(
        key,
        offer.event,
        offer.player,
        offer.platform,
        model.side,
        offer.variant,
        model.mass,
        offer.start,
        isinstance(offer.offered, tuple) and model.side in ("over", "under") and model.side in offer.offered,
        offer.modifier,
    )


def holds(offer, model, now):
    # Include every failed check so an operations problem never masquerades as validation.
    reasons = []
    if not all(
        map(
            nonempty,
            (
                offer.sport,
                offer.event,
                offer.player,
                offer.stat,
                offer.period,
                offer.variant,
                offer.platform,
                offer.offer,
                offer.revision,
            ),
        )
    ) or not finite(offer.line):
        reasons.append("identity")
    if (
        not isinstance(offer.offered, tuple)
        or not all(isinstance(s, str) for s in offer.offered)
        or len(set(offer.offered)) != len(offer.offered)
        or set(offer.offered) - {"over", "under"}
        or model.side not in ("over", "under")
        or model.side not in offer.offered
    ):
        reasons.append("unavailable")
    if not all(
        map(finite, (now, offer.observed, offer.start, offer.expires))
    ) or not 0 < offer.observed <= now < min(offer.expires, offer.start):
        reasons.append("stale_or_locked")
    if (
        not all(map(finite, (now, model.as_of, model.forecast_at)))
        or not 0 < model.as_of <= model.forecast_at <= now
    ):
        reasons.append("inputs_unverified")
    if not all(
        map(
            nonempty,
            (
                model.version,
                model.route,
                model.input_hash,
                model.artifact,
                model.calibration_hash,
                model.policy_hash,
            ),
        )
    ) or model.basis not in ("decided", "unconditional", "played"):
        reasons.append("version_unverified")
    if not finite(model.projection) or not isinstance(model.mass, Mass):
        reasons.append("incomplete_forecast")
    elif model.mass.decided(model.side) is None:
        reasons.append("no_decision")
    if model.release != "validated":
        reasons.append("release_" + str(model.release or "unknown"))
    if model.grade not in ("A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-") or (
        model.display_grade is not None
        and model.display_grade not in ("A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-")
    ):
        reasons.append("no_letter")
    if not finite(model.units) or model.units <= 0:
        reasons.append("no_model_stake")
    if not nonempty(offer.rules_hash):
        reasons.append("rules_unknown")
    if offer.platform == "underdog" and (not finite(offer.modifier) or offer.modifier <= 0):
        reasons.append("modifier_missing")
    reasons.extend(model.blockers)
    return tuple(dict.fromkeys(reasons))


def decide(offer, model, *, now, allocation, price=None, parent=None):
    """Run after a validated model. Never infer approval from a letter or missing cap."""
    primary = holds(offer, model, now)
    reasons = list(primary)
    selection = leg(offer, model)
    available = "unavailable" not in reasons
    proof = price if isinstance(price, Price) else Price(reasons=("no_payout_snapshot",))
    if (
        not proof.valid(selection.key, now)
        or not offer.rules_hash
        or proof.rules_hash != offer.rules_hash
        or not finite(offer.start)
        or now >= offer.start
        or not finite(offer.expires)
        or now >= offer.expires
        or "stale_or_locked" in reasons
        or "inputs_unverified" in reasons
        or proof.valid_from < max(offer.observed, model.forecast_at)
        or not available
    ):
        reasons.extend(proof.reasons or ("quote_mismatch_or_expired",))
        value = "unknown"
    elif proof.expected_return <= 1e-12:
        reasons.append("no_positive_value")
        value = "nonpositive"
    else:
        value = "positive"
    if not finite(allocation) or allocation <= 0:
        reasons.append("no_allocation")
    reasons = tuple(dict.fromkeys(reasons))
    final = 0.0 if reasons else min(float(allocation), float(model.units))
    confidence = (
        "validated"
        if model.release == "validated" and not primary
        else "held"
        if model.blockers or model.release == "failed"
        else "unverified"
    )
    # Re-reading the identical effective facts is idempotent. Parent links do not change content IDs.
    digest = fingerprint(_seal([selection.key, asdict(proof), allocation, final, reasons, VERSION]))
    return Decision(
        digest,
        parent if parent != digest else None,
        offer,
        model,
        proof,
        final,
        final if available else None,
        reasons,
        value,
        confidence,
        available,
    )


def allocate(ranked, limits, now):
    """Portfolio caps in addition to each offer's existing allocation.

    Input order is fixed by the caller. An item is (decision, tuple of group IDs).
    Multiple books for the same player share one risk key. No automatic cap relaxation.
    """
    remaining = dict(limits)
    already = set()
    for d, groups in ranked:
        ident = d.identity
        groups = tuple(set(groups))
        risk = (ident.sport, ident.event, ident.player, ident.stat, ident.period)
        cap = min([d.final] + [remaining.get(g, 0) if finite(remaining.get(g)) else 0 for g in groups])
        if not groups or risk in already or not _current(d, now):
            cap = 0.0
        cap = max(0.0, cap)
        if cap:
            for g in groups:
                remaining[g] -= cap
            already.add(risk)
        yield d, cap


def _current(d, now):
    return (
        d.eligible
        and d.price.valid(leg(d.identity, d.forecast).key, now)
        and now < min(d.identity.expires, d.identity.start)
    )


def potd_order(decisions, now):
    """Only actionable entries compete. Evidence and availability precede value."""
    return sorted(
        (d for d in decisions if _current(d, now) and d.status == "positive" and d.confidence == "validated"),
        key=lambda d: (-d.price.expected_return, d.identity.start, d.decision_id),
    )
