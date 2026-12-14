"""Receipt contract for the separately registered period and workload comparison."""

from __future__ import annotations

import os

from . import opportunity as op, single_offer

SPORTS = frozenset({"cfb", "nhl"})
REGISTERED = "2026-12-14T18:42:37Z"
PROTOCOL = "ee85af4cb2ce606ee0be93ef51cba8ea2992a4710904bbabf895de77f2aaeeae"
STORE = "verified-period-1214"
CONTROL = "research:history-p1"


def enabled(sport):
    return sport in SPORTS and op.on(sport) and os.getenv("SCOUT_VERIFIED_PERIOD", "1") != "0"


def kind(sport, offer):
    """Keep exactly the observed offering. Never infer a second direction."""
    if sport not in SPORTS or offer.get("variant") != "standard" or offer.get("promotional"):
        return None
    sides = offer.get("sides")
    if not isinstance(sides, dict):
        return None
    if sorted(sides) == ["over", "under"]:
        if offer.get("platform") not in ("prizepicks", "underdog"):
            return None
        if all(
            isinstance(t, dict)
            and t.get("offered", True) is True
            and (t.get("multiplier") is None or (op.number(t["multiplier"]) and t["multiplier"] > 0))
            for t in sides.values()
        ):
            return "two_sided"
    if single_offer.enabled():
        return single_offer.offered(sport, offer.get("platform"), offer)
    return None


def valid(row):
    """Pure verification. Never consult the current enable switch for an old receipt."""
    sides = row.get("sides_offered")
    if sides == ["over", "under"]:
        if row.get("flags") or "single_protocol" in row:
            return False
        group = "two_sided"
    elif sides in (["over"], ["under"]) and single_offer.valid(row):
        group = sides[0]
    else:
        return False
    return (
        row.get("period_protocol") == PROTOCOL
        and row.get("sport") in SPORTS
        and row.get("version") == CONTROL
        and row.get("protocol") == op.PROTOCOL
        and row.get("platform") in ("prizepicks", "underdog")
        and not row.get("promotional")
        and row.get("variant") == "standard"
        and row["candidate_version"].startswith("period-workload-1@")
        and row["candidate_version"].endswith(":" + group)
        and all(
            isinstance(row.get(key), str) and len(row[key]) == 64
            for key in ("history_digest", "revisions_digest", "identity_digest")
        )
        and op.ts(REGISTERED) <= op.ts(row["baseline_at"]) == op.ts(row["known"])
        and op.ts(row["quote_at"])
        <= op.ts(row["known"])
        < op.ts(row["quote_until"])
        <= op.ts(row["quote_at"]) + 1800
    )
