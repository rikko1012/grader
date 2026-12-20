"""kes-1 (A3 coverage 2026-12-20, coverage_sources.md "Kalshi esports player stats": BUILDABLE - public market data, no key, no
login): DISCOVERY of Kalshi's esports player-stat series (Kalshi's CFTC-filed rulebook lists an esports "player specific-stat
performance over event timeframe" contract). Their tickers could not be verified from the build PC (no book / exchange requests
from there), so none is hard-coded: the server lists Kalshi's Sports series once, keeps those whose title / tags name an esports
title AND a player stat, and reads ONE page of open events of each (bounded) - counts and a few market titles only. Whether
Kalshi files esports series under its "Sports" category is unverified, so the series list is read twice per discovery - with
category=Sports and with no category filter - and the two are merged by ticker (each pass counted; one failing keeps the other).

Nothing here feeds a board, a chance or a grade. Next step after the inventory: read the found series' rules (settlement scope:
maps, overtime, voids), then map exact markets like sports/kalshi.py does for NBA, under its own check.

Requests: only from the admin smoke route /admin/kalshi_esports_stats.json (an explicit admin read - members never trigger it), at
most one discovery per REFRESH_S per process, through kalshi.py's send gate (_get: the one 0.3 s spacing and the shared 429
cooldown for every Kalshi request in this process). A failure keeps the last good inventory and is not retried sooner than
RETRY_S. Flag SCOUT_KALSHI_ESPORTS_STATS (on unless "0"; "0" = the route answers 404, no request)."""
import os
import re
import threading
import time

VERSION = "kes-1"
REFRESH_S = 6 * 3600
RETRY_S = 15 * 60
MAX_SERIES = 12
SAMPLE = 3
GAMES = re.compile(r"\b(counter[- ]?strike|cs2|csgo|cs:go|league of legends|\blol\b|dota|valorant|esports?)\b", re.I)
STATS = re.compile(r"\b(kills?|deaths?|assists?|headshots?|k/d|kda)\b", re.I)
_LOCK = threading.Lock()
_STATE = {"at": None, "attempt_at": float("-inf"), "inventory": None, "error": None, "requests": 0}


def enabled():
    return os.environ.get("SCOUT_KALSHI_ESPORTS_STATS", "1").strip().lower() not in ("0", "false", "off", "no")


def _text(s):
    return " ".join(str(x) for x in (s.get("title"), s.get("ticker"), " ".join(s.get("tags") or []),
                                     s.get("category"), s.get("product_metadata") or "") if x)


def pick_series(doc):
    """Kalshi GET /series answer -> the esports player-stat series (pure): title / tags / ticker name a game AND a stat."""
    out = []
    for s in (doc or {}).get("series") or []:
        if not isinstance(s, dict) or not s.get("ticker"):
            continue
        t = _text(s)
        if GAMES.search(t) and STATS.search(t):
            out.append({"ticker": s["ticker"], "title": s.get("title"), "tags": list(s.get("tags") or [])[:6],
                        "frequency": s.get("frequency"), "settlement_sources": [x.get("name") for x in s.get("settlement_sources") or []
                                                                               if isinstance(x, dict)][:3]})
    return out


def summarize_events(doc):
    """One /events page (with nested markets) -> counts and up to SAMPLE market titles (no prices kept)."""
    evs = [e for e in (doc or {}).get("events") or [] if isinstance(e, dict)]
    mks = [m for e in evs for m in e.get("markets") or [] if isinstance(m, dict)]
    return {"open_events": len(evs), "markets": len(mks),
            "sample_titles": [m.get("title") or m.get("yes_sub_title") for m in mks[:SAMPLE]],
            "has_strike": sum(1 for m in mks if m.get("floor_strike") is not None or m.get("cap_strike") is not None),
            "more_pages": bool((doc or {}).get("cursor"))}


LISTINGS = (("Sports", {"category": "Sports"}), ("all categories", {}))


def discover(get=None, now=None):
    """One discovery (network). get(url, params) -> response with .json(); default kalshi._get (shared gate)."""
    import kalshi
    g = get or (lambda url, params: kalshi._get(url, None, params))
    n, found, listed, errors = 0, {}, {}, {}
    for name, params in LISTINGS:
        try:
            doc = g(f"{kalshi.API}/series", dict(params)).json()
        except Exception as e:                       # noqa: BLE001 - one listing failing never hides the other
            errors[name] = type(e).__name__
            continue
        finally:
            n += 1
        listed[name] = len((doc or {}).get("series") or [])
        for s in pick_series(doc):
            found.setdefault(s["ticker"], dict(s, listed_in=[]))["listed_in"].append(name)
        del doc
    if not listed:
        raise RuntimeError("every series listing failed: " + ", ".join(f"{k} {v}" for k, v in errors.items()))
    series = list(found.values())
    for s in series[:MAX_SERIES]:
        try:
            s["events"] = summarize_events(g(f"{kalshi.API}/events", {"series_ticker": s["ticker"], "status": "open",
                                                                    "with_nested_markets": "true", "limit": 50}).json())
        except Exception as e:                       # noqa: BLE001 - one series failing never hides the others
            s["events"] = {"error": type(e).__name__}
        n += 1
    return {"series_listed": listed, "listing_errors": errors, "esports_stat_series": series,
            "truncated": len(series) > MAX_SERIES}, n


def status(get=None, now=None):
    """The admin view: the cached inventory, refreshed at most every REFRESH_S (a failure: not before RETRY_S)."""
    now = time.time() if now is None else now
    with _LOCK:
        due = (_STATE["at"] is None or now - _STATE["at"] >= REFRESH_S) and now - _STATE["attempt_at"] >= RETRY_S
        if due:
            _STATE["attempt_at"] = now
    if due:
        try:
            inv, n = discover(get, now)
            with _LOCK:
                _STATE.update(at=now, inventory=inv, error=None)
                _STATE["requests"] += n
        except Exception as e:                       # noqa: BLE001 - keep the last good inventory
            with _LOCK:
                _STATE["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    with _LOCK:
        st = dict(_STATE)
    return {"version": VERSION, "inventory_at": st["at"], "inventory": st["inventory"], "last_error": st["error"],
            "requests_sent": st["requests"], "refresh_s": REFRESH_S,
            "note": "discovery only - nothing here feeds a board, chance or grade"}


def reset():
    with _LOCK:
        _STATE.update(at=None, attempt_at=float("-inf"), inventory=None, error=None, requests=0)
