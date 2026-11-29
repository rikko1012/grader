"""GET /api/sports/admin/line_usual - lu-1 side store (ADMIN only; sports/line_vs_usual.py).

Bounded read of <SPORTS_DATA_DIR>/line_usual.db (read-only, the worker writes it): per sport over the last `days` (default 30,
max 120) the side-store rows, moved lines, explained / unexplained and the unexplained rate, the reason-code counts, the latest
unexplained moved lines (limit default 50, max 200) and the closings index size per league. All counts use the LATEST
side row per (sport, key, event, line) (the shared lu-1 side-store rule). Also the closing comparison ("line movement after
the grade, relative to the original side": computed by the worker's fill pass and frozen in closing_cmp; this route only
aggregates it, with unavailable lines counted apart, never as 0) and the board coverage per pass (written by the board
build). Cached 300 s (single flight): a request never recomputes a comparison or reads the offer store. Never on a member page.

Render layout (deploy/render.sports-api.yaml): ONE service, scout-sports-api, `python -m sports.service`, with ONE disk
mounted at /sports-data and SPORTS_DATA_DIR=/sports-data. The worker jobs that write line_usual.db (settle-post ->
line_vs_usual.fill, ui-snapshots -> snapshots.build -> BoardPass.finish) are CHILD processes of that same service
(sports/service.py: "this process runs the SCHEDULE ... as CHILD processes"; sports/scheduler.py _py = sys.executable), so
the web handler and the writers resolve the same config.DATA_DIR / line_usual.db on the same disk.
"""
from __future__ import annotations

from . import line_vs_usual

CACHE_S = 300                       # >= 5 min (owner 2026-11-29: bounded reads, cached reports)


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
    return 200, cached(("admin_line_usual", limit, days), lambda: line_vs_usual.admin_summary(limit=limit, days=days), ttl=CACHE_S)
