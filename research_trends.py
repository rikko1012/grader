"""Compact, display-only board facts from the same most-recent-first results as the card."""
import math
import os


def workspace_fields(games, line, tally=None):
    """Keep the original NBA, NFL and LoL record shape on full workspace rollback.

    These three adapters already cache by units_all.key(), including the side-facts
    flag. The separately cached CS2 hits and newer sports use fields() directly.
    """
    import offer_sides
    import units_all
    if not (offer_sides.enabled() or units_all.enabled()):
        return {}
    return fields(games, line, tally)


def fields(games, line, tally=None):
    """Return avg10, over/under/count in 15 and signed streak in the newest 20. A push stops a streak."""
    if not games or os.environ.get("SCOUT_RESEARCH_1220") == "0" or type(line) not in (int, float) or not math.isfinite(line):
        return {}
    if not isinstance(games, (list, tuple)):
        return {}
    vals = [g.get("value") if isinstance(g, dict) else g for g in games[:20]]
    if not all(type(v) in (int, float) and math.isfinite(v) for v in vals):
        return {}
    first = vals[:10]
    if tally is not None and (len(first) != tally.get("n") or
                              sum(x > line for x in first) != tally.get("over") or
                              sum(x < line for x in first) != tally.get("under")):
        return {}
    sample = vals[:15]
    streak = 0
    for v in vals:
        if v == line or (v < line and streak > 0) or (v > line and streak < 0):
            break
        streak += 1 if v > line else -1
    return {"trend": [round(sum(first) / len(first), 4), sum(v > line for v in sample),
                      sum(v < line for v in sample), len(sample), streak]}
