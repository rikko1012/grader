"""Private receipt contract for the CFB receiving-share comparison."""

import os
import re

from . import opportunity as op
from . import single_offer

REGISTERED = "2026-12-15T05:31:00Z"
PROTOCOL = "0166588baf739576446f5a59ae40592bb8915e01d24d57e32b7571008b3c845a"
STORE = "cfb-receiving-1215"
BASIS = "receiving"
CONTROL = "research:history-p1"


def enabled():
    return op.on("cfb") and os.getenv("SCOUT_CFB_RECEIVING", "1") == "1"


def valid(row):
    """No current enable flags or file hashes are consulted on old records."""
    sides = row.get("sides_offered")
    if sides == ["over", "under"]:
        if "single_protocol" in row or row.get("flags"):
            return False
        group = "two_sided"
    elif sides in (["over"], ["under"]) and single_offer.valid(row):
        group = sides[0]
    else:
        return False
    return (
        row.get("sport") == "cfb"
        and row.get("protocol") == op.PROTOCOL
        and row.get("receiving_protocol") == PROTOCOL
        and row.get("version") == CONTROL
        and row.get("platform") in ("prizepicks", "underdog")
        and row.get("variant") == "standard"
        and not row.get("promotional")
        and row.get("stat") in ("rec", "rec_yds", "rec_td")
        and row.get("period") in ("full_game", "first_half", "q1")
        and not any(
            k in row
            for k in ("period_protocol", "published_protocol", "candidate_over", "grade", "slip_ok", "units")
        )
        and re.fullmatch(r"cfb-receiving-1@[0-9a-f]{20}:" + group, row.get("candidate_version", "")) is not None
        and all(
            re.fullmatch("[0-9a-f]{64}", row.get(k, ""))
            for k in ("history_digest", "revisions_digest", "identity_digest")
        )
        and op.ts(REGISTERED) <= op.ts(row["quote_at"]) <= op.ts(row["known"]) == op.ts(row["baseline_at"])
        and op.ts(row["known"])
        < op.ts(row["quote_until"])
        <= min(op.ts(row["start"]), op.ts(row["quote_at"]) + 300)
    )
