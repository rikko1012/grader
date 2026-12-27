"""Short, read-only NHL workload batches on a single history snapshot.

A forecast may be much older than today's price. Keep all revisions for a
handful of players, never a selected history, and rank at each forecast time.
Nothing from this page survives the optional workload pass.
"""
import os
import sqlite3
from collections import defaultdict

from . import nhl_window, store

PAGE = 8
MAX_ROWS = 2048
MAX_BYTES = 2 * 1024 * 1024


def _page(con, players, until, clock):
    if (not con.in_transaction or clock() >= until or not 1 <= len(players) <= PAGE
            or any(not isinstance(p, str) or not p.startswith("nhl:") for p in players)):
        return {}
    marks = ",".join("?" for _ in players)
    # Do not truncate on a clock or game count. Older eligible observations
    # can be displaced by late imports, DNPs and corrections. An oversize
    # page falls back to history() in its entirety.
    query = f"""SELECT rowid, player, event, scope, start, observed, revision, payload
        FROM observations WHERE rowid IN (
            SELECT rowid FROM observations INDEXED BY revision_latest
            WHERE sport='nhl' AND player IN ({marks}) LIMIT ?
        ) ORDER BY rowid"""
    rows = {p: [] for p in players}
    revisions = set()
    size = 0
    con.set_progress_handler(lambda: int(clock() >= until), 2048)
    try:
        for i, (rid, player, event, scope, start, seen, rev, payload) in enumerate(
                con.execute(query, (*players, MAX_ROWS + 1)), 1):
            size += len(payload.encode("utf-8"))
            if i > MAX_ROWS or size > MAX_BYTES or (i % 64 == 0 and clock() >= until):
                return {}
            rows[player].append((event, scope, start, seen, rid, rev, payload))
            revisions.add(rev)
        imports = {}
        if revisions and con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'").fetchone():
            for rev, at in nhl_window._available(con, revisions, True):
                if rev in revisions:
                    imports[rev] = at
        if not con.in_transaction or clock() >= until:
            return {}
        return {p: [(*r, imports.get(r[5])) for r in values] for p, values in rows.items()}
    finally:
        con.set_progress_handler(None, 0)


def prepare(read, path, groups, end, stats, clock):
    """Keep two-way offers first and only hold one bounded page at a time."""
    if (not getattr(read, "rate_snapshot", None) or not path or len(groups) < PAGE
            or os.environ.get("SPORTS_NHL_WORKLOAD_BATCH", "1") != "1"):
        return groups.items(), read
    tiers = (defaultdict(list), defaultdict(list))
    for key, group in groups.items():
        single = all(len(row["offer"].get("sides") or {}) == 1 for row, _ in group)
        tiers[int(single)][key[0]].append((key, group))
    order, pages = [], {}
    for tier in tiers:
        roster = list(tier)
        for i in range(0, len(roster), PAGE):
            players = roster[i:i + PAGE]
            pages[tier[players[0]][0][0]] = players
            for p in players:
                order.extend(tier[p])

    cached = {}
    con = None

    def get(db, sport, player, limit, *, as_of):
        nonlocal cached, con
        if db != path or sport != "nhl" or limit != 500 or (player, as_of) not in groups:
            return read(db, sport, player, limit, as_of=as_of)
        players = pages.get((player, as_of))
        if players:
            cached = {}
            try:
                con = read.rate_snapshot(db)
                if con is not None and con.in_transaction and clock() < end:
                    stats["batch_pages"] = stats.get("batch_pages", 0) + 1
                    cached = _page(con, players, end, clock)
            except (sqlite3.Error, KeyError, ValueError, TypeError, AttributeError, OSError):
                if clock() < end:
                    stats["batch_errors"] = stats.get("batch_errors", 0) + 1
        if clock() >= end:
            return []
        if con is not None and not con.in_transaction:
            # An interrupted statement must never turn into unpinned reuse.
            cached = {}
            return store.history(db, sport, player, limit, as_of=as_of)
        if player in cached:
            rows = nhl_window.select(cached[player], store._instant(as_of), limit=limit)
            result = store._unpack(rows)
            stats["batch_hits"] = stats.get("batch_hits", 0) + 1
            return result
        return read(db, sport, player, limit, as_of=as_of)

    return order, get
