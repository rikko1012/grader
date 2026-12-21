"""Public player quotes for exact board matches. No network, user state, odds generation or grading.

The existing sports responses carry books separately from gradeable offers.
Only the latest complete response of each sport is retained. In particular,
an empty refresh replaces its old quotes and never changes their observed time.
"""
import os
import threading

from price_contracts.player_prices import (
    PRO, EXPANSION, SPORTSBOOKS, EXCHANGES, _MAX_ROWS, _AGE, _public,
    epoch, kambi_lines, make_row, decimal_price, numeric, pair,
)

_QUOTES = {}
_LOCK = threading.Lock()


def _replace(sport, stamp, rows):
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
    with _LOCK:
        if stamp >= _QUOTES.get(sport, (0,))[0]:
            _QUOTES[sport] = stamp, tuple(r for r in keyed.values() if r)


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
    if sport not in PRO or doc.get("sport") != sport:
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
        if sport in PRO:
            observe_newsport(sport, doc)
        elif sport in EXPANSION:
            observe_expansion(sport, doc)
    except (ValueError, TypeError, KeyError, OverflowError, IndexError, AttributeError):
        with _LOCK:
            _QUOTES.pop(sport, None)


def publication(sport, now):
    """Immutable generation for the member-body cache. No copy or I/O."""
    with _LOCK:
        current = _QUOTES.get(sport)
    return current if current and 0 <= now-current[0] < _AGE else None


def offers(sport, now):
    """Local, bounded, copy-on-read. Disabled books are never a fallback for another provider."""
    if (sport not in PRO + EXPANSION or not epoch(now) or os.getenv("SCOUT_RESEARCH_1220") == "0" or
            (sport in PRO and os.getenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper()) != "1")):
        return []
    with _LOCK:
        stamp, rows = _QUOTES.get(sport, (0, ()))
    if not rows or not 0 <= now - stamp < _AGE:
        return []
    import book_providers
    allowed = {book for book in SPORTSBOOKS if book_providers.enabled(book)}
    if os.getenv("SCOUT_SUPPLEMENTAL_BOOKS") == "0":
        allowed.clear()
    if os.getenv("SCOUT_SUPPLEMENTAL_EXCHANGES") != "0":
        allowed.update(k for k in EXCHANGES if os.getenv("SCOUT_BOOK_" + k.upper()) != "0")
    return [dict(q, teams=list(q["teams"])) for q in rows
            if q["book"] in allowed and q["seen"] <= now < q["expires"]]
