"""Read-only comparison of the two pick'em inventories with a board from the same build.

Pass decoded workspace_listings.build src or workspace_expansion._build doc, a
decoded board (before or after grading) and the build epoch. No I/O, cache
changes, player matching, or grading. Counts start at normalized offers. Neither
period_research.inputs nor expansion_pp_soccer.received is a market denominator.
"""
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import math


BOOKS = ("prizepicks", "underdog")
LISTED = ("nba", "nfl")
SIDES = ("over", "under")


def _obj(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _epoch(value):
    if _number(value):
        return value
    if isinstance(value, str):
        try:
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if date.tzinfo is not None:
                return date.timestamp()
        except (ValueError, OSError, OverflowError):
            pass


def _age(seen, now, fresh, keep):
    stamp = _epoch(seen)
    if stamp is None:
        return "unknown", None
    age = round(now - stamp, 6)
    state = ("future" if age < 0 else "fresh" if age < fresh else
             "retained" if age < keep else "expired")
    return state, age


def _inventory(sport, doc, book, now):
    """An absent source has no denominator. A successful, empty read has zero."""
    if sport in LISTED:
        import workspace_listings as wl

        books = doc.get("books")
        if isinstance(books, list):
            hits = [d for d in books if _obj(d).get("book") == book]
            if len(hits) == 1:
                d = hits[0]
                rows, at = d.get("rows"), d.get("at")
                if (d.get("league") == sport and d.get("v") == 1 and _number(at)
                        and isinstance(rows, list) and len(rows) <= wl.MAX_COUNT):
                    return rows, at, _age(at, now, wl.FRESH, wl.keep_s())[0]
    elif doc.get("sport") == sport and isinstance(doc.get("offers"), list):
        state = _obj(_obj(doc.get("sources")).get(book))
        rows = [r for r in doc["offers"] if _obj(r).get("platform") == book]
        at = state.get("checked_at")
        if state.get("ok") is True:
            return rows, at, _age(at, now, 300, 300)[0]
        if rows:
            return rows, at, "carried" if state.get("carried") else "unconfirmed"
    return None, None, "unavailable"


def _market(row, listed):
    if listed and isinstance(row, list) and len(row) >= 11:
        return row[8], row[10]
    return _obj(row).get("stat"), _obj(row).get("scope")


def _terms(sport, book, row, at, doc, now):
    """Yield either one reason, or aliases and the exact comparison fields.

    Primary s- records have an independent revision format. Their public line,
    sides, payouts, period, stat and fixture clock are checked directly.
    """
    if sport in LISTED:
        import workspace_listings as wl

        if not isinstance(row, list) or len(row) not in (15, 16):
            return "invalid"
        key, start, game, player = row[:4]
        stat = row[8]
        period, line, over, under = row[10:14]
        lock = row[15] if len(row) == 16 else start
        if (not all(isinstance(x, str) and 0 < len(x) <= 160 and "|" not in x
                    for x in (key, player, game, stat, period, row[4], row[5], row[6], row[9]))
                or not isinstance(row[7], str) or row[14] not in (0, 1)
                or any(v is not None and v is not False and not wl._offered(v) for v in (over, under))
                or period not in wl.core.PERIOD or not all(map(_number, (start, lock, line)))
                or lock > start or not (wl._offered(over) or wl._offered(under))):
            return "invalid"
        if lock <= now:
            return "locked"
        primary = wl._base_id(book, key)
        raw = wl._dump([sport, book, key, player, game, stat, period])
        extra = "i-" + hashlib.sha256(raw).hexdigest()[:24]
        rev = "d-" + wl.core._hash(key, line, over, under, start, lock)
        sides = [wl._side(x) for x in (over, under)]
        return {primary: None, extra: rev}, line, sides, start
    import workspace_expansion as we

    if row.get("sport") != sport or not we._price_ok(row):
        return "invalid"
    if row.get("variant") != "standard" and not (book == "underdog" and row.get("variant") == "balanced"):
        return "alternate" if row.get("variant") in ("demon", "goblin") else "unsupported_variant"
    start = _epoch(row.get("start"))
    if start is None:
        return "invalid"
    if start <= now:
        return "locked"
    facts = _obj(doc.get("research")).get(we._key(row)) or {}
    if not we._fixture_clock(row, facts, now):
        return "fixture_guard"
    sides = [dict(offered=row["sides"].get(k) is not None,
                  payout=_obj(row["sides"].get(k)).get("multiplier")) for k in SIDES]
    if any(s["payout"] is not None and (not _number(s["payout"]) or s["payout"] <= 0) for s in sides):
        return "invalid"
    key = "e-" + hashlib.sha256(row["offer_id"].encode()).hexdigest()[:24]
    # The canonical fixture clock can legitimately replace the provider clock.
    return {key: row["revision"]}, row["line"], sides, None


def _changes(expected, market, record):
    aliases, line, sides, start = expected
    offer, public = record["offer"], _obj(record.get("market"))
    if market != (public.get("stat"), public.get("period")):
        yield "market"
    if not _number(offer.get("line")) or offer["line"] != line:
        yield "line"
    if start is not None and _epoch(_obj(record.get("event")).get("start_utc")) != start:
        yield "start"
    rev = aliases[offer["offer_id"]]
    if rev is not None and rev != offer.get("revision"):
        yield "revision"
    for name, side in zip(SIDES, sides):
        got = _obj(offer.get(name))
        if got.get("offered") is not side["offered"]:
            yield name + "_offered"
        payout = got.get("payout")
        if payout != side["payout"] or (payout is not None and not _number(payout)):
            yield name + "_payout"


def _tally(group, field, value):
    group[field] += 1
    group[field + "_" + value] += 1


def _report(sport, book, doc, records, now):
    import workspace_listings as wl

    listed = sport in LISTED
    fresh, keep = (wl.FRESH, wl.keep_s()) if listed else (300, 300)
    rows, at, state = _inventory(sport, doc, book, now)
    groups, by_id = defaultdict(Counter), defaultdict(list)
    ages, offsets, source_ages = [], [], []
    members = []
    for rec in records or ():
        offer, market = _obj(_obj(rec).get("offer")), _obj(_obj(rec).get("market"))
        if offer.get("platform") != book:
            continue
        group = groups[_key(market.get("stat"), market.get("period"))]
        if book == "prizepicks" and rec.get("price_ladder_only") is True:
            group["ladder_only_member"] += 1
            continue
        members.append((rec, group))
        health, age = _age(offer.get("seen_at"), now, fresh, keep)
        _tally(group, "member", health)
        if age is not None:
            ages.append(age)
        rid = offer.get("offer_id")
        if isinstance(rid, str) and rid:
            by_id[rid].append(len(members) - 1)
        else:
            group["invalid_member_id"] += 1

    expected, native_ids = [], Counter()
    for row in rows or ():
        market = _key(*_market(row, listed))
        group = groups[market]
        group["source"] += 1
        try:
            check = _terms(sport, book, row, at, doc, now)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            check = "invalid"
        if isinstance(check, str):
            _tally(group, "excluded" if check in ("alternate", "locked", "fixture_guard") else "unverified", check)
            continue
        seen = at if listed else row.get("observed_at")
        health, age = _age(seen, now, fresh, keep)
        if age is not None:
            source_ages.append(age)
        if health not in ("fresh", "retained"):
            _tally(group, "unverified", health)
            continue
        native_ids[next(iter(check[0]))] += 1
        expected.append((group, market, check, age, health))

    used = set()
    for group, market, check, age, health in expected:
        aliases = check[0]
        hits = [i for rid in aliases for i in by_id.get(rid, ())]
        if native_ids[next(iter(aliases))] != 1 or len(hits) > 1:
            _tally(group, "unverified", "ambiguous")
            continue
        _tally(group, "eligible", health)
        if records is None:
            group["no_board"] += 1
        elif not hits:
            group["missing"] += 1
        else:
            used.add(hits[0])
            rec = members[hits[0]][0]
            changes = list(_changes(check, market, rec))
            group["matched"] += 1
            group["changed" if changes else "same_terms"] += 1
            for key in changes:
                group["changed_" + key] += 1
            member_health, member_age = _age(rec["offer"].get("seen_at"), now, fresh, keep)
            if member_age is not None:
                offsets.append(abs(age - member_age))
                if abs(age - member_age) >= 1:
                    group["later_source" if age < member_age else "later_member"] += 1
            if not changes and health == member_health == "fresh" and state == "fresh":
                group["fresh_match"] += 1
    for i, (_, group) in enumerate(members):
        if i not in used:
            comparable = state in ("fresh", "retained") and not group["unverified"]
            group["member_only" if comparable else "uncompared_member"] += 1
    totals = Counter()
    for group in groups.values():
        totals.update(group)
    return dict(state=state, source_rows=len(rows) if rows is not None else None,
                source_age_s=_age(at, now, fresh, keep)[1],
                member_rows=len(members) if records is not None else None,
                oldest_source_quote_s=max(source_ages, default=None), oldest_member_s=max(ages, default=None),
                max_skew_s=round(max(offsets), 6) if offsets else None,
                counts=dict(totals), markets=[dict(stat=s, period=p, counts=dict(group))
                     for (s, p), group in sorted(groups.items())])


def _key(stat, period):
    return tuple(x if isinstance(x, str) and x else "unknown" for x in (stat, period))


def reconcile(sport, source, board, now):
    """A sparse count report by book, market and scope. Unknown totals are None.

    missing and member_only are discrepancies to investigate. Time skew alone
    does not prove a withdrawal. A match is an ID match, not a fresh quote.
    Changed fields overlap. Excluded and unverified are disjoint from eligible.
    """
    if sport not in (*LISTED, "soccer", "tennis") or not _number(now):
        raise ValueError("expected a supported league and finite build epoch")
    doc = _obj(source)
    records = _obj(board).get("records")
    if _obj(board).get("sport") != sport or not isinstance(records, list):
        records = None
    omitted = doc.get("omitted_offers") if sport not in LISTED else None
    return dict(sport=sport, at=now, upstream_total=None,
                omitted_offers=omitted if type(omitted) is int and omitted >= 0 else None,
                books={book: _report(sport, book, doc, records, now) for book in BOOKS})
