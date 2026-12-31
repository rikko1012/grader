"""Public player quotes for exact board matches. No network, user state, odds generation or grading.

The existing sports responses carry books separately from gradeable offers.
Only the latest complete response of each sport is retained. In particular,
an empty refresh replaces its old quotes and never changes their observed time.
"""
import os
import threading
import time

from scout_flags import all_props
from price_contracts.player_prices import (
    LEAGUES, MAJOR, PRO, EXPANSION, SPORTSBOOKS, EXCHANGES, _MAX_ROWS, _AGE, _public,
    epoch, kambi_lines, make_row, decimal_price, numeric, pair,
)

_QUOTES = {}
_PANEL = {}                     # sport -> (stamp, rows): the sports service's own book-lines section, read beside the board (all-props-1222)
_NEXT = {}                      # sport -> [not before, a read is running]
BESIDE = ("soccer",) + MAJOR
REFRESH_S = 60
_LOCK = threading.Lock()


def panels():
    """Leagues whose board answer carries a supplemental_books section."""
    return tuple(s for s in LEAGUES if s not in EXPANSION) if all_props.on() else PRO


class _Publication(tuple):
    """The immutable (stamp, rows) pair may own a bounded derived index."""


def _rows(sport, stamp, rows):
    keyed = {}
    for r in rows:
        q = _public(r, sport, stamp)
        if q is None:
            continue
        k = q["book"], q["source_id"]
        if k in keyed and keyed[k] != q:
            keyed[k] = None
        else:
            keyed[k] = q
        if len(keyed) >= _MAX_ROWS:
            break
    result = stamp, tuple(r for r in keyed.values() if r)
    return _Publication(result) if sport in MAJOR else result


def _replace(sport, stamp, rows):
    got = _rows(sport, stamp, rows)
    with _LOCK:
        if stamp >= _QUOTES.get(sport, (0,))[0]:
            _QUOTES[sport] = got


def refresh(srv, sport, wait=False):
    """Soccer's, NBA's and NFL's sportsbook panel from our sports service, on its own thread: the board build that calls this never
    waits for it and never fails with it. One read per sport at a time, REFRESH_S apart; the cards show it from the next attach."""
    if sport not in BESIDE or not all_props.on() or os.getenv("SCOUT_SUPPLEMENTAL_BOOKS") == "0":
        return
    now = time.time()
    with _LOCK:
        slot = _NEXT.setdefault(sport, [0.0, False])
        if slot[1] or now < slot[0]:
            return
        slot[:] = [now + REFRESH_S, True]

    def read():
        try:
            import workspace_sports as remote
            doc, _ = remote.call(srv, "/api/sports/books/lines", {"sport": sport})
            section = doc.get("supplemental_books") if isinstance(doc, dict) and doc.get("sport") == sport else None
            stamp = epoch(section.get("at")) if isinstance(section, dict) else None
            got = _rows(sport, stamp, section["offers"]) if stamp and isinstance(section.get("offers"), list) else None
            if got and sport in MAJOR and any(header.get("ok") is False or header.get("active") is False
                    or any(header.get(k) for k in ("pending", "stale", "suspended", "withdrawn", "disabled", "blocked"))
                    or header.get("status") not in (None, "ok", "ready", "active")
                    or header.get("state") not in (None, "ok", "ready", "active") for header in (doc, section)):
                got.listing_prices = None
            published = False
            with _LOCK:
                if got is None:
                    published = _PANEL.pop(sport, None) is not None
                elif stamp >= _PANEL.get(sport, (0,))[0]:
                    _PANEL[sport] = got
                    published = True
            # Never run the board, query a receipt or signal under the
            # publisher lock. The worker still checks whether it is due.
            if published and sport in MAJOR:
                import workspace_ready
                workspace_ready.panel_published(sport)
        except Exception:
            pass                                    # the last good panel serves until its own age limit
        finally:
            with _LOCK:
                slot[1] = False
    if wait:
        read()
    else:
        threading.Thread(target=read, daemon=True, name=sport + "-book-lines").start()


def observe_expansion(sport, doc):
    """Called only from a successful, already-authorized soccer / tennis board read."""
    if sport not in EXPANSION or doc.get("sport") != sport:
        return
    stamp = epoch(doc.get("built_at"))
    if not stamp:
        with _LOCK:
            _QUOTES.pop(sport, None)
        return
    source = (doc.get("sources") or {}).get("betrivers") or {}
    markets = doc.get("game_odds")
    rows = []
    if source.get("ok") is True and not source.get("carried") and isinstance(markets, list):
        for m in markets:
            if (not isinstance(m, dict) or m.get("jurisdiction") != "US-OH" or not m.get("revision")
                    or not (m.get("outcomes") or [{}])[0].get("participant")):
                continue
            rows.extend(kambi_lines(m, sport))
            if len(rows) >= _MAX_ROWS:
                break
    _replace(sport, stamp, rows)


def observe_newsport(sport, doc):
    if sport not in panels() or doc.get("sport") != sport:
        return
    section = doc.get("supplemental_books")
    if not isinstance(section, dict) or not epoch(section.get("at")):
        with _LOCK:
            _QUOTES.pop(sport, None)
        return
    rows = section.get("offers")
    _replace(sport, epoch(section["at"]), rows if isinstance(rows, list) else ())


def observe(sport, doc):
    """A damaged optional section cannot make the ordinary board unavailable."""
    try:
        if sport in panels():
            observe_newsport(sport, doc)
        elif sport in EXPANSION:
            observe_expansion(sport, doc)
    except (ValueError, TypeError, KeyError, OverflowError, IndexError, AttributeError):
        with _LOCK:
            _QUOTES.pop(sport, None)


def _held(sport, now):
    """(the board document's own rows, the panel read beside it), each None once it is too old. Immutable generations, no copy."""
    with _LOCK:
        both = _QUOTES.get(sport), _PANEL.get(sport)
    return tuple(x if x and 0 <= now-x[0] < _AGE else None for x in both)


def publication(sport, now):
    """Immutable generation for the member-body cache. No copy or I/O."""
    current, panel = _held(sport, now)
    return (current, panel) if panel else current


def offers(sport, now):
    """Local, bounded, copy-on-read. Disabled books are never a fallback for another provider."""
    if (sport not in panels() + EXPANSION + MAJOR or not epoch(now) or os.getenv("SCOUT_RESEARCH_1220") == "0" or
            (sport not in EXPANSION + MAJOR and os.getenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper()) != "1")):
        return []
    board, panel = _held(sport, now)
    rows = board[1] if board else ()
    if panel:
        # A match the panel prices at a book is that book's newer, fuller read: its few rows on the board document step back.
        seen = {(q["book"], q["start"], frozenset(q["teams"])) for q in panel[1]}
        rows = panel[1] + tuple(q for q in rows if (q["book"], q["start"], frozenset(q["teams"])) not in seen)
    if not rows:
        return []
    import book_providers
    allowed = {book for book in SPORTSBOOKS if book_providers.enabled(book)}
    if os.getenv("SCOUT_SUPPLEMENTAL_BOOKS") == "0":
        allowed.clear()
    if os.getenv("SCOUT_SUPPLEMENTAL_EXCHANGES") != "0":
        allowed.update(k for k in EXCHANGES if os.getenv("SCOUT_BOOK_" + k.upper()) != "0")
    return [dict(q, teams=list(q["teams"])) for q in rows
            if q["book"] in allowed and q["seen"] <= now < q["expires"]]
