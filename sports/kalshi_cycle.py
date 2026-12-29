"""Bounded progress for the scheduled Kalshi NBA/NFL prop sweep.

Never remember prices here. Successful series are beside the next unsampled
series, once per key, so a rejected request cannot monopolize subsequent
sweeps. Shared host limits in kalshi_pace remain authoritative.
"""
import os
import math
import sqlite3
import time
from contextlib import closing

from . import kalshi_pace as pace

_SCHEMA = """CREATE TABLE IF NOT EXISTS prop_series_progress (
  league TEXT NOT NULL, series TEXT NOT NULL, attempt REAL NOT NULL,
  complete REAL NOT NULL DEFAULT 0, state TEXT NOT NULL, rows_seen INTEGER NOT NULL,
  PRIMARY KEY(league,series))"""
_CYCLE = """CREATE TABLE IF NOT EXISTS prop_series_cycle (
  id INTEGER PRIMARY KEY CHECK(id=1), finished REAL, state TEXT, retry REAL, last_retry REAL)"""
_PRICES = """CREATE TABLE IF NOT EXISTS prop_price_reads (
  league TEXT PRIMARY KEY, received REAL NOT NULL)"""


def enabled():
    return pace.enabled() and os.environ.get("SPORTS_KALSHI_RECOVERY","1")!="0"


def _read(sql, fallback):
    if not enabled():
        return fallback
    try:
        f=pace._path()
        if f.is_file():
            with closing(sqlite3.connect(f.resolve().as_uri()+"?mode=ro",uri=True,timeout=.025)) as c:
                return c.execute(sql).fetchall()
    except (OSError, sqlite3.Error, ValueError):
        pass
    return fallback


def _ages():
    return {(sport,s):t for sport,s,t in _read(
        "SELECT league,series,attempt FROM prop_series_progress LIMIT 64",[]) if type(t) in (int,float) and math.isfinite(t)}


def leagues(items):
    # Keep the attempt-based cursor within each league. At the league boundary,
    # a 429 on the first request of the second league is not a successful turn.
    # Otherwise a provider admitting exactly one slate always serves the same one.
    rows = _read("""SELECT league, MAX(attempt), MAX(complete),
                   MAX(CASE WHEN state='limited' THEN attempt ELSE 0 END)
                   FROM prop_series_progress GROUP BY league LIMIT 8""", [])
    marks = {lg: (at, ok, blocked) for lg, at, ok, blocked in rows
             if all(type(t) in (int, float) and math.isfinite(t) for t in (at, ok, blocked))}
    ordered = sorted(items, key=lambda lg: marks.get(lg, (0,))[0])
    if len(ordered) == 2 and set(ordered) == {"nba", "nfl"} and all(lg in marks for lg in ordered):
        first_at, first_ok, _ = marks[ordered[0]]
        last_at, last_ok, limited = marks[ordered[1]]
        # A limited first request can pass the cursor to the healthy league even when the
        # stale league has not read a series in hours. Give the next scheduled discovery
        # to the long-stale league while the other is fresh. Never create a request, shorten
        # a hold or monopolize the turn if both leagues are stale.
        if last_at == limited and os.getenv("SPORTS_KALSHI_STALE_FIRST_1222", "1") == "1":
            now = time.time()
            # The NFL can have current, persisted game-window quotes while
            # both discovery passes are many hours old. Use real price times
            # for scheduling only, never to claim discovery success.
            prices = price_times() if pace.resume_enabled() and pace.player_window() else {}
            fresh = [max(marks[lg][1], prices.get(lg, 0)) for lg in ordered]
            if 0 < fresh[1] < fresh[0] and 0 <= now - fresh[0] < 7200 <= now - fresh[1] and last_at <= now:
                return ordered[::-1]
        if last_at == limited and first_at == first_ok and last_ok < first_ok < limited:
            # Incremental recovery also reports "partial", but only refreshes
            # known events. Never promote a cursor that predates that retry.
            last = _read("""SELECT finished, COALESCE(last_retry,0)
                            FROM prop_series_cycle WHERE id=1 AND state='partial'""", [])
            if (last and all(type(t) in (int, float) and math.isfinite(t) for t in last[0])
                    and last[0][1] < first_ok < limited <= last[0][0]):
                ordered.reverse()
    return ordered


def order(lg, mapping):
    if not pace.resume_enabled():
        seen = _ages()
        return sorted(mapping.items(), key=lambda pair: seen.get((lg, pair[0]), 0))
    return _rotation(lg, mapping)[0]


def _rotation(lg, mapping):
    # A rejected series goes to the back immediately. Once a peer has
    # succeeded, restore its position based on the last real completion.
    # Never-attempted siblings still go first. A second rejection sends the
    # series back again, so it cannot monopolize a one-request window.
    rows = _read("SELECT league,series,attempt,complete,state FROM prop_series_progress LIMIT 64", [])
    history = {series: (at, ok, state) for league, series, at, ok, state in rows
               if league == lg and series in mapping and all(
                   type(v) in (int, float) and math.isfinite(v) for v in (at, ok))}
    newest = max((ok for at, ok, state in history.values()), default=0)

    def priority(pair):
        at, ok, state = history.get(pair[0], (0, 0, None))
        return (ok if state == "limited" and at < newest else at, at)

    return sorted(mapping.items(), key=priority), history


def overdue_first(lg, now):
    """Only the next normal turn can replace a redundant player refresh."""
    if os.getenv("SPORTS_KALSHI_MIXED_SERIES_1228", "1") != "1" or not pace.resume_enabled():
        return False
    from .kalshi import SERIES
    active = SERIES.get(lg) or {}
    work, history = _rotation(lg, active)
    if not work or len(history) != len(active):
        return False
    # Do not split a pass that merely straddles the six-hour threshold.
    # Give the leading market one normal 15-minute window of grace. A more
    # recent rejection must still yield to the next market in fair order.
    first = history[work[0][0]][1]
    return (0 < first < now - 6*3600 - 900 and
            all(0 <= ok <= at <= now and state in ("ok", "failed", "limited")
                for at, ok, state in history.values()))


def peer_only_first(lg, prices, finished, now):
    """One normal turn only. The last batch refreshed the peer, then this
    league's first discovery was refused in that same second. A gap, a
    different series outcome or any recent lead price keeps the usual order.
    """
    if os.getenv("SPORTS_KALSHI_PEER_FIRST_1229", "1") != "1" or not pace.resume_enabled():
        return None
    lead, peer = prices
    if not (all(type(t) in (float, int) and 0 < t <= finished <= now for t in prices)
            and finished - lead > 6 * 3600 and finished - peer <= 120 and now - peer < 7200):
        return None
    from .kalshi import SERIES
    active = SERIES[lg]
    order, history = _rotation(lg, active)
    if len(history) != len(active) or not order:
        return None
    refused = 0
    for at, ok, state in history.values():
        if not 0 < ok <= at <= finished or finished - ok <= 6 * 3600:
            return None
        if state == "limited" and peer <= at < peer + 1:
            refused += 1
        elif state != "ok" or at != ok:
            return None
    return (lg, order[0][0]) if refused == 1 else None


def record(lg, results):
    """Only real attempts move the cursor. Call after the offer write succeeds."""
    if not enabled() or not results:
        return
    try:
        from .kalshi import SERIES
        with closing(pace._open()) as c, c:
            c.execute(_SCHEMA)
            for series,attempt,state,count in results:
                if series not in SERIES.get(lg,{}) or state not in ("ok","failed","limited"):
                    continue
                c.execute("""INSERT INTO prop_series_progress VALUES(?,?,?,?,?,?)
                  ON CONFLICT(league,series) DO UPDATE SET attempt=excluded.attempt,
                  complete=MAX(complete,excluded.complete),state=excluded.state,rows_seen=excluded.rows_seen
                  WHERE excluded.attempt >= attempt""",
                  (lg,series,attempt,attempt if state=="ok" else 0,state,count))
    except (sqlite3.Error, OSError, ValueError):
        pass  # A diagnostics fault cannot touch an offer or change the rate gate.


def finish(start, total, *, refreshed=False, recovery_only=False):
    """One early recovery in a rolling hour, only after a completely blocked pass.

    Gate the request again in the transport. Do not occupy a heavy slot sleeping
    for the provider and never shorten its hold. A partial pass uses normal cadence.
    """
    if not enabled() or not total:
        return
    try:
        with closing(pace._open()) as c, c:
            c.execute(_SCHEMA)
            c.execute(_CYCLE)
            matched,limited=c.execute("""SELECT SUM(state='ok'),SUM(state='limited')
                FROM prop_series_progress WHERE attempt>=?""",(start,)).fetchone()
            last=c.execute("SELECT last_retry FROM prop_series_cycle WHERE id=1").fetchone()
            previous=last[0] if last else 0
            now=time.time()
            state="complete" if matched==total else "partial" if matched else "failed"
            stop=pace._until(c)
            retry=0
            if refreshed and not matched:
                state = "partial"     # updated known offers only, no series advanced
            elif recovery_only and not matched:
                # An unused, empty or held retry produced no UI input. Consume
                # its credit and wait for ordinary discovery, even if the
                # provider's previous Retry-After lasted over an hour.
                state = "deferred"
            elif not matched and (limited or stop>now):
                state="deferred"
                if not previous or now-previous>=3600:
                    retry=max(now+360,stop+5)
                    previous=now
            c.execute("INSERT OR REPLACE INTO prop_series_cycle VALUES(1,?,?,?,?)",
                      (now,state,retry,previous))
    except (sqlite3.Error, OSError, ValueError):
        pass


def last_cycle():
    a=_read("SELECT finished,state,retry FROM prop_series_cycle WHERE id=1",[])
    if not a or not all(type(v) in (int,float) and math.isfinite(v) for v in (a[0][0],a[0][2])):
        return {}
    return dict(zip(("checked_at","state","next_retry"),a[0]))


def priced(league, observed):
    """An actual persisted, resolved, open quote. Independent of the discovery cursor and retry counters."""
    if not pace.player_window() or league not in ("nba", "nfl") or not math.isfinite(observed):
        return
    try:
        with closing(pace._open()) as c, c:
            c.execute(_PRICES)
            c.execute("""INSERT INTO prop_price_reads VALUES(?,?)
                         ON CONFLICT(league) DO UPDATE SET received=MAX(received,excluded.received)""",
                      (league, observed))
    except (OSError, sqlite3.Error):
        pass  # Only a timing hint. Never affect the successfully persisted prices.


def price_times():
    return {lg: t for lg, t in _read("SELECT league,received FROM prop_price_reads LIMIT 4", [])
            if type(t) in (int, float) and math.isfinite(t)}


def recovery(now, started, normal):
    """Read only the just-finished worker. Never let a stale hint cause a loop."""
    last=last_cycle()
    if (not last or not started or not started<=last["checked_at"]<=now
            or now-last["checked_at"]>60 or last["state"]!="deferred"):
        return normal, False
    when=last["next_retry"]
    return (when-now if when>now else normal), True


def summary():
    result=last_cycle()
    if not result:
        return {}
    result["sports"]={lg:{"last_series_ok":done or None, "attempted":tried or None,
                          "series":total,"latest_ok":ok} for lg,done,tried,total,ok in _read(
        """SELECT league,MAX(complete),MAX(attempt),COUNT(*),SUM(state='ok')
           FROM prop_series_progress GROUP BY league LIMIT 8""",[])}
    for lg, at in price_times().items():
        if lg in result["sports"]:
            result["sports"][lg]["last_player_price"] = at
    return result
