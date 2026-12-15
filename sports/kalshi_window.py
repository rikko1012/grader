"""Use one scheduled recovery slot for a read of already listed events.

The normal NBA and NFL discovery sweeps are unchanged. An early retry is
incremental and has no authority to infer removals or advance an entire series.
"""

import math
import os
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime, timedelta

from . import cache, kalshi, net
from . import kalshi_cycle as cycle
from . import kalshi_pace as pace


def enabled():
    return cycle.enabled() and os.getenv("SPORTS_KALSHI_WINDOW_1215", "1") == "1"


def waiting(job, now):
    """Skip admission while a peer's hold still forbids the very first read.

    No request, new reservation, counter, block on other jobs or lost retry.
    The transport still takes a slot and rechecks the shared gate at send time.
    """
    if not enabled():
        job.pop("hold_until", None)
        return False
    if job.get("hold_until", 0) > now:
        return True
    job.pop("hold_until", None)
    try:
        path = pace._path()
        if not path.is_file():
            return False
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.025)) as db:
            until = pace._until(db)
            if math.isfinite(until) and until > now:
                job["hold_until"] = until
                return True
            # Four requests in the current minute can themselves block the
            # entire sweep. Read but never mutate this budget from the scheduler.
            if os.getenv("SCOUT_KALSHI_RECOVERY_1214", "1") == "1":
                last, streak = db.execute("SELECT last_limit,streak FROM kalshi_gate WHERE id=1").fetchone()
                if last > 0 and streak >= 2 and 0 <= now - last < 600:
                    n, first = db.execute(
                        "SELECT COUNT(*),MIN(at) FROM kalshi_recent WHERE at>?", (now - 60,)
                    ).fetchone()
                    if n >= 4 and math.isfinite(first) and first <= now:
                        job["hold_until"] = first + 60
                        return True
    except (OSError, ValueError, TypeError, sqlite3.Error):
        pass  # No hint. The mandatory transport gate decides.
    return False


def targets(league, now):
    if not enabled() or league not in ("nba", "nfl"):
        return {}
    stamp = cycle.last_cycle()
    when = stamp.get("next_retry", 0)
    if stamp.get("state") != "deferred" or not 0 < when <= now < when + 1800:
        return {}
    # Never reuse quote data or estimate open status from the cache. The
    # previous local evening is eligible around UTC midnight.
    floor = (datetime.fromtimestamp(now, UTC) - timedelta(hours=8)).date().isoformat()
    items = []
    for series in kalshi.SERIES[league]:
        rows = cache.get("kalshi:events", series, 86400)
        if not isinstance(rows, list):
            continue
        tickers = set()
        for row in rows:
            if not isinstance(row, dict) or row.get("series_ticker") != series:
                continue
            key = row.get("event_ticker")
            if not isinstance(key, str) or not re.fullmatch(series + r"-[A-Z0-9]{7,64}", key):
                continue
            day = kalshi.event_date(key)
            if day and day >= floor:
                tickers.add((day, key))
        # One upcoming event from every series before a second from any.
        items.extend((rank, day, ticker, series) for rank, (day, ticker) in enumerate(sorted(tickers)))
    return {ticker: series for _, _, ticker, series in sorted(items)[:20]}


def fresh(wanted):
    params = {"tickers": ",".join(wanted), "status": "open", "with_nested_markets": "true", "limit": 200}
    doc = net.get_json(kalshi.API + "/events", params=params, tries=1, timeout=15, max_bytes=8_000_000)
    if (
        not isinstance(doc, dict)
        or not isinstance(doc.get("events"), list)
        or doc.get("cursor") not in ("", None)
    ):
        raise ValueError("incomplete exchange retry")
    by_series = defaultdict(list)
    seen = set()
    for ev in doc["events"]:
        key = ev.get("event_ticker") if isinstance(ev, dict) else None
        if (
            not isinstance(key, str)
            or key in seen
            or key not in wanted
            or ev.get("series_ticker") != wanted[key]
            or not isinstance(ev.get("markets"), list)
        ):
            raise ValueError("unexpected exchange event")
        seen.add(key)
        for market in ev["markets"]:
            tick = market.get("ticker") if isinstance(market, dict) else None
            if (
                not isinstance(tick, str)
                or tick in seen
                or not tick.startswith(key + "-")
                or market.get("event_ticker") != key
            ):
                raise ValueError("unexpected exchange market")
            seen.add(tick)
        by_series[wanted[key]].append(ev)
    return by_series
