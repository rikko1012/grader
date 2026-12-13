"""Bounded, read-only query plans for background Results and teammate history.

No changes to the canonical store, ordering of batches, content hashes,
prediction basis or result reduction. No durable index or side database.
"""

import os
import sqlite3


def enabled():
    return os.environ.get("SPORTS_SETTLED_SCAN_1213", "1") == "1"


def _has(con, *names):
    return set(names).issubset(row[1] for row in con.execute("PRAGMA main.index_list('records')"))


EVENTS = """SELECT e.event_id FROM
          (SELECT DISTINCT event_id FROM records INDEXED BY records_event
           WHERE kind='settlement' AND event_id LIKE ?) AS e
          WHERE EXISTS(
            SELECT 1 FROM records AS f INDEXED BY records_event
            WHERE f.kind='forecast' AND f.event_id=e.event_id AND f.league=?)
          ORDER BY e.event_id"""


def events(con, league):
    """Preserve the legacy LIKE (including case), late rows and all versions.

    The original scanned every forecast payload page just to test league.
    Read unique settled identities using the existing covering event index,
    then stop at the first forecast of the requested league in each event.
    """
    if league not in ("nba", "nfl") or not enabled():
        return None
    try:
        if not _has(con, "records_event"):
            return None
        return [r[0] for r in con.execute(EVENTS, (league + ":%", league))]
    except sqlite3.OperationalError as exc:
        if "no such index" not in str(exc).lower():
            raise
        return None


def batches(con, league):
    """Only plans keys. The existing bkey, signature and reduction still guard every chunk."""
    from . import results_public, snapshots

    keys = events(con, league)
    if keys is None:
        return results_public.event_batches(con, league)
    n = snapshots.RESULTS_EVENTS_PER_PASS
    return [keys[i : i + n] for i in range(0, len(keys), n)]


def query(league):
    # All dimensions for choosing the latest applicable revision are covered.
    # SQLite's single MAX aggregate yields the rid for that revision (the
    # source revision is unique). Read those payloads once, in rid order,
    # avoiding one random payload seek per old stat version.
    if league == "nba":
        index = "records_current_stat"
        pred = "AND stat='min'"
    elif league == "nfl":
        index = "records_current_league"
        pred = ""
    else:
        raise ValueError("unsupported participation league")
    return (
        index,
        f"""SELECT event_id,player_id,payload FROM records
         WHERE rid IN (
           SELECT rid FROM records INDEXED BY {index}
           WHERE kind='stat' AND league=? AND late=0 {pred}
           GROUP BY source,source_key HAVING MAX(revision) IS NOT NULL
         ) ORDER BY rid""",
    )


def participation(con, league):
    from . import store

    if not enabled() or league not in ("nba", "nfl") or store.CURRENT_SQL != "late = 0":
        return None
    name, sql = query(league)
    # Legacy stores without an enforced unique revision must use the old
    # tie behavior. Some small historical stores omit the covering indexes.
    if not _has(con, name, "records_ident_rev"):
        return None
    if not any(
        r[1] == "records_ident_rev" and r[2] and not r[4]
        for r in con.execute("PRAGMA main.index_list('records')")
    ):
        return None
    if tuple(r[2] for r in con.execute("PRAGMA main.index_info('records_ident_rev')")) != (
        "kind",
        "source",
        "source_key",
        "revision",
    ):
        return None
    try:
        rows = con.execute(sql, (league,))
    except sqlite3.OperationalError as exc:
        if "no such index" not in str(exc).lower():
            raise
        return None
    out = {}
    for event, player, raw in rows:
        if not event or not player:
            continue
        key = event, player
        if out.get(key) == "played":
            continue
        part = store._unpack(raw).get("participation")
        if part == "played":
            out[key] = "played"
        elif part in ("did_not_play", "inactive"):
            out[key] = "dnp"
    return out
