"""Ephemeral two-sided proof for the private BO3 worker only.

The ordinary board deliberately keeps just the oldest side update and does
not expose boost metadata. Keep one bounded private sidecar. Never include
it in board.json, offer revisions, quote history, or member responses.
"""

from __future__ import annotations

import os
import tempfile
from collections import Counter

from forecast_feedback import opportunity as op

from . import expansion_offers as offers

FILE = "tennis-bo3-current-1215.json"
LIMIT = 256_000
MARKETS = ("sets_won", "sets_played")
FLAGS = (
    "boost",
    "supercharge_type",
    "promotional",
    "promotion",
    "is_promo",
    "is_promotional",
    "discounted",
    "is_discounted",
    "live_event",
    "in_game",
    "is_live",
)


def key(row):
    return op.digest([row["offer_id"], row["revision"], row["ud_ids"], row["observed_at"]])


def clean(line, row):
    ou = line["over_under"]
    active = [s for s in line["options"] if s.get("status") == "active"]
    if (
        len(active) != 2
        or {s["choice"] for s in active} != {"higher", "lower"}
        or any(
            d.get("non_discounted_stat_value") is not None or any(d.get(k) for k in FLAGS)
            for d in (line, ou, *active)
        )
        or (ou.get("id") and ou["id"] != row["ud_ids"][0])
        or (line.get("over_under_id") and line["over_under_id"] != row["ud_ids"][0])
    ):
        return None
    clocks = {}
    for option in active:
        side = "over" if option["choice"] == "higher" else "under"
        value = offers.number(option.get("payout_multiplier"))
        stamp = offers.timestamp(option.get("updated_at"))
        if (
            not stamp
            or not value
            or value <= 0
            or value != row["sides"][side]["multiplier"]
            or op.ts(stamp) > op.ts(row["observed_at"])
        ):
            return None
        clocks[side] = stamp
    return clocks


def prepare(body, rows, observed):
    lines = body.get("over_under_lines") or []
    if not op.on("tennis") or len(lines) > 20_000:
        return None
    wanted = {
        o["offer_id"]: o
        for o in rows
        if o.get("stat") in MARKETS
        and o.get("scope") == "full_game"
        and o.get("variant") == "balanced"
        and o.get("ud_ids")
        and o["observed_at"] == observed
    }
    if len(wanted) > 1000:
        return None
    counts = Counter(str(x.get("id")) for x in lines)
    verified = {}
    for line in lines:
        oid = str(line.get("id"))
        if oid not in wanted or counts[oid] != 1:
            continue
        try:
            clocks = clean(line, wanted[oid])
            if clocks:
                verified[key(wanted[oid])] = clocks
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue
    return {"observed": observed, "lines": verified}


def save(directory, proof):
    # Publication has already succeeded. A missing or interrupted sidecar is
    # harmless. Exact observation and revision checks reject an earlier read.
    raw = op.encode(proof)
    if len(raw) > LIMIT:
        return
    fd, temp = tempfile.mkstemp(dir=directory, prefix="bo3-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        os.replace(temp, directory / FILE)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
