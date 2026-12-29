"""Board market view (mv-1): every book that prices the identical market, each with its own chance, plus the market
consensus by the mc-1 RULE - built in the WORKER (sports/snapshots.py), never in a member request.

Owner decision 2026-10-23: every book we hold is a PRIMARY market source. The board's headline "Market (N books)" is
therefore the mc-1 combination rule (sports/model/market.py, frozen 2026-10-23) applied to every VERIFIED source on the
row: Kalshi, Polymarket, each Odds API book (oddsapi:<book>) and the books' own feeds (fanduel, betrivers).
  - DISPLAY FRESHNESS = OBSERVED AGE: a quote counts when Grader re-read it and found it unchanged within 15 min,
    whatever the book's own last-change time (BetRivers' changedDate on a steady price can be hours old). This is the
    only difference from the registered mc-1 forecasts, which keep the source-time age; source time still orders
    revisions and detects late answers (LINE_CORRECTNESS.md).
  - per source, the frozen eligibility filters of market.quote_prob (fresh <= 15 min, before the start, open, two-sided
    priced pair de-vigged multiplicatively per book; Kalshi = eligible rung YES midpoint; Polymarket = two-sided YES
    midpoint, spread <= 0.05, liquidity > 0, divided by 1 - DNP share);
  - per source the quote nearest the target line, moved to the target line with the dispersion.json shape;
  - equal-weight mean of log-odds across sources (one vote per source); never best-price normalisation across books;
  - the target's own pricing family is never a source for it (including relays and other Kambi sites).
The REGISTERED mc-1 forecasts (sports/model/forward.py) keep their registered source set (REGISTER.md 10, amendment A4:
the direct book feeds are single-source candidates there). This view is a display of the market, not a model record;
its version string is DISPLAY_VERSION and the manifest names the rule and the source set.

Capture-only sources (sports/books SOURCES verified=False: thunderpick, oddspapi) are listed with "format not
verified" and never enter a chance.

Per-book chance shown (its own line, P(Over | no push) - a two-way book refunds a push):
  devig      both sides priced: (1/o) / (1/o + 1/u) for that book's exhaustive pair only
  mid        exchange midpoint (Kalshi YES, Polymarket YES) when bid and ask both exist
  one_sided  only one side priced: the price is shown, no chance (a one-sided price is not a probability)
A book that is shown but not in the consensus carries the frozen filter's reason (e.g. "older than 15 min").
"""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

from . import capabilities
from .contracts import parse_utc

DISPLAY_VERSION = "mv-1"
TARGET_BOARDS = ("prizepicks", "underdog")          # pick'em boards graded against; never market sources
DIRECT_BOOKS = ("fanduel", "betrivers")
_ART = Path(__file__).resolve().parent / "model" / "artifacts" / "market_mc1.json"


def dnp_share(league):
    try:
        return float(json.loads(_ART.read_text(encoding="utf-8")).get("dnp_share", {}).get(league) or 0.0)
    except (OSError, ValueError):
        return 0.0


def source_status(platform):
    """-> (in_display_consensus, reason_if_not). Verified flags from sports/books SOURCES."""
    from .books import SOURCES
    if platform in TARGET_BOARDS:
        return False, "pick'em board (graded against, never a market source)"
    base = platform.split(":", 1)[0]
    meta = SOURCES.get(base)
    if meta is None:
        return False, "unknown source"
    if not meta["verified"]:
        return False, "capture-only: prop format not verified"
    if meta.get("display_only"):
        return False, "AU reference prices; excluded from Grader's consensus"
    return True, None


HARDROCK_COUNT_FLAG = "SPORTS_HARDROCK_COUNT"


# more-books-1209: books counted only at the target's exact line (Hard Rock lists every rung; the nearest one is shown,
# but a moved rung is never counted). No effect while SPORTS_HARDROCK is off: no hardrockbet row exists.
EXACT_LINE_ONLY = ("hardrockbet",)


def display_books(env=None):
    """Books besides mc-1's own that the board's market chance counts. Bovada (as on main); Hard Rock Bet only with
    SPORTS_HARDROCK_COUNT=1 (more-books-1209, default off: its rows are then shown with their reason, never counted).
    The market chance feeds the board's signal, so counting a new book is its own switch, separate from collecting it."""
    on = ((os.environ if env is None else env).get(HARDROCK_COUNT_FLAG) or "").strip() == "1"
    return ("bovada", "hardrockbet") if on else ("bovada",)


def is_book(platform):
    return platform not in TARGET_BOARDS


def exchange_yes(bid, ask, over, under):
    """Return only executable YES prices. A bid buys Under at 1 - bid, an ask buys Over."""
    if not (under and type(bid) in (int, float) and 0 < bid < 1):
        bid = None
    if not (over and type(ask) in (int, float) and 0 < ask < 1):
        ask = None
    if bid is not None and ask is not None and bid > ask:
        return None, None
    return bid, ask


def exchange_prices(o, u):
    return exchange_yes(o.bid, o.ask, o.offered, u and u.offered) if o else (None, None)


def reading(q):
    """A book's own chance at its own line. -> dict(kind, c, over, under) - c = P(Over | no push) or None."""
    o, u = q.side("over"), q.side("under")
    out = {"kind": "none", "c": None, "over": None, "under": None}
    if q.platform in ("kalshi", "polymarket"):
        bid, ask = exchange_prices(o, u)
        if bid is not None and ask is not None:
            out.update(kind="mid", c=(bid + ask) / 2, over=[bid, ask])
        elif bid is not None or ask is not None:
            out.update(kind="one_sided", over=[bid, ask])
        return out
    op = o.price if (o and o.offered and o.price and o.price > 1) else None
    up = u.price if (u and u.offered and u.price and u.price > 1) else None
    out["over"], out["under"] = op, up
    if op and up:
        io, iu = 1 / op, 1 / up
        out.update(kind="devig", c=io / (io + iu))
    elif op or up:
        out["kind"] = "one_sided"
    return out


def _age(now, t):
    try:
        return max(0, int((parse_utc(now) - parse_utc(t)).total_seconds()))
    except Exception:                                   # noqa: BLE001 - unknown time = unknown age
        return None


CLAMP_S = 300


def _clamp(meta, now):
    """A re-confirmation stamped during this build (ingest runs beside it) counts as seen at `now`; anything later than
    CLAMP_S after `now` is left as is (and the frozen filter then excludes it)."""
    ls = meta.get("last_seen_at")
    if ls and ls > now:
        try:
            if (parse_utc(ls) - parse_utc(now)).total_seconds() <= CLAMP_S:
                return {**meta, "last_seen_at": now}
        except Exception:                               # noqa: BLE001
            pass
    return meta


def book_list(target, items, event, now, dnp, once=None):
    """Every book quote of the identical market (capabilities.compatible with the target), nearest line first per book.
    items: [(rid, OfferSnapshot, meta)] with meta last_seen_at / last_source_updated_at.
    -> [dict(p, l, kind, c, over, under, t, su, age, in, why, rid)] one entry per source (its quote nearest the
    target line; ties: the lower line), and per source the eligibility verdict of the frozen filters.
    once: a dict one row_view keeps for its row: which quotes count for the market, and each quote's own reading and verdict,
    do not depend on the target's LINE, so a row with several lines works them out once (board_keep, 2026-12-23)."""
    from .model import market
    if once is not None:
        same = (target.league, target.event_id, target.player_id, target.stat, target.scope, target.promotional,
                capabilities.variant_of(target) in capabilities.ORDINARY_VARIANTS)      # all capabilities.compatible() asks of it
        if same not in once:
            once[same] = list(_market_quotes(target, items, now, market))
        quotes = once[same]
    else:
        quotes = _market_quotes(target, items, now, market)
    best = {}
    for rid, q, meta in quotes:
        cand = (abs(q.line - target.line), q.line, rid, q, meta)
        cur = best.get(q.platform)
        if cur is None or cand[:2] < cur[:2]:
            best[q.platform] = cand
    out = []
    for plat, (_, line, rid, q, meta) in sorted(best.items()):
        got = once.get(id(q)) if once is not None else None
        if got is None:
            got = _verdict(plat, q, meta, event, now, dnp, market)
            if once is not None:
                once[id(q)] = got                        # the row's items keep every q alive: an id is one quote
        r, seen, p, why = got
        if p is not None and plat in EXACT_LINE_ONLY and line != target.line:
            p, why = None, "no price at this exact line"       # more-books-1209: a rung is never moved to the line
        out.append({"p": plat, "l": line, "v": capabilities.variant_of(q), "rid": rid, "kind": r["kind"], "c": r["c"], "over": r["over"],
                    "under": r["under"], "t": seen, "su": meta.get("last_source_updated_at") or q.source_updated_at,
                    "age": _age(now, seen), "in": p is not None, "pc": p, "why": None if p is not None else why})
    return out


def _market_quotes(target, items, now, market):
    """The priced book quotes of the target's market among `items`, with the times this board may use: (rid, offer, meta)."""
    strict = market.sighting_cap_on()
    for rid, q, meta in items:
        if strict:
            if any(t and t > now for t in (q.observed_at, q.known_at, q.source_updated_at, meta.get("known_at"))):
                continue
            # A concurrent response cannot refresh a quote in an earlier board.
            if (meta.get("last_seen_at") or "") > now:
                meta = {**meta, "last_seen_at": None, "last_source_updated_at": None}
            elif (meta.get("last_source_updated_at") or "") > now:
                meta = {**meta, "last_source_updated_at": None}
        else:
            meta = _clamp(meta, now)
        if not is_book(q.platform):
            continue
        ok, why = capabilities.compatible(target, q)
        if not ok:
            continue                                     # different scope / variant / promo: not the same market
        if reading(q)["kind"] == "none":
            continue                                     # owner rule: a book without odds is never shown (no price,
            #                                              no bid / ask: nothing to show or count) - its priced lines stay
        yield rid, q, meta


def _verdict(plat, q, meta, event, now, dnp, market):
    """(reading, seen, probability or None, reason) of one book quote at its own line."""
    r = reading(q)
    seen = max(x for x in (q.observed_at, meta.get("last_seen_at")) if x)
    ok_src, why_src = source_status(plat)
    p, why = (None, why_src)
    if ok_src:
        # DISPLAY freshness = OUR observation age (re-read and confirmed within 15 min); the source's own change
        # time is not used here, so a steady price re-read minutes ago is current. The registered mc-1 / mi-1
        # forecasts keep market.quote_prob's source-time age unchanged (REGISTER.md 10); ordering and late
        # detection keep using source time (LINE_CORRECTNESS.md).
        qd = dataclasses.replace(q, source_updated_at=None) if q.source_updated_at else q
        p, why = market.quote_prob(qd, event, now, meta.get("last_seen_at"),
                                   dnp if plat == "polymarket" else 0.0, None, display_books=display_books())
    return r, seen, p, why


def consensus_at(target, books, league, exclude=None):
    """mc-1 rule over the eligible books at target.line, excluding the target's pricing family.
    -> dict(po, pu, pp, n, used) or None."""
    from .board_view import family_of
    from .model import market
    omitted = {family_of(target.platform), family_of(exclude)}
    per = {b["p"]: (b["rid"], b["l"], b["pc"]) for b in books if b["in"] and family_of(b["p"]) not in omitted}
    if not per:
        return None
    res = market.consensus(target, per)
    if res is None:
        return None
    po, pu, pp, used = res
    return {"po": round(po, 4), "pu": round(pu, 4), "pp": round(pp, 4), "n": len(used), "used": used}


FALLBACK_FLAG = "SPORTS_MARKET_FALLBACK"


def fallback_on(env=None):
    """SPORTS_MARKET_FALLBACK (default off, owner on): write the display-only books fallback into the snapshot."""
    import os
    return ((os.environ if env is None else env).get(FALLBACK_FLAG) or "").strip().lower() in ("1", "true", "yes", "on")


def fallback_at(books, line):
    """Display-only Market-column fallback for a row whose consensus is None (every book failed the frozen 15-minute
    rule): the listed books' OWN readings (devig / mid) at exactly `line`, equal-weight mean of log-odds, with the
    oldest observation age. -> {po, pu, n, l, books, age, why} or None. It is a label for a stale cell - never a lean,
    edge, gap, confidence or sort input (board_view.market_at / table.js marketAt read `c` and `at` only)."""
    import math
    counted = display_books()
    use = [b for b in books if b.get("kind") in ("devig", "mid") and b.get("c") is not None and b.get("l") == line
           and 0.0 < float(b["c"]) < 1.0 and (b.get("p") not in EXACT_LINE_ONLY or b.get("p") in counted)]
    # more-books-1209: a collected-but-not-counted book (Hard Rock without SPORTS_HARDROCK_COUNT) stays out of this too
    if not use:
        return None
    logits = [math.log(float(b["c"]) / (1.0 - float(b["c"]))) for b in use]
    p = 1.0 / (1.0 + math.exp(-sum(logits) / len(logits)))
    ages = [b["age"] for b in use if isinstance(b.get("age"), (int, float))]
    return {"po": round(p, 4), "pu": round(1.0 - p, 4), "n": len(use), "l": line, "books": sorted(b["p"] for b in use),
            "age": max(ages) if ages else None, "why": "no book passed the 15-minute rule; books' own prices, display only"}


def row_view(targets, items, event, now, league, dnp, fallback=False):
    """One board row. targets: [(rid, OfferSnapshot)] ordinary quotes on the row (pick'em + books, the lines a member
    can act on); items: every offer of the row's market incl. Kalshi rungs. -> compact dict:
      l   headline line (first pick'em line, else the first book line)
      c   headline consensus {po, pu, pp, n, used} at l, or None
      bk  per-book list (book_list)
      at  {record_id: consensus excluding that quote's own family, at its line} for every target quote whose value
          differs from `c` (absent = same as the headline)
      fb  only with fallback=True (SPORTS_MARKET_FALLBACK) and c None: fallback_at(books, l) when it exists
      fb_at  overrides for same-line targets whose family contributes to fb. Null means no independent price."""
    from . import board_keep
    from .board_view import family_of
    if not targets:
        return None
    once = {} if board_keep.on() else None
    pick = [t for t in targets if t[1].platform in TARGET_BOARDS] or targets
    head = pick[0][1]
    books = book_list(head, items, event, now, dnp, once)
    at = {}
    cache = {}
    lists = {head.line: books}
    own_only = []
    for rid, t in targets:
        # the exclusion is decided on the book list actually used at t.line (bug sweep 2026-11-06 #8): the head's list
        # can hold a different (stale) quote of t's platform, which let t's own book into its own consensus
        if t.line not in lists:
            lists[t.line] = book_list(t, items, event, now, dnp, once)
        tb = lists[t.line]
        # A display-only target can still have a sibling source in this list
        # (Unibet AU and BetRivers), even when its own price is never counted.
        family = family_of(t.platform)
        key = (t.line, family if any(b["in"] and family_of(b["p"]) == family for b in tb) else None)
        if key not in cache:
            cache[key] = consensus_at(t, tb, league)
        at[rid] = cache[key]
        if (at[rid] is None and family and t.platform not in TARGET_BOARDS
                and any(b["in"] and b["p"] != t.platform and family_of(b["p"]) == family for b in tb)):
            # A sibling was the only comparator. Losing that comparator
            # must not bypass the non-positive-edge hold.
            own_only.append(rid)
    head_c = at[pick[0][0]]
    slim = [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in b.items() if k not in ("rid", "pc")}
            for b in books]
    # `at` keeps only quotes whose market chance differs from the headline (the UI falls back to `c`): size
    out = {"l": head.line, "hp": head.platform, "c": head_c, "bk": slim,
           "at": {rid: v for rid, v in at.items() if v != head_c}}
    if own_only:
        out["own_family_only"] = own_only
    if fallback and head_c is None:
        def older_prices(own):
            return fallback_at([b for b in slim if family_of(b["p"]) != own], head.line)

        fb = older_prices(family_of(head.platform))
        if fb:
            out["fb"] = fb
            # Filter each affected target before averaging. Keep explicit None
            # so a target without another book cannot inherit its own price.
            contributors = {family_of(p) for p in fb["books"]}
            by_family = {}
            for rid, t in targets:
                family = family_of(t.platform)
                if t.line == head.line and at[rid] is None and family in contributors:
                    if family not in by_family:
                        by_family[family] = older_prices(family)
                    out.setdefault("fb_at", {})[rid] = by_family[family]
    return out
