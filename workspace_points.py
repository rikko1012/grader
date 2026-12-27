"""Display precomputed exact-stat point forecasts without making picks."""
import math

VERSION = "history-p1"


def attach(record, point):
    """Preserve every existing forecast and restriction, including unavailable sides."""
    if not isinstance(point, dict) or point.get("model") != VERSION:
        return
    sc, ev, offer = record.get("scout") or {}, record.get("event") or {}, record.get("offer") or {}
    value, n = point.get("projection"), point.get("n")
    if (record.get("stale") or record.get("dota_estimate") or ev.get("status") != "scheduled"
            or sc.get("chance_withheld") or sc.get("uncalibrated") or sc.get("side")
            or any(sc.get(k) is not None for k in ("grade","projection","p_side","p_over","p_under","forecast_at"))
            or not any((offer.get(s) or {}).get("offered") for s in ("over", "under"))
            or type(n) is not int or not 3 <= n <= 20
            or type(value) not in (float, int) or not math.isfinite(value)):
        return
    record["point_estimate"] = {k:point[k] for k in ("model","projection","n","through") if k in point}
    if record.get("sport")=="nfl" and record.get("inventory_only") and point.get("previous_clubs_only") is True:
        record["point_estimate"]["previous_clubs_only"] = True


# An unproven projection prints no pick this sure. From here on the whole prop keeps today's reading, on every app: one prop, one source.
# Read as it is printed, 0.1% steps.
UNPROVEN_LIMIT = .60
