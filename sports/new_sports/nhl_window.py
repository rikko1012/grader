"""Read an NHL slate's last 40 games per player in rowid order.

The per-player selector also serves college football and VLR research.
Only for optional history on an existing, unsegmented WAL snapshot.
Never used for forecast, identity or settlement. A miss means use store.history.
"""

import json
import os
import sqlite3
import time

MAX_PLAYERS = 128
MAX_OBSERVATIONS = 16_384
MAX_TEXT = 8 * 1024 * 1024


def prime(con, players, cutoff, deadline, window=None, primary=False):
    if con is None or not con.in_transaction or not cutoff:
        return {}
    if not 24 <= len(players) <= MAX_PLAYERS or any(not p.startswith("nhl:") for p in players):
        return {}
    # Only the member roster may rank overflow on a later individual read.
    # A price-only turn has its own batch deadline and fallback policy.
    if (primary and getattr(window, "sport", None) == "nhl" and getattr(window, "wide", False)
            and con is getattr(window, "con", None)):
        window.primary_cutoff = cutoff
        window.before_interrupt = frozenset()
    if time.monotonic() >= deadline:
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
            quiet = (48 <= len(want) <= len(players) <= 64
                     and os.getenv("SPORTS_NHL_QUIET_BATCH_1228", "1") == "1")
            cold = (primary and len(want) >= 96
                    and os.getenv("SPORTS_NHL_COLD_BATCH_1228", "1") == "1")
            if ((quiet or cold) and getattr(window, "wide", False)
                    and getattr(window, "sport", None) == "nhl" and len(set(players)) == len(players)):
                # Keep complete prefixes when a cold 128-player read times out.
                # The large query still ranks before loading payloads and uses
                # its original one-row overflow sentinel across all groups.
                room = [MAX_OBSERVATIONS + int(cold), MAX_TEXT]
                mid = len(want) // 2
                groups = ((want[i:i+32] for i in range(0, len(want), 32)) if cold
                          else (want[:mid], want[mid:]))
                for group in groups:
                    if time.monotonic() >= deadline or not con.in_transaction or min(room) <= 0:
                        break
                    try:
                        batch = _read(con, group, cutoff, deadline, window, room=room, ranked=cold)
                    except sqlite3.Error as exc:
                        if ((getattr(exc, "sqlite_errorcode", 0) or 0) & 255) != sqlite3.SQLITE_INTERRUPT:
                            raise
                        break
                    if len(batch) != len(group):
                        break
                    ready.update(batch)
                return ready if con.in_transaction else {}
            try:
                fresh = _read(con, want, cutoff, deadline, window)
            except sqlite3.Error as exc:
                # With 33 warm skaters, the other 95 no longer get the grouped
                # interrupt path above. Keep only IDs already selected by
                # Window.get on this view. No rows from this cancelled batch
                # may enter a result cache or the next price pass.
                if (primary and ready and len(players) >= 96 and len(set(players)) == len(players)
                        and getattr(window, "sport", None) == "nhl" and getattr(window, "wide", False)
                        and getattr(window, "con", None) is con and con.in_transaction
                        and ((getattr(exc, "sqlite_errorcode", 0) or 0) & 255) == sqlite3.SQLITE_INTERRUPT
                        and os.getenv("SPORTS_NHL_COLD_BATCH_1228", "1") == "1"
                        and os.getenv("SPORTS_NHL_KEEP_PRIMED_1231", "1") == "1"):
                    window.before_interrupt = frozenset(p for p, rows in ready.items() if rows)
                raise
            ready.update(fresh)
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


class PPReads:
    """Group only adjacent cold full-game requests in one read transaction."""
    def __init__(self, path, players, as_of, deadline, metrics):
        self.path, self.at, self.deadline = path, as_of, deadline
        self.metrics = metrics
        self.players = tuple(dict.fromkeys(players))
        self.index = {p: i for i, p in enumerate(self.players)}
        self.cursor = 0
        self.ready = {}

    def take(self, active, player, cutoff, carried, primed=()):
        if player in self.ready:
            return self.ready.pop(player)
        pos = self.index.get(player, -1)
        if pos < self.cursor or player in active.players or not active.wide:
            return None
        # Consume relayed slots before using them for another player. Never
        # retain a second bulk result, even if a roster hint was ambiguous.
        # Larger chunks can hit the deadline on slow volumes, leaving
        # fewer completed full-game rows than a single-player reader.
        room = min(10, MAX_PLAYERS - len(carried) - len(primed))
        if room < 8:
            return None
        group = []
        for pid in self.players[pos:pos + 96]:
            if pid not in active.players and pid not in carried and pid not in primed:
                group.append(pid)
                if len(group) == room:
                    break
        if len(group) < 8:
            return None
        now = time.monotonic()
        if self.deadline - now < .35:
            return None
        self.ready.clear()
        self.ready = pp_batch(active, group, cutoff, now + .24)
        if self.metrics is not None:
            self.metrics["nhl_bulk_ms"] = self.metrics.get("nhl_bulk_ms", 0) + round(1000 * (time.monotonic() - now))
            self.metrics["nhl_bulk_players"] = self.metrics.get("nhl_bulk_players", 0) + len(self.ready)
        # A timeout, large result or unsupported schema falls back ONCE.
        # A hot loop of failed lookups would displace ordinary histories.
        self.cursor = self.index[group[-1]] + 1 if self.ready else len(self.players)
        return self.ready.pop(player, None)


def pp_batch(window, players, cutoff, deadline):
    """A small read from the active NHL snapshot, without writing a new cache.

    A cold alternative line must not decode seasons of unused observations or
    displace a primary skater in the disk window. Retain the same eligibility,
    import timestamps, rowid order and ranking as the ordinary bulk reader.
    """
    con = window.con
    if (not window.wide or window.sport != "nhl" or not con.in_transaction
            or not 8 <= len(players) <= 32 or not cutoff or time.monotonic() >= deadline):
        return {}
    con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 512)
    try:
        rows = _read(con, players, cutoff, deadline, window, retain=False)
        return rows if con.in_transaction and time.monotonic() < deadline else {}
    except (sqlite3.Error, OSError, ValueError):
        return {}
    finally:
        con.set_progress_handler(None, 0)


def board_mark(rows):
    """Same COUNT(*), MAX(rowid), MAX(observed) as Source.mark, before trimming."""
    return [len(rows), max(r[4] for r in rows), max(r[3] for r in rows)]


def _read(con, players, cutoff, deadline, window=None, *, retain=True, room=None, ranked=False):
    # Pull just this slate's observations in physical order within one WAL view.
    marks = ",".join("?" for _ in players)
    # Unfiltered source rows can be re-ranked at a later cutoff without ever
    # reusing a prior decision. A one-shot read retains its early date filter.
    filter_time = " AND observed<=?" if window is None else ""
    sport = getattr(window, "sport", "nhl")
    if sport not in ("cfb", "nhl") or any(not pid.startswith(sport + ":") for pid in players):
        return {}
    # A grouped slate has a single budget across all groups. A full LIMIT
    # can hide another revision. Fall back without trusting that group.
    limit, text_cap = room if room is not None else (MAX_OBSERVATIONS + 1, MAX_TEXT)
    params = (sport, *players, *((cutoff,) if filter_time else ()), limit)
    # Bound even the rowid set before SQLite orders it. Check start below
    # so filtering out a future game can never disguise a truncated query.
    recent = {}
    needed = set()
    nbytes = 0
    # A short PP read already visits every row for stamps and event IDs.
    # Take the payload on that visit. A second random pass can exhaust the
    # 240 ms deadline. Still bound all text and never cache one-shot rows.
    slim = sport == "nhl" and getattr(window, "wide", False) and (
        ranked or len(players) > 64 or (not retain and len(players) > 10))
    column = "rowid" if slim else "payload"
    sql = f"""SELECT rowid,player,event,scope,start,observed,revision,{column}
              FROM observations WHERE rowid IN (
                  SELECT rowid FROM observations INDEXED BY revision_latest
                  WHERE sport=? AND player IN ({marks}){filter_time} LIMIT ?
              ) ORDER BY rowid"""
    n = 0
    for n, row in enumerate(con.execute(sql, params), 1):
        rid, player, event, scope, start, stamp, rev, raw = row
        if n >= limit:
            return {}
        if window is None and start >= cutoff:
            continue
        nbytes += 0 if slim else len(raw)
        if nbytes > text_cap:
            return {}
        recent.setdefault(player, []).append((event, scope, start, stamp, rid, rev, raw))
        needed.add(rev)
    if room is not None:
        room[0] -= n
        room[1] -= nbytes
    imported = {}
    if needed and con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_availability'").fetchone():
        for rev, stamp in _available(con, needed, sport == "nhl" and getattr(window, "wide", False)):
            if rev in needed:
                imported[rev] = stamp
    # Only a complete, unfiltered primary read contains all revisions.
    # Rank can discard older revisions, so count first and retain the mark
    # only after the entire group succeeds on the original snapshot.
    captured = getattr(window, "board_marks", None)
    if (captured is not None and retain and sport == "nhl" and window.primary_cutoff == cutoff
            and window.con is con and con.in_transaction and time.monotonic() < deadline):
        pending = {pid: board_mark(rows) for pid, rows in recent.items()}
    else:
        pending = None

    def finished(result):
        if (pending and len(result) == len(players) and con.in_transaction
                and time.monotonic() < deadline):
            for pid, mark in pending.items():
                if len(captured) < window.limit and pid in result and window.complete_at.get(pid) == cutoff:
                    captured[pid] = mark
        return result

    if slim:
        needed.clear()
        if room is not None:
            return finished(_ranked(con, recent, imported, players, cutoff, window, deadline, room=room))
        if retain:
            return finished(_ranked(con, recent, imported, players, cutoff, window, deadline))
        return finished(_ranked(con, recent, imported, players, cutoff, window, deadline, retain=False))
    out = {}
    staged = [] if room is not None else None
    for player in players:
        if time.monotonic() >= deadline:
            return {}
        rows = recent.pop(player, ()) if staged is not None else recent.get(player, ())
        values = [(*r, imported.get(r[5])) for r in rows]
        if staged is not None:
            staged.append((player, values))
        elif window is not None and retain:
            window.cache(player, values, cutoff)
        elif hasattr(window, "mark_complete"):
            window.mark_complete(player, values, cutoff)
        out[player] = select(values, cutoff)
    if staged is not None:
        if not con.in_transaction or time.monotonic() >= deadline:
            return {}
        # Only a complete group is eligible. Optional compression uses
        # the remaining original time, never another read.
        for player, values in staged:
            if time.monotonic() >= deadline:
                break
            window.cache(player, values, cutoff)
    return finished(out)


def _ranked(con, recent, imported, players, cutoff, window, deadline, *, retain=True, room=None):
    # Do not decode a full season of boxes only to discard all but 40.
    # Keep all revisions if a later cutoff could change the ranking.
    wanted, chosen, trimmed = set(), {}, {}
    for player in players:
        if time.monotonic() >= deadline:
            return {}
        values = [(*r, imported.get(r[5])) for r in recent.pop(player, ())]
        if (len(values) > window.sample and
                all(v[2] < cutoff and v[3] <= cutoff and (not v[7] or v[7] <= cutoff) for v in values)):
            ids = {rid for rid, _, _ in select(values, cutoff, limit=window.sample)}
            trimmed[player] = len(values)
            values = [r for r in values if r[4] in ids]
        chosen[player] = values
        wanted.update(v[4] for v in values)
    imported.clear()
    nbytes, payload = 0, {}
    if not con.in_transaction or time.monotonic() >= deadline:
        return {}
    if wanted:
        query = """SELECT rowid,payload FROM observations
                   WHERE rowid IN (SELECT value FROM json_each(?)) ORDER BY rowid"""
        for rid, text in con.execute(query, (json.dumps(tuple(wanted)),)):
            nbytes += len(text)
            if nbytes > (room[1] if room is not None else MAX_TEXT):
                return {}
            payload[rid] = text
        if payload.keys() != wanted or not con.in_transaction:
            return {}
    if room is not None:
        room[1] -= nbytes
    out = {}
    for player in players:
        if time.monotonic() >= deadline:
            return {}
        values = [(*r[:6], payload[r[4]], r[7]) for r in chosen.pop(player)]
        if room is not None:
            # Reuse the metadata slots until the whole group has ranked.
            # A timeout before then must leave no part of this group behind.
            chosen[player] = values
        elif retain:
            window.cache(player, values, cutoff, before_trim=trimmed.get(player, 0))
        elif hasattr(window, "mark_complete"):
            window.mark_complete(player, values, cutoff)
        out[player] = select(values, cutoff)
    if room is not None:
        if not con.in_transaction or time.monotonic() >= deadline:
            return {}
        for player, values in chosen.items():
            if time.monotonic() >= deadline:
                break
            window.cache(player, values, cutoff, before_trim=trimmed.get(player, 0))
    return out


def _available(con, revisions, wide):
    # Only the small set of revision hashes in these source rows can affect
    # this read. Visit matching stamps in physical order, not one complete
    # database scan per batch of 48 skaters. One fixed statement on this WAL.
    if (wide and len(revisions) <= 8192 and
            all(isinstance(r, str) and len(r) <= 64 for r in revisions)):
        try:
            return con.execute("""SELECT revision, imported_at FROM import_availability
                WHERE rowid IN (SELECT rowid FROM import_availability
                    WHERE revision IN (SELECT value FROM json_each(?))) ORDER BY rowid""",
                (json.dumps(tuple(revisions), separators=(",", ":")),))
        except sqlite3.OperationalError as exc:
            if not any(s in str(exc) for s in ("no such table: json_each", "no such column: rowid")):
                raise
    return con.execute("SELECT revision,imported_at FROM import_availability NOT INDEXED")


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
