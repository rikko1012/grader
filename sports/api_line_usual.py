"""GET /api/sports/admin/line_usual - lu-1 side store (ADMIN only; sports/line_vs_usual.py).

Bounded read of <SPORTS_DATA_DIR>/line_usual.db (read-only, the worker writes it) over the last `days` (default 30, max 120).
Two comparisons, kept apart since lc-3 (owner 2026-11-29 item 5), each with its own label, field names and timestamps:
  usual_line          "current line vs prior games' closing lines": per sport the side-store rows, moved lines, explained /
                      unexplained and the unexplained rate, the reason-code counts (all on the LATEST side row per (sport,
                      key, event, line), the shared lu-1 rule), the latest unexplained moved lines (limit default 50, max
                      200; current_line, usual_line, prior_events_n, prior_events, prior_through_start, usual_as_of), the
                      closings index per league (rows, events done / skipped, el-1 eligibility counts, discovery cursors)
                      and the board coverage per pass (written by the board build);
  closing_comparison  "this pick's original line at grade vs this event's closing line" ("line movement after the grade,
                      relative to the original side": computed by the worker's fill pass and frozen in closing_cmp; this
                      route only aggregates it, unavailable lines counted apart, never as 0; `latest`: line_at_grade,
                      graded_at, original_side, closing_line, closing_known_at).
lc-5 (owner 2026-11-30): usual_line.closings.<league>.reconcile (the late-correction reconciliation: cursors, last passes,
checks / corrections / rows appended), usual_line.identity_audit (moved lines vs the identity of every closing behind
them), closing_comparison.results (units by recorded result) and closing_comparison.units (at most 100 units of every
status, or every unit of `event=<event id>`: saved closing line, line at grade, original side, actual result, exclusion,
appended corrections).
Cached 300 s (single flight): a request never recomputes a comparison or reads the offer store. Never on a member page.
lc-6 (owner 2026-11-30, cache invalidation of corrections): the cache key also carries the store's correction generation
(line_vs_usual.generation: the newest row id of closings_elig / cmp_excl / cmp_result / closings_sides, four indexed
MAX(rowid) reads of the read-only store), so a settlement / box-score correction, an exclusion change or newly established
side availability that the worker appended is in the very next admin read instead of up to 300 s later; the TTL still
bounds everything else (side rows, coverage).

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
    event = (req.query.get("event") or "").strip()[:80] or None     # lc-5: every comparison unit of one game
    from . import web
    gen = line_vs_usual.generation()
    key = ("admin_line_usual", limit, days, event, gen)
    _drop_superseded(web, key)
    return 200, web.cached(key, lambda: line_vs_usual.admin_summary(limit=limit, days=days, event=event), ttl=CACHE_S)


def _drop_superseded(web, key):
    """lc-6: a report cached under an older correction generation is never served again - release it now instead of
    holding it until its TTL sweep (the service sits near its memory limit)."""
    with web._LOCK:
        for k in [k for k in web._CACHE if isinstance(k, tuple) and len(k) == len(key) and k[:4] == key[:4] and k != key]:
            web._CACHE.pop(k, None)
