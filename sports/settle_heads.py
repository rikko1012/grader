"""Read current NBA/NFL settlement offers from the same event, in the same order.

The general metadata view joins every historical revision to all its dimensions
and renders a timestamp for each. Only five columns are needed here. A segment
has ONE identity and event, so only its highest non-late revision can win the
outer MAX. A different segment, file or newer hot revision can still win.
No persistent cache, new index, or shared transaction with a writer.
"""

import os
import sqlite3

from . import archive


_QUERY = f"""
/* settle_heads_1215 */
WITH candidates(rid, known_at, source, source_key, revision) AS (
    SELECT rid, known_at, source, source_key, revision
    FROM main.records INDEXED BY records_event
    WHERE kind='offer' AND event_id=?1 AND late=0
    UNION ALL
    SELECT a.rid, a.known_at, d.v, a.source_key, a.revision
    FROM main.archive_rows a INDEXED BY archive_rows_event
    CROSS JOIN main.archive_dims d ON d.id=a.source
    WHERE a.kind=(SELECT id FROM main.archive_dims WHERE v='offer')
      AND a.event_id=(SELECT id FROM main.archive_dims WHERE v=?1) AND a.late=0
    UNION ALL
    SELECT r.rid, COALESCE(t.known_at, strftime('{archive.TS}', r.known, 'unixepoch')),
           s.v, g.source_key, r.revision
    FROM main.arch_segs g INDEXED BY arch_segs_event
    CROSS JOIN main.archive_dims s ON s.id=g.source
    CROSS JOIN main.arch_revs r ON r.rid=(
        SELECT rr.rid FROM main.arch_revs rr INDEXED BY arch_revs_seg
        WHERE rr.seg=g.id AND rr.late=0 ORDER BY rr.revision DESC LIMIT 1
    )
    LEFT JOIN main.arch_text t ON t.rid=r.rid
    WHERE g.kind=(SELECT id FROM main.archive_dims WHERE v='offer')
      AND g.event_id=(SELECT id FROM main.archive_dims WHERE v=?1)
)
SELECT rid, known_at, source, source_key, MAX(revision)
FROM candidates GROUP BY source, source_key
ORDER BY known_at DESC, source, source_key LIMIT ?2
"""


def full_views(con):
    """Old or partially installed archive views can omit one of the arms. Only
    the full schema may be read directly: never select IDs the payload reader
    can't see."""
    views = dict(con.execute(
        "SELECT name, sql FROM temp.sqlite_master WHERE type='view' "
        "AND name IN ('records','records_meta_all','records_all')"
    ))
    if "records" in views or len(views) != 2:
        return False
    return all("main.archive_rows" in v and "main.arch_segs" in v for v in views.values())


def current(con, event_id, limit, current_sql):
    """Return None to use the original selection. An empty result is valid."""
    enabled = os.getenv("SPORTS_SETTLE_NARROW_1215", "1").strip().lower()
    if enabled not in ("1", "on", "true", "yes") or current_sql != "late = 0":
        return None
    try:
        # An older database can also be missing an index.
        if not full_views(con):
            return None
        return con.execute(_QUERY, (event_id, int(limit))).fetchall()
    except sqlite3.OperationalError as exc:
        if any(s in str(exc).lower() for s in ("no such index", "no such table", "no such column", "no query solution")):
            return None
        raise
