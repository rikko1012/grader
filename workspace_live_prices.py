"""Independent quote delivery for the NBA/NFL EV and arbitrage sheets.

The heavy board owns match identity, player identity and every grade. A completed
game read may replace one book's prices on those markets, including withdrawals.
Its observation time never advances on a cache hit or when the board is rebuilt.
There are no requests to books here. Roll back with SCOUT_LIVE_BOOK_PRICES=0.
"""

import math
import os
import threading
from datetime import datetime

import workspace_books as wb
import workspace_sports as ws

_DIRECT = ("fanduel", "betrivers", "hardrockbet", "bovada")
_SCOPES = ("full_game", "regulation")
_KEEP = 35 * 60
_LOCKS = {lg: threading.Lock() for lg in ("nba", "nfl")}
_CACHE = {}


def _read(srv, league, now):
    # One slot per league, including the cached ETag and failed-read backoff.
    # The price request has a separate circuit from the board and member cards.
    with _LOCKS[league]:
        slot = _CACHE.get(league)
        if slot is None or slot["srv"] is not srv:
            slot = _CACHE[league] = {"srv": srv, "groups": {}, "etag": None, "retry": 0}
        if slot["retry"] > now:
            return slot["groups"]
        slot["retry"] = now + 12
        try:
            doc, tag = ws.call(
                srv,
                "/api/sports/board",
                {"league": league, "part": "prices"},
                etag=slot["etag"],
                timeout=1.25,
            )
            if doc is ws._NOT_MODIFIED:
                return slot["groups"]
            if (
                not isinstance(doc, dict)
                or doc.get("version") != "live-1"
                or doc.get("league") != league
                or not isinstance(doc.get("groups"), list)
                or len(doc["groups"]) > 512
            ):
                return slot["groups"]
            # Preserve a withdrawal or newer price on a stale replica response.
            groups = {k: v for k, v in slot["groups"].items() if 0 <= now - v[0] <= _KEEP}
            for g in doc["groups"]:
                if not isinstance(g, dict) or g.get("book") not in _DIRECT:
                    continue
                event = g.get("event")
                if not isinstance(event, str) or not event.startswith(league + ":espn:") or len(event) > 80:
                    continue
                try:
                    stamp = datetime.fromisoformat(g["at"])
                    if stamp.tzinfo is None:
                        continue
                    at = stamp.timestamp()
                except (KeyError, TypeError, ValueError, AttributeError, OSError, OverflowError):
                    continue
                if at > now:
                    # The sheet's clock is set before it reads the sports. Never
                    # accept a 304 for a document we have only partly applied.
                    tag = None
                    continue
                if now - at > _KEEP:
                    continue
                key = g["book"], event
                prev = groups.get(key)
                if prev and prev[0] > at:
                    continue
                rows = g.get("rows") if g.get("complete") is True else []
                if (
                    not isinstance(rows, list)
                    or len(rows) > 10000
                    or (prev and prev[0] == at and prev[1] != rows)
                ):
                    rows = []  # malformed, conflicting or partial reads never restore a stale leg
                groups[key] = at, rows
            if len(groups) <= 512 and sum(len(rows) for _, rows in groups.values()) <= 50000:
                slot.update(groups=groups, etag=tag)
        except (ws.Down, ValueError, TypeError, OSError, OverflowError):  # optional during a rolling release
            return slot["groups"]
        return slot["groups"]


def _number(x, minimum):
    return type(x) in (int, float) and minimum < x < 1e6 and math.isfinite(x)


def _revision(row):
    if not isinstance(row, list) or len(row) != 7:
        return None
    player, stat, scope, line, over, under, variant = row
    if (
        not isinstance(player, str)
        or not isinstance(stat, str)
        or scope not in _SCOPES
        or not _number(line, -1e6)
        or variant not in ("main", "alternate", "ladder_rung")
        or over is under is None
        or any(p is not None and not _number(p, 1) for p in (over, under))
    ):
        return None
    return (player, stat, scope, float(line)), (over, under, variant)


def active(srv, league, now):
    setting = os.environ.get("SCOUT_LIVE_BOOK_PRICES", "").strip().lower()
    if (
        league not in _LOCKS
        or setting in ("off", "false", "no", "0")
        or (not ws.internal_base() and setting not in ("1", "true", "on", "yes"))
    ):
        return {}
    # A late caller must not roll the cache backwards. A group already
    # advanced beyond that request's clock can't be priced on that request.
    return {
        k: v if v[0] <= now else (now, []) for k, v in _read(srv, league, now).items() if now - v[0] <= _KEEP
    }


def cached(srv, league, now):
    """Already published handoffs only. This cannot wait on or initiate an upstream read.

    _read replaces the entire groups map when a read completes. Its dictionaries
    and price lists are never edited in place, so a reader can pin that map
    even while the next request holds the league lock.
    """
    slot = _CACHE.get(league)
    setting = os.environ.get("SCOUT_LIVE_BOOK_PRICES", "").strip().lower()
    if not slot or slot["srv"] is not srv or setting in ("off", "false", "no", "0"):
        return {}
    groups = slot["groups"]
    return {k: v if v[0] <= now else (v[0], []) for k, v in groups.items() if now - v[0] <= _KEEP}


def revision(groups):
    # For a given book/game, identical timestamps with different rows
    # invalidate both pulls. An empty revision can never produce a quote.
    return tuple(sorted((k, stamp, len(rows)) for k, (stamp, rows) in groups.items()))


def suffix(srv, now):
    """A newly observed withdrawal must invalidate older shared sheet answers."""
    revisions = tuple(revision(active(srv, league, now)) for league in _LOCKS)
    return (revisions,) if any(revisions) else ()


def freshen(srv, league, snapshot, quotes, now, groups=None):
    if groups is None:
        groups = active(srv, league, now)
    if not groups:
        return quotes
    # Match raw canonical IDs. Display names, normalized names and dates alone
    # cannot create a match. An inactive market cannot receive a fresh quote.
    targets = {}
    for (platform, _), x in (snapshot.get("index") or {}).items():
        if platform not in wb.PICKEM or not x.get("pid") or x.get("scope") not in _SCOPES:
            continue
        key = x.get("e"), x["pid"], x.get("st"), x["scope"]
        if x.get("started") or not x.get("pkey") or (wb._ts(x.get("start")) or 0) <= now:
            targets[key] = None
        elif key not in targets:
            targets[key] = x
        elif targets[key] and targets[key]["pkey"] != x["pkey"]:
            targets[key] = None

    final = []
    old = {}
    advanced = set()
    for key, quote, x in quotes:
        book, event, _, stat, scope, line = key
        fresh = groups.get((book, event))
        if not fresh or scope not in _SCOPES:
            final.append((key, quote, x))
            continue
        old[key] = quote
        if (wb._ts(quote.get("seen_at")) or 0) > fresh[0]:
            # A newer read of this game may have moved or removed another
            # line. A stale handoff must not add that old number back.
            advanced.add((book, event))
            final.append((key, quote, x))
    for (book, event), (stamp, rows) in groups.items():
        if (book, event) in advanced:
            continue
        changed = {}
        for raw in rows:
            parsed = _revision(raw)
            if parsed is None:
                # Dropping just the malformed row might leave the other half
                # of a conflicting revision on the sheet.
                changed.clear()
                break
            market, value = parsed
            # Two offer IDs for the same price key must agree on both sides and type.
            if market in changed and changed[market] != value:
                changed[market] = None
            else:
                changed[market] = value
        for (player, stat, scope, line), value in changed.items():
            x = targets.get((event, player, stat, scope))
            if not x or value is None:
                continue
            key = book, event, x["pkey"], stat, scope, line
            prev = old.get(key) or {}
            prior = wb._ts(prev.get("seen_at")) or 0
            if prior > stamp:
                continue
            same = (prev.get("over"), prev.get("under"), prev.get("variant")) == value
            if prior == stamp and not same:
                continue
            over, under, variant = value
            b = {
                "platform": book,
                "line": line,
                "seen_at": stamp,
                "variant": variant,
                "over": over,
                "under": under,
                "kind": "decimal",
                "recent_read": True,
                "new_price": not same,
            }
            final.append((key, b, x))
    return final


def attached(srv, league, snapshot, groups, now):
    """Return per-market replacements for the pick'em price readers.

    The full snapshot and its embedded forecasts stay immutable. None means
    the old path. An empty list for an affected market is a withdrawal.
    """
    if not groups:
        return None
    current, _ = wb.book_quotes(snapshot)
    result = {}
    for _, quote, x in freshen(srv, league, snapshot, current, now, groups):
        key = x.get("e"), x.get("pid"), x.get("st"), x.get("scope")
        if key[1]:
            result.setdefault(key, []).append(quote)
    return {event for book, event in groups}, result


def rows_for(batch, x):
    if batch and x.get("e") in batch[0] and x.get("pid") and x.get("scope") in _SCOPES:
        return batch[1].get((x["e"], x["pid"], x.get("st"), x["scope"]), [])
    same, other = x.get("books") or ([], [])
    return list(same) + list(other)
