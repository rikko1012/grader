"""PG-02 comparison read for saved, trusted board/card records.

Additional facts must come from linked server-side artifacts. The board JSON alone
cannot establish an exact version release, calibration, void mass or payout. Never
accept a client-supplied validation object. Never send full decisions to members.
"""

from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
from typing import Optional
from .entry_price import Mass, Price, finite, fingerprint
from .recommendation import Identity, Forecast, decide


@dataclass(frozen=True)
class Facts:
    record_hash: str
    route: str
    feature_cutoff: float
    expires: float
    artifact: str
    input_hash: str
    calibration_hash: str
    policy_hash: str
    rules_hash: str
    validation: str
    basis: str
    probability: Optional[Mass]
    allocation: float
    raw: Optional[Mass] = None
    n: Optional[int] = None
    blockers: tuple[str, ...] = ()
    quote_ids: tuple[str, ...] = ()
    families: tuple[str, ...] = ()
    fair_probability: Optional[float] = None
    news_revision: Optional[str] = None


def _utc(v):
    if finite(v):
        return v
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d.timestamp() if d.tzinfo is not None else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _id(v):
    return (str(v) if isinstance(v, str) or type(v) is int else "").strip()


def _side_list(o):
    return tuple(side for side in ("over", "under") if (o.get(side) or {}).get("offered") is True)


def _identity(r, facts):
    e, o, player, m, s = (r.get(k) or {} for k in ("event", "offer", "player", "market", "scout"))
    offered = _side_list(o)
    if (s.get("offer_fact") or {}).get("actionable") is False or s.get("side_unavailable"):
        offered = ()
    start, lock = _utc(e.get("start_utc")), _utc(e.get("lock_utc"))
    if start is not None and lock is not None:
        start = min(start, lock)
    return Identity(
        _id(r.get("sport")),
        _id(e.get("id")),
        _id(player.get("id")) or _id(player.get("key")),
        _id(m.get("stat")),
        _id(m.get("period")),
        _id(o.get("platform")),
        _id(m.get("line_type")),
        _id(o.get("offer_id")),
        _id(o.get("revision")),
        o.get("line"),
        offered,
        _utc(o.get("seen_at")),
        facts.expires if facts else None,
        start,
        facts.rules_hash if facts else "",
        (o.get(s.get("side")) or {}).get("payout"),
        _id(player.get("team")),
    )


def record_hash(r):
    """Do not let the same offer ID confer permission on a replacement read or payout."""
    from dataclasses import asdict
    from .recommendation import _seal

    s = r.get("scout") or {}
    o = r.get("offer") or {}
    return fingerprint(
        _seal(
            [
                asdict(_identity(r, None)),
                o.get("over"),
                o.get("under"),
                (r.get("event") or {}).get("status"),
                r.get("state"),
                r.get("research_only"),
                {
                    k: s.get(k)
                    for k in (
                        "read_rev",
                        "model_version",
                        "forecast_at",
                        "grade",
                        "side",
                        "projection",
                        "p_side",
                        "p_over",
                        "p_under",
                        "p_push",
                        "p_void",
                        "units",
                        "units_model",
                        "no_stake",
                        "hold",
                        "letter_held",
                        "chance_withheld",
                        "news_revision",
                        "offer_fact",
                    )
                },
            ]
        )
    )


def _blocks(row, sc):
    codes = []
    if (row.get("state") or {}).get("kind") != "ok" or (row.get("event") or {}).get("status") != "scheduled":
        codes.append("state")
    if row.get("research_only") or row.get("view_only") or row.get("extra"):
        codes.append("research")
    for k in ("hold", "letter_held", "chance_withheld", "no_stake", "unavailable", "role_change"):
        if sc.get(k):
            codes.append(k)
    if not sc.get("read_rev"):
        codes.append("missing_read")
    return codes


def compare(row, now, *, facts=None, price: Optional[Price] = None, parent=None):
    """Return an immutable decision. No implied approval from absent fields or display flags."""
    sc = row.get("scout") or {}
    blocks = _blocks(row, sc)
    digest = record_hash(row)
    if not isinstance(facts, Facts) or facts.record_hash != digest:
        blocks.append("evidence_changed" if facts else "evidence_missing")
        facts = None
    offer = _identity(row, facts)
    mass = facts.probability if facts else None
    if facts:
        blocks.extend(facts.blockers)
        if facts.news_revision != sc.get("news_revision"):
            blocks.append("news_changed")
        if not sc.get("side") or not finite(sc.get("p_side")) or not 0 <= sc["p_side"] <= 1:
            blocks.append("chance_missing")
        elif isinstance(mass, Mass):
            side = sc["side"]
            got = mass.decided(side)
            if facts.basis in ("unconditional", "played") and got is not None:
                p = getattr(mass, side)
                got = p if facts.basis == "unconditional" else p / (1 - mass.void)
            if got is None or abs(got - sc["p_side"]) > 0.000501:
                blocks.append("chance_mismatch")
    shown = sc.get("units")
    model = sc.get("units_model", shown)
    if not finite(shown) or shown <= 0:
        blocks.append("no_display_allocation")
    if not finite(model) or model <= 0:
        blocks.append("no_model_stake")
    forecast = Forecast(
        _id(sc.get("model_version")),
        facts.route if facts else "",
        facts.input_hash if facts else digest,
        facts.artifact if facts else "",
        facts.calibration_hash if facts else "",
        facts.policy_hash if facts else "",
        facts.feature_cutoff if facts else None,
        _utc(sc.get("forecast_at")),
        sc.get("projection"),
        sc.get("side"),
        sc.get("grade"),
        facts.basis if facts else "unknown",
        model,
        mass,
        raw=facts.raw if facts else None,
        history_n=facts.n if facts else None,
        release=facts.validation if facts else "unknown",
        blockers=tuple(blocks),
        quote_ids=facts.quote_ids if facts else (),
        families=facts.families if facts else (),
        fair_probability=facts.fair_probability if facts else None,
        news_revision=sc.get("news_revision"),
    )
    allocation = (
        min(shown, facts.allocation) if facts and finite(shown) and finite(facts.allocation) else None
    )
    return decide(offer, forecast, now=now, allocation=allocation, price=price, parent=parent)


def surface(d, name):
    """A current reference only. A tracked receipt is always read from its own snapshot."""
    if name not in ("board", "card", "ladder", "other_book", "manual", "generated", "potd", "alert", "slip"):
        raise ValueError("unknown recommendation surface")
    return dict(d.summary(), surface=name, research=d.available and name == "manual" and not d.eligible)
