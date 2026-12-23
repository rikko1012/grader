"""Novig public catalog across supported leagues. Price comparison only.

The existing server book reader calls tick(). No member request, settlement,
EV, grade or slip accesses the network through this module. Only the current
two-sided, pre-game book is held. Catalog Date is the observation, not a
provider timestamp for an individual bid. Prices are before fees per $1 won.
https://docs.novig.com/api-reference/catalog/list-markets
https://docs.novig.com/api/concepts/money
"""
from __future__ import annotations

import re
import json
import math
import os
import threading
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime

from scripts import novig_coverage as nv


ROOT = "https://api.novig.com/v3/public/catalog/"
TTL = 300                 # seconds a price counts after its read. 180 (Dec 22) left no room for one late read of a 90 s turn: every row left the board
POLL = 90
MAX_PAGES = 3
PAGE_BYTES = 8_000_000
WINDOW = 24
LOCK = threading.Lock()
# Only mappings of exact market terms to the sport's own vocabulary.
# An event's presence does not imply a player market exists.
LEAGUES = {
    "nba": ("BASKETBALL", ("NBA",)), "nfl": ("FOOTBALL", ("NFL",)),
    "nhl": ("ICE_HOCKEY", ("NHL",)), "wnba": ("BASKETBALL", ("WNBA",)),
    "cbb": ("BASKETBALL", ("NCAAB",)), "cfb": ("FOOTBALL", ("NCAAF",)),
    "mlb": ("BASEBALL", ("MLB",)), "tennis": ("TENNIS", ("ATP", "WTA")),
    "soccer": ("SOCCER", ("EPL", "La Liga", "MLS", "Serie A", "Bundesliga", "Ligue 1")),
}
LEAGUE_IDS = {"EPL": "eng.1", "La Liga": "esp.1", "MLS": "usa.1", "Serie A": "ita.1",
              "Bundesliga": "ger.1", "Ligue 1": "fra.1"}
BASKETBALL = {k: v[0] for k, v in nv.STATS["nba"].items()}
BASKETBALL.update(TURNOVERS="turnovers")
FOOTBALL = {k: v[0] for k, v in nv.STATS["nfl"].items()}
FOOTBALL.update(LONGEST_RECEPTION="longest_reception", LONGEST_RUSH="longest_rush",
                LONGEST_COMPLETION="longest_completion", KICKING_POINTS="kicking_points",
                FIELD_GOALS_MADE="field_goals")
STATS = {
    "nba": BASKETBALL, "wnba": BASKETBALL, "cbb": BASKETBALL,
    "nfl": FOOTBALL, "cfb": FOOTBALL,
    "nhl": {"PLAYER_GOALS": "goals", "SHOTS_ON_GOAL": "shots_on_goal", "SAVES": "saves",
            "POINTS": "points", "ASSISTS": "assists", "POWER_PLAY_POINTS": "power_play_points",
            "FIRST_GOAL_SCORER": "first_goal_scorer"},
    "soccer": {"PLAYER_GOALS": "goals", "SHOTS_ON_TARGET": "shots_on_target", "SAVES": "saves",
               "GOALS_ASSISTS": "goals_assists", "ASSISTS": "assists", "FOULS": "fouls"},
    "tennis": {"PLAYER_ACES": "aces", "PLAYER_GAMES_WON": "games_won"},
    "mlb": {"PITCHER_STRIKEOUTS": "pitcher_strikeouts", "HOME_RUNS": "home_runs",
            "TOTAL_BASES": "total_bases", "RBIS": "rbi", "HITS": "hits",
            "HITS_RUNS_RBIS": "hits_runs_rbi", "PITCHER_OUTS": "pitcher_outs",
            "RUNS": "runs", "EARNED_RUNS": "earned_runs", "HITS_ALLOWED": "hits_allowed",
            "BATTING_STRIKEOUTS": "batter_strikeouts", "BATTING_WALKS": "batter_walks",
            "STOLEN_BASES": "stolen_bases"},
}
# all-props-1222: these books usually rest a bid on one side only. That bid is a real ask for the other side (1 - bid), so the line is
# kept with one price; the side nobody bids against has none. NBA / NFL keep the two-sided rule (their rows have a budget).
ONE_SIDED = ("nhl", "soccer")
SLOTS = {s: {} for s in LEAGUES}
GATE = {"after": 0, "running": False}
STARTED = False


def enabled():
    return (os.environ.get("SCOUT_BOOK_NOVIG", "1") == "1" and
            os.environ.get("SCOUT_RESEARCH_1220") != "0" and os.getenv("SCOUT_PRICE_COMPARISON") != "0")


def keep_on():
    """SCOUT_PRICE_ROWS_KEEP=0: one failed read drops the prices of the read before it at once, as before 23 December."""
    return os.environ.get("SCOUT_PRICE_ROWS_KEEP", "1").strip().lower() not in ("0", "false", "off", "no")


def arm():
    """Invoked at web-service startup only. Offline test servers never poll."""
    global STARTED
    STARTED = True


def running():
    return STARTED and enabled()


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


class Failure(Exception):
    def __init__(self, code, delay=0):
        super().__init__(code)
        self.code = code
        self.delay = delay


def _date(headers, now):
    try:
        dt = parsedate_to_datetime(headers.get("Date", ""))
        stamp = dt.timestamp() if dt.tzinfo is not None else None
        age = int(headers.get("Age", 0))
    except (ValueError, TypeError, OverflowError, AttributeError, OSError):
        raise Failure("clock") from None
    if stamp is None or stamp > now + 10 or age < 0 or age >= TTL or now - stamp >= TTL:
        raise Failure("clock")
    return min(stamp, now - age)


def _download(resource, params, limit):
    import requests
    import book_providers

    if time.monotonic() >= limit:
        raise Failure("budget")
    headers = {"Accept": "application/json", "User-Agent": "PropGrader/1.0 (+https://propsgrader.com)"}
    with requests.get(ROOT + resource, params=params, headers=headers, allow_redirects=False, stream=True,
                      timeout=(3, 4)) as r:
        if r.status_code != 200:
            delay = book_providers._retry_after(r.headers.get("Retry-After")) or 0
            if not math.isfinite(delay):
                delay = 21600
            raise Failure("http_" + str(r.status_code), delay)
        at = _date(r.headers, time.time())
        if r.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            raise Failure("not_json")
        buf = bytearray()
        for chunk in r.iter_content(65536):
            if len(buf) + len(chunk) > PAGE_BYTES:
                raise Failure("page_bytes")
            if time.monotonic() >= limit:
                raise Failure("budget")
            buf.extend(chunk)
        return json.loads(buf, parse_float=Decimal, object_pairs_hook=nv._unique_object,
                          parse_constant=nv._invalid_constant), at


def _read(group, resource, fetch, deadline):
    params = {"limit": 5000}
    if resource == "markets":
        params.update(eventStatus="OPEN_PREGAME",
                      league=",".join(sorted({lg for leagues in group.values() for lg in leagues})),
                      marketType=",".join(sorted({k for s in group for k in STATS[s]})))
    rows, stamps, used = [], [], set()
    for _ in range(MAX_PAGES):
        if time.monotonic() >= deadline:
            raise Failure("budget")
        doc, stamp = fetch(resource, params.copy(), deadline)
        if (not isinstance(doc, dict) or not isinstance(doc.get("items"), list) or len(doc["items"]) > 5000
                or any(doc.get(k) for k in ("hasMore", "nextPageToken", "nextCursor"))):
            raise Failure("invalid_page")
        stamps.append(stamp)
        rows.extend(doc["items"])
        if "next" not in doc or doc["next"] is None:
            return rows, min(stamps)
        nxt = doc["next"]
        if not isinstance(nxt, str) or not 0 < len(nxt) <= 4096 or nxt in used:
            raise Failure("cursor")
        used.add(nxt)
        params["after"] = nxt
    raise Failure("incomplete")


@dataclass(frozen=True)
class Contract:
    fixture: str
    name: str
    stat: str
    line: float
    market_id: str
    over: float | None                  # None = nobody bids against that side now (ONE_SIDED leagues)
    under: float | None


def _grid(bid):
    # Novig's three-band tick grid, including 0.050 and 0.950.
    step = "0.001" if min(bid, 1-bid) <= Decimal("0.050") else "0.005"
    return bid % Decimal(step) == 0


def _fixtures(events, sport, now):
    if sport in nv.SPORTS:
        return nv.event_index(events, sport, datetime.fromtimestamp(now, timezone.utc))[0]
    ids = nv.unique(events, "eventId")
    fixtures = {}
    for e in events:
        try:
            eid = nv.ident(e["eventId"])
            family, leagues = LEAGUES[sport]
            if (ids[eid] != 1 or not e.keys() <= nv.EVENT_FIELDS or e["league"] not in leagues
                    or e["sport"] != family or e["status"] != "OPEN_PREGAME"):
                continue
            start = nv.kickoff(e["startsTs"])
            sep = r" @ | vs\.? " if sport == "tennis" else r" @ "
            pair = tuple(re.split(sep, e["description"]))
            if (start.timestamp() <= now or len(pair) != 2 or any(not x.strip() for x in pair)
                    or pair[0].casefold() == pair[1].casefold()):
                continue
            fixtures[eid] = (pair, start)
        except (TypeError, AttributeError, OSError, KeyError, OverflowError, ValueError):
            continue
    return fixtures


def _key(m, sport):
    # Reuse the offline audit's field, strike, void and protection checks,
    # including its deliberate exclusion of binary scorer propositions.
    return nv.market_key(m, sport, stats=STATS)


def _scorer(m):
    """A yes / no scorer market in the shape of the numbered ones: Yes = Over 0.5, No = Under 0.5. Anything else is left alone."""
    if m.get("marketType") != "FIRST_GOAL_SCORER":
        return m
    name, _, kind = m["description"].rpartition(" ")
    sides = {"YES": ("OVER", "Yes", "Over 0.5"), "NO": ("UNDER", "No", "Under 0.5")}
    if (kind != "FIRST_GOAL_SCORER" or m["strike"] != "0" or not isinstance(m["outcomes"], list)
            or [(o["side"], o["name"]) for o in m["outcomes"]] not in ([("YES", "Yes"), ("NO", "No")], [("NO", "No"), ("YES", "Yes")])):
        raise ValueError("scorer")
    return dict(m, strike="0.5", description=f"{name} 0.5 {kind}",
                outcomes=[dict(o, side=sides[o["side"]][0], name=sides[o["side"]][2]) for o in m["outcomes"]])


def _asks(m, strike, outcomes, sport):
    """(over ask, under ask): 1 - the opposite side's resting bid; a side nobody bids against is None (ONE_SIDED leagues only)."""
    from scout_flags import all_props
    rested = [o for o in m["outcomes"] if o.get("bid") is not None]
    if len(rested) == 1 and len(m["outcomes"]) == 2 and sport in ONE_SIDED and all_props.on():
        # every rule of the two-sided check, on the side that has a bid; the missing one stands in as the smallest bid there is
        whole = dict(m, outcomes=[o if o.get("bid") is not None else dict(o, bid={"price": "0.001", "qty": 100}) for o in m["outcomes"]])
        bids = {k: v for k, v in nv.check_bids(whole, strike, outcomes).items() if k == rested[0]["side"]}
    else:
        bids = nv.check_bids(m, strike, outcomes)
    if not all(isinstance(o["bid"]["price"], str) for o in rested) or not all(_grid(p) for p in bids.values()):
        raise ValueError("price")
    return (float(1 - bids["UNDER"]) if "UNDER" in bids else None), (float(1 - bids["OVER"]) if "OVER" in bids else None)


def _index_markets(markets):
    ids = nv.unique(markets, "marketId")
    outcomes = nv.unique((o for m in markets if isinstance(m, dict) and isinstance(m.get("outcomes"), list)
                          for o in m["outcomes"]), "outcomeId")
    by_event = defaultdict(list)
    other = []
    for m in markets:
        eid = m.get("eventId") if isinstance(m, dict) else None
        if isinstance(eid, str):
            by_event[eid].append(m)
        else:
            other.append(m)
    return ids, outcomes, by_event, other


def parse(sport, events, markets, observed, now, _indexed=None):
    """Isolate a complete response. Ambiguity never selects an arbitrary row."""
    if not 0 <= now - observed < TTL:
        raise Failure("clock")
    fixtures = _fixtures(events, sport, now)
    if _indexed is None:
        ids = nv.unique(markets, "marketId")
        outcomes = nv.unique((o for m in markets if isinstance(m, dict) and isinstance(m.get("outcomes"), list)
                              for o in m["outcomes"]), "outcomeId")
        scan = markets
    else:
        ids, outcomes, by_event, other = _indexed
        scan = [m for eid in fixtures for m in by_event.get(eid, ())] + other
    keys, contracts = Counter(), {}
    for m in scan:
        try:
            m = _scorer(m)
            key = _key(m, sport)
            eid, name, stat, strike = key
            if eid not in fixtures:
                continue
            keys[key] += 1
            if ids[nv.ident(m["marketId"])] != 1 or nv.kickoff(m["startsTs"]) != fixtures[eid][1]:
                continue
            contracts[key] = Contract(eid, name, stat, float(strike), m["marketId"], *_asks(m, strike, outcomes, sport))
        except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, OSError, OverflowError):
            continue
    return {"at": observed, "fixtures": fixtures,
            "competitions": {e["eventId"]: e["league"] for e in events if isinstance(e, dict)
                             and isinstance(e.get("eventId"), str) and e["eventId"] in fixtures},
            "quotes": tuple(c for k, c in contracts.items() if keys[k] == 1)}


def health():
    now = time.time()
    with LOCK:
        out = {}
        for sport, v in SLOTS.items():
            data = v.get("data") or {}
            at = data.get("at")
            fresh = at is not None and 0 <= now - at < TTL
            state = "ok" if fresh else "failing" if v.get("fail") else "stale" if at else "starting"
            out[sport] = {"state": state, "at": _iso(at) if at else None, "count": len(data["quotes"]) if fresh else 0,
                          "error": v.get("reason"), "retry_in_s": round(max(0, GATE["after"]-now, v.get("next", 0)-now))}
        return out


def _events(events, now):
    """Map open leagues from the catalog, including quiet/off-season boards."""
    active = defaultdict(set)
    for event in events:
        try:
            if event["status"] != "OPEN_PREGAME" or nv.kickoff(event["startsTs"]).timestamp() <= now:
                continue
            for sport, (family, leagues) in LEAGUES.items():
                if event["sport"] == family and event["league"] in leagues:
                    active[sport].add(event["league"])
        except (KeyError, TypeError, ValueError, OSError, OverflowError):
            continue
    return active


def _groups(active):
    # A dedicated page budget for dense primary slates. The light leagues share
    # one scoped query; separate them on a page limit, never publish a partial page.
    groups = [("nba",), ("nfl",), ("nhl", "soccer"), ("cbb", "cfb", "mlb", "wnba", "tennis")]
    for batch in groups:
        current = tuple(s for s in batch if active.get(s))
        if current:
            yield current


def _swap(sports, data, error, now):
    with LOCK:
        for sport in sports:
            if sport in data:
                SLOTS[sport] = {"data": data[sport], "next": now + POLL, "fail": 0}
            else:
                n = SLOTS[sport].get("fail", 0) + 1
                delay = max(error.delay, min(3600, POLL * 2 ** min(5, n-1)))
                if error.code == "budget" and keep_on():
                    delay = 30 if n == 1 else POLL      # our own clock ran out, nobody refused: once more soon, then the ordinary turn
                held = SLOTS[sport].get("data")
                if error.code in ("http_401", "http_403"):
                    delay = max(delay, 21600)
                if error.code in ("http_401", "http_403", "http_429") or error.delay:
                    GATE["after"] = max(GATE["after"], now + max(240, delay))
                if error.code in ("http_401", "http_403"):
                    for v in SLOTS.values():
                        v.pop("data", None)
                    held = None
                # Never roll a previously seen quote into a new observation.
                SLOTS[sport] = {"next": now + delay, "fail": n, "reason": error.code}
                if held and keep_on():
                    SLOTS[sport]["data"] = held         # its own read time: snapshot() ends it TTL s after that, no later


def tick(fetch=None, clock=time.time):
    """One bounded poll in the existing server reader. No fan-out per member."""
    if not running():
        return
    now = clock()
    with LOCK:
        if GATE["running"] or GATE["after"] > now:
            return
        due = {s for s, v in SLOTS.items() if v.get("next", 0) <= now}
        if not due:
            return
        GATE["running"] = True
    deadline = time.monotonic() + WINDOW
    try:
        try:
            events, et = _read((), "events", fetch or _download, deadline)
            active = _events(events, clock())
        except Exception as exc:
            _swap(due, {}, exc if isinstance(exc, Failure) else Failure("read_failed"), clock())
            return
        inactive = due.difference(active)
        empty = {s: {"at": et, "fixtures": {}, "quotes": (), "competitions": {}} for s in inactive}
        _swap(inactive, empty, None, clock())
        batches = list(_groups({s: active[s] for s in due if s in active}))
        while batches:
            group = batches.pop(0)
            if keep_on() and threading.current_thread().name == "novig-quotes":
                # This reader's own thread holds nobody up: each group gets the whole window, so a slow NBA list neither ends half-read
                # nor takes the NFL's turn. The pages of a poll are the same.
                deadline = time.monotonic() + WINDOW
            if time.monotonic() >= deadline:
                break
            try:
                subset = {s: active[s] for s in group}
                markets, mt = _read(subset, "markets", fetch or _download, deadline)
                indexed = _index_markets(markets) if len(group) > 1 else None
                data = {s: parse(s, events, markets, min(et, mt), clock(), _indexed=indexed) for s in group}
                _swap(group, data, None, clock())
                del markets
            except Exception as exc:
                error = exc if isinstance(exc, Failure) else Failure("read_failed")
                if error.code == "incomplete" and len(group) > 1:
                    batches.extend((s,) for s in group)
                    continue
                _swap(group, {}, error, clock())
                if error.code in ("http_401", "http_403", "http_429") or error.delay:
                    break
    finally:
        with LOCK:
            GATE["running"] = False
            GATE["after"] = max(GATE["after"], clock() + 10)


def snapshot(sport, now):
    if not enabled():
        return
    with LOCK:
        slot = SLOTS.get(sport) or {}
        data = slot.get("data")
    if data and 0 <= now - data["at"] < TTL and data["quotes"]:
        return data


def offers(sport, now, data=None):
    data = data or snapshot(sport, now)
    if not data or not enabled() or not 0 <= now - data["at"] < TTL:
        return ()
    out = []
    for c in data["quotes"]:
        teams, start = data["fixtures"][c.fixture]
        label = data["competitions"].get(c.fixture)
        q = {"sport": sport, "book": "novig", "source_id": c.market_id,
             "player": c.name, "teams": teams, "start": start.timestamp(),
             "stat": c.stat, "period": "full_game", "line": c.line, "kind": "ask",
             "over": c.over, "under": c.under, "seen": data["at"],
             "expires": min(data["at"] + TTL, start.timestamp())}
        if sport in ("nba", "nfl", "nhl", "mlb", "wnba"):
            q["ordered"] = True
        if sport == "tennis":
            if label not in ("ATP", "WTA"):
                continue
            q["competition"] = label.lower()
        if sport == "soccer":
            # Regulation-only settlement must not be paired with knockout ET.
            if label not in LEAGUE_IDS:
                continue
            q.update(competition=LEAGUE_IDS[label], period="regulation")
        out.append(q)
    return out
