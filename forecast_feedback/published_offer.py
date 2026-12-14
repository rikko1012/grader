"""A published snapshot comparison never counts as a second original capture."""

import os
from . import opportunity as op, single_offer

REGISTERED = "2026-12-14T20:38:11Z"
PROTOCOL = "b98bee6c905b4ae898150aab53c4eb4f09c3a6b87cddc28ff3f046496f27cb79"
SPORTS = frozenset("cbb cfb nhl mlb wnba cod valorant".split())
STORES = {"published": "published-1214", "published_side": "published-one-1214"}


def enabled(sport=None):
    return op.on(sport) and os.getenv("SCOUT_PUBLISHED_TRIALS", "1") == "1"


def valid(row, basis):
    """The source cutoff is the immutable forecast time. Only quote freshness is rechecked."""
    try:
        t = op.ts
        single = basis == "published_side"
        return bool(
            basis in STORES
            and row.get("published_protocol") == PROTOCOL
            and row["sport"] in SPORTS
            and row["platform"] in ("prizepicks", "underdog")
            and row["variant"] == "standard"
            and row["version"].startswith("ns-base-3@")
            and row["candidate_version"].startswith("published-workload-1@")
            and row["baseline_forecast_id"].startswith("nsf-")
            and t(REGISTERED) <= t(row["quote_at"]) <= t(row["published_at"]) == t(row["known"])
            and t(op.REGISTERED)
            <= t(row["baseline_at"])
            <= t(row["original_capture"])
            <= t(row["published_at"])
            and t(row["published_at"])
            < t(row["quote_until"])
            <= min(
                t(row["start"]),
                t(row["baseline_at"]) + 10800,
                t(row["quote_at"]) + 300,
                t(row["published_at"]) + 180,
                t(row["source_at"]) + 21600,
            )
            and t(row["source_at"]) <= t(row["published_at"])
            and t(row["original_quote"]) <= t(row["baseline_at"]) <= t(row["original_quote"]) + 1800
            and row["revision"]
            and row["board_revision"]
            and (
                single_offer.valid(row)
                if single
                else row["sides_offered"] == ["over", "under"] and "single_protocol" not in row
            )
        )
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
        return False
