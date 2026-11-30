"""ar-1130 finding D (owner brief 2026-11-30): the card's "matching results" count, one rule for every sport.

A card lists at most 20 recent results (the chart / table). The line doc's history.matching says how many completed results of
the SAME stat and period the card's own read holds, and the date that read starts at:

    history.matching = {"n": <count>, "since": "YYYY-MM-DD"}

Each producer passes the full newest-first list its read returned (before the 20-result cut), already filtered to completed,
comparable results (the producer's own rules: DNP / void / remake / retirement / partial rows left out exactly as the card's list
leaves them out). Every read is a contiguous newest-first window (CS2: the cached HLTV year; LoL: the newest series of the
player's read; NBA / NFL: the cached player file; soccer / tennis: the research list), so the count is exact for "since the oldest
date in it" - never a claim about the whole database. No count when the list is empty or a date is missing. Pure; no read."""
import math
import re

_DAY = re.compile(r"^\d{4}-\d\d-\d\d")


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def matching(results, value="value", day="date"):
    """{"n", "since"} for a newest-first list of result dicts, or None (empty list, a missing date or a non-numeric value)."""
    rows = [r for r in results or [] if isinstance(r, dict) and _num(r.get(value))]
    if not rows:
        return None
    days = [str(r.get(day) or "")[:10] for r in rows]
    if not all(_DAY.match(d) for d in days):
        return None
    return {"n": len(rows), "since": min(days)}
