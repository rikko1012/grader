"""Isolated, point-only supplement for a single observed Underdog side.

The parent protocol, identity and timing seal still apply. No pricing, staking,
lettering, manual pick or release path reads this archive. We never complete a
quote with an inferred opposite side, multiplier or break-even.
"""

from __future__ import annotations

import os
from pathlib import Path

from . import opportunity as op


REGISTERED = "2026-12-14T18:23:19Z"
PROTOCOL = "85b033592c646c9b636ba779cfbf4a2f9ed52914b507cb9be562586837235cf9"
SPORTS = frozenset("soccer tennis cbb cfb nhl mlb wnba valorant cod".split())
STORE = "one-side-1214"
FLAG = "one_sided_offer"


def enabled():
    return op.on() and os.getenv("SCOUT_OPPORTUNITY_ONE_SIDE", "1") != "0"


def journal(root):
    """Only workers create the journal. Exports must stay read-only."""
    target = Path(root) / STORE
    target.mkdir(exist_ok=True)
    return target


def _valid_multiplier(value):
    return value is None or (op.number(value) and value > 0)


def offered(sport, platform, quote):
    sides = quote.get("sides")
    if (
        sport not in SPORTS
        or platform != "underdog"
        or quote.get("platform", platform) != platform
        or quote.get("variant") not in ("standard", "balanced")
        or quote.get("promotional")
        or quote.get("single_ineligible")
        or not isinstance(sides, dict)
        or len(sides) != 1
    ):
        return None
    side, terms = next(iter(sides.items()))
    if (
        side not in ("over", "under")
        or not isinstance(terms, dict)
        or terms.get("offered", True) is not True
        or not _valid_multiplier(terms.get("multiplier"))
    ):
        return None
    return side


def valid(row):
    """Re-verify on export as well as at capture."""
    return (
        row.get("single_protocol") == PROTOCOL
        and row.get("protocol") == op.PROTOCOL
        and row["sport"] in SPORTS
        and row["platform"] == "underdog"
        and not row.get("promotional")
        and row.get("variant") in ("standard", "balanced")
        and row.get("flags") == [FLAG]
        and row.get("sides_offered") in (["over"], ["under"])
        and _valid_multiplier(row.get("side_multiplier"))
        and op.ts(REGISTERED) <= op.ts(row["baseline_at"])
        and op.ts(row["quote_at"]) <= op.ts(row["known"])
        and op.ts(row["quote_at"]) < op.ts(row["quote_until"]) <= op.ts(row["quote_at"]) + 1800
    )


def tag(row, quote, observed, lifetime):
    side = offered(row["sport"], row["platform"], quote)
    if not side or not 0 < lifetime <= 1800:
        raise ValueError("ineligible single-side quote")
    tagged = dict(
        row,
        single_protocol=PROTOCOL,
        variant=quote["variant"],
        flags=[FLAG],
        sides_offered=[side],
        quote_at=op.iso(op.ts(observed)),
        quote_until=op.iso(op.ts(observed) + lifetime),
        side_multiplier=quote["sides"][side].get("multiplier"),
    )
    if not valid(tagged) or len(op.encode(tagged)) > 6000:
        raise ValueError("invalid one-side supplement")
    return tagged
