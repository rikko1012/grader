"""Read-only market examples for EV and Arbitrage. No forecasts, stake math or slip inputs."""
from itertools import chain
import json
import math
import os
import threading

import workspace_books as wb


def draft_terms_on():
    return os.environ.get("SCOUT_DRAFT_TERMS", "").strip() == "1"


def pick_terms(row, now):
    """Two active Underdog options on this single observed offer. Display only.

    Never assemble a pair from other lines, quotes, legs or providers. A decimal
    price is a different field and cannot fill in a missing payout multiplier.
    The calling card also enforces the app, feed and inventory deadlines.
    """
    o = row.get("offer") or {}
    if o.get("platform") != "underdog" or not draft_terms_on():
        return None
    e, m = row.get("event") or {}, row.get("market") or {}
    seen = wb._ts(o.get("seen_at"))
    if (not o.get("revision") or not o.get("offer_id") or not e.get("id") or not (row.get("player") or {}).get("key")
            or not m.get("stat") or not m.get("period") or m.get("line_type") != "standard"
            or type(o.get("line")) not in (int, float) or not math.isfinite(o["line"])
            or e.get("status") != "scheduled" or e.get("started") or e.get("locked")
            or any(o.get(k) for k in ("closed", "suspended", "promotional", "locked"))
            or seen is None or not 0 <= now - seen < 1800
            or not now < min(wb._ts(e.get("start_utc")) or 0, wb._ts(e.get("lock_utc") or e.get("start_utc")) or 0)
            or (o.get("expires_at") is not None and not now < (wb._ts(o["expires_at"]) or 0))
            or (row.get("inventory_until") is not None and not now < (wb._ts(row.get("inventory_until")) or 0))):
        return None
    terms = []
    for side in ("over", "under"):
        v = o.get(side)
        if (not isinstance(v, dict) or v.get("offered") is not True or v.get("status") not in (None, "active")
                or v.get("line", o["line"]) != o["line"] or v.get("revision", o["revision"]) != o["revision"]
                or type(v.get("payout")) not in (float, int) or not 0 < v["payout"] < 1e6):
            return None
        terms.append(v["payout"])
    return terms if terms != [1, 1] else None


def varied(rows, limit, rank):
    """Keep the strongest row per stat, then fill the remaining places in rank order."""
    best, more = {}, []
    for row in sorted(rows, key=rank):
        key = row.get("stat") or row.get("stat_label")
        if key not in best:
            best[key] = row
        else:
            more.append(row)
    return sorted((list(best.values()) + more)[:limit], key=rank)


def examples(rows, supplemental):
    """One sport's bounded research tray. Never combine prices across records.

    The client shows one example per line. If a complete direct example covers
    the entire life of a duplicate card, its second slot can show a different
    exact comparison. Preserve fallback cards that outlast the direct example.
    """
    def display(r):
        return tuple(r.get(k) for k in ("sport", "app", "player", "team", "event", "start_utc",
                                        "stat_label", "period_label", "line"))

    def deadline(r):
        return min(wb._ts(r.get("offer_until")) or 0,
                   max((wb._ts(q.get("expires_at")) or 0 for q in r["comparisons"]), default=0))

    # A contract ask can fill a second comparison. It cannot move a one-book
    # example above a line with two sportsbook prices.
    def rank(r):
        return (-sum(q.get("kind") != "ask" for q in r["comparisons"]), r["start_utc"], r["player"] or "")

    main = varied(rows, 60, rank)
    direct = {display(r): deadline(r) for r in main if r.get("posted_only")}
    kept = [r for r in supplemental if display(r) not in direct or deadline(r) > direct[display(r)]]
    space = len(supplemental) - len(kept)
    if space:
        seen = {display(r) for r in main + kept}
        eligible = [r for r in rows if r.get("posted_only") and display(r) not in seen]
        kept.extend(varied(eligible, space, lambda r: (not any(q.get("kind") == "ask" for q in r["comparisons"]), rank(r))))
    return main, kept


def reference(leg, quotes, labels, at, limits, *, now=None):
    """A live app line with insufficient exact prices. Never publish a derived chance.
    'different line' is set only after the quote passed the existing age, two-sided,
    spread, liquidity and rule checks. Keep the actual number, never shift it.
    """
    row = {k: leg.get(k) for k in ("sport", "app", "player", "team", "stat_label", "period_label", "event",
                                    "line", "start_utc", "offer_until")}
    now = at if now is None else now
    if leg.get("_pick_terms") and leg.get("offer_until") and (wb._ts(leg["offer_until"]) or 0) > now:
        row["pick_terms"] = leg["_pick_terms"]
    posted_prices = [q for q in leg.get("_posted") or () if wb._ts(q["expires_at"]) > now]
    if posted_prices:
        return dict(row, reference_only=True, posted_only=True, comparisons=posted_prices)
    sources, books = [], set()
    eligible = list((quotes or {}).get("sources") or ())
    eligible.extend(d for d in (quotes or {}).get("dropped") or () if d["reason"] == "different line")
    for q in eligible:
        name, age, kind = q["book"], q.get("age_s"), q["kind"]
        if (name in books or name in ("unibet_au", "pointsbet_au") or len(books) >= 3
                or not isinstance(age, (int, float)) or not 0 <= age + max(0, now - at) < limits.get(kind, 0)):
            continue
        books.add(name)
        sources.append({"label": labels.get(name, name.title()), "line": q["line"], "seen_at": wb._iso(at - age),
                        "expires_at": wb._iso(at + limits[kind] - age)})
    if not sources and not leg.get("offer_until"):
        return None
    return dict(row, reference_only=True, comparisons=sources)


# Last two sport snapshots, shared across the entry-size scan. No additional
# upstream read and no retained board, player histories or user information.
_CACHE = {}
_LOCK = threading.Lock()


def _inventory(sport, cards, now, keep):
    from itertools import zip_longest
    grouped = {}
    limit = 240
    for (book, _), item in cards.items():
        try:
            row = json.loads(item[0])
            o, ev, m, player = (row[k] for k in ("offer", "event", "market", "player"))
            if (not row.get("inventory_only") or row["sport"] != sport or o["platform"] != book
                    or ev["status"] != "scheduled" or ev.get("locked") or ev.get("started")
                    or m["line_type"] != "standard" or any(o.get(k) for k in ("closed", "suspended", "promotional", "locked"))
                    or not all(o[side]["offered"] is True for side in ("over", "under"))
                    or type(o["line"]) not in (int, float) or not math.isfinite(o["line"])
                    or (row.get("scout", {}).get("hold") or {}).get("short") in ("Out", "Ruled out")):
                continue
            seen = wb._ts(o["seen_at"])
            until = min(wb._ts(ev["lock_utc"]), wb._ts(ev["start_utc"]), seen + keep, row["inventory_until"])
            if o.get("expires_at") is not None:
                until = min(until, wb._ts(o["expires_at"]) or 0)
            if not seen <= now < until:
                continue
            stat = m["stat_label"]
            group = grouped.setdefault(book, {}).setdefault((stat, m["period"]), [])
            if len(group) >= limit:
                continue
            group.append(dict(reference_only=True, inventory_only=True, sport=sport, app=book, player=player["name"],
                              team=player.get("team"), stat_label=stat, period_label=m["period_label"], event=ev["label"],
                              line=o["line"], start_utc=ev["start_utc"], offer_until=wb._iso(until), seen_at=o["seen_at"]))
            if terms := pick_terms(row, now):
                group[-1].update(pick_terms=terms, offer_until=wb._iso(min(until, seen + 1800)))
        except (AttributeError, KeyError, TypeError, ValueError, IndexError, OverflowError):
            continue
    result = {}
    # Reserve every stat and period first. App-specific fantasy scores have no
    # sportsbook equivalent, so keep their existing allowance of 48 per period.
    # Spend the remaining places evenly and keep smaller slates fully searchable.
    for book, groups in grouped.items():
        ordered = sorted(groups, key=lambda k: ("fantasy" not in k[0].lower(), k[1] != "full_game"))
        fantasy = {k for k in ordered if "fantasy" in k[0].lower()}
        dest = result[book] = []
        for batch in ([groups[k][:1] for k in ordered], [groups[k][1:48] for k in ordered if k in fantasy],
                      [groups[k][48 if k in fantasy else 1:] for k in ordered]):
            for sample in zip_longest(*batch):
                dest.extend([r for r in sample if r is not None][:limit - len(dest)])
                if len(dest) >= limit:
                    break
    return result


def inventory(sport, now, app):
    """Sample the same current listing already published on the main board."""
    if sport not in ("nba", "nfl"):
        return []
    import workspace_listings as listing
    view = listing.LIVE.get(sport)
    if not view or not listing.enabled() or not view.get("at", now + 1) <= now < view.get("stop", 0):
        return []
    cards = view.get("cards")
    if not cards:
        return []
    token = (id(cards), view.get("full_at"), listing.keep_s(), draft_terms_on())
    with _LOCK:
        hit = _CACHE.get(sport)
        if not hit or hit[0] != token:
            hit = _CACHE[sport] = token, _inventory(sport, cards, now, listing.keep_s())
    return [r for r in hit[1].get(app, ()) if wb._ts(r["offer_until"]) > now]


# Member-only comparisons. These are a separate display path. In particular an
# exchange ask is not a fill, nor is an app modifier a sportsbook price.
_CONTRACTS = ("kalshi", "polymarket")
_PAIR_UNITS = {
    **dict.fromkeys(_CONTRACTS, "ask"),
    "novig": "ask", "sleeper": "multiplier", "splash": "chance", "hotstreak": "multiplier",
    "fanduel": "decimal", "betrivers": "decimal", "hardrockbet": "decimal", "bovada": "decimal",
}
_PAIR_CACHE = {}
_PAIR_LOCK = threading.Lock()


def _pair_key(sport, r, now):
    import grade_every
    e, p, m, o = (r[k] for k in ("event", "player", "market", "offer"))
    k = (e["id"], p["id"], p["key"], m["stat"], m["period"], o["line"], wb._ts(e["start_utc"]))
    if (r["sport"] != sport or e.get("id_kind") != "canonical" or not all(k[:5]) or not k[-1]
            or type(k[-2]) not in (float, int) or not math.isfinite(k[-2]) or not o.get("revision") or not o.get("offer_id")
            or e.get("status") != "scheduled" or e.get("locked") or e.get("started")
            or o.get("closed") or o.get("suspended") or o.get("promotional") or o.get("locked")
            or not now < min(k[-1], wb._ts(e.get("lock_utc") or e["start_utc"]) or 0)
            or ("expires_at" in o and not now < (wb._ts(o["expires_at"]) or 0))
            or not all((o.get(s) or {}).get("offered") is True for s in ("over", "under"))
            or grade_every._fantasy(m["stat"], m.get("stat_label"))
            or grade_every.closed(r, now) or " + " in str(p.get("name") or "")):
        return None
    if sport in ("nfl", "cfb") and m["stat"] == "rush_rec_td" and not str(m.get("stat_label") or "").casefold().startswith("anytime td"):
        return None
    name = " ".join(str(p.get("name") or "").casefold().split())
    return k + (name, p.get("team")) if name else None


def _posted(o, now, ages):
    """Only a complete pair quoted by one provider with its own explicit deadline."""
    book, kind = o["platform"], o.get("price_kind")
    if not kind or _PAIR_UNITS.get(book) != kind:
        return None
    seen, end = wb._ts(o.get("seen_at")), wb._ts(o.get("expires_at"))
    if not seen or not end or not math.isfinite(end) or not seen <= now < min(end, seen + ages.get(book, 1200)):
        return None
    k = {"ask": "ask", "decimal": "price", "multiplier": "payout", "chance": "price"}[kind]
    a, b = (o[s].get(k) for s in ("over", "under"))
    if not all(type(v) in (float, int) and 0 < v < 1e6 for v in (a, b)):
        return None
    if ((kind == "decimal" and min(a, b) <= 1) or (kind in ("chance", "ask") and max(a, b) >= 1)
            or (kind == "ask" and a + b <= 1)):
        return None
    if book in _CONTRACTS and (any(round(v, 4) != v for v in (a, b)) or any(
            o[s].get(k) is not None for s in ("over", "under") for k in ("price", "payout"))):
        return None
    return dict(label=o["platform_label"], line=o["line"], kind=kind, over=a, under=b, seen_at=wb._iso(seen),
                expires_at=wb._iso(min(end, seen + ages.get(book, 1200))))


def _rules(sport, book, q):
    # Show the book's posted terms without suggesting the two wagers settle alike.
    from gradecore import book_rules
    if q and book in _CONTRACTS:
        rule = (book_rules.rule(book, sport) or {}).get("dnp")
        q["rule"] = {"loses_over": "Over loses if the player sits out",
                     "fair_price": "A sit-out settles at fair price"}.get(rule, "Settlement rules unverified")
    if q and q["kind"] == "decimal" and not book_rules.for_pickem(book, sport)[0]:
        q["rule"] = ("Active roster may count without a snap" if (sport, book) == ("nfl", "bovada")
                     else "Settlement rules unverified")
    return q


def _exchange_books(sport):
    """Sports' native exchanges use their own switches outside book_providers."""
    import workspace_sports
    if (sport not in ("nba", "nfl") or not workspace_sports._exchange_on()
            or os.getenv("SCOUT_SUPPLEMENTAL_EXCHANGES") == "0"):
        return ()
    return tuple(k for k in _CONTRACTS if os.getenv("SCOUT_BOOK_" + k.upper()) != "0")


def _contract(row):
    o = row["offer"]
    return (row["market"]["period"] == "full_game" and (row.get("state") or {}).get("kind") == "ok"
            and not o.get("halted") and o.get("active", True) is True and o.get("availability", "open") == "open"
            and o.get("source_period", "full_game") == "full_game" and o.get("price_kind", "ask") == "ask")


def direct_books(sport):
    """Only the US-facing direct providers already enabled for this league."""
    if os.getenv("SCOUT_RESEARCH_1220") == "0" or os.getenv("SCOUT_PRICE_COMPARISON") == "0":
        return ()
    import book_providers
    import workspace_live_prices as live
    providers = book_providers.providers()
    return tuple(b for b in live._DIRECT if b in _PAIR_UNITS and book_providers.enabled(b)
                 and sport in (providers.get(b) or {}).get("sports", ())) + _exchange_books(sport)


def _indexed(sport, row, x, now):
    key = _pair_key(sport, row, now)
    o = row["offer"]
    if (not key or not x or x.get("started") or key[:6] != tuple(x.get(k) for k in ("e", "pid", "pkey", "st", "scope", "l"))
            or x.get("rev") != o["revision"] or x.get("rid") != o["offer_id"] or x.get("p") != o["platform"]
            or wb._ts(x.get("start")) != key[6]):
        return None
    return key


def direct_index(sport, recs, snapshot, groups, now, books):
    """Standalone display index. Nothing from this function enters an EV quote or slip."""
    if not books:
        return {}
    import offer_sizing
    found, index, candidates = {}, snapshot.get("index") or {}, {}
    for row in recs:
        try:
            o = row["offer"]
            if o["platform"] not in books:
                continue
            m = row["market"]
            ident = o["platform"], row["event"]["id"], row["player"]["id"], m["stat"], m["period"], o["line"]
            # A conflicting or suspended second copy blocks the entire pair.
            candidates[ident] = row if ident not in candidates or candidates[ident] == row else None
        except (KeyError, TypeError):
            continue
    for row in candidates.values():
        if row is None:
            continue
        try:
            o = row["offer"]
            book = o["platform"]
            if (row.get("inventory_only") or row.get("comparison_only") or row.get("exchange_only")
                    or o.get("revision_kind") != "exact"
                    or (snapshot.get("feeds", {}).get(book) or {}).get("state", "ok") != "ok"
                    or (row.get("payout") or {}).get("basis") != "price" or o.get("price_side_known") is False):
                continue
            x = index.get((book, o["offer_id"]))
            key = _indexed(sport, row, x, now)
            if not key or x.get("variant") not in ("main", "alternate", "ladder_rung"):
                continue
            stamp, fresh = wb._ts(o["seen_at"]), groups.get((book, key[0]))
            if not stamp or (fresh and fresh[0] >= stamp):
                continue  # only the completed handoff below could restore this price after an update
            end = min(key[6], wb._ts(row["event"].get("lock_utc") or key[6]), wb._ts(o.get("expires_at") or key[6]))
            if book in _CONTRACTS:
                # Only the record's own two executable-side asks. No midpoint,
                # implied chance, price conversion or separate nearby rung.
                import supplemental_quotes as sq
                if (x["variant"] != "main" or row["market"]["line_type"] != "standard" or not _contract(row)
                        or any(row["payout"]["break_even"][s] != o[s]["ask"] for s in ("over", "under"))):
                    continue
                q = _posted(dict(o, price_kind="ask", expires_at=end), now, sq._AGE)
            else:
                if not all(offer_sizing.reference(row, s) for s in ("over", "under")):
                    continue
                q = _posted(dict(o, price_kind="decimal", expires_at=end), now, {})
            if not q:
                continue
            found.setdefault(key, {})[book] = _rules(sport, book, q)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            continue
    return found


def direct_prices(sport, row, x, index, quotes, now, books):
    """The same app offer plus the current complete revision of each exact sportsbook pair."""
    if not books or row.get("inventory_only") or row.get("view_only"):
        return ()
    try:
        key = _indexed(sport, row, x, now)
        if not key or not 0 <= now - wb._ts(row["offer"]["seen_at"]) < 1800:
            return ()
        block = dict(index.get(key) or {})
        for b in quotes:
            book = b.get("platform")
            if (book not in books or book in _CONTRACTS or not b.get("recent_read")
                    or b.get("kind") != "decimal" or b.get("line") != key[5]):
                continue
            import book_providers
            o = dict(platform=book, platform_label=book_providers.providers()[book]["label"], line=key[5],
                     seen_at=b["seen_at"], expires_at=key[6], price_kind="decimal",
                     over={"price": b.get("over")}, under={"price": b.get("under")})
            block[book] = _rules(sport, book, _posted(o, now, {}))
        return [block[b] for b in books if block.get(b)][:2]
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return ()


def _pair_sample(sport, recs, feeds, rows, now, ages, enabled, groups=None, *, listing_targets=()):
    """Join the board's verified raw IDs again. No name, nearby number or different period suffices."""
    targets, prices, ambiguous = {}, {}, set()
    for r, deadline in chain(((r, None) for r in recs), listing_targets):
        try:
            o = r["offer"]
            app = o["platform"]
            if (app not in ("prizepicks", "underdog") or deadline is None and (r.get("inventory_only") or r.get("view_only"))
                    or r["market"]["line_type"] != "standard" or (feeds.get(app) or {}).get("state", "ok") != "ok"):
                continue
            key = _pair_key(sport, r, now)
            if not key or not 0 <= now - (wb._ts(o.get("seen_at")) or 0) < 1800:
                continue
            key += (deadline is not None,)
            if app in targets.setdefault(key, {}):
                targets[key][app] = None
            else:
                targets[key][app] = r, deadline
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
            continue
    if not targets:
        return {}
    for r in rows:
        try:
            o = r["offer"]
            book = o["platform"]
            if (book not in enabled or r.get("comparison_only") is not True or r.get("slip_ok") is not False
                    or r.get("exchange_only") is not True or o.get("revision_kind") != "exact"
                    or o.get("source_period") != r["market"]["period"] or (book in _CONTRACTS and not _contract(r))):
                continue
            key = _pair_key(sport, r, now)
            listed = r.get("sleeper_listing_only") is True
            if not key or listed and (sport != "nfl" or book != "sleeper" or o.get("price_kind") != "multiplier"
                                      or not r.get("view_only") or not r.get("research_only")):
                continue
            key += (listed,)
            if key not in targets:
                continue
            fresh = (groups or {}).get((book, key[0]))
            if fresh and fresh[0] >= (wb._ts(o.get("seen_at")) or 0):
                continue  # a later handoff can withdraw prices still present in a card snapshot
            q = _rules(sport, book, _posted(o, now, ages))
            if not q:
                continue
            block = prices.setdefault(key, {})
            if book in block and q != block[book]:
                ambiguous.add((key, book))
            block[book] = q
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, OverflowError):
            continue
    out = {}
    for key, block in prices.items():
        quotes = [q for book, q in block.items() if (key, book) not in ambiguous]
        if not quotes:
            continue
        quotes.sort(key=lambda q: (q["kind"] != "decimal", q["kind"] == "ask", q["label"]))
        for app, target in targets[key].items():
            if not target:
                continue
            row, deadline = target
            o, e, p, m = (row[k] for k in ("offer", "event", "player", "market"))
            until = min(deadline if deadline is not None else key[6], wb._ts(e.get("lock_utc") or e["start_utc"]), wb._ts(o["seen_at"]) + 1800,
                        wb._ts(o.get("expires_at") or e["start_utc"]))
            if until <= now or not p.get("name") or not m.get("stat_label"):
                continue
            out.setdefault(app, []).append(dict(reference_only=True, posted_only=True, sport=sport, app=app,
                player=p["name"], team=p.get("team"), stat_label=m["stat_label"], period_label=m.get("period_label") or m["period"],
                event=e.get("label"), line=o["line"], start_utc=e["start_utc"], offer_until=wb._iso(until),
                comparisons=quotes[:2], _offer=o["offer_id"]))
            if terms := pick_terms(row, now):
                out[app][-1]["pick_terms"] = terms
    return out


def _changed_sources(sq, sport, c, now):
    """An in-flight republication invalidates only the sources it replaced.

    The board and all quote deadlines still apply. Never carry a withdrawn
    provider across generations or reuse examples after a switch change.
    """
    data, flags = sq.novig_quotes.snapshot(sport, now), sq._inputs(sport, now)
    if sq._fresh(c, c[0], data, flags, now):
        return frozenset()
    prev = c[2]
    if (not sq.keep_on() or len(prev) != 5 or len(flags) != 5
            or prev[0] != flags[0] or prev[3] != flags[3]):
        return None
    changed = set()
    if data is not c[1]:
        changed.add("novig")
    if prev[1] != flags[1]:
        before = {item[0]: item for item in prev[1] or ()}
        after = {item[0]: item for item in flags[1] or ()}
        changed.update(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    if prev[2] != flags[2]:
        # One immutable generation supplies the entire supplemental panel.
        changed.update((*sq.SPORTSBOOKS, *_CONTRACTS, "hardrockbet"))
    if prev[4] != flags[4]:
        changed.add("sleeper")
    return frozenset(changed)


def posted(sport, now, app, *, srv=None):
    """An optional local read, never a fetch. New publications and withdrawals invalidate the cached comparisons."""
    import sys
    sq, cb = sys.modules.get("supplemental_quotes"), sys.modules.get("card_books")
    if (not sq or not cb or not cb.on() or os.getenv("SCOUT_RESEARCH_1220") == "0"
            or os.getenv("SCOUT_PRICE_COMPARISON") == "0"):
        return []
    c, board = sq.CACHE.get(sport), cb._BOARD.get(sport)
    if not board or not c or len(c) < 8 or not c[7] or not c[3] <= now < min(c[4], c[6]):
        return []
    parsed = wb._PARSED.get(sport)
    if not parsed or parsed[1] is not board[0] or parsed[0] is not board[1].get("body"):
        return []
    changed = _changed_sources(sq, sport, c, now)
    if changed is None:
        return []
    import grade_every
    import workspace_listings as listing
    import workspace_live_prices as live
    groups = live.cached(srv, sport, now) if sport in ("nba", "nfl") else {}
    exchanges = _exchange_books(sport)
    token = (id(c[7]), c[3], id(board[0]), board[1].get("gen"), live.revision(groups), exchanges, changed, draft_terms_on())
    with _PAIR_LOCK:
        hit = _PAIR_CACHE.get(sport)
        if not hit or hit[0] != token:
            rows = grade_every._listed(c[7].decode("utf-8"), json.JSONDecoder().raw_decode)
            enabled = {b for b in _PAIR_UNITS if b not in _CONTRACTS and b != "novig" and sq.book_providers.enabled(b)}
            if c[1]:
                enabled.add("novig")
            enabled.update(exchanges)
            enabled.difference_update(changed)
            feeds, targets = board[1].get("feeds") or {}, ()
            if sport == "nfl" and "sleeper" in enabled and b'"sleeper_listing_only":true' in c[7]:
                import sleeper_listing_quotes as slq
                targets = slq.listings(slq.current(now, board[1]), feeds, now)
            sample = _pair_sample(sport, board[0], feeds, rows, now, sq._AGE, enabled, groups, listing_targets=targets)
            if _changed_sources(sq, sport, c, now) != changed:
                return []  # a second publication won the race while we were matching
            slim = {name: varied(data, 72, lambda x: (-len(x["comparisons"]), x["start_utc"], x["player"]))
                    for name, data in sample.items()}
            hit = _PAIR_CACHE[sport] = (token, slim)
    if sq.CACHE.get(sport) is not c or wb._PARSED.get(sport) is not parsed or cb._BOARD.get(sport) is not board:
        return []
    view = listing.LIVE.get(sport) if sport in ("nba", "nfl") and listing.enabled() else None
    out = []
    for r in hit[1].get(app, ()):
        if view and any((app, r["_offer"]) in (view.get(f) or ()) for f in ("omit", "payouts")):
            continue
        live = [q for q in r["comparisons"] if wb._ts(q["expires_at"]) > now]
        until = min(wb._ts(r["offer_until"]), c[6], c[3] + 90)
        if not live or until <= now:
            continue
        chosen = dict(r, comparisons=live, offer_until=wb._iso(until))
        del chosen["_offer"]
        out.append(chosen)
    return varied(out, 36, lambda x: (-len(x["comparisons"]), x["start_utc"], x["player"]))
