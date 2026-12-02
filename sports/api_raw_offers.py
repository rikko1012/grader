"""GET /api/sports/admin/raw_offers - coverage audit of the raw offer capture (ADMIN; sports/raw_offers.py, rc-1).

Read-only: opens one day file of <SPORTS_DATA_DIR>/raw_offers/ with mode=ro (never creates it) and counts captured rows
by platform / league / stat label / projection_type. Nothing here grades or changes anything.
Query: date=YYYY-MM-DD (default: today UTC), platform=prizepicks|underdog, league=<key>, limit (default 200, max 1000),
offset (default 0) - groups are paged (total_groups / next_offset). days=1 lists the day files present (newest first,
at most 400). Answers come from a 60-s cache.
"""
from __future__ import annotations

import math
import os
import re
from datetime import datetime, timezone

from . import raw_offers

_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_KEY = re.compile(r"^[a-z0-9_]{1,32}$")



def _mb_out(v):
    """A floor in whole MB for the admin answer; an infinite floor (never write) is shown as "inf", never raises."""
    return round(v) if math.isfinite(v) else "inf"

def _int(v, default, lo, hi):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def admin(req):
    from .web import cached
    q = req.query
    on = raw_offers.enabled()
    if q.get("days") == "1":
        return 200, {"enabled": on, "days": cached(("raw_offers_days",), lambda: raw_offers.days()[:400], ttl=60)}
    day = q.get("date") or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not _DAY.match(day):
        return 400, {"error": "date must be YYYY-MM-DD"}
    platform, league = q.get("platform") or None, q.get("league") or None
    if platform not in (None, "prizepicks", "underdog"):
        return 400, {"error": "platform must be prizepicks or underdog"}
    if league is not None and not _KEY.match(league):
        return 400, {"error": "bad league"}
    limit = _int(q.get("limit"), 200, 1, 1000)
    offset = _int(q.get("offset"), 0, 0, 10 ** 6)
    try:
        res = cached(("raw_offers", day, platform, league), lambda: raw_offers.counts(day, platform, league), ttl=60)
    except Exception as e:                                   # noqa: BLE001 - a locked / damaged file is reported
        return 200, {"enabled": on, "date": day, "error": f"{type(e).__name__}: {str(e)[:160]}"}
    if res is None:
        return 200, {"enabled": on, "date": day, "exists": False, "groups": [], "total_groups": 0, "offset": offset,
                     "limit": limit, "next_offset": None,
                     "switch": "SPORTS_RAW_OFFER_CAPTURE" + ("" if on else " is off (owner approves turning it on)")}
    groups = res["groups"]
    out = {k: v for k, v in res.items() if k != "groups"}
    out.update(enabled=on, date=day, exists=True, groups=groups[offset:offset + limit], total_groups=len(groups),
               offset=offset, limit=limit, next_offset=offset + limit if offset + limit < len(groups) else None,
               caps_mb={"day": os.environ.get("SPORTS_RAW_OFFER_DAY_MB", "200"),
                        "total": os.environ.get("SPORTS_RAW_OFFER_MAX_MB", "4000"),
                        "free_floor": _mb_out(raw_offers.free_floor_mb()),        # rc-1c: effective floor
                        "ingestion_floor": _mb_out(raw_offers.ingestion_floor_mb()), "reserve": _mb_out(raw_offers.reserve_mb())})
    return 200, out
