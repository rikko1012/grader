"""Durable, private follow-up for NBA/NFL point comparisons.

A missing provider field never establishes a zero, a loss or a void. An
undecided row retains its original receipt and can be resolved at any age.
Keep the research-only NFL queue separate from paired forecasts.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone


SCHEMA = """
CREATE TABLE IF NOT EXISTS trial_wait(
    cohort TEXT NOT NULL, row_id TEXT NOT NULL, event TEXT NOT NULL, start TEXT NOT NULL,
    reason TEXT NOT NULL, last_check TEXT NOT NULL, next_check TEXT NOT NULL,
    attempts INTEGER NOT NULL, aged INTEGER NOT NULL,
    PRIMARY KEY(cohort, row_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS trial_wait_next ON trial_wait(aged, next_check, cohort);
CREATE INDEX IF NOT EXISTS fwd_pending_event ON fwd_pending(event, start);
"""


def _source(line):
    if line:
        return "nop1_pending", "'nop1'"
    return "fwd_pending", "p.cohort"


def defer(con, cohort, rid, event, start, reason, now, *, aged):
    t = datetime.fromisoformat(now.replace("Z", "+00:00"))
    if not t.tzinfo:
        raise ValueError("missing timezone")
    # Fresh jobs run half-hourly. Avoid a tight retry loop within a single
    # run and check old corrections daily, keeping the hot queue bounded.
    due = (t + timedelta(seconds=86400 if aged else 120)).astimezone(timezone.utc)
    con.execute(
        """INSERT INTO trial_wait VALUES(?,?,?,?,?,?,?,1,?)
                   ON CONFLICT(cohort,row_id) DO UPDATE SET reason=excluded.reason,
                   last_check=excluded.last_check, next_check=excluded.next_check,
                   attempts=attempts+1, aged=excluded.aged""",
        (
            cohort,
            rid,
            event,
            start,
            reason or "unknown",
            now,
            due.isoformat().replace("+00:00", "Z"),
            int(aged),
        ),
    )


def completed(con, cohort, rid):
    con.execute("DELETE FROM trial_wait WHERE cohort=? AND row_id=?", (cohort, rid))


def restore(con, now, room, *, line=False):
    """Stage at most 32 old rows, with a reserved fraction of the pass for current games."""
    if room < 1:
        return 0
    n = min(32, max(1, room // 10))
    which = "cohort='nop1'" if line else "cohort<>'nop1'"
    rows = con.execute(
        f"""SELECT cohort,row_id,event,start FROM trial_wait
                            WHERE aged=1 AND next_check<=? AND {which}
                            ORDER BY next_check, row_id LIMIT ?""",
        (now, n),
    ).fetchall()
    if line:
        con.executemany("INSERT OR IGNORE INTO nop1_pending VALUES(?,?,?)", (x[1:] for x in rows))
    else:
        con.executemany("INSERT OR IGNORE INTO fwd_pending VALUES(?,?,?,?)", rows)
    return len(rows)


def events(con, now, count, *, line=False):
    table, cohort = _source(line)
    return [
        e
        for (e,) in con.execute(
            f"""
        SELECT p.event FROM {table} p
        LEFT JOIN trial_wait w ON w.cohort={cohort} AND w.row_id=p.row_id
        WHERE p.start<? AND (w.next_check IS NULL OR w.next_check<=?)
        GROUP BY p.event ORDER BY min(coalesce(w.next_check, p.start)),p.event LIMIT ?
        """,
            (now, now, int(count)),
        )
    ]


def pending(con, event, now, room, *, line=False):
    table, cohort = _source(line)
    fields = "p.row_id,p.start" if line else "p.cohort,p.row_id,p.start"
    return con.execute(
        f"""
        SELECT {fields} FROM {table} p
        LEFT JOIN trial_wait w ON w.cohort={cohort} AND w.row_id=p.row_id
        WHERE p.event=? AND p.start<? AND (w.next_check IS NULL OR w.next_check<=?)
        ORDER BY coalesce(w.next_check,p.start),{cohort},p.row_id LIMIT ?
        """,
        (event, now, now, int(room)),
    ).fetchall()


def counts(con, *, line=False):
    which = "cohort='nop1'" if line else "cohort<>'nop1'"
    return {
        c: n
        for c, n in con.execute(f"""SELECT cohort,count(*) FROM trial_wait
                                               WHERE aged=1 AND {which} GROUP BY cohort""")
    }
