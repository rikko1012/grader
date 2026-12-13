"""Read a slate's last 40 player games per store in rowid order.

Only for the NHL card's optional history on an existing, unsegmented WAL snapshot.
Never used for forecast, identity or settlement. A miss means use store.history.
"""

import sqlite3
import time

MAX_PLAYERS = 128
MAX_OBSERVATIONS = 16_384
MAX_TEXT = 8 * 1024 * 1024


def prime(con, players, cutoff, deadline):
    if con is None or not con.in_transaction or not cutoff or time.monotonic() >= deadline:
        return {}
    if not 24 <= len(players) <= MAX_PLAYERS or any(not p.startswith("nhl:") for p in players):
        return {}
    # Dedicated snapshot from history_batch, never the worker's writer.
    con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 4096)
    try:
        return _read(con, players, cutoff, deadline)
    except sqlite3.Error:
        # Database busy, interrupted scan, old schema or missing covering index.
        # Publish no partial cache. The regular reader remains authoritative.
        return {}
    finally:
        con.set_progress_handler(None, 0)


def _read(con, players, cutoff, deadline):
    # Pull just this slate's observations in physical order within one WAL view.
    marks = ",".join("?" for _ in players)
    params = (*players, cutoff, MAX_OBSERVATIONS + 1)
    # Bound even the rowid set before SQLite orders it. Check start below
    # so filtering out a future game can never disguise a truncated query.
    recent = {}
    needed = set()
    nbytes = 0
    sql = f"""SELECT rowid,player,event,scope,start,observed,revision,payload
              FROM observations WHERE rowid IN (
                  SELECT rowid FROM observations INDEXED BY revision_latest
                  WHERE sport='nhl' AND player IN ({marks}) AND observed<=? LIMIT ?
              ) ORDER BY rowid"""
    for n, row in enumerate(con.execute(sql, params), 1):
        rid, player, event, scope, start, stamp, rev, raw = row
        if n > MAX_OBSERVATIONS:
            return {}
        if start >= cutoff:
            continue
        nbytes += len(raw)
        if nbytes > MAX_TEXT:
            return {}
        recent.setdefault(player, []).append((event, scope, start, stamp, rid, rev, raw))
        needed.add(rev)
    # The availability table's key is a hash. Thousands of point lookups
    # jump between unrelated pages. Stream once, keeping just requested stamps.
    imported = {}
    if needed and con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'").fetchone():
        for rev, stamp in con.execute("SELECT revision,imported_at FROM import_availability NOT INDEXED"):
            if rev in needed:
                imported[rev] = stamp
    out = {}
    for player in players:
        if time.monotonic() >= deadline:
            return {}
        # Match history() exactly. Exclude unavailable revisions BEFORE
        # selecting the newest correction and use rowid as its tie breaker.
        last = {}
        for event, scope, start, stamp, rid, rev, raw in recent.get(player, ()):
            known = imported.get(rev)
            if known and known > cutoff:
                continue
            prev = last.get((event, scope))
            if prev is None or (stamp, rid) > prev[:2]:
                last[event, scope] = stamp, rid, start, raw, known, rev
        # SQL window partition order breaks ties between equal starts.
        ranked = sorted(sorted(last), key=lambda key: last[key][2], reverse=True)[:40]
        out[player] = [last[key][3:] for key in ranked]
    return out
