"""Exact player markets for other pro leagues on the worker's existing book transports.

This file is a parser only. A listing must establish the league, competition,
two teams, event and start. A detail response must agree with that listing.
Never reuse an NBA/NFL event or recognize a player by a price or team total.
"""
import math
import re
from dataclasses import dataclass

from price_contracts import player_prices as quotes
from . import fanduel


FAMILIES = {"nhl": "ICE_HOCKEY", "mlb": "BASEBALL", "wnba": "BASKETBALL"}
FAMILY_PATH = {"nhl": "hockey", "mlb": "baseball", "wnba": "basketball"}
PATHS = {key: "/" + base + "/" + key for key, base in FAMILY_PATH.items()}
KAMBI_PATHS = {s: f"{f.lower()}/{s}" for s, f in FAMILIES.items()}
_STATS = {
    "nhl": {"Shots on Goal": "shots_on_goal", "Shots On Goal": "shots_on_goal",
            "Goals": "goals", "Assists": "assists", "Points": "points",
            "Blocked Shots": "blocked_shots", "Hits": "hits", "Goalie Saves": "saves",
            "Saves": "saves", "Faceoffs Won": "faceoffs_won"},
    "wnba": fanduel.STAT["basketball"],
    "mlb": {"Hits": "hits", "Home Runs": "home_runs", "Total Bases": "total_bases",
            "Runs Scored": "runs", "Runs Batted In": "rbi", "RBIs": "rbi", "Stolen Bases": "stolen_bases",
            "Pitcher Strikeouts": "pitcher_strikeouts", "Pitching Outs": "pitcher_outs",
            "Hits Allowed": "hits_allowed", "Walks Allowed": "walks_allowed", "Earned Runs Allowed": "earned_runs"},
}
_BAD = re.compile(r"\b(virtual|simulated|esports?|futures?|specials?|boosted|promo|quarter|period|inning|half)\b", re.I)
_ALT = re.compile(r"(.+) (Over|Under) ([0-9]+(?:\.[0-9]+)?)")
_PLAYER = re.compile(r"Total (.+?) - (.+) \(([A-Z0-9]{2,5})\)")


@dataclass(frozen=True)
class Event:
    id: str
    start: float
    teams: tuple
    competition: str
    link: str = ""


def _number(x):
    if isinstance(x, bool):
        return None
    try:
        n = float(x)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _event(raw, book, sport, seen):
    link = ""
    if book == "fanduel":
        if raw.get("inPlay") is not False or not raw.get("competitionId"):
            return None
        start = quotes.epoch(raw.get("openDate"))
        away, _, home = (raw.get("name") or "").partition(" @ ")
        if "(" in away + home or " @ " in home:
            return None
        eid, league = raw.get("eventId"), str(raw["competitionId"])
    elif book in ("betrivers", "unibet_au"):
        path = raw.get("path") or []
        if (raw.get("state") != "NOT_STARTED" or raw.get("sport") != FAMILIES[sport]
                or raw.get("group") != sport.upper() or not path or path[-1].get("termKey") != sport):
            return None
        start = quotes.epoch(raw.get("start"))
        away, home = raw.get("awayName"), raw.get("homeName")
        eid, league = raw.get("id"), str(raw.get("groupId") or path[-1].get("id") or "")
    elif book == "bovada":
        link = raw.get("link") or ""
        if (raw.get("type") != "GAMEEVENT" or raw.get("status") != "U" or raw.get("live") is not False
                or not re.fullmatch(PATHS[sport] + r"/[A-Za-z0-9_-]+", link)):
            return None
        start = (_number(raw.get("startTime")) or 0) / 1000
        teams = raw.get("competitors") or []
        if len(teams) != 2 or {t.get("home") for t in teams} != {True, False}:
            return None
        away, home = [t.get("name") for t in sorted(teams, key=lambda t: t["home"])]
        eid, league = raw.get("id"), PATHS[sport]
    else:
        return None
    if (not str(eid).isdigit() or not league or not start or not seen < start <= seen + 72 * 3600
            or not quotes.pair((away, home)) or _BAD.search(away + " " + home)):
        return None
    return Event(str(eid), start, (away, home), league, link)


def events(book, sport, body, seen, *, detail=False):
    """Return only unambiguous events. Unrecognized response envelopes are failures, not an empty slate."""
    if sport not in quotes.PRO or book not in quotes.SPORTSBOOKS:
        raise ValueError("unsupported league")
    if book == "fanduel":
        att = body["attachments"]
        raw = list(att["events"].values())
        if not detail:
            ids = {str(c["competitionId"]) for c in att["competitions"].values() if c.get("name") == sport.upper()}
            raw = [e for e in raw if str(e.get("competitionId")) in ids]
    elif book in ("betrivers", "unibet_au"):
        raw = body["events"] if detail else [i["event"] for i in body["events"]]
    else:
        if not isinstance(body, list):
            raise ValueError("Bovada coupon unavailable")
        raw = [e for g in body for e in g["events"]]
    found = {}
    for row in raw:
        event = _event(row, book, sport, seen)
        if event:
            found[event.id] = None if event.id in found and found[event.id] != event else event
    return sorted((e for e in found.values() if e), key=lambda e: (e.start, e.id))


def _pairs(book, sport, event, market_id, player, stat, selections, seen, team=None):
    """One price per named selection. Two thresholds never become one two-sided price."""
    groups, used = {}, set()
    for line, side, price, sid in selections:
        if (not quotes.numeric(line) or line < 0 or side not in ("over", "under")
                or not price or not sid or str(sid) in used or side in groups.setdefault(line, {})):
            return
        groups[line][side] = price
        used.add(str(sid))
    for line, sides in groups.items():
        row = quotes.make_row(sport, book, event.id, market_id, player, event.teams, event.start,
                              stat, "full_game", line, sides, seen, team)
        if row:
            yield row


def _fd(market, sport, event, seen):
    if (str(market.get("eventId")) != event.id or str(market.get("competitionId")) != event.competition
            or not market.get("marketId") or market.get("inPlay") is not False or market.get("marketStatus") != "OPEN"):
        return
    typ, name = str(market.get("marketType") or ""), str(market.get("marketName") or "")
    if (not typ.startswith("PLAYER_") or _BAD.search(name) or fanduel._PERIOD.search(typ)
            or re.search("INNING|PERIOD|REGULATION|BOOST|PROMO|SPECIAL", typ)):
        return
    player, _, label = name.partition(" - ")
    alt = label.startswith("Alt ")
    if alt != ("_ALT_" in typ) or market.get("bettingType") != ("ODDS" if alt else "MOVING_HANDICAP"):
        return
    stat = _STATS[sport].get(label.removeprefix("Alt "))
    if not stat:
        return
    sides, teams = [], set()
    for r in market.get("runners") or []:
        if r.get("runnerStatus") != "ACTIVE":
            continue
        if r.get("isPlayerSelection") is not True:
            return
        runner = r.get("runnerName") or ""
        if alt:
            g = _ALT.fullmatch(runner)
            if not g or g[1] != player:
                return
            side, line = g[2].lower(), _number(g[3])
        else:
            side = {player + " Over": "over", player + " Under": "under"}.get(runner)
            line = _number(r.get("handicap"))
        a, d = fanduel._price(r)
        if a is not None and _number(a) is None:
            return
        if r.get("teamAbbr"):
            teams.add(r["teamAbbr"])
        sides.append((line, side, quotes.decimal_price(_number(d), _number(a)), r.get("selectionId")))
    if len(teams) > 1 or (not alt and len({s[0] for s in sides}) > 1):
        return
    yield from _pairs("fanduel", sport, event, market["marketId"], player, stat, sides, seen, next(iter(teams), None))


def _br(market, sport, event, seen, book="betrivers"):
    tags = set(market.get("tags") or [])
    # Kambi's "closed" in the captured responses is a deadline, not a boolean.
    close = quotes.epoch(market.get("closed"))
    if (str(market.get("eventId")) != event.id or not market.get("id")
            or (market.get("closed") is not None and (not close or close <= seen))
            or "OFFERED_PREMATCH" not in tags or any("PROMO" in t or "BOOST" in t for t in tags)):
        return
    crit = market.get("criterion") or {}
    outcomes, ids = [], {}
    for o in market.get("outcomes") or []:
        if o.get("status") != "OPEN":
            continue
        person, pid = o.get("participant"), o.get("participantId")
        price, line = _number(o.get("odds")), _number(o.get("line"))
        if (str(o.get("betOfferId")) != str(market["id"]) or not person or not pid
                or _number(o.get("oddsAmerican")) is None
                or ids.setdefault(person, pid) != pid or not price or line is None):
            return
        outcomes.append({"type": o.get("type"), "participant": person, "label": o.get("label"), "line": line / 1000,
                         "decimal": price / 1000, "american": _number(o.get("oddsAmerican")), "selection_id": o.get("id"),
                         "source_updated_at": o.get("changedDate")})
    for row in quotes.kambi_lines({
        "sport": sport, "source": "kambi", "platform": book, "label": crit.get("label"),
        "scope": crit.get("lifetime"), "outcomes": outcomes, "offer_id": market["id"],
        "market_type": (market.get("betOfferType") or {}).get("name"), "observed_at": seen,
        "event_id": f"{sport}:{book}:{event.id}", "teams": event.teams, "start": event.start}, sport):
        if close:
            row["expires"] = min(row["expires"], close)
        yield row


def _bv(market, sport, event, seen, competitors):
    if (not market.get("id") or market.get("key") != "2W-OU" or market.get("status") != "O"
            or (market.get("period") or {}).get("description") != "Game"):
        return
    match = _PLAYER.fullmatch(market.get("description") or "")
    if not match:
        return
    stat = _STATS[sport].get(match[1])
    if not stat:
        return
    sides, ids = [], set()
    for o in market.get("outcomes") or []:
        if o.get("status") != "O":
            continue
        pid = str(o.get("competitorId") or "")
        if not pid or pid in competitors:
            return
        ids.add(pid)
        price = o.get("price") or {}
        side = {"O": "over", "U": "under"}.get(o.get("type"))
        if "american" in price and _number(price.get("american")) is None:
            return
        dec = quotes.decimal_price(_number(price.get("decimal")), _number(price.get("american")))
        sides.append((_number(price.get("handicap")), side, dec, o.get("id")))
    if len(ids) == 1:
        yield from _pairs("bovada", sport, event, market["id"], match[2], stat, sides, seen, match[3])


def listed(book, sport, games, body, seen):
    """Some full responses already include player markets. Retain them without any detail call."""
    live = {g.id: g for g in games}
    if book == "fanduel":
        for m in (body["attachments"].get("markets") or {}).values():
            e = live.get(str(m.get("eventId")))
            if e:
                yield from _fd(m, sport, e, seen)
    elif book in ("betrivers", "unibet_au"):
        for item in body["events"]:
            e = live.get(str(item["event"].get("id")))
            if e:
                for m in item.get("betOffers") or []:
                    yield from _br(m, sport, e, seen, book=book)
    elif book == "bovada":
        for group in body:
            for raw in group["events"]:
                e = live.get(str(raw.get("id")))
                if e:
                    ids = {str(t["id"]) for t in raw["competitors"]}
                    for display in raw.get("displayGroups") or []:
                        for m in display.get("markets") or []:
                            yield from _bv(m, sport, e, seen, ids)


def detail(book, sport, event, body, seen):
    """One event, one response and observation clock, no cross-read side pairing."""
    if not isinstance(event, Event) or event not in events(book, sport, body, seen, detail=True):
        raise ValueError("event detail identity mismatch")
    if book == "fanduel":
        return [r for market in body["attachments"]["markets"].values() for r in _fd(market, sport, event, seen)]
    if book in ("betrivers", "unibet_au"):
        return [r for market in body["betOffers"] for r in _br(market, sport, event, seen, book=book)]
    raw = [e for g in body for e in g["events"] if str(e.get("id")) == event.id]
    if len(raw) != 1:
        raise ValueError("ambiguous event")
    ids = {str(t["id"]) for t in raw[0]["competitors"]}
    return [r for group in raw[0]["displayGroups"] for m in group["markets"] for r in _bv(m, sport, event, seen, ids)]
