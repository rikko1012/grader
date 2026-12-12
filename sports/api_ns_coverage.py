"""ns-refusals-1212: GET /api/sports/admin/newsports/coverage[?sport=cbb] (ADMIN) - the per-sport reason table of every current
new-sport offer without a model estimate (sports/new_sports/coverage_audit.py buckets: joined / refused:<reason> /
join_failed:<problem> / never_attempted ...), with counts and at most coverage_audit.MAX_EXAMPLES example ids per bucket
(platform, offer id, stat, scope, start - no player names).

Read-only and cheap: the table is computed and written by the shadow job at the end of each run (<root>/coverage-summary.json,
atomic); this route only reads that file (bounded by coverage_audit.SUMMARY_MAX_BYTES), through the service's single-flight
60 s cache. It never opens a store, never imports the forecaster and never writes. built_at / age_s say how old the table is.
"""
import json
import time
from datetime import datetime

from .new_sports.catalog import NEW_SPORTS

TTL_S = 60
SUMMARY = "coverage-summary.json"     # = coverage_audit.SUMMARY (pinned by a test; this module never imports the auditor)
MAX_BYTES = 512 * 1024                # = coverage_audit.SUMMARY_MAX_BYTES


def _root():
    from .config import DATA_DIR
    return DATA_DIR / "new_sports"


def _load(path):
    """-> (status, doc). Missing / oversized / unreadable files are answers, not exceptions (cached like any answer)."""
    try:
        size = path.stat().st_size
    except OSError:
        return 503, {"error": "coverage_summary_unavailable", "why": "missing"}
    if size > MAX_BYTES:
        return 503, {"error": "coverage_summary_unavailable", "why": "oversize", "bytes": size}
    try:
        with open(path, "rb") as f:
            doc = json.loads(f.read(MAX_BYTES + 1))
    except (OSError, ValueError):
        return 503, {"error": "coverage_summary_unavailable", "why": "unreadable"}
    if not isinstance(doc, dict) or not isinstance(doc.get("sports"), dict):
        return 503, {"error": "coverage_summary_unavailable", "why": "schema"}
    return 200, doc


def admin(req):
    from .web import cached
    sport = req.query.get("sport")
    if sport is not None and sport not in NEW_SPORTS:
        return 404, {"error": "unknown_sport", "sports": list(NEW_SPORTS)}
    root = _root()
    code, doc = cached(("ns_coverage", str(root)), lambda: _load(root / SUMMARY), ttl=TTL_S)
    if code != 200:
        return code, doc
    out = {k: v for k, v in doc.items() if k != "sports"}
    out["sports"] = {sport: doc["sports"].get(sport) or {"sport": sport, "status": "no_data"}} if sport else doc["sports"]
    try:
        out["age_s"] = round(time.time() - datetime.fromisoformat(str(doc.get("built_at"))).timestamp(), 1)
    except (TypeError, ValueError):
        out["age_s"] = None
    return 200, out
