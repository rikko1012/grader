"""Display-only, already scheduled Kalshi and Polymarket player markets for NHL, WNBA and MLB.

The only writer is a successful *shared* games pass, after the player, game and other existing work.
One replaced game sweep normally reads 9+ series. It spends one slot on the NBA/NFL mixed batch and
at most one here, with the same cross-process gate and no retries. No GET, board or matcher can fetch.
Never infer the game time from the exchange's occurrence or expiration dates. Do not use quotes to
price a pick, compare settlement rules, forecast, track a bet or run an alert.

Series scope reviewed on the operator's own listings. Examples (not used as a data feed):
 https://kalshi.com/markets/kxnhlpts/pro-hockey-points/kxnhlpts-26dec16sjvgk
 https://kalshi.com/markets/kxnhlast/pro-hockey-assists/kxnhlast-26dec19utaedm
 https://kalshi.com/markets/kxnhlgoal/nhl-goalscorer/kxnhlgoal-26dec20phibos
 https://kalshi.com/markets/kxnhlsave/goaltender-saves/kxnhlsave-26dec18seapit
 https://kalshi.com/markets/kxmlbks/pro-baseball-strikeouts/kxmlbks-26jul211905pitnyy
 https://kalshi.com/markets/kxmlbhit/pro-baseball-hits/kxmlbhit-26jul181610balhou
 https://kalshi.com/markets/kxmlbhr/pro-baseball-home-runs/kxmlbhr-26jul261410athmin
 https://kalshi.com/markets/kxmlbrbi/pro-baseball-rbis/kxmlbrbi-26jul111905kcbal
 https://kalshi.com/markets/kxmlbtb/pro-baseball-total-bases/kxmlbtb-26jul211940sfkc
 WNBA has the existing sports.kalshi.SERIES allow-list (PTS, REB, AST, 3PT).
 These thresholds are for an individual in one game. The source may settle non-participation
 at a fair price. MLB strikeouts require the pitcher to start and pitch, and batter series can
 require a start and plate appearance. Kalshi YES and NO are separate asks. Neither is a prediction.

Polymarket's verified WNBA player O/U and MLB pitcher strikeout / H+R+RBI contracts:
 https://polymarket.com/teams/wnba/las-vegas-aces
 https://polymarket.com/event/mlb-tb-nyy-2026-10-07/mlb-tb-nyy-2026-10-07
 https://polymarket.com/sports/mlb/mlb-nym-nyy-2026-09-11
Only full-game, two-outcome contracts. The opposite ask is one minus the first token's bid,
as in sports.books.sources. MLB non-starting pitchers can settle 50/50, while batter and
basketball non-participation can settle to Under. These prices have no common settlement model.
"""
from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sports import kalshi, kalshi_pace as pace, kalshi_window, net, polymarket
from sports.books import ledger
from sports.identity import parse_game
from sports.new_sports import discover, identity, member
from sports.new_sports.archive import save

SERIES = {
    "nhl": {"KXNHLPTS": "points", "KXNHLAST": "assists", "KXNHLGOAL": "goals", "KXNHLSAVE": "saves"},
    "wnba": {s: kalshi.SERIES["wnba"][s] for s in ("KXWNBAPTS", "KXWNBAREB", "KXWNBAAST", "KXWNBA3PT")},
    "mlb": {"KXMLBKS": "pitcher_strikeouts", "KXMLBHIT": "hits", "KXMLBHR": "home_runs",
            "KXMLBRBI": "rbi", "KXMLBTB": "total_bases"},
}
SOURCE = {"wnba": "espn", "nhl": "nhl", "mlb": "mlb"}
MAX_ROWS, MAX_BYTES, TTL = 1200, 750_000, 900
TICKER = re.compile(r"([A-Z0-9]{4,20}-[0-9A-Z]{11,20})-([A-Z0-9]{4,68})-([1-9]\d{0,3})")
TITLE = re.compile(r"([^:]{3,96}): ([1-9]\d{0,3})\+")
STATE = "kalshi-player-window-v1.json"
POLY = {"wnba": "10105", "mlb": "3"}
POLY_STATS = {"wnba": ("points", "assists", "rebounds"), "mlb": ("pitcher_strikeouts", "hits_runs_rbi")}
EVENT_SLUG = re.compile(r"(wnba|mlb)-([a-z]{2,4})-([a-z]{2,4})-(\d{4}-\d{2}-\d{2})(?:-player-props)?")
PM_TITLE = re.compile(r"([^:]{3,96}): (Points|Assists|Rebounds) O/U (\d{1,3}\.5)")
PM_BASEBALL = re.compile(
    r'resolve to "Over" if ([^:"\n]{3,96}) records more than (\d{1,3}\.5) '
    r'(strikeouts|combined hits, runs, and RBIs) during the game\.', re.I)
KEYS = {"sport", "book", "source_id", "player", "team", "teams", "start", "stat", "period", "line",
        "kind", "seen", "expires", "over", "under"}


def _on():
    return os.getenv("SCOUT_SUPPLEMENTAL_EXCHANGES", "1") == "1" and pace.player_window()


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _time(x):
    return identity.instant(x).timestamp()


def _dollars(x):
    try:
        v = float(x)
        return v if not isinstance(x, bool) and 0 < v < 1 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _file(path):
    try:
        with path.open("rb") as stream:
            body = stream.read(MAX_BYTES + 1)
        if len(body) <= MAX_BYTES:
            doc = json.loads(body)
            if isinstance(doc, dict) and doc.get("schema") == 1:
                return doc
    except FileNotFoundError:
        return {}
    raise ValueError("invalid saved exchange document")


def _verified(r, sport, now):
    if not isinstance(r, dict) or set(r) - {"price_only"} != KEYS or r.get("price_only", True) is not True or r.get("sport") != sport or not _number(r["line"]):
        return False
    if r["book"] == "kalshi":
        t = TICKER.fullmatch(r.get("source_id") or "")
        if (not t or SERIES[sport].get(t[1].split("-")[0]) != r.get("stat") or not r.get("stat")
                or r["line"] != int(t[3]) - .5):
            return False
    elif r["book"] == "polymarket":
        if (r["stat"] not in POLY_STATS.get(sport, ()) or r["line"] <= 0 or r["line"] % 1 != .5
                or not re.fullmatch(sport + r"-[a-z0-9-]{18,230}", r["source_id"])):
            return False
    else:
        return False
    teams, player = r.get("teams"), r.get("player")
    if (not isinstance(teams, list) or len(teams) != 2 or not all(re.fullmatch(r"[A-Z]{2,4}", k) for k in teams)
            or len(set(teams)) != 2 or r.get("team") not in teams or not isinstance(player, str)
            or len(player.split()) < 2 or len(player) > 96 or r.get("kind") != "ask" or r.get("period") != "full_game"):
        return False
    seen, expires, start = r["seen"], r["expires"], r["start"]
    prices = [r[k] for k in ("over", "under") if r[k] is not None]
    return (all(_number(v) for v in (seen, expires, start, r["line"])) and seen <= now < expires <= start
            and expires <= seen + TTL
            and bool(prices) and all(_number(p) and 0 < p < 1 for p in prices)
            and (len(prices) == 1 or sum(prices) >= 1 - 1e-9))


_STREAM = {}                            # sport -> (made at, {source_id: row}, {ticker: closed at}); the schedule and rosters -> read again every 5 minutes


def _streamed(sport, now, rows):
    """Kalshi's live stream (sports/kalshi_feed.py) beside the saved rows: the same markets through the same _quote, each at the moment its
    own price arrived. The saved rows can carry a letter, so the stream neither moves nor removes one: it only fills in where no saved row
    is current, marked price_only. With SPORTS_KALSHI_FEED_GRADES=1 the newer reading of a contract is kept instead, and one the
    stream saw close, or whose newest state is no valid price, leaves. The saved file is not touched."""
    from price_contracts import kalshi_contract
    from sports import kalshi_feed
    if not (kalshi_feed.on() and kalshi_feed.keyed()):          # no key: a store left from before is not read, nor what was read of it
        return rows
    made, live, listed, catalog, ended = _STREAM.get(sport) or (0, {}, 0, None, {})
    if not 0 <= now - made < 30:
        live, ended, markets = {}, kalshi_feed.closed(now), []
        for m in kalshi_feed.read((sport,), now, TTL)[1]:
            if not m.get("title"):
                continue                                        # just listed: the public list names it in a while
            if kalshi_contract.read(m, m["series"], now)[0] is None:
                ended[m["ticker"]] = max(m["seen"], ended.get(m["ticker"], 0))
            else:
                markets.append(m)
        if markets and not 0 <= now - listed < 300:
            listed, catalog = now, _catalog(sport, now)
        for event in kalshi_feed.events(markets):
            series, parent = event["series_ticker"], event["event_ticker"]
            hits = catalog[0].get(parent[len(series) + 1:], []) if series in SERIES[sport] else []
            pair = parse_game(event["sub_title"])
            if len(hits) != 1 or pair not in ((None, None), (hits[0][3], hits[0][4])):
                continue
            for m in event["markets"]:
                try:
                    row = _quote(m, parent, hits[0], catalog[1], series, m["seen"])
                except (ValueError, TypeError, KeyError, AttributeError):
                    continue
                if row:
                    closes = kalshi_contract.epoch(m.get("close_time"))
                    live[row["source_id"]] = dict(row, expires=min(row["expires"], closes)) if closes else row
        _STREAM[sport] = now, live, listed, catalog, ended
    if ended and kalshi_feed.grades_on():
        rows = [r for r in rows if r.get("book") != "kalshi" or ended.get(r["source_id"], 0) < r["seen"]]
    if not live:
        return rows
    if not kalshi_feed.grades_on():
        have = {r["source_id"] for r in rows if _verified(r, sport, now)}
        return rows + [dict(r, price_only=True) for k, r in live.items() if k not in have][:max(0, MAX_ROWS - len(rows))]
    kept = [r for r in rows if not (r["source_id"] in live and live[r["source_id"]]["seen"] >= r["seen"])]
    have = {r["source_id"] for r in kept}
    return (kept + [r for k, r in live.items() if k not in have])[:MAX_ROWS]


def offers(sport, now, stream=True):
    """Bounded read-only public market data for the sports service sidecar. No cache initialization or I/O writes.
    stream=False: the saved rows alone, for collect(), which writes them back: a streamed price is never saved among them."""
    if not _on() or sport not in SERIES or not _number(now) or not member.member_on(sport):
        return []
    try:
        rows = _file(member._default_root() / sport / STATE).get("rows") or []
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            return []
        try:
            rows = _streamed(sport, now, rows) if stream else rows
        except Exception:                               # noqa: BLE001 - the saved rows do not depend on the stream
            pass
        filled = {r["source_id"] for r in rows if r.get("price_only")}
        rows = [r for r in rows if r.get("price_only") or r["source_id"] not in filled]      # an expired saved row and its streamed price
        counts = Counter(r["source_id"] for r in rows)
        return [r for r in rows if counts[r["source_id"]] == 1 and _verified(r, sport, now)]
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return []


def _catalog(sport, now):
    """Use official six-hour schedules/rosters already saved by the new-sports collector, never network lookups."""
    directory = member._default_root() / sport
    events, people = discover.load(directory, datetime.fromtimestamp(now, timezone.utc).isoformat())
    by_team = defaultdict(list)
    prefix = f"{sport}:{SOURCE[sport]}:"
    for p in people:
        if (p.get("sport") == sport and str(p.get("id", "")).startswith(prefix)
                and 0 <= now - _time(p["observed_at"]) < 21600 and len(p["name"].split()) >= 2):
            by_team[str(p["team_id"])].append(p)
    games = defaultdict(list)
    for e in events:
        if (e.get("sport") != sport or e.get("source") != SOURCE[sport] or not e["id"].startswith(prefix)
                or e.get("status") != "scheduled" or not 0 <= now - _time(e["observed_at"]) < 21600
                or len(e["teams"]) != 2 or not now < _time(e["start"]) <= now + 48 * 3600):
            continue
        pair = e["teams"]
        if str(pair[0]["id"]) == str(pair[1]["id"]):
            continue
        et = identity.instant(e["start"]).astimezone(ZoneInfo("America/New_York"))
        tag = et.strftime("%y%b%d" + ("%H%M" if sport == "mlb" else "")).upper()
        # NHL/MLB schedules are ordered. An ESPN competition may list the home side first.
        for a, b in ([pair, pair[::-1]] if sport == "wnba" else [pair]):
            for away in _codes(e, a):
                for home in _codes(e, b):
                    if away != home:
                        games[tag + away + home].append((e, a, b, away, home))
    return games, by_team


def _codes(event, team):
    order = team.get("aliases") or []
    if not order or not re.fullmatch(r"[A-Z]{2,4}", order[0]):
        return set()
    return {v for v in order if re.fullmatch(r"[A-Z]{2,4}", v)} | (
        {"TB"} if event["sport"] == "nhl" and str(team["id"]) == "14" and order[0] == "TBL" else set())


def _person(teams, codes, people, name, segment):
    matches = []
    for team, code in zip(teams, codes):
        if not segment.startswith(code):
            continue
        for player in people.get(str(team["id"]), []):
            names = [player["name"], *player.get("aliases", [])]
            if not any(identity.key(v) == identity.key(name) for v in names):
                continue
            token = segment[len(code):]
            parts = name.split()
            expected = identity.key(parts[0][:1] + "".join(parts[1:])).upper()
            if not re.fullmatch(re.escape(expected) + r"\d{0,3}", token):
                continue
            jersey = player.get("context", {}).get("jersey")
            if jersey is not None and token[len(expected):] and token[len(expected):] != str(jersey):
                continue
            matches.append((team["aliases"][0], player))
    return matches[0] if len(matches) == 1 else (None, None)


def _quote(m, parent, game, people, series, now):
    e, a, b, away, home = game
    sport = e["sport"]
    t = TICKER.fullmatch(m.get("ticker") or "")
    title = TITLE.fullmatch(m.get("yes_sub_title") or "")
    if (not t or not title or m.get("event_ticker") != parent or t[1] != parent or t[3] != title[2]
            or m.get("market_type") != "binary" or m.get("status") != "active" or m.get("result")
            or m.get("strike_type") != "greater" or not _number(m.get("floor_strike"))
            or m["floor_strike"] != int(t[3]) - .5 or _time(m["open_time"]) > now):
        return None
    team, player = _person([a, b], [away, home], people, title[1], t[2])
    if not player:
        return None
    stat = SERIES[sport][series]
    if (sport == "nhl" and stat == "saves" and player.get("role") != "G"
            or stat == "pitcher_strikeouts" and player.get("role") not in ("P", "SP", "RP")):
        return None
    start = _time(e["start"])
    expires = min(now + TTL, start, _time(m["close_time"]), _time(e["observed_at"]) + 21600,
                  _time(player["observed_at"]) + 21600)
    prices = {}
    for key, side in (("over", "yes"), ("under", "no")):
        ask = _dollars(m.get(side + "_ask_dollars"))
        size = m.get(side + "_ask_size_fp")
        prices[key] = ask if size is None or float(size) > 0 else None
    r = dict(sport=sport, book="kalshi", source_id=t[0], player=player["name"], team=team,
             teams=[a["aliases"][0], b["aliases"][0]], start=start, stat=stat, period="full_game",
             line=m["floor_strike"], kind="ask", seen=now, expires=expires, **prices)
    return r if _verified(r, sport, now) else None


def _parse(doc, sport, series, catalog, now):
    if (not isinstance(doc, dict) or not isinstance(doc.get("events"), list) or doc.get("cursor")
            or len(doc["events"]) > 200 or series not in SERIES[sport]):
        raise ValueError("incomplete supplemental series")
    games, people = catalog
    rows, seen = [], set()
    for event in doc["events"]:
        parent = event["event_ticker"]
        if (not parent.startswith(series + "-") or event["series_ticker"] != series or parent in seen
                or not isinstance(event.get("markets"), list)):
            raise ValueError("unexpected supplemental event")
        seen.add(parent)
        hits = games.get(parent[len(series) + 1:], [])
        if len(hits) != 1:
            continue
        _, _, _, away, home = hits[0]
        pair = parse_game(event.get("sub_title"))
        if pair != (None, None) and pair != (away, home):
            continue
        for m in event["markets"]:
            ticker = m["ticker"]
            if ticker in seen or m.get("event_ticker") != parent or not ticker.startswith(parent + "-"):
                raise ValueError("unexpected supplemental market")
            seen.add(ticker)
            row = _quote(m, parent, hits[0], people, series, now)
            if row:
                rows.append(row)
    return rows


def _poly_get(sport, now):
    """One small upcoming-event page, charged to the existing Polymarket ledger. Never queue or retry here."""
    if net.holds().get("gamma-api.polymarket.com", 0) > now:
        raise ValueError("polymarket hold")
    url = polymarket.API + "/events"
    ok, _ = ledger.reserve("polymarket", 1., "/events", wait_s=0.)
    if not ok:
        raise ValueError("polymarket budget")
    def utc(delta):
        return datetime.fromtimestamp(now + delta, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    params = {"series_id": POLY[sport], "active": "true", "closed": "false", "limit": 10,
              "order": "endDate", "ascending": "true", "end_date_min": utc(0), "end_date_max": utc(48 * 3600)}
    try:
        response = net.get(url, params=params, max_bytes=6_000_000, tries=1, timeout=12)
    except net.HttpError as exc:
        if not exc.held:
            ledger.report("polymarket", exc.status)
        raise
    ledger.report("polymarket", response.status_code)
    return response.json()


def _prop_terms(sport, m):
    """Refuse a game/team total even if its title looks like a player's O/U."""
    kind = m.get("sportsMarketType")
    question = m.get("question") or ""
    outcomes = m.get("outcomes")
    if isinstance(outcomes, str):
        outcomes = json.loads(outcomes)
    if sport == "wnba":
        parsed = PM_TITLE.fullmatch(question)
        if (not parsed or outcomes != ["Yes", "No"] or parsed[2].lower() != kind
                or kind not in POLY_STATS[sport] or re.search(
                    r"\b(?:quarter|half|regulation only|first period)\b", m.get("description") or "", re.I)):
            return None
        return parsed[1], kind, float(parsed[3])
    if sport != "mlb" or outcomes != ["Over", "Under"] or not isinstance(kind, str):
        return None
    terms = " ".join((m.get("description") or "").split())
    parsed = PM_BASEBALL.search(terms)
    if not parsed or "entire game including all extra innings" not in terms.lower():
        return None
    name, threshold, stat = parsed.groups()
    stated = re.fullmatch(r"([^:\n]+): ([^:\n]+) O/U (\d{1,3}\.5)", question)
    if (not stated or identity.key(stated[1]) != identity.key(name) or stated[3] != threshold or
            f'resolve to "Under" if {name} records less than {threshold} {stat} during the game.' not in terms):
        return None
    if stat.lower() == "strikeouts":
        if (not re.fullmatch(r"(?:baseball_)?(?:pitcher_)?strikeouts", kind) or "starting pitcher" not in terms.lower()
                or identity.key(stated[2]) not in ("strikeouts", "pitcherstrikeouts")):
            return None
        return name, "pitcher_strikeouts", float(threshold)
    if (not re.fullmatch(r"(?:baseball_)?(?:player_)?hits_runs_rbis?", kind)
            or identity.key(stated[2]) not in ("hitsrunsrbis", "hitsrunsrbi")):
        return None
    return name, "hits_runs_rbi", float(threshold)


def _poly_row(sport, slug, m, catalog, now):
    if (m.get("active") is not True or m.get("closed") is not False or m.get("acceptingOrders") is not True
            or m.get("archived") or m.get("enableOrderBook") is False or m.get("negRisk")
            or not isinstance(m.get("slug"), str) or not m["slug"].startswith(slug[0].removesuffix("-player-props") + "-")):
        return None
    terms = _prop_terms(sport, m)
    if not terms or not _number(m.get("line")) or terms[2] != m["line"]:
        return None
    bid, ask = _dollars(m.get("bestBid")), _dollars(m.get("bestAsk"))
    if not bid or not ask or not 0 < round(ask - bid, 6) <= polymarket.MAX_SPREAD:
        return None
    start = identity.instant(m["gameStartTime"])
    et = start.astimezone(ZoneInfo("America/New_York"))
    if et.date().isoformat() != slug[4] or start.timestamp() <= now:
        return None
    tag = et.strftime("%y%b%d" + ("%H%M" if sport == "mlb" else "")).upper() + (slug[2] + slug[3]).upper()
    games, people = catalog
    hits = games.get(tag, [])
    if len(hits) != 1:
        return None
    e, a, b, _, _ = hits[0]
    if start.timestamp() != _time(e["start"]) or not all(people.get(str(t["id"])) for t in (a, b)):
        return None
    name, stat, line = terms
    matching = [(team["aliases"][0], p) for team in (a, b) for p in people[str(team["id"])]
                if any(identity.key(v) == identity.key(name) for v in [p["name"], *p.get("aliases", [])])]
    if len(matching) != 1:
        return None
    team, player = matching[0]
    if stat == "pitcher_strikeouts" and player.get("role") not in ("P", "SP", "RP"):
        return None
    expires = min(now + TTL, start.timestamp(), _time(m["endDate"]) if m.get("endDate") else start.timestamp(),
                  _time(e["observed_at"]) + 21600, _time(player["observed_at"]) + 21600)
    row = dict(sport=sport, book="polymarket", source_id=m["slug"], player=player["name"], team=team,
               teams=[a["aliases"][0], b["aliases"][0]], start=start.timestamp(), stat=stat, period="full_game",
               line=line, kind="ask", seen=now, expires=expires, over=ask, under=round(1 - bid, 6))
    return row if _verified(row, sport, now) else None


def _poly_parse(doc, sport, catalog, now):
    if not isinstance(doc, list) or len(doc) > 10 or sport not in POLY:
        raise ValueError("invalid event page")
    rows, conflicts = {}, set()
    for event in doc:
        slug = EVENT_SLUG.fullmatch(event.get("slug") or "")
        if (not slug or slug[1] != sport or event.get("closed") or event.get("archived")
                or event.get("active") is False):
            continue
        for m in event.get("markets") or []:
            try:
                r = _poly_row(sport, slug, m, catalog, now)
            except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
                continue
            if not r:
                continue
            uid = r["source_id"]
            if uid in rows and rows[uid] != r:
                conflicts.add(uid)
            rows[uid] = r
    return [r for uid, r in rows.items() if uid not in conflicts]


def _ready(now):
    gate = pace.status()
    last = gate.get("last_limit")
    return (gate.get("state") == "observed" and gate.get("hold_s") == 0 and _number(last)
            and (last == 0 or now - last >= 600) and not kalshi_window.waiting({}, now))


def _save(path, rows):
    # Bound memory on the read path as well as disk. Retain nearer confirmed starts first.
    keep, size = [], 64
    for row in sorted(rows, key=lambda r: (r["start"], r["source_id"])):
        size += len(json.dumps(row, allow_nan=False)) + 2
        if size > MAX_BYTES or len(keep) >= MAX_ROWS:
            break
        keep.append(row)
    save(path, {"schema": 1, "rows": keep})
    return len(keep)


def collect(league, games_result, player_result, deadline):
    """One residual, scheduled request, never a retry. Both primary game and player reads must have succeeded."""
    if (not _on() or league not in ("nba", "nfl") or not games_result.get("partial")
            or games_result.get("requests") != 1 or not games_result.get("matched") or games_result.get("error")
            or not player_result.get("repriced") or player_result.get("invalid")):
        return {"state": "no_slot"}
    now = time.time()
    if not _number(deadline) or deadline - now < 30 or not _ready(now):
        return {"state": "deferred"}
    cursor = member._default_root() / STATE
    state = _file(cursor) or {"schema": 1, "attempt": {}, "loans": {}}
    attempts = state["attempt"]
    # The previous game loan counts even on an error. Failed or stale reads cannot update a price timestamp.
    if now - state["loans"].get(league, 0) < 1800 or now - max(attempts.values(), default=0) < 60:
        return {"state": "pacing"}
    candidates = []
    for sport, mapping in SERIES.items():
        if not member.member_on(sport):
            continue
        markets = list(mapping)
        if sport in POLY and state.get("poly_hold", 0) <= now:
            markets.insert(1, "poly-" + sport)
        marks = [attempts.get(s, 0) for s in markets]
        series = min(markets, key=lambda s: attempts.get(s, 0))
        candidates.append((max(marks), min(marks), sport, series))
    for _, _, sport, series in sorted(candidates):
        catalog = _catalog(sport, now)
        if not all(catalog):
            continue
        now = time.time()
        if deadline - now < 30 or not _ready(now):
            return {"state": "deferred"}
        # Existing scheduler's canonical, games and cache locks serialize both league jobs.
        attempts[series] = state["loans"][league] = now
        save(cursor, state)
        poly = series == "poly-" + sport
        try:
            if poly:
                data = _poly_get(sport, now)
            else:
                data = net.get_json(kalshi.API + "/events", params={"series_ticker": series, "status": "open",
                                    "limit": 200, "with_nested_markets": "true"}, max_bytes=6_000_000, tries=1, timeout=12)
            seen = time.time()
            if seen < now or seen >= deadline:
                return {"state": "late", "series": series}
            rows = _poly_parse(data, sport, catalog, seen) if poly else _parse(data, sport, series, catalog, seen)
        except (net.HttpError, sqlite3.Error, ValueError, TypeError, AttributeError, KeyError, OverflowError) as exc:
            if poly and _number(getattr(exc, "not_before", None)):
                state["poly_hold"] = max(state.get("poly_hold", 0), exc.not_before)
                save(cursor, state)
            return {"state": "failed", "series": series, "error": net.error_label(exc)}
        other = [r for r in offers(sport, seen, stream=False)
                 if not (r["book"] == "polymarket" if poly else r["source_id"].startswith(series + "-"))]
        retained = _save(member._default_root() / sport / STATE, other + rows)
        return {"state": "observed" if rows else "empty", "series": series, "valid": len(rows), "stored": retained}
    return {"state": "no_scheduled_games"}
