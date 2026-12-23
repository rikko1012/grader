"""Exact player markets for other pro leagues on the worker's existing book transports.

This file is a parser only. A listing must establish the league, competition,
two teams, event and start. A detail response must agree with that listing.
Never reuse an NBA/NFL event or recognize a player by a price or team total.
"""
import math
import re
from dataclasses import dataclass

from price_contracts import player_prices as quotes, prop_labels
from . import fanduel


FAMILIES = {"nhl": "ICE_HOCKEY", "mlb": "BASEBALL", "wnba": "BASKETBALL", "cbb": "BASKETBALL", "cfb": "AMERICAN_FOOTBALL",
            "soccer": "FOOTBALL"}
# all-props-1222: the competitions each book lists for a league, by the book's own names and keys (read 2026-12-22). The board's
# five leagues where full time is the whole match, plus the two UEFA cups.
_TOP = {"england/premier_league": "English Premier League", "spain/la_liga": "Spanish La Liga", "italy/serie_a": "Italian Serie A",
        "germany/bundesliga": "German Bundesliga", "france/ligue_1": "French Ligue 1", "champions_league": "UEFA Champions League",
        "europa_league": "UEFA Europa League"}
FANDUEL_COMPETITIONS = {"nhl": {"NHL"}, "mlb": {"MLB"}, "wnba": {"WNBA"}, "cfb": {"NCAA Football Games", "NCAA FCS"},
                        "cbb": {"NCAA Basketball Mens Games"}, "soccer": set(_TOP.values())}
FANDUEL_PAGES = {"cfb": "ncaaf", "cbb": "ncaab", "soccer": "SPORT:1"}     # SPORT:<its event type> = the whole sport's page
# The event page's player tabs. A tab the event does not have is never asked for (tabs()).
FANDUEL_TABS = {"nhl": ("goals", "points-assists", "shots", "goalies"), "soccer": ("goal-scorer", "shots-on-target", "shots"),
                "cfb": ("td-scorer-props", "receiving-props", "rushing-props", "passing-props"), "wnba": ("player-points",),
                "cbb": ("player-points", "player-rebounds", "player-assists", "player-combos", "player-threes"), "mlb": ()}
KAMBI_PATHS = {"nhl": ("ice_hockey/nhl",), "mlb": ("baseball/mlb",), "wnba": ("basketball/wnba",), "cfb": ("american_football/ncaaf",),
               "cbb": ("basketball/ncaab",), "soccer": tuple("football/" + p for p in _TOP)}
# Bovada answers a soccer or college-basketball match page with 404 (read twice, 2026-12-22): no reads there.
PATHS = {"nhl": "/hockey/nhl", "mlb": "/baseball/mlb", "wnba": "/basketball/wnba", "cfb": "/football/college-football"}
_BAD = re.compile(r"\b(virtual|simulated|esports?|futures?|specials?|boosted|promo|quarter|period|inning|half)\b", re.I)
_SIDE = re.compile(r"(.+?)(?: -)? (Over|Under)(?: ([0-9]+(?:\.[0-9]+)?))?")
_RUNG = re.compile(r"(?:(.+) )?([0-9]{1,3})\+(?: [A-Za-z ]+)?")
_TYPE_NO = re.compile("INNING|REGULATION|BOOST|PROMO|SPECIAL|EITHER|EACH_|OUTSIDE|HEADER")
_PERIOD_HEAD = re.compile(r"((?:1st|2nd|3rd) Period) (.+)")
_PLAYER = re.compile(r"(.+?) - (.+) \(([A-Z0-9]{2,5})\)")
_NAMED = re.compile(r"(.+) \(([A-Z0-9]{2,5})\)")
_BV_RUNG = re.compile(r"(?:To (?:Score|Record) )?([0-9]{1,3})\+ (.+)")


HOURS = {"soccer": 168, "cfb": 168}         # weekly leagues list their matches (and the apps their lines) most of a week ahead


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
        # The listing has no inPlay key at all (2026-12-22); only an explicit yes is a game in play. The start rule below
        # still leaves out every game that has begun.
        if raw.get("inPlay") not in (None, False) or not raw.get("competitionId"):
            return None
        start = quotes.epoch(raw.get("openDate"))
        joiner = " v " if sport == "soccer" else " @ "
        away, _, home = (raw.get("name") or "").partition(joiner)
        if "(" in away + home or joiner in home:
            return None
        eid, league = raw.get("eventId"), str(raw["competitionId"])
    elif book in ("betrivers", "unibet_au"):
        path = raw.get("path") or []
        if (raw.get("state") != "NOT_STARTED" or raw.get("sport") != FAMILIES[sport]
                or "/".join(str(p.get("termKey")) for p in path) not in KAMBI_PATHS[sport]):
            return None
        start = quotes.epoch(raw.get("start"))
        away, home = raw.get("awayName"), raw.get("homeName")
        eid, league = raw.get("id"), str(raw.get("groupId") or path[-1].get("id") or "")
    elif book == "bovada":
        link = raw.get("link") or ""
        if (raw.get("type") != "GAMEEVENT" or raw.get("status") != "U" or raw.get("live") is not False
                or not re.fullmatch(re.escape(PATHS[sport]) + r"/[A-Za-z0-9_-]+", link)):
            return None
        start = (_number(raw.get("startTime")) or 0) / 1000
        teams = raw.get("competitors") or []
        if len(teams) != 2 or {t.get("home") for t in teams} != {True, False}:
            return None
        away, home = [re.sub(r" \(#\d+\)$", "", str(t.get("name") or "")) for t in sorted(teams, key=lambda t: t["home"])]
        eid, league = raw.get("id"), PATHS[sport]
    else:
        return None
    if sport in ("cfb", "cbb") and isinstance(away, str) and isinstance(home, str):
        away, home = [re.sub(r"^\(\d{1,2}\) ", "", t) for t in (away, home)]      # "(22) Liberty": a poll rank, not the name
    if (not str(eid).isdigit() or not league or not start or not seen < start <= seen + HOURS.get(sport, 72) * 3600
            or not quotes.pair((away, home)) or _BAD.search(away + " " + home)):
        return None
    return Event(str(eid), start, (away, home), league, link)


def events(book, sport, body, seen, *, detail=False):
    """Return only unambiguous events. Unrecognized response envelopes are failures, not an empty slate."""
    if sport not in FAMILIES or book not in quotes.SPORTSBOOKS or (book == "bovada" and sport not in PATHS):
        raise ValueError("unsupported league")
    if book == "fanduel":
        att = body["attachments"]
        raw = list(att["events"].values())
        if not detail:
            ids = {str(c["competitionId"]) for c in att["competitions"].values() if c.get("name") in FANDUEL_COMPETITIONS[sport]}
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


def _pairs(book, sport, event, market_id, player, stat, selections, seen, team=None, period=None):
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
                              stat, period or prop_labels.full_period(sport), line, sides, seen, team)
        if row:
            yield row


def _drop(drops, book, sport, label):
    """What a book offers that this app has no market for, by the book's own words (admin only, bounded)."""
    if drops is not None:
        key = book, sport, re.sub(r"[0-9]+(?:\.[0-9]+)?", "N", " ".join(str(label).split()))[:90]
        if key in drops or len(drops) < 120:
            drops[key] = drops.get(key, 0) + 1


def _fd(market, sport, event, seen, drops=None):
    if (str(market.get("eventId")) != event.id or str(market.get("competitionId")) != event.competition
            or not market.get("marketId") or market.get("inPlay") is not False or market.get("marketStatus") != "OPEN"):
        return
    typ, name = str(market.get("marketType") or ""), " ".join(str(market.get("marketName") or "").split())
    runners = [r for r in market.get("runners") or [] if r.get("runnerStatus") == "ACTIVE"]
    if not runners or _TYPE_NO.search(typ):
        return
    odds = market.get("bettingType") == "ODDS"

    def price(r):
        a, d = fanduel._price(r)
        return None if a is not None and _number(a) is None else quotes.decimal_price(_number(d), _number(a))
    whole = prop_labels.fanduel(sport, name)
    if whole:
        # one market, one threshold in its name, a player per selection
        stat, period, n = whole
        if n is None or not odds or not prop_labels.fanduel_type_ok(typ, period):
            return
        people = [r.get("runnerName") for r in runners]
        for r in runners:
            if (r.get("isPlayerSelection") is False if sport == "soccer" else r.get("isPlayerSelection") is not True):
                continue
            p = price(r)
            if p and people.count(r.get("runnerName")) == 1:
                yield from _pairs("fanduel", sport, event, market["marketId"], r.get("runnerName"), stat,
                                  [(n - .5, "over", p, r.get("selectionId"))], seen, r.get("teamAbbr") or None, period)
        return
    part = _PERIOD_HEAD.fullmatch(name)              # "1st Period Carter Hart Alt Saves"
    part, name = (part[1] + " ", part[2]) if part else ("", name)
    # "Carter Hart Alt Saves": the player is in the market's own name and its selections are only "17+"
    bare = odds and " Alt " in name and all(_RUNG.fullmatch(str(r.get("runnerName") or "")) and not r.get("handicap") for r in runners)
    if not bare and any(r.get("isPlayerSelection") is not True for r in runners):
        if typ.startswith("PLAYER_") or typ.startswith("TO_SCORE"):
            _drop(drops, "fanduel", sport, name)
        return
    sides, teams, people = [], set(), set()
    for r in runners:
        runner = " ".join(str(r.get("runnerName") or "").split())
        g = _SIDE.fullmatch(runner)
        if g:
            line = _number(g[3]) if g[3] else _number(r.get("handicap"))
            player, side = g[1], g[2].lower()
            if odds != bool(g[3]):
                return
        else:
            g = _RUNG.fullmatch(runner)
            if not g or not odds or " Alt " not in name:
                _drop(drops, "fanduel", sport, name)
                return
            player, side, line = g[1] or name.partition(" Alt ")[0].removesuffix(" -"), "over", int(g[2]) - .5
        people.add(player)
        if r.get("teamAbbr"):
            teams.add(r["teamAbbr"])
        sides.append((line, side, price(r), r.get("selectionId")))
    player = next(iter(people))
    if len(people) != 1 or len(teams) > 1 or not name.startswith(player + " ") or (not odds and len({s[0] for s in sides}) > 1):
        return
    label = name[len(player):].strip().removeprefix("- ")
    got = prop_labels.fanduel(sport, part + label)
    if not got or got[2] is not None or odds != label.startswith("Alt ") or (odds and "ALT" not in typ) or not prop_labels.fanduel_type_ok(typ, got[1]):
        _drop(drops, "fanduel", sport, part + label)
        return
    yield from _pairs("fanduel", sport, event, market["marketId"], player, got[0], sides, seen, next(iter(teams), None), got[1])


def tabs(sport, body):
    """The event page's own player tabs, from its layout: FanDuel's tab id in the address is the title in lower case with hyphens."""
    held = {re.sub(r"[^a-z0-9]+", "-", str(t.get("title") or "").casefold()).strip("-")
            for t in ((body.get("layout") or {}).get("tabs") or {}).values() if isinstance(t, dict)}
    return tuple(t for t in FANDUEL_TABS[sport] if t in held)


def _br(market, sport, event, seen, book="betrivers", drops=None):
    tags = set(market.get("tags") or [])
    # Kambi's "closed" in the captured responses is a deadline, not a boolean.
    close = quotes.epoch(market.get("closed"))
    if (str(market.get("eventId")) != event.id or not market.get("id")
            or (market.get("closed") is not None and (not close or close <= seen))
            or "OFFERED_PREMATCH" not in tags or any("PROMO" in t or "BOOST" in t for t in tags)):
        return
    crit = market.get("criterion") or {}
    if not prop_labels.kambi(sport, crit.get("label"), crit.get("lifetime")):
        if (market.get("betOfferType") or {}).get("name") == "Player Occurrence Line":
            _drop(drops, book, sport, crit.get("label"))
        return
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


def _bv(market, sport, event, seen, competitors, drops=None):
    key = market.get("key")
    if not market.get("id") or key not in ("2W-OU", "GAME-PROP", "GAME-PROP-12") or market.get("status") != "O":
        return
    text = " ".join(str(market.get("description") or "").split())
    outcomes = [o for o in market.get("outcomes") or [] if o.get("status") == "O"]
    period = prop_labels.bovada_period(sport, (market.get("period") or {}).get("description"))
    if not outcomes or not period:
        return

    def price(o):
        p = o.get("price") or {}
        if "american" in p and str(p["american"]).upper() != "EVEN" and _number(p["american"]) is None:
            return None
        return quotes.decimal_price(_number(p.get("decimal")), 100 if str(p.get("american")).upper() == "EVEN" else _number(p.get("american")))
    if key == "GAME-PROP":
        # one market, a player per selection ("Cutter Gauthier (ANA)")
        got = prop_labels.bovada(sport, text)
        if not got or got[1] is None or (got[0] == "rush_rec_td" and period != prop_labels.full_period(sport)):
            if text and re.search("score|player", text, re.I) and " - " not in text:
                _drop(drops, "bovada", sport, text)
            return
        for o in outcomes:
            who, p = _NAMED.fullmatch(str(o.get("description") or "").strip()), price(o)
            if who and p:
                yield from _pairs("bovada", sport, event, market["id"], who[1], got[0], [(got[1] - .5, "over", p, o.get("id"))],
                                  seen, who[2], period)
        return
    match = _PLAYER.fullmatch(text)
    got = prop_labels.bovada(sport, match[1]) if match else None
    if not got or got[1] is not None or got[2] != (key == "GAME-PROP-12"):
        if match:
            _drop(drops, "bovada", sport, match[1])
        return
    sides, ids = [], set()
    for o in outcomes:
        pid = str(o.get("competitorId") or "")
        if not pid or pid in competitors:
            return
        ids.add(pid)
        if got[2]:
            g = _BV_RUNG.fullmatch(str(o.get("description") or "").strip())
            if not g or prop_labels.named(sport, g[2]) != (got[0], None):
                return
            line, side = int(g[1]) - .5, "over"
        else:
            line, side = _number((o.get("price") or {}).get("handicap")), {"O": "over", "U": "under"}.get(o.get("type"))
        sides.append((line, side, price(o), o.get("id")))
    if len(ids) == 1:
        yield from _pairs("bovada", sport, event, market["id"], match[2], got[0], sides, seen, match[3], period)


def listed(book, sport, games, body, seen, drops=None):
    """Some full responses already include player markets. Retain them without any detail call."""
    live = {g.id: g for g in games}
    if book == "fanduel":
        for m in (body["attachments"].get("markets") or {}).values():
            e = live.get(str(m.get("eventId")))
            if e:
                yield from _fd(m, sport, e, seen, drops)
    elif book in ("betrivers", "unibet_au"):
        for item in body["events"]:
            e = live.get(str(item["event"].get("id")))
            if e:
                for m in item.get("betOffers") or []:
                    yield from _br(m, sport, e, seen, book=book, drops=drops)
    elif book == "bovada":
        for group in body:
            for raw in group["events"]:
                e = live.get(str(raw.get("id")))
                if e:
                    ids = {str(t["id"]) for t in raw["competitors"]}
                    for display in raw.get("displayGroups") or []:
                        for m in display.get("markets") or []:
                            yield from _bv(m, sport, e, seen, ids, drops)


def detail(book, sport, event, body, seen, drops=None):
    """One event, one response and observation clock, no cross-read side pairing."""
    if not isinstance(event, Event) or event not in events(book, sport, body, seen, detail=True):
        raise ValueError("event detail identity mismatch")
    if book == "fanduel":
        return [r for market in body["attachments"]["markets"].values() for r in _fd(market, sport, event, seen, drops)]
    if book in ("betrivers", "unibet_au"):
        return [r for market in body["betOffers"] for r in _br(market, sport, event, seen, book=book, drops=drops)]
    raw = [e for g in body for e in g["events"] if str(e.get("id")) == event.id]
    if len(raw) != 1:
        raise ValueError("ambiguous event")
    ids = {str(t["id"]) for t in raw[0]["competitors"]}
    return [r for group in raw[0]["displayGroups"] for m in group["markets"] for r in _bv(m, sport, event, seen, ids, drops)]
