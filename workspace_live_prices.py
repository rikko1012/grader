"""Independent quote delivery for the NBA/NFL EV and arbitrage sheets.

The heavy board owns match identity, player identity and every grade. A completed
game read may replace one book's prices on those markets, including withdrawals.
Its observation time never advances on a cache hit or when the board is rebuilt.
There are no requests to books here. Roll back with SCOUT_LIVE_BOOK_PRICES=0.
"""

import contextvars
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
_OVERLAP = threading.Lock()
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


def _enabled():
    setting = os.environ.get("SCOUT_LIVE_BOOK_PRICES", "").strip().lower()
    return setting not in ("off", "false", "no", "0") and (
        ws.internal_base() or setting in ("1", "true", "on", "yes"))


def active(srv, league, now):
    if league not in _LOCKS or not _enabled():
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
    # Both tools ask for the same two internal snapshots. Start one read
    # beside the other when both are due. Retain the per-league locks below:
    # the cache key must include a withdrawal even if that read was slower.
    # One helper at most across all members. No timer or extra source calls.
    def due(league):
        slot = _CACHE.get(league)
        return not slot or slot["srv"] is not srv or slot["retry"] <= now

    def second():
        try:
            _read(srv, "nfl", now)
        finally:
            _OVERLAP.release()

    if _enabled() and all(due(lg) for lg in _LOCKS) and _OVERLAP.acquire(blocking=False):
        try:
            threading.Thread(target=contextvars.copy_context().run, args=(second,),
                             name="prices-nfl", daemon=True).start()
        except (RuntimeError, MemoryError):
            _OVERLAP.release()  # Under thread pressure the existing serial path still reads both.
    # Finish both blocking reads before constructing the immutable key. A
    # concurrent heap sample can hold a tuple(generator) mid-resize on 3.12.
    revisions = [revision(active(srv, league, now)) for league in _LOCKS]
    return (tuple(revisions),) if any(revisions) else ()


def _same_price(previous, over, under, variant):
    """The compact comparison in sports.market_view is rounded to four decimals.
    Accept only the exact serialization of both sides of this same revision.
    In particular, never round a line, splice two sides or relax direct conflicts.
    """
    if previous.get("variant") != variant:
        return False
    slim = previous.get("kind") in ("devig", "one_sided")
    return all(a == b or (slim and b is not None and a == round(b, 4))
               for a, b in ((previous.get("over"), over), (previous.get("under"), under)))


def _market_attachments(snapshot, now):
    """One whole quote for a book and its relays, before testing either side.

    Leave different operators in a shared family separate. Settlement and
    family weighting are applied later. A tied disagreement stays withdrawn
    until a strictly newer observation replaces it.
    """
    from gradecore import book_rules
    best = {}
    for key, b, x in wb.quote_attachments(snapshot):
        book = book_rules.base_book(key[0])
        key = (book, *key[1:])
        seen = wb.quote_time(b.get("seen_at"))
        if not seen:
            continue
        old, other = best.get(key, ({}, None))
        prior = old.get("seen_at")
        if prior is not None and seen < prior:
            continue
        end = wb.quote_time(b["expires_at"]) if b.get("expires_at") is not None else None
        if seen == prior:
            if (old.get("withdrawn") or any(old.get(k) != b.get(k) for k in ("over", "under", "variant"))
                    or (other.get("pid") and x.get("pid") and other["pid"] != x["pid"])):
                best[key] = (dict(seen_at=seen, withdrawn=True), x)
                continue
            if old.get("until") is not None:
                end = old["until"] if end is None else min(end, old["until"])
            if (old["platform"] != book, old["platform"]) < (b["platform"] != book, b["platform"]):
                b, x = old, other
        if end is not None and end <= now:
            best[key] = (dict(seen_at=seen, withdrawn=True), x)
        else:
            best[key] = (dict(b, seen_at=seen, until=end), x)
    return best


def board_quotes(league, snapshot, records, now=None, *, market=False):
    """Complete the pick'em comparisons with the books' own indexed prices.

    A comparison may contain only the alternate nearest the app line, or no row
    at all when neither app lists this prop. Use the original book's *whole*
    quote, never a multiplier, grade, inventory listing or another period. A
    newer suspended side supersedes both old sides. On a tied conflict neither
    quote can be trusted. The live handoff still has the final say afterwards.
    """
    from gradecore import book_rules
    if market:
        best, props = _market_attachments(snapshot, now), snapshot.get("props") or {}
    else:
        joined, props = wb.book_quotes(snapshot)
        best = {key: (b, x) for key, b, x in joined}
    index = snapshot.get("index") or {}
    for r in records:
        o = r.get("offer") or {}
        book = o.get("platform")
        if (not book or book in wb.PICKEM or r.get("sport") != league or r.get("inventory_only")
                or book_rules.base_book(book) in ("kalshi", "polymarket")
                or not book_rules.confirmed(book, league)):
            continue
        x = index.get((book, o.get("offer_id")))
        if not x or x.get("started") or not x.get("pid") or x.get("scope") not in _SCOPES:
            continue
        event, player, prop = (r.get(k) or {} for k in ("event", "player", "market"))
        key = book, event.get("id"), player.get("key"), prop.get("stat"), prop.get("period"), o.get("line")
        if (not all(key[1:5]) or not _number(key[5], -1e6) or key[1:5] not in props
                or key != tuple(x.get(k) for k in ("p", "e", "pkey", "st", "scope", "l"))
                or player.get("id") != x["pid"]
                or x.get("rev") != o.get("revision") or x.get("variant") not in ("main", "alternate", "ladder_rung")):
            continue
        seen = wb.quote_time(o.get("seen_at"))
        if not seen:
            continue
        if market:
            key = (book_rules.base_book(book), *key[1:])
        old, other = best.get(key, ({}, None))
        prior = wb._ts(old.get("seen_at"))
        if prior is not None and seen < prior:
            continue
        # A later source can close a listing without erasing its last two
        # prices. Suppress the compact copy as well as the standalone row.
        end = wb.quote_time(event.get("start_utc"))
        if event.get("lock_utc") is not None:
            end = min(end, wb.quote_time(event["lock_utc"]))
        if o.get("expires_at") is not None:
            end = min(end, wb.quote_time(o["expires_at"]))
        if (event.get("status", "scheduled") != "scheduled" or event.get("locked") or event.get("started")
                or any(o.get(field) for field in ("closed", "suspended", "locked", "promotional"))
                or o.get("price_side_known") is False or r.get("view_only") or r.get("comparison_only")
                or not math.isfinite(end) or end <= (now if now is not None else seen)
                or ((snapshot.get("feeds") or {}).get(book) or {}).get("state", "ok") != "ok"):
            # Keep a tombstone while scanning alternate copies, so an older
            # record later in the list cannot revive this price.
            best[key] = (dict(seen_at=seen, withdrawn=True), x)
            continue
        if seen == prior and old.get("withdrawn"):
            continue
        sides = {}
        for side in ("over", "under"):
            leg = o.get(side) or {}
            sides[side] = leg["price"] if leg.get("offered") is True and _number(leg.get("price"), 1) else None
        if seen == prior:
            if not _same_price(old, **sides, variant=x["variant"]) or (market and other.get("pid") not in (None, x["pid"])):
                if market:
                    best[key] = (dict(seen_at=seen, withdrawn=True), x)
                    continue
                sides = {"over": None, "under": None}
            if market and old.get("until") is not None:
                end = min(end, old["until"])
            if market and old.get("kind") == "decimal" and (old["platform"] != key[0], old["platform"]) < (book != key[0], book):
                book = old["platform"]
        b = dict(platform=book, line=key[5], variant=x["variant"], seen_at=seen, kind="decimal", **sides)
        if market:
            b["until"] = end
        best[key] = (b, x)
    return [(k, b, x) for k, (b, x) in best.items() if market or not b.get("withdrawn")], props


def freshen(srv, league, snapshot, quotes, now, groups=None, *, all_markets=False):
    if groups is None:
        groups = active(srv, league, now)
    if not groups:
        return quotes
    # Match raw canonical IDs. Display names, normalized names and dates alone
    # cannot create a match. An inactive market cannot receive a fresh quote.
    targets = {}
    for (platform, _), x in (snapshot.get("index") or {}).items():
        if (platform not in wb.PICKEM and not (all_markets and platform in _DIRECT)) or not x.get("pid") or x.get("scope") not in _SCOPES:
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
            same = _same_price(prev, *value)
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
            if prior == stamp and prev.get("until") is not None:
                b["until"] = prev["until"]
            final.append((key, b, x))
    return final


def attached(srv, league, snapshot, groups, now, *, records=None):
    """Return per-market replacements for the pick'em price readers.

    The full snapshot and its embedded forecasts stay immutable. None means
    the old path. An empty list for an affected market is a withdrawal.
    """
    if not groups and records is None:
        return None
    current, _ = wb.book_quotes(snapshot) if records is None else board_quotes(league, snapshot, records, now)
    events = {event for book, event in groups}
    if records is not None:
        # A source can withdraw the last active price on this event. Keep it
        # in the batch so rows_for cannot fall back to the old compact copy.
        events.update(x["e"] for (p, _), x in (snapshot.get("index") or {}).items()
                      if p in wb.PICKEM and x.get("e") and x.get("pid"))
        events.update(k[1] for k, _, x in current if k[1] and x.get("pid"))
    result = {}
    for _, quote, x in freshen(srv, league, snapshot, current, now, groups):
        key = x.get("e"), x.get("pid"), x.get("st"), x.get("scope"), x.get("pkey")
        if key[1]:
            result.setdefault(key, []).append(quote)
    return events, result


def rows_for(batch, x):
    if batch and x.get("e") in batch[0] and x.get("pid") and x.get("scope") in _SCOPES:
        return batch[1].get((x["e"], x["pid"], x.get("st"), x["scope"], x.get("pkey")), [])
    same, other = x.get("books") or ([], [])
    return list(same) + list(other)
