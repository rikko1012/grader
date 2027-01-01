#!/usr/bin/env python3
"""
kalshi.py - Kalshi CS2 SERIES-WINNER markets, normalized to one quote per team (public data, no key).

Docs used (checked 2026-12-15, docs.kalshi.com, trade-api v2):
  GET /events?series_ticker=KXCS2GAME&status=open&with_nested_markets=true   (cursor paging, limit <= 200)
  GET /markets/{ticker}/orderbook   -> {"orderbook_fp": {"yes_dollars": [[price, size]...], "no_dollars": [...]}}
      The book holds BIDS only.  A NO bid at X is a YES ask at 1 - X (same market, same size).
      Live: levels arrive worst -> best, so we take max() rather than trusting the order.
  GET /markets/orderbooks?tickers=A&tickers=B -> {"orderbooks": [{"ticker": "A", "orderbook_fp": ...}, ...]}
      Batch the optional depth requests in groups of 32 under the same send and recovery limits.
      The public endpoint can be throttled independently of authenticated tiers.
Host: external-api-read.kalshi.com/trade-api/v2 (public market data).

Market structure (verified live): one EVENT per match (KXCS2GAME-26OCT121300MEGUNK) with TWO markets,
one per team ("<team> wins", yes_sub_title = team).  Each market is its own YES/NO contract:
NO of team A is the complement of team A's YES - it is NOT team B's YES.  KXCS2MAP (map winner) is a
different scope and is never read here.

Kalshi supplies no quote timestamp (updated_time is "last non-trading metadata update"), so
source_ts is always None; received_ts is our fetch time.
"""
import math
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests

API = "https://external-api-read.kalshi.com/trade-api/v2"
SERIES = "KXCS2GAME"                 # series winner.  KXCS2MAP = map winner (never used)
HEADERS = {"User-Agent": "cs2-scout/1.0", "Accept": "application/json"}
TIMEOUT = 10
PAGE = 200
MAX_PAGES = 10
PLATFORM = "kalshi"
BOOK_WORKERS = 4          # staggered reads under one per-process send gate
BOOK_BUDGET = 40          # seconds; books not started by then fall back to the market's best levels
BOOK_BATCH = 32           # below the 100-ticker API limit, also bounded for proxies
_depth_after = 0.0        # give event listings priority on recovery from a depth 429

_MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def _f(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# ---------------------------------------------------------------- fetch (network)

# One cooldown for every Kalshi request in this process (events, depth and Desk).
# Access denial and service outages honor the venue hold as well. On 429 use
# Retry-After when Kalshi sends it (seconds or an HTTP date), else 30 s doubling per consecutive 429, at most 10 min -
# and no Kalshi request is sent until it ends (2026-10-18: the orderbook workers kept requesting after 429s).
COOL = {"until": 0.0, "hits": 0, "last_retry_after": None, "last_429": None}
COOL_MAX = 600


class RateLimited(RuntimeError):
    def __init__(self, msg, retry_after, *, held=False):
        super().__init__(msg)
        self.retry_after = retry_after
        self.held = held  # True only when the gate prevented this request from being sent.


def _retry_after(r):
    v = (r.headers or {}).get("Retry-After")
    if not v:
        return None
    try:
        delay = float(v)
    except ValueError:
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(v)
            if dt.tzinfo is None:
                return None
            delay = dt.timestamp() - time.time()
        except (TypeError, ValueError, OverflowError, OSError):
            return None
    except (TypeError, OverflowError):
        return COOL_MAX
    # This now reaches millisecond cache deadlines too. Keep long valid venue
    # holds intact, but avoid an infinite timestamp or unusable JS clock.
    return max(0., delay) if math.isfinite(delay) and delay <= 366*86400 else COOL_MAX


# The event and depth workers share a single send interval. No request switches
# host or retries after a limit. An in-flight response cannot erase a newer hold.
_turn = threading.Lock()
_cooling = threading.Lock()
_last_sent = 0.


def _check_hold():
    with _cooling:
        wait = COOL["until"] - time.time()
        if wait > 0:
            raise RateLimited(f"Kalshi rate limit: cooling down {wait:.0f} s (no request sent)", wait, held=True)


def _hold_until():
    """Absolute stop time for every reader, including cached Desk prices."""
    with _cooling:
        return COOL["until"]


def _send_turn(admit=None):
    """One spacing gate. Check local dispatch capacity after waiting, never within I/O."""
    global _last_sent
    with _turn:
        _check_hold()
        wait = _last_sent + 0.30 - time.monotonic()
        if 0 < wait <= .31:
            time.sleep(wait)
        _check_hold()
        if admit is not None:
            admit(time.time())
        _last_sent = time.monotonic()


def _record_hold(code, ra, *, minimum=0, now=None):
    """A late response may extend a pause, never shorten or clear it."""
    with _cooling:
        now = time.time() if now is None else now
        if code == 429:
            COOL["hits"] += 1
            fallback = min(COOL_MAX, 30 * 2 ** min(5, COOL["hits"] - 1))
            minimum = max(minimum, ra if ra is not None and ra > 0 else fallback)
            COOL.update(last_retry_after=ra, last_429=now_iso())
        COOL["until"] = max(COOL["until"], now + minimum)
        return COOL["until"] - now


def _get(url, session=None, params=None):
    _send_turn()
    r = (session or requests).get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
    if r.status_code == 429:
        ra = _retry_after(r)
        delay = _record_hold(429, ra)
        raise RateLimited(f"Kalshi 429: cooling down {delay:.0f} s" + (" (Retry-After)" if ra is not None else ""), delay)
    if r.status_code in (401, 403, 503):
        # Preserve the HTTP error and the independent 429 streak. Propagate
        # the hold first so live readers stop serving cached prices too.
        ra = _retry_after(r)
        floor = 60 if r.status_code == 503 else 300
        _record_hold(r.status_code, ra, minimum=max(floor, ra or 0))
    r.raise_for_status()
    with _cooling:
        if COOL["until"] <= time.time():
            COOL["hits"] = 0
    return r


def fetch_events(session=None, status="open"):
    """All open KXCS2GAME events with their markets nested.  Raises on HTTP / timeout errors."""
    events, cursor = [], None
    for _ in range(MAX_PAGES):
        params = {"series_ticker": SERIES, "status": status, "with_nested_markets": "true", "limit": PAGE}
        if cursor:
            params["cursor"] = cursor
        try:
            j = _get(f"{API}/events", session, params).json()
        except RateLimited as e:
            if cursor and e.held:
                # Earlier pages went out. This refresh is incomplete, not a skipped turn.
                raise RateLimited("Kalshi event refresh interrupted during cooldown", e.retry_after) from e
            raise
        events += j.get("events") or []
        cursor = j.get("cursor")
        if not cursor:
            break
    return events


def fetch_orderbook(ticker, session=None):
    return _get(f"{API}/markets/{ticker}/orderbook", session).json()


def _valid_depth(row):
    """A legitimate one-sided market can have an empty list on either side."""
    fp = row.get("orderbook_fp")
    if not isinstance(fp, dict):
        return False
    for name in ("yes_dollars", "no_dollars"):
        levels = fp.get(name)
        if not isinstance(levels, list):
            return False
        seen = set()
        for level in levels:
            if not isinstance(level, list) or len(level) != 2 or any(isinstance(v, bool) for v in level):
                return False
            try:
                price, size = map(float, level)
            except (TypeError, ValueError, OverflowError):
                return False
            if price in seen or not (0 < price < 1 and math.isfinite(size) and size > 0):
                return False
            seen.add(price)
    return True


def _fetch_batches(wanted, session):
    """Join by exact requested ticker. Never fan out to singles on failure."""
    global _depth_after
    books, received, errors = {}, {}, {}
    deadline = time.monotonic() + BOOK_BUDGET
    for start in range(0, len(wanted), BOOK_BATCH):
        batch = wanted[start:start + BOOK_BATCH]
        try:
            with _cooling:
                wait = _depth_after - time.time()
            if wait > 0:
                errors.update(dict.fromkeys(wanted[start:], "RateLimited: optional depth cooling down"))
                break
            if time.monotonic() > deadline:
                raise TimeoutError("depth budget spent")
            data = _get(f"{API}/markets/orderbooks", session, {"tickers": batch}).json()
            if not isinstance(data, dict) or not isinstance(data.get("orderbooks"), list):
                raise ValueError("missing orderbooks")
            stamp = now_iso()
        except Exception as exc:  # as for singles, a depth outage must leave usable event listings
            if isinstance(exc, RateLimited):
                with _cooling:
                    _depth_after = max(_depth_after, time.time() + exc.retry_after + 300)
            errors.update(dict.fromkeys(wanted[start:], f"{type(exc).__name__}: Kalshi depth unavailable"))
            break
        by_ticker = {}
        for row in data["orderbooks"]:
            ticker = row.get("ticker") if isinstance(row, dict) else None
            if isinstance(ticker, str) and ticker in batch:
                # Ambiguous duplicates are invalid even if one record looks usable.
                by_ticker[ticker] = None if ticker in by_ticker else row
        for ticker in batch:
            row = by_ticker.get(ticker)
            if row and _valid_depth(row):
                books[ticker] = {"orderbook_fp": row["orderbook_fp"]}
                received[ticker] = stamp
            else:
                errors[ticker] = "Missing, duplicate or malformed Kalshi depth"
    return books, received, errors


def fetch(session=None, now=None):
    """One refresh: events + one orderbook per open, not-started team market.
    An orderbook failure never fails the refresh - that quote falls back to the market's own
    best bid/ask and sizes (depth within 5c then unknown).  Returns raw data + receive times."""
    events = fetch_events(session)
    received_list = now_iso()
    now = now or datetime.now(timezone.utc)
    books, book_ts, book_errors = {}, {}, {}
    wanted = []
    for ev in events:
        start = event_start(ev)
        for m in ev.get("markets") or []:
            if m.get("status") == "active" and not (start is not None and start <= now) and m.get("ticker"):
                wanted.append(m["ticker"])
    wanted = list(dict.fromkeys(wanted))
    if os.environ.get("KALSHI_BATCH_BOOKS", "1") != "0":
        books, book_ts, book_errors = _fetch_batches(wanted, session)
        return {"events": events, "received_ts": received_list, "books": books,
                "book_ts": book_ts, "book_errors": book_errors}
    t0 = time.time()

    def one(t):
        # errors are returned as text, never raised into the future: a future holding an exception keeps its traceback
        # (every frame and local) in a reference cycle - 2026-10-18 production showed hundreds retained (Kalshi 429s)
        try:
            if time.time() - t0 > BOOK_BUDGET:
                raise TimeoutError(f"orderbook budget {BOOK_BUDGET}s spent")
            b = fetch_orderbook(t, session)
            return b, now_iso(), None
        except Exception as e:         # noqa: BLE001 - one book failing never blocks the rest
            return None, None, f"{type(e).__name__}: {str(e)[:120]}"
    with ThreadPoolExecutor(max_workers=BOOK_WORKERS) as pool:
        futs = {t: pool.submit(one, t) for t in wanted}
        for t, f in futs.items():
            b, ts, err = f.result()
            if err:
                book_errors[t] = err
            else:
                books[t], book_ts[t] = b, ts
        futs.clear()
    return {"events": events, "received_ts": received_list, "books": books,
            "book_ts": book_ts, "book_errors": book_errors}


# ---------------------------------------------------------------- parsing

_SCHED = re.compile(r"scheduled for ([A-Z][a-z]{2})[a-z]* (\d{1,2}), (\d{4}) at (\d{1,2}):(\d{2}) ([AP]M) (EDT|EST|ET)")
_TICK = re.compile(r"-(\d{2})([A-Z]{3})(\d{2})(\d{2})(\d{2})")


def _eastern(y, mo, d, hh, mm, zone=None):
    naive = datetime(y, mo, d, hh, mm)
    if zone == "EDT":
        return naive.replace(tzinfo=timezone(timedelta(hours=-4)))
    if zone == "EST":
        return naive.replace(tzinfo=timezone(timedelta(hours=-5)))
    try:
        from zoneinfo import ZoneInfo
        return naive.replace(tzinfo=ZoneInfo("America/New_York"))
    except Exception:          # noqa: BLE001 - no tz database: EDT is right most of the season
        return naive.replace(tzinfo=timezone(timedelta(hours=-4)))


def event_start(ev):
    """Scheduled start (UTC datetime).  rules_primary states it ('originally scheduled for Oct 12,
    2026 at 9:00 PM EDT'); the event ticker (26OCT122100 = Eastern time) is the fallback.
    close_time / expected_expiration_time are NOT the start (they are start + hours/days)."""
    for m in ev.get("markets") or []:
        mt = _SCHED.search(m.get("rules_primary") or "")
        if mt:
            mon = _MONTHS.get(mt.group(1).upper()[:3])
            hh = int(mt.group(4)) % 12 + (12 if mt.group(6) == "PM" else 0)
            if mon:
                return _eastern(int(mt.group(3)), mon, int(mt.group(2)), hh, int(mt.group(5)),
                                mt.group(7)).astimezone(timezone.utc)
    mt = _TICK.search(ev.get("event_ticker") or "")
    if mt and _MONTHS.get(mt.group(2)):
        return _eastern(2000 + int(mt.group(1)), _MONTHS[mt.group(2)], int(mt.group(3)),
                        int(mt.group(4)), int(mt.group(5))).astimezone(timezone.utc)
    return None


def event_name(ev):
    """Tournament name from the rules text ('... wins the <EVENT>: A vs. B CS2 match ...')."""
    for m in ev.get("markets") or []:
        mt = re.search(r"wins the (.+?): .+? vs\. .+? CS2 match", m.get("rules_primary") or "")
        if mt:
            return mt.group(1).strip()
    return None


def _levels(arr):
    out = []
    for lv in arr or []:
        try:
            p, s = float(lv[0]), float(lv[1])
        except (TypeError, ValueError, IndexError):
            continue
        if s > 0:
            out.append((p, s))
    return out


def book_quote(book):
    """Best YES bid/ask (+ sizes, + total size within 5c of each best) from a Kalshi orderbook.
    YES asks come from the SAME market's NO bids: ask = 1 - no_bid."""
    ob = (book or {}).get("orderbook_fp") or (book or {}).get("orderbook") or {}
    yes = _levels(ob.get("yes_dollars"))
    no = _levels(ob.get("no_dollars"))
    asks = [(round(1 - p, 4), s) for p, s in no]
    bid = max(yes, default=None)
    ask = min(asks, default=None)
    q = {"bid": bid[0] if bid else None, "bid_size": bid[1] if bid else None,
         "ask": ask[0] if ask else None, "ask_size": ask[1] if ask else None}
    q["depth"] = {
        "bid_best": q["bid_size"], "ask_best": q["ask_size"],
        "bid_5c": round(sum(s for p, s in yes if bid and p >= bid[0] - 0.05 - 1e-9), 2) if bid else 0.0,
        "ask_5c": round(sum(s for p, s in asks if ask and p <= ask[0] + 0.05 + 1e-9), 2) if ask else 0.0,
        "source": "orderbook",
    }
    return q


def market_quote(m):
    """Fallback from the market object itself: best levels only.  A 0 bid or a 1.00 ask = no order."""
    bid, ask = _f(m.get("yes_bid_dollars")), _f(m.get("yes_ask_dollars"))
    bs, as_ = _f(m.get("yes_bid_size_fp")), _f(m.get("yes_ask_size_fp"))
    if bid is not None and bid <= 0:
        bid, bs = None, None
    if ask is not None and ask >= 1:
        ask, as_ = None, None
    return {"bid": bid, "ask": ask, "bid_size": bs if bid is not None else None,
            "ask_size": as_ if ask is not None else None,
            "depth": {"bid_best": bs if bid is not None else None, "ask_best": as_ if ask is not None else None,
                      "bid_5c": None, "ask_5c": None, "source": "market best level only"}}


def _is_map_market(ev, m):
    text = " ".join(str(x or "") for x in (ev.get("series_ticker"), ev.get("event_ticker"), m.get("ticker"),
                                            m.get("title"), ev.get("title")))
    return "KXCS2MAP" in text.upper() or re.search(r"\bmap\s*\d", text, re.I) is not None


def normalize(raw):
    """Raw fetch -> list of match listings, one per Kalshi event:
    {platform, event_id, teams [t0, t1], start, bo, event_title, url, rules, quotes [q0, q1], problem}
    quotes[i] = team i's OWN YES contract.  Map-winner and non-two-team events are skipped."""
    out = []
    books, book_ts, errs = raw.get("books") or {}, raw.get("book_ts") or {}, raw.get("book_errors") or {}
    for ev in raw.get("events") or []:
        if (ev.get("series_ticker") or SERIES) != SERIES:
            continue
        markets = [m for m in ev.get("markets") or [] if not _is_map_market(ev, m)]
        if not markets or len(markets) != len(ev.get("markets") or []):
            continue                                  # map / mixed scope: never series
        start = event_start(ev)
        listing = {
            "platform": PLATFORM, "event_id": ev.get("event_ticker"),
            "teams": [str(m.get("yes_sub_title") or "").strip() for m in markets],
            "start": _iso(start), "bo": None,           # Kalshi does not state the series length
            "event_title": event_name(ev) or ev.get("title"),
            "url": f"https://kalshi.com/markets/{SERIES.lower()}/{(ev.get('event_ticker') or '').lower()}",
            "rules": None, "quotes": [], "problem": None,
        }
        if len(markets) != 2:
            listing["problem"] = f"{len(markets)} markets in event (expected one per team)"
        for m in markets:
            t = m.get("ticker")
            if t in books:
                q = book_quote(books[t])
                received = book_ts.get(t) or raw.get("received_ts")
            else:
                q = market_quote(m)
                received = raw.get("received_ts")
                if t in errs:               # member-visible (the platform block): the cause only (2026-10-13 audit A4)
                    from moneyline import member_error
                    q["depth"]["error"] = member_error(errs[t])
            last = _f(m.get("last_price_dollars"))
            vol = _f(m.get("volume_fp")) or 0
            rules = (m.get("rules_primary") or "").strip()
            srcs = ", ".join(s.get("url") or s.get("name") or "" for s in ev.get("settlement_sources") or [])
            listing["rules"] = listing["rules"] or (rules + (f" Settlement sources: {srcs}" if srcs else ""))
            q.update({
                "platform": PLATFORM, "event_id": ev.get("event_ticker"), "market_id": t,
                "outcome_id": "yes", "team_name": str(m.get("yes_sub_title") or "").strip(),
                "scope": "series",
                "last_trade": ({"price": last, "label": "last trade (not a quote)"}
                               if last is not None and last > 0 and vol > 0 else None),
                "source_ts": None, "received_ts": received,
                "status": m.get("status"), "market_open": m.get("status") == "active",
                "rules": listing["rules"], "start": listing["start"], "bo": None,
                "event_title": listing["event_title"],
                "raw": {k: m.get(k) for k in ("ticker", "event_ticker", "status", "yes_bid_dollars", "yes_ask_dollars",
                                              "yes_bid_size_fp", "yes_ask_size_fp", "no_bid_dollars", "no_ask_dollars",
                                              "last_price_dollars", "volume_fp", "close_time",
                                              "expected_expiration_time", "updated_time", "yes_sub_title")},
            })
            listing["quotes"].append(q)
        out.append(listing)
    return out


def snapshot(session=None):
    """fetch + normalize (one call, for scripts)."""
    return normalize(fetch(session))


if __name__ == "__main__":
    import json
    t0 = time.time()
    ls = snapshot()
    print(json.dumps([{k: v for k, v in x.items() if k not in ("quotes", "rules")} for x in ls], indent=1)[:4000])
    print(len(ls), "events in", round(time.time() - t0, 1), "s")
