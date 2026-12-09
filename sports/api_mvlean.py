"""GET /api/sports/admin/mvlean_preview - what NBA rule mvlean-1 WOULD do (ADMIN, read-only; owner 2026-12-09: board
preview before a board-wide grading change).

Whatever NBA_MVLEAN1 / NBA_MVLEAN1_FROM are set to, it answers from two small files the WORKER writes - no store query,
no scan on a request (one stat + read per file, cached on the file's mtime):
  board   <snapshots>/nba/mvlean_preview.json (snapshots.write_mvlean_preview, every board build): the current board's
          lettered NBA pick'em quotes, how many mvlean-1 would show as Lean, split by letter / stat / platform / side, and
          up to 50 example rows (player, stat, platform, side, line, open line, mv, letter).
  record  <snapshots>/nba/mvlean_record_preview.json (results_public.write_mv_record_preview, every record build): the
          settled NBA record's last 14 days (the rows the Grades table scores, first shown grade): letters it would have
          demoted and W-L-P of demoted vs kept letters, Over / Under split.
Both use the rule's own grade_rules.move_toward / mvlean_demotes / OpenLines (grade_rules.BoardPreview / RecordPreview).
A file not built yet answers {"built": False}.
"""
from __future__ import annotations

import json

from . import grade_rules, results_public, snapshots

CACHE_S = 60


def _load(path):
    """The file's JSON, cached on (path, mtime) for CACHE_S seconds (web.cached: single flight, bounded). None if absent."""
    from . import web
    try:
        mt = path.stat().st_mtime_ns
    except (OSError, ValueError):
        return None

    def read():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return web.cached(("admin_mvlean_preview", str(path), mt), read, ttl=CACHE_S)


def admin(req):
    board = _load(snapshots.snap_root() / "nba" / snapshots.MVLEAN_PREVIEW_FILE)
    record = _load(results_public.mv_preview_path())
    return 200, {"rule": {"version": grade_rules.MVLEAN_VERSION, "threshold": grade_rules.MV_THRESHOLD,
                          "flag_on": grade_rules.mvlean_on("nba"), "from": grade_rules.mvlean_from(),
                          "why": grade_rules.MV_WHY,
                          "definition": "NBA pick'em quote with a Grader side and an A-C letter: mv = (+1 Over / -1 "
                                        "Under) x (line - open line of the first sm-1 forecast for the same game, "
                                        "player, stat and platform); mv > 0.75 = shown as Lean (stake 0, side kept)"},
                 "preview": "what the rule would do whatever NBA_MVLEAN1 is set to; read-only",
                 "board": board if board is not None else {"built": False},
                 "record": record if record is not None else {"built": False}}
