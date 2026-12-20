"""Display-only language for a guard on an original NFL projection.

A pa-1b total moves toward a book line. The original sanity check still
stands. Never run a new gate or infer a direction from the adjusted total.
"""

import math


def _number(v):
    return type(v) in (int, float) and math.isfinite(v)


def initial_reason(league, code, ca, line):
    """Short and full descriptions, or None to keep the published reason."""
    if league != "nfl" or not isinstance(ca, dict) or not str(ca.get("v")).startswith("pa-1b:"):
        return None
    raw, shown = ca.get("mu0"), ca.get("mu")
    if not all(_number(x) for x in (raw, shown, line)) or raw == shown or line <= 0:
        return None
    if code in ("ratio_low", "role_low", "small_low") and raw < line:
        short, detail = "Low initial estimate", "The original projection was far below the line."
    elif code in ("ratio_high", "role_high") and raw > line:
        short, detail = "High initial estimate", "The original projection was far above the line."
    elif code == "floor":
        short, detail = "Initial estimate at floor", "The original projection hit the minimum estimate for this stat."
    elif code == "certain":
        short, detail = "One-sided forecast", "The original forecast put nearly all its weight on one side."
    else:
        return None
    return short, detail + " The adjusted projection is for research only."


def original_side_reason(league, ca, line, shown_side):
    """fix-labels-1220 (D5): (short, detail) for a pa-1b row whose ADJUSTED projection and chance agree on shown_side at this
    line while the ORIGINAL projection (ca["mu0"], the mean the published side was decided on) is not on that side - the
    published signal then has no side. None otherwise (keep the published reason). Display only: never a side, letter or
    stake."""
    if (league != "nfl" or not isinstance(ca, dict) or not str(ca.get("v")).startswith("pa-1b:")
            or shown_side not in ("over", "under")):
        return None
    raw, shown = ca.get("mu0"), ca.get("mu")
    if not all(_number(x) for x in (raw, shown, line)) or raw == shown:
        return None
    if (raw > line) if shown_side == "over" else (raw < line):
        return None
    detail = ("The original projection was exactly at this line." if raw == line else
              "The original projection was on the other side of this line.")
    return "Original projection disagrees", detail + " The adjusted projection is for research only."
