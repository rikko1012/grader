"""Receipt contract for the private NHL power-play comparison."""

import os
import re

from . import opportunity as op
from . import single_offer

REGISTERED = "2026-12-15T06:25:00Z"
COMMITTED = "2026-12-15T06:25:23Z"
PROTOCOL = "45d270f5fd2bfa4259631e45d1a06d18b01d33e87d0289c35fadf3125d7fb983"
STORE = "nhl-power-play-1215"
BASIS = "power_play"
CONTROL = "research:history-p1"


def enabled():
    return op.on("nhl") and os.getenv("SCOUT_NHL_POWER_PLAY", "1") == "1"


def valid(row):
    """Versioned historical receipts remain verifiable when the worker changes."""
    sides = row.get("sides_offered")
    if sides == ["over", "under"] and not row.get("flags") and "single_protocol" not in row:
        group = "two_sided"
    elif sides in (["over"], ["under"]) and single_offer.valid(row):
        group = sides[0]
    else:
        return False
    at = op.ts(row["known"])
    ctx = row["fixture"]
    evidence = row["evidence"]
    return (
        row.get("sport") == "nhl"
        and row.get("protocol") == op.PROTOCOL
        and row.get("power_play_protocol") == PROTOCOL
        and row.get("version") == CONTROL
        and row.get("platform") in ("prizepicks", "underdog")
        and row.get("variant") == "standard"
        and not row.get("promotional")
        and row.get("stat") == "power_play_points"
        and row.get("period") == "full_game"
        and not any(
            k in row
            for k in (
                "period_protocol",
                "receiving_protocol",
                "published_protocol",
                "candidate_over",
                "grade",
                "slip_ok",
                "units",
            )
        )
        and re.fullmatch(r"nhl-power-play-1@[0-9a-f]{20}:" + group, row.get("candidate_version", "")) is not None
        and all(
            re.fullmatch("[0-9a-f]{64}", row.get(k, ""))
            for k in ("history_digest", "revisions_digest", "identity_digest")
        )
        and re.fullmatch("[0-9a-f]{64}", ctx["roster_digest"]) is not None
        and ctx["away"] != ctx["home"]
        and len(ctx["anchors"]) <= 3
        and 0 <= at - op.ts(ctx["roster_at"]) <= 21600
        and all(0 <= at - op.ts(x[1]) <= 21600 for x in ctx["anchors"])
        and max(op.ts(REGISTERED), op.ts(COMMITTED)) <= op.ts(row["quote_at"]) <= at == op.ts(row["baseline_at"])
        and at < op.ts(row["quote_until"]) <= min(op.ts(row["start"]), op.ts(row["quote_at"]) + 300)
        and (
            row.get("candidate") is None
            or (
                op.number(row["candidate"])
                and row["candidate"] >= 0
                and 4 <= evidence["appearances"] <= 12
                and 4 <= evidence["opponent_games"] <= 12
                and evidence["team_pp_goals"] >= 3
                and 0 <= evidence["participation"] <= 1
                and bool(ctx["anchors"])
                and all(
                    re.fullmatch("[0-9a-f]{64}", evidence.get(k, ""))
                    for k in ("team_revisions", "opponent_revisions", "locator_revisions")
                )
            )
        )
    )
