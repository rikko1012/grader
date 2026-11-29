"""GET /api/sports/admin/line_usual - lu-1 side store (ADMIN only; sports/line_vs_usual.py).

Bounded read of <SPORTS_DATA_DIR>/line_usual.db (read-only, the worker writes it): per sport over the last `days` (default 30,
max 120) the side-store rows, moved lines, explained / unexplained and the unexplained rate, the reason-code counts, the latest
unexplained moved lines (limit default 50, max 200) and the closings index size per league. Cached 60 s (single flight).
Never on a member page.
"""
from __future__ import annotations

from . import line_vs_usual


def admin(req):
    try:
        limit = max(1, min(200, int(req.query.get("limit") or 50)))
    except ValueError:
        limit = 50
    try:
        days = max(1, min(120, int(req.query.get("days") or 30)))
    except ValueError:
        days = 30
    from .web import cached
    return 200, cached(("admin_line_usual", limit, days), lambda: line_vs_usual.admin_summary(limit=limit, days=days), ttl=60)
