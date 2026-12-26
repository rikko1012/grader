"""Bound cold reads for large college football slates without reusing projections.

The ordinary reader always opens its own fresh snapshot after warming, so
a write during or after the grouped lookup invalidates the source hints.
"""
import os
import sqlite3
import time
from functools import lru_cache

from . import identity, nhl_sources, nhl_window, source_archive, splits, store


def enabled():
    return (os.getenv("SPORTS_CFB_GROUP_HISTORY_1217", "1") == "1"
            and os.getenv("SPORTS_CFB_WINDOW_REUSE", "1") == "1")


def prime(path, players, as_of, deadline):
    wanted = list(dict.fromkeys(players))[:nhl_sources.CFB_PLAYERS]
    if (not enabled() or len(wanted) < 24 or time.monotonic() >= deadline
            or any(not isinstance(p, str) or not p.startswith("cfb:") for p in wanted)):
        return 0
    before = nhl_sources.start(path, sport="cfb")
    if not before:
        return 0
    with source_archive.history_snapshot(path) as con:
        window = nhl_sources.open_window(path, before, con)
        if window is None or window.sport != "cfb":
            return 0
        misses = [p for p in wanted if p not in window.players]
        if len(misses) < 24 or time.monotonic() >= deadline:
            return 0
        window.priority = frozenset(wanted)
        con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 2048)
        try:
            # Cache only complete source rows in the existing physical snapshot.
            # No fallback to a partial import scan, even at the deadline.
            if not nhl_window._read(con, misses, store._instant(as_of), deadline, window):
                return 0
        finally:
            con.set_progress_handler(None, 0)
    if time.monotonic() >= deadline:
        return 0
    window.flush()
    return window.loaded


def prepare(rows, events, players, at, memo, main, detail, deadline, metrics):
    """A verified ID only hints which histories to read. Recheck each row at use."""
    wanted, periods = {}, {}
    for i, r in enumerate(rows):
        if i % 16 == 0 and time.monotonic() >= deadline:
            return
        if "forecast" in r:
            continue
        try:
            o = r["offer"]
            proof = identity.resolve(o, events, players, now=at, memo=memo)
            if not proof["resolved"] or any(proof.get(k) != v for k, v in r.get("link", {}).items()):
                continue
            pid = proof["player_id"]
            if not pid.startswith("cfb:"):
                continue
            # Book-specific player IDs sort far apart. Note only verified
            # overlaps in this very pass. Every use still rechecks its link.
            book = o.get("platform")
            wanted[pid] = wanted.get(pid, 0) | (1 if book == "prizepicks" else 2 if book == "underdog" else 0)
            if detail and splits.supported("cfb", o):
                periods[pid] = None
        except (ValueError, TypeError, KeyError, AttributeError, IndexError):
            continue
    now = time.monotonic()
    for label, path, people, until in [
        ("full", main, wanted, now + (deadline-now)*.55 if periods else deadline),
        ("splits", detail, periods, deadline),
    ]:
        if not path or not people or time.monotonic() >= until:
            continue
        try:
            n = prime(path, people, at, until)
            if metrics is not None and n:
                metrics["cfb_grouped_" + label] = n
        except (sqlite3.Error, ValueError, OSError, ArithmeticError, TypeError, KeyError):
            # A busy or segmented store remains on its ordinary reader.
            continue
    if len(wanted) > 96 and os.getenv("SCOUT_CFB_BOOK_CACHE", "1") == "1":
        return tuple(pid for pid, books in wanted.items() if books == 3)


def shared_reader(read, common):
    """Split the existing 96 slots. Keep current-snapshot rows only."""
    shared = frozenset(common[:88])
    shared_read = lru_cache(maxsize=len(shared))(read)
    nearby_read = lru_cache(maxsize=96 - len(shared))(read)
    return lambda pid: (shared_read if pid in shared else nearby_read)(pid)


def wait_limit(started, seconds, form_deadline, size):
    """Spend only I/O headroom. Preserve 11 seconds for NHL within the shared form limit."""
    if size < 1000 or form_deadline is None or os.getenv("SCOUT_CFB_FORM_WAIT", "1") != "1":
        return started
    return min(form_deadline - 11.0, started + min(seconds, 27.0))
