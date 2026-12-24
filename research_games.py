"""Optional Games detail from already matched team prices and resident public cuts.

No provider calls, board builds, file reads or background refreshes. An absent
cut leaves the primary listing intact. All probabilities are fractions in
board team order, followed by the draw for three-way soccer. Movement compares
consecutive observations on this process, never a claimed opening line.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone
import json
import math
import os
import re
import sys
import threading

from game_day import game_day
import team_odds as odds


_ESPN = ("nba", "nfl")
_CUTS = {}  # at most one encoded result per supported sport
_LOCKS = {sport: threading.Lock() for sport in odds.SPORTS}
_PREVIOUS = OrderedDict()
_GUARD = threading.Lock()
_HISTORY_LIMIT = 4096
_SCOPE = {"nba": "Full game", "nfl": "Full game", "lol": "Series winner",
          "tennis": "Match winner", "soccer": "Match result (90 min + stoppage)"}
_SIGNALS = {"Lineup rating": "rating", "Recent form": "form", "Map pool": "map_pool", "Head-to-head": "h2h"}
_MATCHUP = {"ESPN matchup projection", "Season record", "Home/road record",
            "Recent scoring margin", "Recent head-to-head"}
_BASIS = {"Market and matchup", "Market only", "Market tie-break", "Matchup only",
          "Level evidence · alphabetical tie-break"}


def _date(value):
    try:
        d = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


def _number(v):
    return type(v) in (float, int) and -1e12 < v < 1e12


def _name(v):
    return "".join(c for c in v.casefold() if c.isalnum()) if isinstance(v, str) else ""


def _pair(teams):
    if not isinstance(teams, (tuple, list)) or len(teams) != 2:
        return None
    a, b = map(_name, teams)
    return (a, b) if a and b and a != b else None


def _inactive(item):
    """An explicit halt always overrides a still-future expiry."""
    return (any(item.get(k) for k in ("stale", "started", "suspended", "paused", "closed", "in_play", "cancelled"))
            or any(item.get(k) is False for k in ("available", "active", "eligible", "usable"))
            or str(item.get("status") or "").casefold() in
            ("suspended", "closed", "cancelled", "canceled", "halted", "settled", "in_play", "live", "paused"))


def _snapshot(srv, key, now, age=120):
    """Only already completed answers. Never invoke shared() on a cache miss."""
    with getattr(srv, "_RG", None) or nullcontext():
        row = getattr(srv, "_RESULTS", {}).get(key)
    if (row and len(row) >= 3 and row[1] == 200 and _number(row[0])
            and 0 <= now.timestamp() - row[0] <= age and isinstance(row[2], bytes)):
        return row[2]


def _read(srv, key, sport, now):
    raw = _snapshot(srv, key, now)
    if raw:
        try:
            doc = json.loads(raw)
        except (ValueError, UnicodeError):
            return {}
        if (isinstance(doc, dict) and not doc.get("pending") and not doc.get("error") and not _inactive(doc)
                and (key == ("moneylines",) or doc.get("league") == sport)):
            return doc
    return {}


def _prices(kind, prices):
    """All sides or none. A midpoint is a reference probability only."""
    if not all(_number(v) for v in prices):
        return None
    if kind == "american" and all(100 <= abs(v) <= 100000 for v in prices):
        decimal = [1 + (v / 100 if v > 0 else -100 / v) for v in prices]
    elif kind == "decimal" and all(1 < v <= 100000 for v in prices):
        decimal = list(prices)
    elif kind == "chance" and all(0 < v < 1 for v in prices):
        decimal = [1 / v for v in prices]
    else:
        return None
    if not all(math.isfinite(v) and v > 1 for v in decimal):
        return None
    implied = [1 / v for v in decimal]
    total = sum(implied)
    return {"decimal": decimal, "fair": [v / total for v in implied], "vig": total - 1}


def _book(sport, row, now):
    if not isinstance(row, dict) or _inactive(row) or not _pair(row.get("teams")):
        return None
    source, kind, prices = row.get("source"), row.get("kind"), row.get("prices")
    if (not isinstance(source, str) or not source.strip() or len(source) > 100
            or not isinstance(prices, list) or len(prices) != 2
            or (sport == "soccer") != (row.get("draw") is not None)):
        return None
    seen, until = _date(row.get("seen_at")), _date(row.get("expires_at"))
    if not seen or not until or not seen <= now < until:
        return None
    if sport in _ESPN:
        limit = odds.GAME_FAR_S
    elif sport == "cs2":
        limit = odds.EXCHANGE_MAX_S if kind == "chance" else odds.GAME_NEAR_S
    else:
        limit = odds.LIMIT_S.get(sport, odds.POLY_LIMIT_S)
    until = min(until, seen + timedelta(seconds=limit))
    if until <= now:
        return None
    sides = prices + ([row["draw"]] if sport == "soccer" else [])
    price = _prices(kind, sides)
    if not price:
        return None
    result = {"teams": list(row["teams"]), "prices": list(prices), "kind": kind,
              "source": source, "seen_at": odds._iso(seen), "expires_at": odds._iso(until), **price}
    if sport == "soccer":
        result["draw"] = row["draw"]
    if kind == "chance":
        result["reference_only"] = True
    return result


def _same(a, b):
    return all(a.get(key) == b.get(key) for key in ("source", "kind", "prices", "draw", "seen_at"))


def _index(rows, key):
    """Ambiguous listings must not provide secondary prices or form."""
    found = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        name = key(row)
        if isinstance(name, (str, tuple)) and name:
            found[name] = None if name in found else row
    return found


def _side_markets(book, markets):
    for kind, field, keys in (("spread", "spread", ("awayOdds", "homeOdds")),
                              ("totals", "total", ("overOdds", "underOdds"))):
        market = markets.get(kind)
        if not isinstance(market, dict):
            continue
        prices = [market.get(k) for k in keys]
        result = _prices("american", prices)
        if not result:
            continue
        if kind == "spread":
            a, h = market.get("awaySpread"), market.get("homeSpread")
            if not _number(a) or not _number(h) or a != -h:
                continue
            result["lines"] = [a, h]
        else:
            total = market.get("total")
            if not _number(total) or total <= 0:
                continue
            result["line"] = total
        book[field] = {"prices": prices, **result}


def _form(rows, seen, start, sport):
    """Project only the capped, as-of summary. Never forward a game document."""
    if not isinstance(rows, list) or len(rows) != 2:
        return None
    result = [None, None]
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        margins, last = row.get("margins"), _date(row.get("last_at"))
        if (not isinstance(margins, list) or not 1 <= len(margins) <= 10
                or row.get("n") != len(margins) or not all(type(m) is int and abs(m) <= 1000 for m in margins)
                or not last or not seen - timedelta(days=120) <= last < seen):
            continue
        result[i] = dict(_run(margins, _day(last, sport), _day(start, sport)), last_at=odds._iso(last))
    return result if any(result) else None


def _day(at, sport):
    """The arena's day, as every card dates the game: an evening game is the next day in UTC and lost one day of rest."""
    return date.fromisoformat(game_day(at.isoformat(), sport))


def _run(margins, last, day):
    marks = ["W" if m > 0 else "L" if m < 0 else "T" for m in margins]
    run = next((n for n, v in enumerate(marks) if v != marks[0]), len(marks))
    return {"margins": list(margins), "n": len(margins), "streak": marks[0] + str(run),
            "rest_days": max(0, (day - last).days - 1)}


def _cs2_board(now):
    """Peek only. moneyline.board() can build a board and ml_sides.sides_for_board() can wake a worker."""
    money = sys.modules.get("moneyline")
    board = getattr(money, "_BOARD", {}).copy()
    at = board.get("at")
    if not _number(at) or not 0 <= now.timestamp() - at <= 120:
        return {}
    return _index(board.get("data"), lambda row: row.get("match_id"))


def _maps(block, start, day, days):
    # One series per actual match, newest first, through the first unknown outcome.
    rows = (block.get("form") or {}).get("series") or []
    margins, dates, ids = [], [], set()
    for series in rows[:10]:
        score = re.fullmatch(r"([0-3])-([0-3])", str(series.get("maps")))
        mid = series.get("hltv_match")
        try:
            when = date.fromisoformat(str(series.get("date")))
        except ValueError:
            break
        if (not score or not mid or mid in ids or not day - timedelta(days=days) <= when < day
                or (dates and when > dates[-1])):
            break
        a, b = map(int, score.groups())
        # A forfeited/partial series can have no score or contradict the recorded winner.
        if a == b or series.get("won") is not (a > b):
            break
        margins.append(a - b)
        dates.append(when)
        ids.add(mid)
    if margins:
        return dict(_run(margins, dates[0], start.date()), unit="maps", last_date=dates[0].isoformat())


def _cs2_form(board, match, primary, now):
    """Use verified per-team keys on the same HLTV fixture, never a name-only history join."""
    sides = sys.modules.get("ml_sides")
    start = _date(match.get("start"))
    if not sides or not board or board.get("started") or _date(board.get("start")) != start:
        return None
    teams = [board["teams"][k] for k in ("a", "b")]
    names = _pair([t["name"] for t in teams])
    keys = [t["key"] for t in teams]
    order = _pair(primary["teams"])
    if (names not in (order, order[::-1]) or keys[0] == keys[1]
            or not all(re.fullmatch(r"team:[1-9]\d*", str(k)) for k in keys)):
        return None
    day = min(start.date(), now.date())
    key = sides._ckey(*keys, day)
    with sides._LOCK:
        entry = sides._EV.get(key)
    if (not entry or not entry.get("ok") or not _number(entry.get("at"))
            or not 0 <= now.timestamp() - entry["at"] < sides.EVIDENCE_TTL):
        return None
    ev = entry["ev"]
    if not ev.get("ok") or ev.get("source") != "hltv" or ev.get("cutoff_day") != day.isoformat():
        return None
    by_key = {b["key"]: b for b in ev["teams"].values()}
    if set(by_key) != set(keys):
        return None
    if names != order:
        keys.reverse()
    out = [_maps(by_key[k], start, day, sides.FORM_DAYS) for k in keys]
    return out if any(out) else None


def _espn(event, sport, primary, now):
    """Exact ESPN game ID, feed order away/home. The board can use short team codes."""
    seen, start = _date(event.get("seen_at")), _date(event.get("start_utc"))
    if (_inactive(event) or not seen or not start or not seen <= now < start or event.get("league") != sport
            or not _pair([event.get("away"), event.get("home")])):
        return [], None
    limit = odds.GAME_NEAR_S if (start - now).total_seconds() < 86400 else odds.GAME_FAR_S
    until = min(seen + timedelta(seconds=limit), start)
    books = []
    for block in (event.get("books") or {}).values():
        markets = block.get("markets") or {}
        ml = markets.get("money-line") or {}
        if _inactive(block) or _inactive(ml):
            continue
        prices = [ml.get("awayOdds"), ml.get("homeOdds")]
        row = _book(sport, {"teams": primary["teams"], "prices": prices,
                            "kind": "american", "source": block.get("label"),
                            "seen_at": seen, "expires_at": until}, now)
        if row:
            _side_markets(row, markets)
            books.append(row)
    if not any(_same(row, primary) for row in books):
        return [], None
    return books, _form(event.get("recent_form"), seen, start, sport)


def _projection(raw, event):
    """External forecast from this ESPN summary, never from an inferred factor."""
    projection = raw.get("research_projection")
    ids = raw.get("winner_team_ids")
    if (not isinstance(projection, dict) or projection.get("event_id") != raw.get("id")
            or not _pair(ids) or projection.get("team_ids") != ids):
        return
    ps = projection.get("ps")
    if (not isinstance(ps, list) or len(ps) != 2 or not all(_number(p) and 0 < p < 1 for p in ps)
            or abs(sum(ps) - 1) > 1e-10):
        return
    event["model"] = {"ps": list(ps), "source": "ESPN matchup predictor", "at": event["seen_at"]}
    # Theoretical net return per unit before fees. Require the exact same two-way
    # full-game quote as the parser certified. NFL ties are not a two-outcome basis.
    book = event["books"][0]
    if (raw["league"] == "nba" and book["source"] == "DraftKings" and book["kind"] == "american"
            and projection.get("draftkings_2way_ot") == book["prices"] and len(event.get("best", [])) == 2
            and all(best["source"] == book["source"] for best in event["best"])):
        event["value"] = [p * d - 1 for p, d in zip(ps, book["decimal"])]


def _fixture_pair(game):
    teams = game.get("teams")
    if isinstance(teams, list) and len(teams) == 3 and _name(teams[1]) == "draw":
        teams = [teams[0], teams[2]]
    return _pair(teams)


def _fixture_key(row):
    pair = _fixture_pair(row)
    return tuple(sorted(pair)) if pair else None


def _winner_books(game, sport, primary, now):
    start = _date(game.get("start"))
    if not start or start <= now or _inactive(game):
        return []
    draw = sport == "soccer"
    if not _fixture_pair(game) or len(game["teams"]) != (3 if draw else 2):
        return []
    if sport in _ESPN:
        limit = odds.GAME_NEAR_S if (start - now).total_seconds() < 86400 else odds.GAME_FAR_S
        reverse = False
    else:
        limit = odds.LIMIT_S[sport]
        reverse = _fixture_pair(game) == _pair(primary["teams"])[::-1]
    books = []
    for q in game.get("quotes") or []:
        prices = q.get("prices")
        seen = _date(q.get("seen_at") or game.get("seen_at"))
        if (_inactive(q) or not seen or seen > now or not isinstance(prices, list) or len(prices) != len(game["teams"])
                or q.get("kind") not in ("american", "midpoint")):
            continue
        sides = [prices[0], prices[-1]]
        row = _book(sport, {"teams": primary["teams"], "prices": sides[::-1] if reverse else sides,
                            "kind": "chance" if q["kind"] == "midpoint" else "american",
                            "source": q.get("source"), "seen_at": seen,
                            "expires_at": min(seen + timedelta(seconds=limit), start),
                            "draw": prices[1] if draw else None}, now)
        if row:
            if sport in ("soccer", "tennis"):
                place = str(q.get("description") or "").removeprefix("American odds · ")
                if re.fullmatch(r"[A-Z]{2}(?:-[A-Z]{2,3})?", place):
                    row["jurisdiction"] = place
            books.append(row)
    return books if any(_same(b, primary) for b in books) else []


def _cs2(doc, match, primary, now):
    """Reuse the Moneylines reader's own per-platform orientation and eligibility."""
    names = match.get("teams") or {}
    a, b = names.get("a"), names.get("b")
    start = _date(match.get("start"))
    if _inactive(match) or not start or start <= now or _pair([a, b]) not in (_pair(primary["teams"]), _pair(primary["teams"])[::-1]):
        return []
    eid = match["match_id"]
    events = {eid: (primary["teams"], start)}
    books = []
    for platform in (None, *odds.EXCHANGE):
        if platform is None:
            if _inactive(match.get("thunderpick") or {}):
                continue
            isolated = dict(match, platforms={})
        else:
            block = (match.get("platforms") or {}).get(platform) or {}
            status = (doc.get("sources") or {}).get(platform) or {}
            if _inactive(status) or _inactive(block) or status.get("ok") is False:
                continue
            age = status.get("age_s")
            pair = _pair([block.get("team_a_name"), block.get("team_b_name")])
            if (not _number(age) or age < 0 or not _date(doc.get("at")) or _date(doc["at"]) > now
                    or pair not in (_pair([a, b]), _pair([b, a]))):
                continue
            isolated = dict(match, thunderpick=None, platforms={platform: block})
        result = odds.cs2(events, dict(doc, matches=[isolated]), _name, now)
        row = _book("cs2", result.get(eid), now)
        if row:
            books.append(row)
    return books if any(_same(b, primary) for b in books) else []


def _published(event, game, sport, teams, at, until):
    """Project only the already released winner decision, never derive a new one from available factors."""
    books = {b["source"]: b for b in event["books"]}
    if sport == "cs2":
        pick = (game.get("pick_without_book") if "Thunderpick" not in books else None) or game.get("research_pick")
        signals = ((game.get("side") or {}).get("composite") or {}).get("signals") or {}
    else:
        pick = game.get("pick")
    if (not isinstance(pick, dict) or pick.get("version") != "winner-research-1"
            or pick.get("team") not in teams or pick.get("basis") not in _BASIS
            or not isinstance(pick.get("factors"), list) or not 1 <= len(pick["factors"]) <= 24):
        return
    factors, seen, cues = [], set(), []
    for f in pick["factors"]:
        label, side, weight = f.get("label"), f.get("team"), f.get("weight")
        if (not isinstance(label, str) or label in seen or "team" not in f
                or (side is not None and side not in teams) or not _number(weight) or not 0 < weight <= 1):
            return
        seen.add(label)
        if label in books:
            pass  # the full quote, source, stamp and orientation were checked on this event
        elif sport == "cs2" and label in _SIGNALS:
            signal = signals.get(_SIGNALS[label])
            if not _number(signal) or side != (teams[0] if signal > 0 else teams[1] if signal < 0 else None):
                return
            if label == "Map pool" and side:
                cues.append({"kind": "map_pool", "label": "Map pool · " + side, "expires_at": odds._iso(until)})
        elif sport not in _ESPN or label not in _MATCHUP:
            # A dropped exchange, a partial quote or a spread-only fallback cannot be relabelled as moneyline evidence.
            return
        factors.append({"label": label, "team": side, "weight": weight})
    if abs(sum(f["weight"] for f in factors) - 1) > len(factors) * .000051:
        return
    event["pick"] = {"team": pick["team"], "basis": pick["basis"], "version": pick["version"], "factors": factors,
                     "source": "Moneylines", "at": odds._iso(at), "expires_at": odds._iso(until)}
    if cues:
        event["situations"] = cues


def _context(event, sport, eid, doc, game, raw, primary, now):
    """Bind the price to its originating market, on the Moneylines page's stricter freshness clock."""
    if not game or game.get("started") or game.get("tie_possible") or game.get("stale"):
        return
    series = sport == "cs2"
    stamp = _date(doc.get("at" if series else "observed_at"))
    limit = timedelta(seconds=odds.EXCHANGE_MAX_S if series else 1800 if sport in _ESPN else odds.LIMIT_S[sport])
    start = _date(game.get("start"))
    market_id = game.get("match_id" if series else "id")
    if (not start or not stamp or not stamp <= now < min(start, stamp + limit)
            or not isinstance(market_id, str) or not 0 < len(market_id) <= 512):
        return
    if series:
        bo = game.get("bo")
        if game.get("scope") != "series" or market_id != eid or (bo is not None and bo not in (1, 3, 5, 7)):
            return
        teams = [game["teams"]["a"], game["teams"]["b"]]
        scope = "Series" + (" · Bo" + str(bo) if bo else "")
    else:
        teams, scope = game["teams"], _SCOPE[sport]
        if sport in _ESPN:
            seen = _date(game.get("seen_at"))
            if (eid != f"{sport}:{market_id}" or teams != [game.get("away"), game.get("home")]
                    or not seen or seen > now or odds._iso(seen) != primary["seen_at"]):
                return
            if any(_name(name) == _name(teams[1-i]) for i, name in enumerate(event["teams"])):
                return  # an explicit home/away contradiction is never a team abbreviation
            if raw and (teams != [raw.get("away"), raw.get("home")] or start != _date(raw.get("start_utc"))
                        or _date(raw.get("seen_at")) != seen):
                return
        elif sport in ("soccer", "tennis"):
            if not market_id.startswith("fixture:"):
                return
            pair = json.loads(market_id[len("fixture:"):])
            if pair != [teams[0], teams[-1], game["start"]]:
                return
        # Even when the ESPN raw feed supplied forms and additional markets, the display decision
        # belongs only to the identical published quote set. Never attach a newer pick to an old cut.
        anchored = _winner_books(game, sport, primary, now)
        if not anchored or len(anchored) != len(event["books"]) or not all(
                sum(_same(b, q) for q in anchored) == 1 for b in event["books"]):
            return
    if not all(isinstance(t, str) and 0 < len(t) <= 120 for t in teams):
        return
    times = [_date(b["seen_at"]) for b in event["books"]]
    if max(times) > stamp + timedelta(seconds=1):
        return
    at = min(stamp, *times)
    until = min(start, at + limit, *(_date(b["expires_at"]) for b in event["books"]))
    if until <= now:
        return
    event.update(scope=scope, start=odds._iso(start), market_id=market_id, market_expires_at=odds._iso(until))
    if series or sport in _ESPN:
        _published(event, game, sport, teams, at, until)
        pick = event.get("pick")
        if pick and pick["team"] not in event["teams"]:
            # Preserve the published explanation inc. full team names. CS2 can reverse
            # canonical A/B, whereas the two ESPN surfaces are always ordered away/home.
            if series:
                name = next((t for t in event["teams"] if _name(t) == _name(pick["team"])), None)
            else:
                name = event["teams"][teams.index(pick["team"])] if raw else None
            if name:
                pick["board_team"] = name


def _movement(sport, eid, book):
    """Record one public observation per source and event, never a member action."""
    key = (sport, eid, _pair(book["teams"]), book["kind"], book["source"], len(book["fair"]))
    at = _date(book["seen_at"])
    point = (at, tuple(book["fair"]))
    with _GUARD:
        current, previous = _PREVIOUS.get(key, (None, None))
        if current and at < current[0]:
            return
        if current and current[0] == at:
            if current != point:  # conflicting values under one timestamp cannot establish movement
                _PREVIOUS[key] = ((at, None), None)
                return
        else:
            previous = current
            _PREVIOUS[key] = (point, previous)
            _PREVIOUS.move_to_end(key)
            if len(_PREVIOUS) > _HISTORY_LIMIT:
                _PREVIOUS.popitem(last=False)
    if previous and previous[1] and at - previous[0] <= timedelta(hours=24):
        book["move"] = [v - old for v, old in zip(book["fair"], previous[1])]
        book["previous_at"] = odds._iso(previous[0])


def _complete(sport, eid, primary, extras, form, observe=True):
    # The primary quote must still be in this exact cut before any other book can join it.
    unique = _index(extras, lambda b: b["source"].strip().casefold())
    first = unique.pop(primary["source"].strip().casefold(), None)
    if not first or not _same(first, primary):
        books = [primary]
        form = None
    else:
        first["expires_at"] = min(first["expires_at"], primary["expires_at"])
        books = [first] + [unique[k] for k in sorted(unique) if unique[k]]
    if observe:
        for book in books:
            _movement(sport, eid, book)
    event = {k: primary[k] for k in ("teams", "prices", "draw", "kind", "source", "seen_at", "expires_at") if k in primary}
    event["books"] = books
    if form:
        event["form"] = form
    executable = [b for b in books if not b.get("reference_only")]
    if executable:
        event["best"] = []
        for i in range(len(primary["fair"])):
            best = max(executable, key=lambda b: (b["decimal"][i], b["seen_at"]))
            event["best"].append({"source": best["source"], "decimal": best["decimal"][i],
                                  "expires_at": best["expires_at"]})
    # A directional research pick can be a market tie-break. No calibrated probability or EV is implied.
    return event


def payload(srv, sport, doc, now=None, *, only=None):
    """Enrich /team-odds. A ticket recheck (only=) must not alter the shared movement history."""
    now = datetime.now(timezone.utc) if now is None else (
        datetime.fromtimestamp(now, timezone.utc) if _number(now) else _date(now))
    result = {"sport": sport, "events": {}}
    if not now or sport not in _LOCKS or not isinstance(doc, dict) or doc.get("sport") != sport:
        return result
    events = doc.get("events")
    if not isinstance(events, dict) or not events:
        return result

    matches, espn, games, fixtures, money, winners = {}, {}, {}, {}, {}, {}
    verified_espn = False
    if sport == "cs2":
        money = _read(srv, ("moneylines",), sport, now)
        matches = _index(money.get("matches"), lambda m: m.get("match_id"))
        resident = _cs2_board(now) if only is None else {}
    elif sport in _ESPN or sport in odds.LIMIT_S:
        winners = _read(srv, ("winner_games", sport), sport, now)
        if sport in _ESPN:
            def espn_id(g):
                gid = g.get("id")
                return f"{sport}:{gid}" if isinstance(gid, str) and gid.startswith("espn:") else None

            raw = _read(srv, ("ws_game_books", sport), sport, now)
            observed = _date(raw.get("observed_at"))
            verified_espn = (raw.get("source") == "ESPN" and observed is not None
                             and 0 <= (now - observed).total_seconds() <= 1800)
            espn = _index(raw.get("events"), espn_id)
            games = _index(winners.get("games"), espn_id)
        else:
            games = _index(winners.get("games"), _fixture_key)
            fixtures = _index(events.values(), _fixture_key)

    for eid, entry in events.items():
        if only is not None and eid != only:
            continue
        primary = _book(sport, entry, now)
        if not primary or not isinstance(eid, str) or not eid.strip():
            continue
        extras, form, projection, game = [], None, None, None
        try:
            if matches.get(eid):
                game = matches[eid]
                extras = _cs2(money, matches[eid], primary, now)
                if extras and resident.get(eid):
                    try:
                        form = _cs2_form(resident[eid], matches[eid], primary, now)
                    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
                        form = None
            elif sport in _ESPN:
                game = games.get(eid)
                if espn.get(eid):
                    extras, form = _espn(espn[eid], sport, primary, now)
                    if extras and verified_espn and _date(espn[eid].get("seen_at")) <= observed:
                        projection = espn[eid]
                if not extras and games.get(eid):
                    extras = _winner_books(games[eid], sport, primary, now)
            elif fixtures:
                pair = _fixture_key(primary)
                if fixtures.get(pair) and games.get(pair):
                    game = games[pair]
                    extras = _winner_books(games[pair], sport, primary, now)
        except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
            # An optional or malformed provider block must never discard the primary price.
            extras, form = [], None
        event = _complete(sport, eid, primary, extras, form, observe=only is None)
        if any(event["books"][0] is b for b in extras):
            if projection:
                _projection(projection, event)
            try:
                _context(event, sport, eid, money if sport == "cs2" else winners, game, espn.get(eid), primary, now)
            except (KeyError, IndexError, AttributeError, TypeError, ValueError, OverflowError):
                pass  # price safety never depends on the optional explanation
        result["events"][eid] = event
    return result


def _encode(data):
    return json.dumps(data, separators=(",", ":"), allow_nan=False).encode()


def shared(srv, sport, body=None):
    """One short-lived build per sport. Never start a missing feed or serve past a price's expiry."""
    if sport not in _LOCKS or not odds.on() or os.environ.get("SCOUT_RESEARCH_1220") == "0":
        return 404, b'{"error":"not found"}'
    with _LOCKS[sport]:
        now = datetime.now(timezone.utc)
        if body is None:
            body = _snapshot(srv, ("ws_team_odds", sport), now)
        if not body:
            return 200, _encode({"sport": sport, "events": {}, "pending": True})
        cached = _CUTS.get(sport)
        if cached and now < cached[0] and cached[1] == id(srv) and cached[2] == body:
            return 200, cached[3]
        try:
            doc = json.loads(body)
            if not isinstance(doc, dict) or doc.get("sport") != sport or not isinstance(doc.get("events"), dict):
                raise ValueError("wrong snapshot")
            data = payload(srv, sport, doc, now)
            encoded = _encode(data)
        except (TypeError, ValueError, OverflowError):
            return 503, b'{"error":"games_unavailable"}'
        expiry = now + timedelta(seconds=8)
        for event in data["events"].values():
            if event.get("market_expires_at"):
                expiry = min(expiry, _date(event["market_expires_at"]))
            for book in event["books"]:
                expiry = min(expiry, _date(book["expires_at"]))
        _CUTS[sport] = (expiry, id(srv), body, encoded)
        return 200, encoded
