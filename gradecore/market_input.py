"""Exact, dated, non-duplicated independent prices for the PG-04 research stream.
Settlement compatibility here is only for the probability given a result.
A void or a tied line can still reprice an actual multi-pick entry.
"""

from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone
import math
from . import book_rules
from .market_snapshot import Market, Quote, consensus, finite, present

PRICE_INPUT_VERSION = "pg-market-read-1"
REGULAR = {"balanced", "main", "standard"}
# Latest day on which the shared pick'em basis was verified. A date without
# a precise observation time becomes available on the NEXT date only.
BASIS_KNOWN = "2026-11-13T00:00:00Z"


def instant(s):
    if finite(s):
        return s
    if isinstance(s, str):
        try:
            t = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if t.tzinfo is not None:
                return t.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def _verified_at(day):
    try:
        t = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return max(t + 86400, instant(BASIS_KNOWN))


def rule_matches(source, sport, line):
    r = book_rules.rule(source, sport) or {}
    known = _verified_at(r.get("read_at"))
    if not known or r.get("dnp") != "void" or r.get("overtime") != "included":
        return None
    if float(line).is_integer() and r.get("push") != "refund":
        return None
    return known


def _identity(offer):
    return tuple(offer.get(k) for k in ("league", "event_id", "player_id", "stat", "scope", "line"))


def _exact(sport, key, src, q):
    seen = instant(q.get("observed_at"))
    posted = instant(q.get("known_at"))
    prior = q.get("source_updated_at")
    source_at = instant(prior)
    stamp = source_at if prior is not None else seen
    ok = seen is not None and posted is not None and seen <= posted and stamp is not None and stamp <= seen
    if not ok or not q.get("rule_version") or not present(q.get("rule_version")):
        stamp = None
    rule = rule_matches(src, sport, key.line)
    sides = q.get("sides")
    prices = {}
    if isinstance(sides, (list, tuple)) and len(sides) == 2:
        for s in sides:
            if (
                isinstance(s, dict)
                and s.get("offered") is True
                and s.get("price_format") == "decimal"
                and s.get("side") in ("over", "under")
            ):
                prices[s["side"]] = s.get("price")
    active = q.get("availability") == "open" and q.get("variant") in REGULAR and q.get("promotional") is False
    return Quote(
        key, src, stamp, posted, rule, prices.get("over"), prices.get("under"), active, rule is not None,
        expires=q.get("expires"),
    )


def reference(offer, rows, as_of, start):
    """Exact quote bundle from one forecast. A missing bundle yields no independent price."""
    when = instant(as_of)
    t = instant(start)
    base = _identity(offer)
    sport, ev, player, stat, scope, line = base
    app = offer.get("platform")
    rule = offer.get("rule_version")
    if not when or not t or not 0 < when < t or app not in {"underdog", "prizepicks"}:
        raise ValueError("invalid target time or app")
    if not finite(line) or not math.isfinite(line) or not present(rule):
        raise ValueError("unknown target terms")
    at = instant(offer.get("observed_at"))
    known = instant(offer.get("known_at"))
    if not at or not known or not 0 < at <= known <= when:
        raise ValueError("invalid target observation")
    if offer.get("source_updated_at") is not None:
        x = instant(offer.get("source_updated_at"))
        if not x or not 0 < x <= at:
            raise ValueError("target source date")
    if offer.get("availability") != "open" or offer.get("promotional") is not False:
        raise ValueError("unavailable target")
    if not all(present(v) for v in (sport, ev, player, stat, scope, offer.get("variant"))):
        raise ValueError("incomplete market")
    key = Market(*base, offer["variant"], rule)
    qs = []
    drops = Counter()
    for src in rows:
        q = src.get("quote") if isinstance(src, dict) else None
        provider = src.get("source") if isinstance(src, dict) else None
        if not isinstance(q, dict) or not present(provider) or q.get("platform") != provider:
            drops["missing_constituent"] += 1
        elif _identity(q) != base or not finite(q["line"]):
            drops["different_market"] += 1
        else:
            qs.append(_exact(sport, key, provider, q))
    found = consensus(key, app, when, qs)
    drops.update(dict(found.drops))
    return replace(found, drops=tuple(sorted(drops.items())))
