"""Read an NHL slate's last 40 games per player in rowid order.

The per-player selector also serves college football and VLR research.
Only for optional history on an existing, unsegmented WAL snapshot.
Never used for forecast, identity or settlement. A miss means use store.history.
"""

import sqlite3
import time

MAX_PLAYERS = 128
MAX_OBSERVATIONS = 16_384
MAX_TEXT = 8 * 1024 * 1024


def prime(con, players, cutoff, deadline, window=None):
    if con is None or not con.in_transaction or not cutoff or time.monotonic() >= deadline:
        return {}
    if not 24 <= len(players) <= MAX_PLAYERS or any(not p.startswith("nhl:") for p in players):
        return {}
    # Dedicated snapshot from history_batch, never the worker's writer.
    con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 4096)
    try:
        if window is None:
            return _read(con, players, cutoff, deadline)
        window.priority = frozenset(players)
        ready = {}
        for p in players:
            rows = window.get(p, cutoff)
            if rows is not None:
                ready[p] = rows
        want = [p for p in players if p not in ready]
        if len(want) >= 24 and time.monotonic() < deadline:
            ready.update(_read(con, want, cutoff, deadline, window))
        return ready
    except sqlite3.Error:
        # Database busy, interrupted scan, old schema or missing covering index.
        # Publish no partial cache. The regular reader remains authoritative.
        return {}
    finally:
        con.set_progress_handler(None, 0)


def prefetch_rest(window, roster, cutoff, deadline):
    """Extend only the compressed source window, on the same view and original clock."""
    window.priority = frozenset(roster)
    if len(roster) <= MAX_PLAYERS or not window.con.in_transaction:
        return
    missing = [p for p in roster[MAX_PLAYERS:] if p not in window.players]
    if len(missing) < 24 or any(not p.startswith("nhl:") for p in missing):
        return
    # The normal first batch may still occupy 128 slots. Do not retain the
    # decoded result of another bulk. A short tail uses the single-player path.
    connection = window.con
    connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 4096)
    try:
        for i in range(0, len(missing), 48):
            group = missing[i:i+48]
            if len(group) < 24 or time.monotonic() >= deadline or not connection.in_transaction:
                break
            if not _read(connection, group, cutoff, deadline, window):
                break
    except sqlite3.Error:
        pass  # Preserve the old miss path even on an interrupted optional read.
    finally:
        connection.set_progress_handler(None, 0)


def _read(con, players, cutoff, deadline, window=None):
    # Pull just this slate's observations in physical order within one WAL view.
    marks = ",".join("?" for _ in players)
    # Unfiltered source rows can be re-ranked at a later cutoff without ever
    # reusing a prior decision. A one-shot read retains its early date filter.
    filter_time = " AND observed<=?" if window is None else ""
    sport = getattr(window, "sport", "nhl")
    if sport not in ("cfb", "nhl") or any(not pid.startswith(sport + ":") for pid in players):
        return {}
    params = (sport, *players, *((cutoff,) if filter_time else ()), MAX_OBSERVATIONS + 1)
    # Bound even the rowid set before SQLite orders it. Check start below
    # so filtering out a future game can never disguise a truncated query.
    recent = {}
    needed = set()
    nbytes = 0
    sql = f"""SELECT rowid,player,event,scope,start,observed,revision,payload
              FROM observations WHERE rowid IN (
                  SELECT rowid FROM observations INDEXED BY revision_latest
                  WHERE sport=? AND player IN ({marks}){filter_time} LIMIT ?
              ) ORDER BY rowid"""
    for n, row in enumerate(con.execute(sql, params), 1):
        rid, player, event, scope, start, stamp, rev, raw = row
        if n > MAX_OBSERVATIONS:
            return {}
        if window is None and start >= cutoff:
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
        values = [(*r, imported.get(r[5])) for r in recent.get(player, ())]
        if window is not None:
            window.cache(player, values, cutoff)
        out[player] = select(values, cutoff)
    return out


def select(values, cutoff, *, limit=40):
    # Match history() exactly. Exclude unavailable revisions BEFORE
    # selecting the newest correction and use rowid as its tie breaker.
    last = {}
    for event, scope, start, stamp, rid, rev, raw, known in values:
        if start >= cutoff or stamp > cutoff or (known and known > cutoff):
            continue
        prev = last.get((event, scope))
        if prev is None or (stamp, rid) > prev[:2]:
            last[event, scope] = stamp, rid, start, raw, known, rev
    # SQL window partition order breaks ties between equal starts.
    ranked = sorted(sorted(last), key=lambda key: last[key][2], reverse=True)[:limit]
    return [last[key][3:] for key in ranked]
