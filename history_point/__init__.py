"""P1, an exact-period point forecast when no model is covering the offer.

The output has a separate schema from forecast receipts. No side, probability,
grade, edge or stake can be inferred by a grade or slip reader from this record.
Callers select one verified player/stat/period from completed pregame records.
"""
import math
from datetime import datetime, timezone

VERSION = "history-p1"
WEIGHTS = tuple(2 ** (-i / 8) for i in range(20))


def _instant(v):
    if not isinstance(v, str):
        return None
    try:
        stamp = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else None
    except (ValueError, OverflowError):
        return None


def weighted(values):
    """Up to twenty actual results, newest first. Zero and negative are observations."""
    xs = values[:len(WEIGHTS)]
    if len(xs) < 3 or not all(type(x) in (int, float) and math.isfinite(x) for x in xs):
        return None
    w = WEIGHTS[:len(xs)]
    return sum(a*b for a, b in zip(xs, w)) / sum(w)


def estimate(samples, event, *, before=None):
    """Samples are (event, played_at, value). Decline duplicate or unbound results."""
    cutoff = _instant(before) if before else None
    if not event or (before and cutoff is None):
        return None
    seen = {str(event)}
    points = []
    for eid, start, val in samples:
        if val is None:
            continue
        ts = _instant(start)
        if not eid or str(eid) in seen or ts is None or (cutoff and ts >= cutoff):
            return None
        seen.add(str(eid))
        points.append((ts, val))
        if len(points) == 20:
            break
    points.sort(key=lambda p:p[0], reverse=True)
    value = weighted([v for _, v in points])
    if value is None or not math.isfinite(value):
        return None
    return {"model":VERSION, "projection":round(value, 2), "n":len(points),
            "through":points[0][0].date().isoformat()}


def opponent_mean(base, total, n):
    """H1 compares the same unmodified reference with exact previous meetings."""
    if type(n) is not int or not 1 <= n <= 10:
        return None
    if not all(type(v) in (int, float) and math.isfinite(v) for v in (base, total)):
        return None
    value = (10*base + total) / (10+n)
    return value if math.isfinite(value) else None
