"""Book quotes -> canonical sc-1 OfferSnapshot records, from the SAME fetch (no second provider request).

The books worker (worker.run_once) reads FanDuel / BetRivers (own public feeds) and, when enabled, OddsPapi. Each
successful game read is handed to sink(), which stores it in the canonical store the UI snapshots and the model read.

One OfferSnapshot per (feed, book, game, player, stat, period, market type, LINE): the two sides of one line are one
offer; a side the book does not list is NOT OFFERED (never invented, never 50%). Platform = the book for its own feed
("fanduel", "betrivers"), "oddspapi:<book>" for OddsPapi. Prices are the book's decimal odds. source_updated_at = the
provider's own change time when it publishes one (BetRivers changedDate, OddsPapi changedAt), else None with
source_time_unknown. A game read completely marks that game's offers of the platform that it no longer lists as removed
(only that game: a pass fetches the games that are due, never the whole slate).

Events come from the books worker's own ESPN mapping (event_key "espn:<id>" -> sc-1 "<league>:espn:<id>"); players are
resolved exactly with the canonical resolver (names + current rosters), never fuzzily: an unresolved player is stored
with player_id None (never graded, shown as unresolved).
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import fields

from .. import names, store
from ..adapters import Batch
from ..contracts import OfferSnapshot, SideQuote
from . import heads, pairing
from .store import fast_write

RULE = "book house rules (not read)"
PERIOD_SCOPE = {"game": "full_game", "regulation": "regulation"}
FEED = {"fanduel": "fanduel sbapi (own public feed, Ohio)", "betrivers": "Kambi offering API (own public feed, Ohio)",
        "bovada": "Bovada public coupon feed (bovada.lv)",
        "unibet_au": "Unibet Australia public Kambi feed (AU)",
        "pointsbet_au": "PointsBet Australia public feed (AU)",
        "hardrockbet": "Hard Rock Bet public sportsbook API (own feed, Ohio)",
        "oddspapi": "OddsPapi v4 (documented feed)"}
DIRECT = ("fanduel", "betrivers", "bovada", "unibet_au", "pointsbet_au", "hardrockbet")
# a multi-line market of these books has no main-line marker: its lines are ladder rungs, never an invented main line
RUNG_BOOKS = ("bovada", "hardrockbet")


_OFFER_FIELDS = tuple(f.name for f in fields(OfferSnapshot))
_SIDE_FIELDS = tuple(f.name for f in fields(SideQuote))


class BookOffer(OfferSnapshot):
    """An OfferSnapshot whose to_dict does not deep-copy (speed-1217). The store asks for the dict up to three times per
    quote (content hash, index columns, payload) and dataclasses.asdict was the largest CPU cost of a book read. Every
    field here is a plain value, a tuple of plain pairs or a SideQuote, so one level is the same dict and the same hash."""

    def to_dict(self):
        d = {k: getattr(self, k) for k in _OFFER_FIELDS}
        d["sides"] = tuple({k: getattr(s, k) for k in _SIDE_FIELDS} for s in self.sides)
        d["kind"] = self.KIND
        return d


def platform_of(offer):
    return offer["book"] if offer["provider"] in DIRECT else f"{offer['provider']}:{offer['book']}"


def _pair_key(o):
    raw = "|".join(str(o.get(k)) for k in ("provider", "book", "jurisdiction", "provider_event_id", "player_key",
                                           "market", "period", "market_type", "line"))
    return hashlib.sha1(raw.encode()).hexdigest()[:24]


def to_offers(offers, lg, event_key, observed_at, resolver=None):
    """Normalized book offers (base.make_offer dicts) of ONE game -> Batch of OfferSnapshot (two sides per line)."""
    b = Batch()
    league = lg["key"]
    event_id = f"{league}:espn:{event_key.split(':', 1)[1]}" if event_key and event_key.startswith("espn:") else None
    record = BookOffer if fast_write() else OfferSnapshot
    groups = {}
    for o in offers:
        if o.get("market") is None or o.get("period") not in PERIOD_SCOPE:
            continue
        groups.setdefault(_pair_key(o), []).append(o)
    for key, rows in groups.items():
        sides = pairing.sides(rows)
        # Keep the original key even for a conflict: a partial read must
        # close a prior actionable quote rather than silently retaining it.
        o = sides.get("over") or sides.get("under") or min(
            rows, key=lambda r: (r["player"], r.get("start") or "", r.get("stat_label") or ""))
        market_id = o.get("provider_market_id") if sides else None
        pid, why = (resolver.player(o["player"], None, event_id) if resolver and event_id else
                    (None, "event unresolved" if not event_id else "no resolver"))
        quotes = tuple(SideQuote(s, s in sides and sides[s].get("price_decimal") is not None, "decimal",
                                 price=(sides[s].get("price_decimal") if s in sides else None))
                       for s in ("over", "under"))
        clocks = sides.values() if sides else rows
        upd = max((x.get("provider_updated_at") for x in clocks if x.get("provider_updated_at")), default=None)
        status = "open" if sides and all(x.get("status") == "open" for x in sides.values()) else "suspended"
        extras = (("feed", FEED.get(o["provider"], o["provider"])), ("provider", o["provider"]),
                  ("jurisdiction", o.get("jurisdiction")), ("provider_event_id", o["provider_event_id"]),
                  ("provider_market_id", market_id))
        if not sides:
            extras += (("pair_conflict", True),)
        if event_id is None:
            extras += (("unresolved_event", "book game not mapped to an ESPN event"),)
        elif pid is None:
            extras += (("unresolved_player", why),)
        b.add(record(
            platform=platform_of(o), offer_id=key, market_id=market_id, league=league,
            event_id=event_id, event_ref=o.get("event_name"), player_id=pid, player_name=o["player"],
            player_key=names.key(o["player"]), team=None, stat=o["market"], source_stat=o.get("stat_label") or "",
            scope=PERIOD_SCOPE[o["period"]], line=float(o["line"]), sides=quotes,
            variant=("ladder_rung" if o["provider"] in RUNG_BOOKS and o.get("market_type") == "alternate"
                     else "main" if o.get("market_type") == "standard" else "alternate"),
            promotional=o.get("market_type") == "promo", availability=status, rule_version=RULE,
            listed_start_utc=o.get("start"), listed_time_kind="start", source_updated_at=upd,
            observed_at=observed_at, source_time_unknown=upd is None, extras=extras, known_at=observed_at))
    return b


def store_game(con, league, platforms, event_id, batch, observed_at, complete, prefix=None):
    """Store one game's offers; after a COMPLETE read, offers of these platforms on this game that the read no longer
    lists get a 'removed' revision (never after a failed / partial read, never on other games). prefix
    ("oddspapi:"): a league-wide read covers EVERY book of that provider, so current offers on this game of any platform
    starting with prefix are covered too - a book that dropped the game (or a game with no props left) is withdrawn,
    matching books.db's save_offers for the same read (bug sweep 2026-11-06 #4).

    speed-1217: the withdrawals are selected before the write lock is taken (the new quotes only touch identities the
    read listed, so the selection is the same) and both writes share one transaction - one commit per read instead of
    two or three, and none for a read with nothing to store."""
    if fast_write():
        stale, failed = [], None
        if complete and event_id:
            try:
                stale = withdrawals(con, league, platforms, event_id, batch, observed_at, prefix)
            except Exception as exc:                    # noqa: BLE001 - the read's own quotes are stored first, as before
                failed = exc
        if batch.records or stale:
            with store.write_tx(con):
                res = store.put_many(con, batch.records)
                removed = store.put_many(con, stale)["revision"] if stale else 0
        else:
            res, removed = dict.fromkeys(("inserted", "duplicate", "revision", "invalid"), 0), 0
        if batch.quarantine:
            store.quarantine_many(con, batch.quarantine, league, observed_at)
        if failed is not None:
            raise failed
        return {k: res[k] for k in ("inserted", "duplicate", "revision", "invalid")} | {"removed": removed}
    res = store.put_many(con, batch.records)
    store.quarantine_many(con, batch.quarantine, league, observed_at)
    removed = 0
    if complete and event_id:
        removed = store.put_many(con, withdrawals(con, league, platforms, event_id, batch, observed_at, prefix))["revision"]
    return {k: res[k] for k in ("inserted", "duplicate", "revision", "invalid")} | {"removed": removed}


CURRENT_LIMIT = 100000


def withdrawals(con, league, platforms, event_id, batch, observed_at, prefix=None):
    """The 'removed' revisions store_game writes after a complete read: every CURRENT offer of these platforms (prefix:
    of every platform starting with it too) on this game that the read no longer lists and that is not removed already
    - the same offers, order and limit as reading store.offers(event_id=, platform=, limit=100000) per platform.

    Keyed and bounded (arbfresh-1130): the identities come from metadata alone (store.current_offer_heads - nothing
    decoded); only the ones this read did NOT list are decoded, hot ones by primary key, archived ones streamed from their
    files (store.records_by_rid). The former full read decoded every current offer of the game per platform - for a
    week-listed NFL game mostly archived, withdrawn identities - through the shared archive file LRU and killed the books
    job over its memory cap. Identity = (platform, offer_id) = the record's (source, source_key).

    speed-1217: a book's own feed is answered from the list carried between reads (books/heads.py), platform by
    platform; the full selection below stays for a whole-provider read (prefix) and whenever that list cannot answer."""
    seen = {(r.platform, r.offer_id) for r in batch.records}
    if not prefix:
        parts = [heads.unlisted(con, league, event_id, p, seen, CURRENT_LIMIT) for p in platforms]
        if all(p is not None for p in parts):
            return [store.withdrawn(o, observed_at) for part in parts for o in part]
    if prefix:
        plats = set(platforms)
        rows = [h for h in store.current_offer_heads(con, league=league, event_id=event_id, limit=CURRENT_LIMIT)
                 if h[3] in plats or (h[3] or "").startswith(prefix)]
    else:
        rows = [h for p in platforms
                 for h in store.current_offer_heads(con, league=league, event_id=event_id, platform=p, limit=CURRENT_LIMIT)]
    order = {}
    for i, (rid, source, key, _plat) in enumerate(rows):
        if (source, key) not in seen:
            order.setdefault(rid, i)
    stale = [(order[rid], store.withdrawn(o, observed_at)) for rid, o in store.records_by_rid(con, list(order))
             if o.availability != "removed" and (o.platform, o.offer_id) not in seen]
    return [o for _, o in sorted(stale, key=lambda x: x[0])]


def sink(con, resolver_for):
    """-> callback(provider, lg, event_key, offers, complete, observed_at) for worker.run_once / _league_reads.
    resolver_for(league) returns the canonical resolver (built once per ingest cycle)."""
    totals = {}

    def put(provider, lg, event_key, offers, complete, observed_at):
        batch = to_offers(offers, lg, event_key, observed_at, resolver_for(lg["key"]))
        plats = sorted({platform_of(o) for o in offers}) or ([provider] if provider in DIRECT
                                                              else [])
        eid = batch.records[0].event_id if batch.records else (
            f"{lg['key']}:espn:{event_key.split(':', 1)[1]}" if event_key and event_key.startswith("espn:") else None)
        r = store_game(con, lg["key"], plats, eid, batch, observed_at, complete,
                       prefix=None if provider in DIRECT else f"{provider}:")
        # An outer transaction can still roll back these prices.
        if provider in DIRECT and not con.in_transaction:
            try:
                from . import live_prices
                # Late/invalid rows did not become canonical heads. They cannot
                # supply an authoritative current group, even on a full pull.
                accepted = r["inserted"] + r["revision"] + r["duplicate"]
                whole = complete is True and not batch.quarantine and accepted == len(batch.records)
                live_prices.publish(lg["key"], provider, eid, observed_at, whole, offers, batch.records)
            except Exception as exc:  # noqa: BLE001 - optional publication cannot affect accounting or collection
                logging.getLogger(__name__).warning("Price handoff failed for %s (%s)", provider, type(exc).__name__)
        t = totals.setdefault(provider, {"offers": 0, "inserted": 0, "revision": 0, "duplicate": 0, "removed": 0,
                                         "unresolved_player": 0})
        t["offers"] += len(batch.records)
        t["unresolved_player"] += sum(1 for x in batch.records if x.player_id is None)
        for k in ("inserted", "revision", "duplicate", "removed"):
            t[k] += r[k]

    def partial(provider, lg, event_key, observed_at):
        from . import live_prices

        if event_key and event_key.startswith("espn:"):
            live_prices.publish(lg["key"], provider, f"{lg['key']}:{event_key}", observed_at)

    put.partial = partial
    put.totals = totals
    # preflight (books.worker._prepare): the resolver is built before the league's first provider read, so a failing
    # build (ESPN down) sends no book request instead of failing in put() after one (arbfresh-1130 review)
    put.prepare = lambda lg: resolver_for(lg["key"])
    return put
