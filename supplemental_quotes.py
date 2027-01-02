"""Price-only quotes for the v3 board and player comparison.

All reads are in memory. This module never writes to any index, cache of
canonical props, grading, alerts, slip pool, or settlement path. Ordinary
records always survive collector errors, partial matches, or price expiry.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections import Counter
from datetime import datetime, timezone

import book_providers
import novig_quotes
import prop_lines_all
from price_contracts.player_prices import SPORTSBOOKS
from quote_identity import Fixtures, Index, SPORTS, _timestamp, numeric, record_iter, slim_records

_LABELS = {"novig": "Novig", "kalshi": "Kalshi", "polymarket": "Polymarket"}
_PRICE = {"novig": "ask", "kalshi": "ask", "polymarket": "ask",
          "dabble": "raw", "sleeper": "multiplier", "splash": "chance", "hotstreak": "multiplier", "epick": "decimal",
          "betrivers": "decimal", "unibet_au": "decimal", "fanduel": "decimal", "bovada": "decimal",
          "hardrockbet": "decimal", "draftkings": "decimal"}
_AGE = {"novig": novig_quotes.TTL, "kalshi": 900, "polymarket": 900, "dabble": 900,
        "sleeper": 900, "splash": 900, "hotstreak": 1200, "epick": 1200}
_LOCKS = {s: threading.Lock() for s in SPORTS}
_CUT = {s: threading.Lock() for s in SPORTS}     # one reader brings the last rows onto the board of now, the others take his copy
CACHE = {}
_GUARD = threading.Lock()
_SWAP = threading.Lock()            # CACHE writes: graded() below never puts an older entry back over a newer one
_BUILDING = {}                      # sport -> Event of the one running attach build
WAIT_S = 2.0                        # a reader with no usable copy waits at most this long for the running build
BACK_S = 20.0                       # ... and a background pass, whose answer everybody gets next, this long
FACTS = Counter()                   # (sport, "made" or "read again"): how often a board's own side of the matching was worked out (admin page)
BARE = Counter()                    # why a board of a sport with prices went out without one of its price rows -> how often (admin page)
NEGATIVE_S = 10.0                   # a fail-closed outcome (board returned as it is) is kept this long
CHANGED_S = 2.0                     # ... except inputs that changed during the build: rebuilt after this long
_STATUS = {}
MAX_ROWS = 4096
MAX_BYTES = 6_000_000
# all-props-1222. NBA / NFL snapshots are rebuilt every few minutes and sometimes pass 15 minutes: every exchange and extra-book price
# then left the board at once, though each price has its own shorter life. The board's own limit is 30 minutes (workspace_sports).
BOARD_AGE = 1800
CARD_ROWS = 7000                    # rows of one sport kept for its cards (c[7]); the board body gets far fewer (_body_rows)
BODY_SHARE = 0.03                   # what the rows this release adds may grow a board body by
MARGIN_S = 15.0                     # a price that ends sooner than this is left out of a build (60 s for prices kept over 10 minutes)
LATE_S = 8.0                        # a finished build with less life left than this is cut again: only the prices that ended leave


def keep_on():
    """SCOUT_PRICE_ROWS_KEEP=0: a build that finished after a source published again is thrown away and the board goes out without any
    price-only row, as before 23 December."""
    return os.environ.get("SCOUT_PRICE_ROWS_KEEP", "1").strip().lower() not in ("0", "false", "off", "no")


def _margin(q):
    return 60.0 if q["expires"] - q["seen"] > 600 else MARGIN_S


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def _hash(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _label(book):
    return _LABELS.get(book) or book_providers.providers()[book]["label"]


def _valid(q, sport, now):
    signed = (isinstance(q, dict) and sport == "nhl" and q.get("book") == "hotstreak"
              and q.get("stat") == "plus_minus" and q.get("period") == "full_game")
    if (not isinstance(q, dict) or q.get("sport") != sport
            or type(q.get("source_id")) is not str or not 0 < len(q["source_id"].strip()) <= 240
            or type(q.get("book")) is not str or q["book"] not in _PRICE
            or _PRICE[q["book"]] != q.get("kind") or q.get("closed") or q.get("suspended")
            or q.get("protected") or q.get("promo") or q.get("live") or q.get("locked")
            or not all(numeric(q.get(k)) for k in ("seen", "start", "expires", "line"))
            or not q["seen"] <= now < min(q["start"], q["expires"])
            or not 0 <= now-q["seen"] < _AGE.get(q["book"], 1800)
            or not (-100 if signed else 0) <= q["line"] <= 1_000_000 or not q.get("period") or not q.get("stat")):
        return False
    prices = [q[side] for side in ("over", "under") if q.get(side) is not None]
    if not prices or not all(numeric(p) and 0 < p <= 1_000_000 for p in prices):
        return False
    if q["kind"] == "ask":
        if any(p >= 1 for p in prices) or (len(prices) == 2 and sum(prices) < 1 - 1e-9):
            return False
        if len(prices) == 1:
            return q["book"] != "novig" or (sport in novig_quotes.ONE_SIDED and prop_lines_all.on())
        return q["book"] != "novig" or sum(prices) > 1 + 1e-9
    if q["kind"] == "chance":
        return max(prices) < 1
    if q["kind"] == "decimal":
        return min(prices) > 1
    return True


def _line_key(r, strike):
    # Keep the adapter's own spelling (dots / pipes, integer / decimal lines)
    # when possible. No lookup in the ordinary card index uses this key.
    sep = "|" if "|" in r["key"] else "."
    m = r["market"]
    eid, player = r["event"]["id"], r["player"]["key"]
    prefix = [eid, player, m["stat"], m["period"]]
    if sep == ".":
        prefix.insert(0, r["sport"])
    return sep.join([*prefix, str(strike)])


def _record(sport, r, q, end):
    e, p, m = r["event"], r["player"], r["market"]
    line, book, kind = float(q["line"]), q["book"], q["kind"]
    oid = _hash(book, sport, e["id"], p["id"], m["stat"], q["period"], line, q["source_id"])[:24]
    rev = _hash(oid, kind, q.get("over"), q.get("under"))[:16]

    def side(price):
        x = {"offered": price is not None, "price": None, "payout": None}
        if price is not None:
            x[{"ask": "ask", "decimal": "price", "raw": "price", "chance": "price", "multiplier": "payout"}[kind]] = price
        return x

    def select(obj, fields):
        return {k: obj[k] for k in fields.split() if k in obj}

    return {
        **({"price_only": True} if q.get("price_only") else {}),
        "sport": sport, "exchange_only": True, "comparison_only": True, "slip_ok": False,
        "key": _line_key(r, line),
        "event": select(e, "id id_kind label teams competition competition_label start_utc lock_utc status"),
        "player": select(p, "id key name team opponent role team_abbr group"),
        "market": dict(select(m, "stat stat_label period period_label"), line_type="alternate"),
        "offer": {"platform": book, "platform_label": _label(book), "offer_id": "s-" + oid,
                  "revision": "d-" + rev, "revision_kind": "exact", "line": line, "seen_at": _iso(q["seen"]),
                  "expires_at": _iso(end), "price_kind": kind, "source_period": q["period"],
                  "over": side(q.get("over")), "under": side(q.get("under"))},
        "state": {"kind": "ok", "reason": None},
        "scout": {"side": None, "grade": None, "units": None, "p_side": None, "model_version": None,
                  "hold": {"label": "View only", "short": "View only", "reason": "Price for comparison only."}},
        "history": {"l5": None, "l10": None, "l20": None, "avg": None, "recent": None},
        "market_chance": None,
    }


def build(sport, records, quotes, now, people=None, *, sleeper_listings=None, found=None):
    games = records if isinstance(records, Fixtures) else Fixtures(sport, records, now)
    return _matched(sport, games, quotes, now, people, sleeper_listings, found)


def _price_only(q):
    return isinstance(q, dict) and q.get("price_only") is True


def _added(sport, games, streamed, quotes, taken, now, people, least):
    """The rows of the price only quotes (Kalshi's live stream), matched by themselves so that nothing about the others depends on them:
    never at a book's line another quote was read for, and only prices good until `least`, so that they never end the others' answer sooner."""
    try:
        names = {(q.get("book"), q.get("source_id")) for q in quotes if isinstance(q, dict) and isinstance(q.get("source_id"), str)}
        rows, _ = build(sport, games, [q for q in streamed if (q.get("book"), q.get("source_id")) not in names], now, people)
        return [r for r in rows if (r["offer"]["platform"], r["key"]) not in taken and _row_end(r) >= least]
    except Exception:                       # they cost only themselves
        return []


def _fill(sport, more, rows, shown, tail, most, room):
    """(the price only rows for the cards, those of them for the board) within what `rows` left of the same limits."""
    try:
        more = prop_lines_all.nearest(more, most - len(rows), lambda r: 1)
        more = prop_lines_all.nearest(more, room - len(tail) - 32, lambda r: len(json.dumps(r, separators=(",", ":"))) + 1)
        board = [r for r in more if not r.get("book_only") and not (sport not in ("nba", "nfl") and r["offer"]["platform"] in SPORTSBOOKS)]
        return more, prop_lines_all.nearest(board, MAX_ROWS - len(shown), lambda r: 1)
    except Exception:
        return [], []


def _one(a, b):
    """One sportsbook's same line read in two of its markets (its two-sided line and its "2+ goals" ladder): the two-sided one, else the
    newer read, else the lower price. Prices more than five points apart are not one contract: None, as every other repeat."""
    if a is None or a["offer"]["platform"] not in SPORTSBOOKS:
        return None
    x, y = a["offer"], b["offer"]
    for side in ("over", "under"):
        p, q = x[side]["price"], y[side]["price"]
        if p and q and abs(1 / p - 1 / q) > .05:
            return None
    return max(a, b, key=lambda r: (r["offer"]["over"]["offered"] and r["offer"]["under"]["offered"], r["offer"]["seen_at"],
                                    -sum(r["offer"][s]["price"] or 0 for s in ("over", "under"))))


def _matched(sport, games, quotes, now, people=None, sleeper_listings=None, taken=None):
    ids = Counter((q["book"], q["source_id"]) for q in quotes if isinstance(q, dict)
                  and isinstance(q.get("book"), str) and isinstance(q.get("source_id"), str))
    found, deadlines = {}, {}
    for q in quotes:
        try:
            if not _valid(q, sport, now) or ids[q["book"], q["source_id"]] != 1:
                continue
            # NBA / NFL: only the books' extra markets come this way; the exchanges keep their rule there
            if people is not None and q["kind"] in ("decimal", "ask") and (sport not in ("nba", "nfl") or q["book"] in SPORTSBOOKS):
                # every board entry of this player, also for a stat no app lists (prop_lines_all)
                for r, lock, listed in people.resolve(q):
                    end = min(lock, q["expires"], q["seen"] + _AGE.get(q["book"], 1800))
                    # a price about to end is left out, so one row's end never cuts the whole attach short of its 45 s
                    if now + _margin(q) < end:
                        row = _record(sport, r, q, end)
                        if not listed:
                            row["book_only"] = True
                        k = q["book"], row["key"]
                        found[k] = row if k not in found else _one(found[k], row)
                        deadlines[k] = min(end, deadlines.get(k, end))
                continue
            hit = games.find(q)
            listed = False
            if hit is None and sport == "nfl" and q["book"] == "sleeper" and sleeper_listings:
                anchor = sleeper_listings.get(q["source_id"])
                if anchor and anchor[0] is q and q["line"] == anchor[1]["offer"]["line"]:
                    hit, listed = anchor[1:], True
            # In these round-robin league fixtures full time is regulation.
            # Do not use this equivalence in knockout / extra-time markets.
            if hit is None and sport == "soccer" and q["period"] == "regulation":
                hit = games.find(dict(q, period="full_game"))
                if hit and hit[0]["event"]["competition"] not in ("eng.1", "esp.1", "ita.1", "ger.1", "fra.1"):
                    hit = None
            if hit is None:
                continue
            r, lock = hit
            end = min(lock, q["expires"], q["seen"] + _AGE.get(q["book"], 1800))
            # feeds-1223: the same margin for every row. One price with seconds left ended the whole attach with it.
            if now + (_margin(q) if keep_on() else 0) >= end:
                continue
            row = _record(sport, r, q, end)
            if listed:
                row.update(sleeper_listing_only=True, research_only=True, view_only=True, pick_ok=False)
                row["scout"]["units"] = 0.
            k = q["book"], row["key"]
            found[k] = row if k not in found else None
            deadlines[k] = end
        except (ValueError, TypeError, KeyError, AttributeError, OSError, OverflowError):
            continue
    if taken is not None:
        taken.update(found)                 # every line a quote was read for, also where two of them contradict each other
    rows = [r for r in found.values() if r is not None]
    return rows, min(deadlines.values(), default=float("inf"))   # no row: no row deadline (inputs still invalidate)


def _other(sport, now):
    # Independent failure boundaries: a broken source cannot evict another.
    try:
        import pickem_extra
        yield from pickem_extra.offers(sport, now)
    except Exception:
        pass
    try:
        import supplemental_books
        yield from supplemental_books.offers(sport, now)
    except Exception:
        pass


def health(now):
    """Last attachment attempt for each sport. No event, player or member fields."""
    with _GUARD:
        snap = _STATUS.copy()
    return {s: dict(v, expired=now >= v["until"]) for s, v in snap.items()}


def _observed(sport, now, until, quotes=(), rows=(), error=None):
    def by_source(items):
        return dict(Counter(b for b in items if isinstance(b, str) and b in _PRICE))
    entry = {
        "at": now, "until": until, "error": error,
        "received": by_source(q.get("book") for q in quotes if isinstance(q, dict)),
        "matched": by_source(r["offer"]["platform"] for r in rows),
    }
    with _GUARD:
        _STATUS[sport] = entry


def _sleeper_input(sport, now):
    import sleeper_extra
    source = sleeper_extra.publication(sport, now)
    if source and sport == "nfl":
        import sleeper_listing_quotes
        view = sleeper_listing_quotes.current(now)
        if view:
            return (*source, ("listing", view["gen"], id(view["cards"]), view.get("full_at")))
    return source


def _has_listing(source):
    return bool(isinstance(source, tuple) and source and isinstance(source[-1], tuple)
                and len(source[-1]) == 4 and source[-1][0] == "listing")


def _for_board(flags, snap):
    # A new fixture generation can arrive before its listing view. Do not carry
    # that old view's extra rows while a different board is being built.
    if flags and _has_listing(flags[-1]) and flags[-1][-1][1] != snap.get("gen"):
        return (*flags[:-1], flags[-1][:-1])
    return flags


def _inputs(sport, now):
    # A replacement snapshot or withdrawal invalidates the body immediately,
    # including when the underlying board and the price have different clocks.
    try:
        import pickem_extra
        pickem = pickem_extra.publication(sport, now)
    except Exception:
        pickem = None
    try:
        import supplemental_books
        secondary = supplemental_books.publication(sport, now)
    except Exception:
        secondary = None
    try:
        sleeper = _sleeper_input(sport, now)
    except Exception:
        sleeper = ()
    return _switches(), pickem, secondary, os.getenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper()), sleeper


def _switches():
    return (tuple(k for k in _PRICE if k not in _LABELS and book_providers.enabled(k)),
            tuple(os.getenv(k) for k in ("SCOUT_PICKEM_EXTRA", "SCOUT_SUPPLEMENTAL_BOOKS",
                                        "SCOUT_SUPPLEMENTAL_EXCHANGES", "SCOUT_BOOK_KALSHI",
                                        "SCOUT_BOOK_POLYMARKET", "SCOUT_BOOK_NOVIG", "SCOUT_ALL_PROPS")))


def _keep(sport, body, data, flags, now, until, result, hard=None, tail=None, shown=None):
    # (board body, Novig snapshot, switches/publications, built at, refresh at, attached body, stale-serving deadline, rows bytes,
    #  the bytes added to the board body)
    with _SWAP:
        CACHE[sport] = (body, data, flags, now, until, result, until if hard is None else hard, tail, tail if shown is None else shown)


def graded(sport, attached, final):
    """mem-1223: the answer `attached` got its grades (grade_every): from now on attach() gives the finished one, and the ungraded copy
    of 20 to 30 MB is let go. -> True when this cache now holds the finished one."""
    with _SWAP:
        c = CACHE.get(sport)
        if not c or c[5] is c[0] or c[5] is not attached and c[5] is not final:
            return False
        CACHE[sport] = c[:5] + (final,) + c[6:]
    return True


def _fresh(current, body, data, flags, now, ahead=0.0):
    return (current and current[0] is body and current[1] is data and current[2] == flags
            and current[3] <= now and now + ahead < current[4])


def _row_end(r):
    return datetime.fromisoformat(r["offer"]["expires_at"].replace("Z", "+00:00")).timestamp()


def _limit(sport, snap):
    """(when this board was made, how long it may carry price-only rows)."""
    stamp = snap.get("at")
    if sport in ("nba", "nfl") and snap.get("as_of"):
        from scripts.novig_coverage import timestamp
        stamp = timestamp(snap["as_of"]).timestamp()
    return stamp, BOARD_AGE if prop_lines_all.on() else 900


def _gone(old, new, had, has):
    """The books whose rows leave at once because their source withdrew, refused or ended since; None = a switch moved: every row.
    Dec 23, 2026: one late Novig read took the Kalshi, Polymarket and extra-book rows off the NFL board with its own."""
    if old != new and (len(old) != 5 or len(new) != 5 or old[0] != new[0] or old[3] != new[3]):
        return None
    out = {"novig"} if had is not None and has is None else set()
    if old != new:
        out |= {x[0] for x in old[1] or ()} - {x[0] for x in new[1] or ()}
        if old[2] and not new[2]:
            out |= {*SPORTSBOOKS, "kalshi", "polymarket"}
        if old[4] and (not new[4] or _has_listing(old[4]) and old[4] != new[4]):
            out.add("sleeper")
    return out


def _refreshed(old, new, had, has):
    """The inputs changed only because sources published again: no switch moved, no source is gone. Every kept row still ends at its
    own time, so rows read a moment ago stay until the next build brings the newer ones."""
    return _gone(old, new, had, has) == set()


def _last(current, body, data, flags, now):
    """The last attached body for these board bytes while every row in it is still valid, else None."""
    if not current or current[0] is not body or not current[3] <= now < current[6]:
        return None
    if current[2] == flags or keep_on() and _refreshed(current[2], flags, current[1], data):
        return current[5]
    return None


def _left(current, data, flags, now):
    """(bytes, first end) of the rows that went out last, cut to what counts now: each row at its own end, none of a source that is
    gone. None = none is left, or a switch moved. The rows are read again only when one of them has to leave."""
    if not keep_on() or not current or current[5] is current[0] or not current[3] <= now:
        return None
    gone = _gone(current[2], flags, current[1], data)
    if gone is None:
        return None
    shown = current[8]
    if not gone and now < current[6]:
        return shown, current[6], True
    doc = json.loads(b"{" + shown[1:] + b"}")
    rows = [r for field in ("novig_rows", "comparison_rows") for r in doc.get(field) or ()
            if r["offer"]["platform"] not in gone and _row_end(r) > now + LATE_S]
    return (_tail(rows), min(map(_row_end, rows)), False) if rows else None


def _carry(sport, snap, body, data, flags, now, current):
    """A new board, or a board whose first row has ended: the last rows that still count go onto it at once (one copy for everybody), so
    nobody gets a board without prices while the new rows are matched. They name the board's own games and players."""
    if not current or _last(current, body, data, flags, now) is not None or body[:1] != b"{" or body[-1:] != b"}":
        return current
    stamp, age = _limit(sport, snap)
    left = _left(current, data, flags, now) if numeric(stamp) and 0 <= now - stamp < age else None
    if left is None:
        return current
    shown, end, whole = left
    held = CACHE.get(sport)             # the same entry, also when grade_every put the finished answer into it meanwhile
    if held and held[0] is current[0] and held[3] == current[3] and held[8] is current[8]:
        # refresh time = now: served only while the build runs. The cards keep their last full list.
        _keep(sport, body, *((current[1], current[2]) if whole else (data, flags)), current[3], now, body[:-1] + shown + b"}",
              min(end, stamp + age), current[7] if whole else None, shown)
    return CACHE.get(sport)


def attach(sport, snap, body, clock=time.time, ahead=0.0):
    """The board body with price-only comparison rows appended. prices-fix-1221: one build per sport at a time (single
    flight). While it runs, other readers get the last attached body for the same board bytes and switches (never past its
    earliest row expiry or board age limit), else wait at most WAIT_S for it, else get the board as it is. Every fail-closed
    outcome (budgets, unavailable board, an error) is kept NEGATIVE_S s (inputs changed mid-build: CHANGED_S), so it is not
    rebuilt per request; an unchanged result keeps its bytes object (send_shared's ETag / compressed copy stay valid).
    ahead: a background pass (workspace_ready) makes rows that end within this many seconds again now. It used to get the old rows back
    as fresh until the second they ended, so the next answer could never be ready in time and a reader waited for the build."""
    if (not snap or sport not in _LOCKS or not isinstance(body, bytes)
            or os.getenv("SCOUT_RESEARCH_1220") == "0" or os.getenv("SCOUT_PRICE_COMPARISON") == "0"):
        return body
    data = flags = now = None
    try:
        now = clock()
        data = novig_quotes.snapshot(sport, now)
        flags = _for_board(_inputs(sport, now), snap)
        current = CACHE.get(sport)
        if _fresh(current, body, data, flags, now, ahead):
            return current[5]
        stale = _last(current, body, data, flags, now)
        with _GUARD:
            ev = _BUILDING.get(sport)
            leader = ev is None
            if leader:
                ev = _BUILDING[sport] = threading.Event()
        if not leader:
            if stale is not None and not ahead:
                return stale
            import background_turn
            with background_turn.wait_turn():
                ev.wait(BACK_S if ahead else WAIT_S)
            current, now = CACHE.get(sport), clock()
            if _fresh(current, body, data, flags, now):
                return current[5]
            if keep_on():
                with _CUT[sport]:
                    last = _last(_carry(sport, snap, body, data, flags, now, CACHE.get(sport)), body, data, flags, now)
                if last is not None:
                    return last
            BARE["waited for a running build"] += 1
            return body
        try:
            with _CUT[sport]:
                current = _carry(sport, snap, body, data, flags, now, CACHE.get(sport))
            return _attach(sport, snap, body, clock, now, data, flags, current)
        finally:
            with _GUARD:
                if _BUILDING.get(sport) is ev:
                    _BUILDING.pop(sport, None)
            ev.set()
    except Exception:
        # A comparison outage must not take the board down.
        now = time.time() if now is None else now
        _observed(sport, now, now, error="attachment_failed")
        try:
            current = CACHE.get(sport)
            last = _last(current, body, data, flags, now) if keep_on() and flags is not None else None
            if last is not None and last is not body:            # the rows of a moment ago stay, each until its own end
                _keep(sport, body, data, flags, current[3], min(now + NEGATIVE_S, current[6]), last, current[6], current[7], current[8])
                return last
            BARE["a build failed"] += 1
            _keep(sport, body, data, flags, now, now + NEGATIVE_S, body)
        except Exception:
            pass
        return body


def _tail(rows):
    chunks = []
    for field, is_novig in ((b"novig_rows", True), (b"comparison_rows", False)):
        part = [r for r in rows if (r["offer"]["platform"] == "novig") == is_novig]
        if part:
            chunks.extend((b',"'+field+b'":', json.dumps(part, separators=(",", ":"), allow_nan=False).encode()))
    return b"".join(chunks)


def _body_rows(sport, rows, size):
    """What the board body itself carries. The card reads every row (c[7], card_books); the board keeps the rows it always had, plus the
    new exchange lines within BODY_SHARE of its size. A sportsbook's rows are on the card and on its own tab, not in every board load;
    NBA / NFL keep theirs here, because FanDuel's tab of those two leagues adds them from the board (book_tabs serves the others)."""
    old, new, own_tab = [], [], sport not in ("nba", "nfl")
    for r in rows:
        o = r["offer"]
        if r.get("book_only") or own_tab and o["platform"] in SPORTSBOOKS:
            continue
        two = o["over"]["offered"] and o["under"]["offered"]
        (new if o["platform"] == "novig" and (not two or r["market"]["stat"] == "first_goal_scorer") else old).append(r)
    if len(old) > MAX_ROWS:
        old = prop_lines_all.nearest(old, MAX_ROWS, lambda r: 1)
    room = min(int(size * BODY_SHARE), MAX_BYTES // 4)
    return old + (prop_lines_all.nearest(new, room, lambda r: len(json.dumps(r, separators=(",", ":"))) + 1) if new else [])


def _facts(sport, snap, body, now, watched):
    """(fixtures, people, meetings) of the whole board, or None: no place to keep them. watched: the meetings are wanted. They hang on the board's rows and on `now` alone, and on
    `now` only through "this line is not locked yet" (quote_identity._anchor). So they stand until the first lock that is still ahead,
    and a clock that went back starts anew. Every price, its age and its own end are checked at each attach, as before."""
    index = snap.get("index")
    if not isinstance(index, Index) or not index:
        return None
    named = sport in prop_lines_all.SPORTS and prop_lines_all.on()
    kept = getattr(index, "facts", None)
    if kept and kept[0] == (named, watched) and kept[1] <= now < kept[2]:
        FACTS[sport, "read again"] += 1
        return kept[3]
    records, meetings = slim_records(sport, snap, body), None
    if watched:
        try:
            import sleeper_links
            records, meetings = sleeper_links.watch(sport, records)       # every meeting, locked/started included
        except Exception:                                   # noqa: BLE001 - the caller goes on without them, as before
            return None
    records, until = list(records), float("inf")
    for lock in {t for r, _ in records if isinstance(r.get("event"), dict) and isinstance(t := r["event"].get("lock_utc"), str)}:
        try:
            end = _timestamp(lock)
        except (ValueError, OverflowError):                 # unreadable: that row is never matched, at any time
            continue
        if end > now:
            until = min(until, end)
    games = Fixtures(sport, records, now)
    out = games, prop_lines_all.People(sport, games, records, now) if named and records else None, meetings
    index.facts = (named, watched), now, until, out
    FACTS[sport, "made"] += 1
    return out


def state():
    """For the admin page: why boards went out without their price rows, and how often a board's own side of the matching was made."""
    return {"without_price_rows": dict(BARE), "board_facts": {f"{s} {what}": n for (s, what), n in FACTS.copy().items()}}


def _attach(sport, snap, body, clock, now, data, flags, previous):
    until = now + 45
    stamp, age = _limit(sport, snap)
    if not numeric(stamp) or not 0 <= now-stamp < age or body[:1] != b"{" or body[-1:] != b"}":
        _observed(sport, now, now, error="board_unavailable")
        BARE["the board is too old"] += 1
        _keep(sport, body, data, flags, now, now + NEGATIVE_S, body)
        return body
    hard = stamp + age
    quotes = list(_other(sport, now))
    if sport not in ("nba", "nfl") and not prop_lines_all.on():
        quotes = [q for q in quotes if not isinstance(q, dict) or q.get("book") not in SPORTSBOOKS]     # the board of 21 December
    if data:
        quotes.extend(novig_quotes.offers(sport, now, data))
    streamed = [q for q in quotes if _price_only(q)] if keep_on() else []
    quotes = [q for q in quotes if not _price_only(q)]
    rows, result, tail, extra = [], body, b"", b""
    more, less, taken = [], [], set()       # price only rows of the cards, those on the board, the lines the others hold
    sleeper = flags[-1]
    if quotes or sleeper or streamed:
        # An already-indexed board can establish the meeting history before
        # Sleeper has a publication. Never read an extra board to warm it.
        observe = False
        if not sleeper and sport in ("nba", "nfl", "cfb"):
            try:
                import sleeper_extra
                observe = sport in sleeper_extra.leagues()
            except Exception:
                pass
        facts = _facts(sport, snap, body, now, bool(sleeper or observe))
        if facts:
            games, everyone, meetings = facts
        else:
            records, meetings = record_iter(sport, snap, body), None
            if sleeper or observe:
                try:
                    import sleeper_links
                    records, meetings = sleeper_links.watch(sport, records)   # every meeting, locked/started included
                except Exception:
                    pass
            everyone = None
            if sport in prop_lines_all.SPORTS and prop_lines_all.on():
                records = list(records)
            games = Fixtures(sport, records, now)
            if isinstance(records, list) and records and sport in prop_lines_all.SPORTS and prop_lines_all.on():
                everyone = prop_lines_all.People(sport, games, records, now)
        sleeper_listings = None
        if sleeper or observe:
            # Resolve against exactly the same fixture generation as
            # the other books. A failure here cannot drop their rows.
            try:
                import sleeper_extra
                import sleeper_links
                candidates = sleeper_extra.candidates(sport, now) if sleeper else ()
                if sport == "nfl" and candidates and _has_listing(sleeper):
                    try:
                        import sleeper_listing_quotes
                        linked, sleeper_listings = sleeper_listing_quotes.attach(games, snap, candidates, meetings, now)
                    except Exception:
                        linked = sleeper_links.link(sport, games, candidates, now, meetings)
                else:
                    linked = sleeper_links.link(sport, games, candidates, now, meetings)
                quotes.extend(linked)
            except Exception:
                pass
        options = {"sleeper_listings": sleeper_listings} if sleeper_listings else {}
        if streamed:
            options["found"] = taken
        rows, expiry = build(sport, games, quotes, now, *((everyone,) if everyone else ()), **options)
        hard = min(hard, expiry)
        if streamed:
            more = _added(sport, games, streamed, quotes, taken, now, everyone, hard if rows else now + 60)
        shown = rows
        if prop_lines_all.on():
            # Over the limit the ladders' far rungs leave, never every book at once (before: no row at all).
            if len(rows) > CARD_ROWS:
                rows = prop_lines_all.nearest(rows, CARD_ROWS, lambda r: 1)
            shown = _body_rows(sport, rows, len(body))
        elif len(rows) > MAX_ROWS:
            _observed(sport, now, now, quotes, error="row_budget")
            _keep(sport, body, data, flags, now, now + NEGATIVE_S, body)
            return body
        room = MAX_BYTES + 2_000_000
        if rows:
            tail = _tail(rows)
            if len(tail) > room and prop_lines_all.on():
                rows = prop_lines_all.nearest(rows, int(room * .95), lambda r: len(json.dumps(r, separators=(",", ":"))) + 1)
                tail, shown = _tail(rows), _body_rows(sport, rows, len(body))
            if len(tail) > (room if prop_lines_all.on() else MAX_BYTES):
                _observed(sport, now, now, quotes, error="byte_budget")
                _keep(sport, body, data, flags, now, now + NEGATIVE_S, body)
                return body
        if more:
            more, less = _fill(sport, more, rows, shown, tail, *((CARD_ROWS, room) if prop_lines_all.on() else (MAX_ROWS, MAX_BYTES)))
        if rows or more:
            if more:
                tail = _tail(rows + more)
            if previous and previous[7] == tail:
                tail = previous[7]              # one copy: the card's and the tabs' rows were read from it
            extra = tail if shown is rows and len(less) == len(more) else _tail(shown + less)
            if previous and previous[8] == extra:
                extra = previous[8]
            if not extra:
                result = body                   # every row is on the cards only: the board is the same object
            elif previous and previous[0] is body and previous[8] is extra and previous[5] is not body:
                result = previous[5]            # same rows on the same board: keep the bytes object
            else:
                result = b"".join((memoryview(body)[:-1], extra, b"}"))
    finish = clock()
    later, newer = novig_quotes.snapshot(sport, finish), _for_board(_inputs(sport, finish), snap)
    gone = _gone(flags, newer, data, later)
    if rows and keep_on() and gone is not None and now <= finish < stamp + age and (gone or hard - finish < LATE_S):
        # Dec 23, 2026: on a busy server a build of 33 s outlived its first price, and the board went out without one of 4,096 rows.
        # A source that withdrew meanwhile takes its own rows with it, not those of the others.
        rows = [r for r in rows if r["offer"]["platform"] not in gone and _row_end(r) > finish + LATE_S]
        hard = min([stamp + age] + [_row_end(r) for r in rows])
        shown = _body_rows(sport, rows, len(body)) if prop_lines_all.on() else rows
        more, less = ([r for r in x if r["offer"]["platform"] not in gone and _row_end(r) >= (hard if rows else finish + LATE_S)] for x in (more, less))
        tail = _tail(rows + more) if rows or more else b""
        extra = tail if shown is rows and len(less) == len(more) else _tail(shown + less)
        result = b"".join((memoryview(body)[:-1], extra, b"}")) if extra else body
    elif more and (gone or min(map(_row_end, more)) - finish < LATE_S):         # they are alone here: the rows of the others end no later
        more, less = ([r for r in x if r["offer"]["platform"] not in (gone or ()) and _row_end(r) > finish + LATE_S] for x in (more, less))
        tail = _tail(rows + more) if rows or more else b""
        extra = tail if shown is rows and len(less) == len(more) else _tail(shown + less)
        result = b"".join((memoryview(body)[:-1], extra, b"}")) if extra else body
    hard = min([hard] + [_row_end(r) for r in more])
    until = min(until, hard)
    if not now <= finish < until or later is not data or newer != flags:
        if keep_on() and now <= finish < hard and gone is not None:
            # feeds-1223: with four or five sources publishing every minute or two a build of a few seconds rarely ended on the inputs
            # it began with, and the whole board then went out without one Novig or extra-book price. The rows are seconds old and end
            # at their own times: they are served, and the next reader's build takes the newer ones.
            _observed(sport, now, min(finish + CHANGED_S, hard), quotes + streamed, rows + more)
            _keep(sport, body, later, newer, finish, min(finish + CHANGED_S, hard), result, hard, tail, extra)
            return result
        BARE["a switch moved" if gone is None else "every price ended during the build"] += 1
        _keep(sport, body, later, newer, finish, finish + CHANGED_S, body)
        return body
    _observed(sport, now, until, quotes + streamed, rows + more)
    _keep(sport, body, data, flags, now, until, result, hard, tail, extra)
    return result
