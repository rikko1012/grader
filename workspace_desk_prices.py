"""A compact, member-only overlay of completed game checks.

Same clock, locks, source and circuit as the existing price sheets. A book's
game receipt is authoritative including an empty replacement. We send only
player markets the current board can identify. There is no public odds feed.
"""
import json
import threading
import time

import background_turn
from gradecore.market_tools import EV_STALE_S
import workspace_books as wb
import workspace_desk as desk
import workspace_live_prices as live
import workspace_sports as sports

_GATE = {league: threading.Lock() for league in ("nba", "nfl")}
_LAST = {}
_LABELS = {"fanduel": "FanDuel", "betrivers": "BetRivers", "hardrockbet": "Hard Rock Bet", "bovada": "Bovada"}


def _millis(value):
    return round(value * 1000)


def compact(sport, index, groups, now, expires=None):
    """Price rows carry no grades, pick ids, model hold changes or slip permissions."""
    matches = {}
    for (book, _), x in index.items():
        if (book not in wb.PICKEM and book not in live._DIRECT) or x.get("scope") not in live._SCOPES:
            continue
        event, pid, stat, scope = x.get("e"), x.get("pid"), x.get("st"), x["scope"]
        if not event or not pid or not stat:
            continue
        k = event, pid, stat, scope
        start = wb.quote_time(x.get("start"))
        lock = wb.quote_time(x.get("lock_utc")) if x.get("lock_utc") is not None else start
        player = x.get("pkey")
        if x.get("started") or not player or min(start, lock) <= now:
            matches[k] = None
        elif k not in matches:
            matches[k] = (player, _millis(start), _millis(min(start, lock)))
        elif matches[k]:
            old, kick, stop = matches[k]
            matches[k] = (old, kick, min(stop, _millis(lock))) if old == player and kick == _millis(start) else None
    deadline = float("inf")
    result = []
    for (book, event), (stamp, rows) in groups.items():
        if book not in _LABELS or not event.startswith(sport + ":espn:") or now - stamp > live._KEEP:
            continue
        # An expired game observation is still a withdrawal. Do not send its
        # old prices or let an earlier board fill in while it is retained.
        if not 0 <= now - stamp < EV_STALE_S:
            rows = ()
        changed = {}
        for row in rows:
            parsed = live._revision(row)
            if parsed is None:
                changed.clear()
                break
            market, value = parsed
            if market in changed and value != changed[market]:
                changed[market] = None
            else:
                changed[market] = value
        markets = []
        for (pid, stat, scope, line), value in changed.items():
            match = matches.get((event, pid, stat, scope))
            if match and value is not None and match[2] > now * 1000:
                player, start, lock = match
                deadline = min(deadline, lock / 1000, stamp + EV_STALE_S)
                markets.append((pid, player, stat, scope, line, *value, start, lock))
        result.append({"book": book, "label": _LABELS[book], "event": event, "seen": _millis(stamp), "rows": markets})
    if expires is not None:
        expires.append(deadline)
    return json.dumps({"sport": sport, "v": 1, "groups": result}, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def _token(sport, snap, groups):
    # A reconstructed service may reuse the prior per-league generation number.
    return (sport, snap.get("gen"), snap.get("at"), id(snap.get("index")), live.revision(groups))


def _read(srv, sport):
    # One optional producer per sport. Never clone or synchronously rebuild a
    # board here. A short miss can be retried on the next foreground refresh.
    snap = sports._SNAP.get(sport)
    if not snap or not snap.get("index") or not live._enabled():
        return b'{"v":1,"groups":[],"sport":"' + sport.encode("ascii") + b'"}'
    gate = _GATE[sport]
    if not gate.acquire(timeout=1.8):
        return None
    try:
        snap = sports._SNAP[sport]
        now = time.time()
        groups = live.cached(srv, sport, now)
        token = _token(sport, snap, groups)
        last = _LAST.get(sport)
        # Reused timestamps and counts cannot identify a different service.
        if last and (last[3] is not srv or not last[1] <= now < last[4]):
            last = None
        if last and last[0] == token and now - last[1] < 10:
            return last[2] if snap is sports._SNAP[sport] and now <= time.time() < last[4] else None
        with background_turn.allocation(38, optional=True, kind="desk_prices") as admitted:
            if not admitted:
                return None
            groups = live.active(srv, sport, now)
            token = _token(sport, snap, groups)
            if last and last[0] == token:
                wire, deadline = last[2], last[4]
            else:
                expires = []
                wire = compact(sport, snap["index"], groups, now, expires)
                deadline, = expires
            done = time.time()
            if (snap is not sports._SNAP[sport] or not now <= done < deadline or
                    token != _token(sport, snap, live.cached(srv, sport, done))):
                return None
            _LAST[sport] = (token, done, wire, srv, deadline)
            return wire
    finally:
        gate.release()


def get_prices(h, srv, q, member, scratch, who):
    from workspace_api import _sport_q
    sport = _sport_q(h, srv, q)
    if sport not in _GATE:
        return h.send(404, {"error": "sport_unavailable"}, headers=desk.HEADERS)
    if not srv.studio_rate_ok(member, bucket=desk._READS, limit=desk.READS_PER_MINUTE):
        return h.send(429, {"error": "Refresh the desk in a minute."}, headers={**desk.HEADERS, "Retry-After": "60"})
    packet = _read(srv, sport)
    if packet is None:
        return h.send(202, {"pending": True, "sport": sport}, headers={**desk.HEADERS, "Retry-After": "10"})
    return h.send_shared(("desk-prices", sport), 200, packet, keep=12)
