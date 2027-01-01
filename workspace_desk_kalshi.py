"""Member-only, in-game winner quotes, independent of pregame acquisition.

Kalshi partner display attestation: sports/RELEASE_MANIFEST.md.
https://docs.kalshi.com/api-reference/milestone/get-milestones
https://docs.kalshi.com/api-reference/live-data/get-multiple-live-data
https://docs.kalshi.com/api-reference/events/get-events

Milestones establish identity only. Never infer live status from a schedule,
an open market or the milestone's lagging status. Market updated_time tracks
non-trading changes, not quotes. Use dated HTTP receipts and hard deadlines.
Each side is a separate team's YES contract, never a synthetic NO complement.
"""
import json
import math
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import requests

import kalshi as shared
from workspace_desk_budget import Busy, Exchange, STOP, delay, retry_delay


class _KalshiBudget(Exchange):
    """Keep the Desk cap independent, but obey the host's turn and stop time."""

    @property
    def until(self):
        # The live cache also reads this on delivery, even when no job is due.
        return max(self._local_until, shared._hold_until())

    @until.setter
    def until(self, value):
        self._local_until = value

    def reserve(self, t, *, hourly=None, check_only=False):
        super().reserve(t, hourly=hourly, check_only=True)
        if check_only:
            return
        # No Desk lock is held while waiting. Charge the actual dispatch time,
        # never the start of a wait behind pregame/depth readers.
        def charge(stamp):
            Exchange.reserve(self, max(stamp, t), hourly=hourly)
        try:
            shared._send_turn(charge)
        except shared.RateLimited as exc:
            raise Busy("Exchange resting") from exc

    def observe(self, response, t):
        code = response.status_code
        if code in STOP:
            header = (response.headers or {}).get("Retry-After")
            ra = retry_delay(header, t) if header else None
            shared._record_hold(code, ra, minimum=delay(response, t), now=t)


_API = shared.API
_BUDGET = _KalshiBudget(60)  # milestones, live scores and two-sided books combined
_EAST = ZoneInfo("America/New_York")
# League, milestone type, full-game winner series, scan window hours, page size.
# hockey_match lacks a current provider update clock in the observed feed.
_LEAGUES = {
    "nba": ("NBA", "basketball_game", "KXNBAGAME", 4, 24),
    "nfl": ("NFL", "football_game", "KXNFLGAME", 5, 20),
    "cfb": ("NCAAFB", "football_game", "KXNCAAFGAME", 5, 60),
    "cbb": ("NCAAMB", "basketball_game", "KXNCAAMBGAME", 4, 150),
}
SUPPORTED = tuple(_LEAGUES)
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_NUMBER = re.compile(r"(?:0|[1-9]\d{0,9})(?:\.\d{1,4})?", re.ASCII)
_STATUS_TTL = 45
_QUOTE_TTL = 12
_MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()


def _parse(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)", value):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _text(value):
    return (isinstance(value, str) and 0 < len(value) <= 128 and value == value.strip()
            and value.isprintable() and not any(c in value for c in "<>"))


def _number(value):
    return float(value) if isinstance(value, str) and _NUMBER.fullmatch(value) else 0.0


def _unique(rows, key):
    """An ambiguous duplicate, even one bad copy, cannot prove one identity."""
    out = {}
    for item in rows:
        val = item.get(key) if isinstance(item, dict) else None
        if isinstance(val, str) and val:
            out[val] = item if val not in out else None
    return {key: val for key, val in out.items() if val is not None}


def _unambiguous(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("Duplicate field")
    return out


def _receipt(headers, now, max_age):
    try:
        date = parsedate_to_datetime(headers.get("Date", ""))
        age = headers.get("Age", "0")
        if not date.tzinfo or not re.fullmatch(r"[0-9]{1,8}", age):
            raise ValueError
        stamp = date.timestamp()
        if stamp > now + 4:
            raise ValueError
        seen = min(stamp, now - int(age))
        if now - seen <= max_age:
            return seen
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    raise requests.RequestException("Missing or expired Kalshi receipt")


def _read(get, now, path, params, key, limit, max_age):
    _BUDGET.reserve(now())
    # Waiting for a provider turn spends no network time. The date of the
    # receipt is still checked against the actual clock after delivery.
    began = time.monotonic()
    response = get(_API + path, params=params, timeout=3, stream=True, allow_redirects=False,
                   headers={"Accept": "application/json", "Accept-Encoding": "identity"})
    try:
        if response.status_code != 200:
            _BUDGET.observe(response, now())
            # Preserve the actual headers for the controller's shared cooldown.
            raise requests.HTTPError("Kalshi read failed", response=response)
        size = response.headers.get("Content-Length")
        if size is not None and (not re.fullmatch(r"\d{1,9}", size) or int(size) > limit):
            raise requests.RequestException("Oversized Kalshi response")
        data = bytearray()
        for chunk in response.iter_content(32768):
            if time.monotonic() - began > 3:
                raise requests.Timeout("Kalshi read timed out")
            if len(data) + len(chunk) > limit:
                raise requests.RequestException("Oversized Kalshi response")
            data.extend(chunk)
        # Reading the stream terminator can itself block after a short chunk.
        if time.monotonic() - began > 3:
            raise requests.Timeout("Kalshi read timed out")
        try:
            doc = json.loads(data, object_pairs_hook=_unambiguous)
        except (ValueError, RecursionError) as exc:
            raise requests.RequestException("Invalid Kalshi response") from exc
        items = doc.get(key) if isinstance(doc, dict) else None
        if not isinstance(items, list) or any(not isinstance(row, dict) for row in items):
            raise requests.RequestException("Unexpected Kalshi response")
        return items, _receipt(response.headers, now(), max_age)
    finally:
        response.close()


def _discover(sport, now, get):
    league, kind, series, hours, limit = _LEAGUES[sport]
    t = now()
    threshold = datetime.fromtimestamp(t - hours*3600, timezone.utc)
    params = {"category": "Sports", "competition": league, "type": kind, "limit": limit,
              "minimum_start_date": threshold.isoformat(timespec="seconds").replace("+00:00", "Z")}
    rows, _ = _read(get, now, "/milestones", params, "milestones", 1024*1024, 30)
    games = []
    for uid, m in _unique(rows, "id").items():
        d, start = m.get("details"), _parse(m.get("start_date"))
        if (not _UUID.fullmatch(uid) or not isinstance(d, dict) or m.get("category") != "Sports"
                or m.get("type") != kind or d.get("league") != league or not _text(m.get("title"))
                or start is None or not 0 <= t - start < hours*3600):
            continue
        ev, primary = d.get("main_game_event_ticker"), m.get("primary_event_tickers")
        a, h = d.get("away_team_id"), d.get("home_team_id")
        local = datetime.fromtimestamp(start, _EAST)
        day = f"{local.year%100:02d}{_MONTHS[local.month-1]}{local.day:02d}"
        if (not isinstance(ev, str) or not re.fullmatch(series+"-"+day+r"[A-Z0-9]{2,30}", ev)
                or not isinstance(primary, list) or primary.count(ev) != 1 or a == h
                or not all(isinstance(x, str) and _UUID.fullmatch(x) for x in (a,h))):
            continue
        games.append({"uid": uid, "id": ev, "title": m["title"], "start": start,
                      "teams": (a, h), "hint": d.get("status") in ("in_progress", "inprogress", "halftime")})
    # Use status as a scheduling hint only. The next endpoint must confirm it.
    ordered = sorted(_unique(games, "id").values(), key=lambda g: (not g["hint"], -g["start"], g["id"]))
    return ordered[:48]


def _clock(sport, d):
    basketball = sport in ("nba", "cbb")
    period = d.get("period" if basketball else "quarter")
    clock = d.get("period_remaining_time" if basketball else "clock")
    if (type(period) is not int or not 1 <= period <= (2 if sport == "cbb" else 4) or
            not isinstance(clock, str) or not re.fullmatch(r"\d{1,2}:[0-5]\d", clock, re.ASCII)):
        return None
    if basketball and d.get("period_type") != ("half" if sport == "cbb" else "quarter"):
        return None
    minutes, seconds = map(int, clock.split(":"))
    if 60*minutes + seconds > 60*{"nba": 12, "cbb": 20}.get(sport, 15):
        return None
    if d.get("status") == "halftime":
        return ("Halftime", "") if period == (1 if sport == "cbb" else 2) and not (minutes or seconds) else None
    return (("H" if sport == "cbb" else "Q") + str(period), clock)


def _game(sport, g, live, t):
    d = live.get("details")
    if (live.get("type") != _LEAGUES[sport][1] or not isinstance(d, dict)
            or d.get("status") not in ("inprogress", "halftime") or d.get("widget_status") != "live"
            or d.get("winner") != "" or d.get("live_data_delayed", False) is not False
            or d.get("result_pending", False) is not False):
        return None
    stamp = d.get("last_updated_ts")
    score = d.get("away_points"), d.get("home_points")
    clock = _clock(sport, d)
    if (type(stamp) is not int or stamp < g["start"] or not -4 <= t-stamp < _STATUS_TTL
            or not all(type(n) is int and 0 <= n <= 400 for n in score) or not clock):
        return None
    # A modest provider clock lead must never extend a local deadline.
    stamp_ms = int(min(stamp, t)*1000)
    return {"id": g["id"], "source": "kalshi", "title": g["title"], "start": int(g["start"]*1000),
            "stamp": stamp_ms, "until": stamp_ms+_STATUS_TTL*1000, "score": f"{score[0]} : {score[1]}",
            "period": clock[0], "clock": clock[1], "markets": []}


def _winner(sport, g, event, seen, until):
    _, kind, series, _, _ = _LEAGUES[sport]
    markets = event.get("markets")
    if (event.get("series_ticker") != series or event.get("category") != "Sports"
            or event.get("mutually_exclusive") is not True or not isinstance(markets, list) or len(markets) != 2):
        return None
    key = kind.split("_")[0] + "_team"
    ends = min(until, int((seen+_QUOTE_TTL)*1000))
    sides, tickers = {}, set()
    for m in markets:
        if not isinstance(m, dict):
            return None
        strike = m.get("custom_strike")
        team = strike.get(key) if isinstance(strike, dict) else None
        ticker = m.get("ticker")
        start, close = _parse(m.get("open_time")), _parse(m.get("close_time"))
        if (team not in g["teams"] or team in sides or m.get("event_ticker") != g["id"]
                or not isinstance(ticker, str) or not re.fullmatch(g["id"]+r"-[A-Z0-9]{1,16}", ticker)
                or ticker in tickers or m.get("status") != "active" or m.get("result", "") != ""
                or m.get("market_type") != "binary" or _number(m.get("notional_value_dollars")) != 1
                or not _text(m.get("yes_sub_title")) or start is None or close is None or not start <= seen < close):
            return None
        bid, ask = _number(m.get("yes_bid_dollars")), _number(m.get("yes_ask_dollars"))
        size = _number(m.get("yes_ask_size_fp"))
        if not 0 < bid < ask < 1 or not size or not _number(m.get("yes_bid_size_fp")):
            return None
        sides[team] = {"label": m["yes_sub_title"], "ask": ask, "bid": bid, "size": size}
        tickers.add(ticker)
        ends = min(ends, int(close*1000))
    ordered = [sides[k] for k in g["teams"]]
    a, b = ordered
    if (a["label"].casefold() == b["label"].casefold()
            or a["bid"] + b["bid"] > 1 + 1e-8 or a["ask"] + b["ask"] < 1 - 1e-8):
        return None
    return {"id": g["id"], "kind": "winner", "title": "Game winner", "seen": int(seen*1000),
            "until": ends, "sides": ordered}


def fetch(sport, *, now=time.time, get=requests.get):
    """At most one page plus two batches per foreground refresh, no retries.

    A failed price request leaves verified scores with delayed=True. An absent
    or closed two-way book just leaves markets empty. Permission/rate failures
    always propagate with response headers. No persistence or background jobs.
    """
    if sport not in SUPPORTED or not math.isfinite(now()):
        raise ValueError("Invalid Kalshi sport or clock")
    games = _discover(sport, now, get)
    if not games:
        return []
    live, _ = _read(get, now, "/live_data/batch", {"milestone_ids": [g["uid"] for g in games]},
                    "live_datas", 256*1024, 6)
    by_id = _unique(live, "milestone_id")
    active = [(g, row) for g in games if (row := _game(sport, g, by_id.get(g["uid"], {}), now()))]
    if not active:
        return []
    # Prefer the freshest verified feeds when a large college slate overlaps.
    active.sort(key=lambda pair: (-pair[1]["stamp"], pair[0]["id"]))
    batch = active[:16]
    for _, game in active[16:]:
        game["delayed"] = True
    params = {"tickers": ",".join(g["id"] for g, _ in batch), "with_nested_markets": "true", "limit": len(batch)}
    try:
        rows, seen = _read(get, now, "/events", params, "events", 256*1024, 5)
    except (Busy, requests.RequestException) as exc:
        if getattr(exc, "response", None) is not None and exc.response.status_code in (403, 429):
            raise
        for _, game in batch:
            game["delayed"] = True
    else:
        events = _unique(rows, "event_ticker")
        for g, game in batch:
            quote = _winner(sport, g, events.get(g["id"], {}), seen, game["until"])
            if quote:
                game["markets"].append(quote)
    end = now()*1000
    held = _BUDGET.until*1000 > end
    result = []
    for _, game in active:
        if game["start"] <= game["stamp"] <= end < game["until"]:
            if held:
                game["delayed"] = True
                game["markets"] = []
            else:
                game["markets"] = [q for q in game["markets"] if q["until"] > end]
            result.append(game)
    return result
