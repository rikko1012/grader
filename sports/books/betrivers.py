"""BetRivers - Kambi's public offering API (eu-offering-api.kambicdn.com), the CDN JSON betrivers.com's own pages read.
No login; it answered a plain, honestly identified request from an Ohio server on 2026-10-23 with operator "rsiusoh"
(BetRivers Ohio - no location is worked around). Endpoints as used by sjhouston23/oddswrap and
declanwalpole/sportsbook-odds-scraper (read for the endpoint shape only); no browser, no client disguise.

  listView/<path>.json             upcoming games of a league (basketball/nba, american_football/nfl)
  betoffer/event/<id>.json         one game's offers; every outcome carries its own changedDate (the provider's time)

Kept (criterion lifetime FULL_TIME_OVERTIME = "game"; FULL_TIME = "regulation"; halves / quarters left out):
  standard   "<stat> by the player - Including Overtime", outcomes Over / Under (line / 1000, odds / 1000 decimal);
             a line listed with Over only is stored with its one side
  alternate  "<N>+ <stat> By The Player - Including Overtime", outcome "Yes" = Over N - 0.5 (one side - no "No" is
             invented; Kambi lists none for these)
"""
import os
import re
import time

from .. import net
from ..lines import utc_iso
from .base import ALTERNATE, PROMO, STANDARD, Event, FetchResult, Provider, kambi_404_withdrawn, make_offer

BASE = "https://eu-offering-api.kambicdn.com/offering/v2018"
PATHS = {"nba": "basketball/nba", "nfl": "american_football/nfl"}
PARAMS = {"lang": "en_US", "market": "US"}
STAT = {
    "basketball": {"points scored": "points", "points": "points", "rebounds": "rebounds", "assists": "assists",
                   "3-point field goals made": "threes", "three-point field goals made": "threes",
                   "points, rebounds & assists": "pra", "points & rebounds": "pr", "points & assists": "pa",
                   "rebounds & assists": "ra", "steals": "steals", "blocks": "blocks", "steals & blocks": "stocks",
                   "turnovers": "turnovers"},
    "football": {"total receiving yards": "rec_yds", "receiving yards": "rec_yds", "total receptions": "rec",
                 "receptions": "rec", "total rushing yards": "rush_yds", "rushing yards": "rush_yds",
                 "total passing yards": "pass_yds", "passing yards": "pass_yds",
                 "total passing touchdowns": "pass_td", "passing touchdowns": "pass_td",
                 "total rushing attempts": "rush_att", "rushing attempts": "rush_att",
                 "total pass attempts": "pass_att", "pass attempts": "pass_att",
                 "total pass completions": "pass_cmp", "pass completions": "pass_cmp",
                 "total rushing & receiving yards": "rush_rec_yds", "rushing & receiving yards": "rush_rec_yds"},
}
PERIOD = {"FULL_TIME_OVERTIME": "game", "FULL_TIME": "regulation"}
_OU = re.compile(r"^(?P<stat>.+?) by the player - including overtime$", re.I)
_REG = re.compile(r"^(?P<stat>.+?) by the player$", re.I)
_LADDER = re.compile(r"^(?P<n>\d+)\+ (?P<stat>.+?) by the player - including overtime$", re.I)

# BetRivers Ohio's full-game NFL player markets, read on 2026-12-26.
# "Total Pass Attempts" in particular has neither of the usual suffixes.
# Only the already validated occurrence-line pair is eligible for the main feed.
_NFL_PASSING = {
    "total interceptions thrown by the player - including overtime": "pass_int",
    "total touchdown passes thrown by the player - including overtime": "pass_td",
    "total passing & rushing yards by the player - including overtime": "pass_rush_yds",
    "total pass attempts": "pass_att",
}


def operator():
    return (os.environ.get("SPORTS_BETRIVERS_OPERATOR") or "rsiusoh").lower()


def jurisdiction():
    op = operator()
    return op[-2:] if op.startswith("rsius") else op


def parse_events(body, lg):
    out = []
    for item in (body or {}).get("events") or []:
        e = item.get("event") or {}
        if e.get("state") != "NOT_STARTED" or not e.get("homeName") or not e.get("awayName"):
            continue
        out.append(Event(str(e.get("id")), lg["key"], e.get("name") or "", e["homeName"], e["awayName"],
                         utc_iso(e.get("start"))))
    return out


def _f(x, div=1.0):
    try:
        return float(x) / div
    except (TypeError, ValueError):
        return None


def _passing_pair(market, event, common, label, seen):
    """Validate the original response before publication. A card or prior offer is never a source."""
    from . import supplemental_sources as source
    try:
        outcomes = market["outcomes"]
        if (market["criterion"].get("lifetime") != "FULL_TIME_OVERTIME"
                or any(market.get(k) for k in ("live", "suspended", "locked", "promo", "boosted"))
                or market["betOfferType"]["name"] != "Player Occurrence Line"
                or len(outcomes) != 2 or {o.get("type") for o in outcomes} != {"OT_OVER", "OT_UNDER"}
                or any(o.get("status") != "OPEN" for o in outcomes)):
            return ()
        start = source.quotes.epoch(event.start)
        closed = source.quotes.epoch(market.get("closed"))
        if not start or not closed or closed < start or start <= seen:
            return ()  # A shorter provider deadline cannot travel on a whole-game quote.
        game = source.Event(str(event.provider_event_id), start, (event.away, event.home), "")
        terms = list(source._br(market, "nfl", game, seen))
        if len(terms) != 1:
            return ()
        q = terms[0]
        if (q["stat"] != _NFL_PASSING[label.casefold()] or q["period"] != "full_game"
                or not q["over"] or not q["under"]):
            return ()
        return tuple(make_offer(**common, player=q["player"], provider_player_id=o["participantId"],
                                market=q["stat"], stat_label=label, period="game", line=q["line"],
                                side=o["label"].lower(), price_american=o["oddsAmerican"], price_decimal=q[o["label"].lower()],
                                market_type=STANDARD, status="open", provider_market_id=market["id"],
                                provider_selection_id=o["id"], provider_updated_at=utc_iso(o["changedDate"]))
                     for o in outcomes)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
        return ()


_NFL_YARDS = {"pass_yds": "Passing Yards", "rush_yds": "Rushing Yards", "rec_yds": "Receiving Yards"}


def _check_yardage_product(market, event, seen, rows):
    """Prove an Ohio NFL O/U or milestone from the original response, before metadata is lost.

    Only the current direct handoff uses this marker. It changes no quote, price,
    database field or canonical variant. An absent marker cannot resolve a conflict.
    """
    from . import supplemental_sources as source
    try:
        first = rows[0]
        name = _NFL_YARDS[first["market"]]
        alternate = first["market_type"] == ALTERNATE
        line = first["line"]
        label = (f"{int(line + .5)}+ {name} By The Player - Including Overtime" if alternate
                 else f"Total {name} by the Player - Including Overtime")
        kinds = {"OT_YES": "Yes"} if alternate else {"OT_OVER": "Over", "OT_UNDER": "Under"}
        outcomes = market["outcomes"]
        start = source.quotes.epoch(event.start)
        closed = source.quotes.epoch(market.get("closed"))
        if (market["criterion"].get("lifetime") != "FULL_TIME_OVERTIME" or first["stat_label"] != label
                or market["betOfferType"]["name"] != "Player Occurrence Line"
                or any(market.get(k) for k in ("live", "suspended", "locked", "promo", "boosted"))
                or not start or start <= seen or (not alternate and not closed) or (closed and closed < start)
                or len(rows) != len(kinds) or len(outcomes) != len(kinds)
                or {o["type"]: o["label"] for o in outcomes} != kinds
                or any(o["status"] != "OPEN" or o["line"] != 1000 * (line + (.5 if alternate else 0))
                       or not o.get("changedDate") for o in outcomes)):
            return
        game = source.Event(str(event.provider_event_id), start, (event.away, event.home), "")
        terms = list(source._br(market, "nfl", game, seen))
        if len(terms) != 1:
            return
        q = terms[0]
        if (q["period"] == "full_game" and q["stat"] == first["market"] and q["line"] == line
                and bool(q["under"]) != alternate
                and all(q["player"] == r["player"] and q[r["side"]] == r["price_decimal"] for r in rows)):
            for row in rows:
                row["_checked_yards"] = True
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
        return


def parse_props(body, lg, event, *, provider="betrivers", book="betrivers", region=None):
    stats = STAT[lg["family"]]
    out = []
    common = {"provider": provider, "book": book, "jurisdiction": jurisdiction() if region is None else region, "league": lg["key"],
              "provider_event_id": event.provider_event_id, "event_name": event.name, "home": event.home,
              "away": event.away, "start": event.start}
    extra, yardage, seen = {}, {}, time.time()
    for b in (body or {}).get("betOffers") or []:
        crit = b.get("criterion") or {}
        label, period = (crit.get("label") or "").strip(), PERIOD.get(crit.get("lifetime"))
        outs = [o for o in b.get("outcomes") or [] if o.get("participant")]
        if not period or not outs or str(b.get("eventId")) != event.provider_event_id:
            continue
        if (provider == book == "betrivers" and common["jurisdiction"] == "oh" and label.casefold() in _NFL_PASSING
                and lg["key"] == event.league == "nfl"):
            pair = _passing_pair(b, event, common, label, seen)
            if pair:
                a = pair[0]
                k = (a["player_key"], a["market"], a["line"])
                extra[k] = pair if k not in extra or extra[k] == pair else None
            continue
        tags = " ".join(b.get("tags") or []).upper()
        promo = "BOOST" in tags or "PROMO" in tags
        ladder = _LADDER.match(label)
        ou = None if ladder else (_OU.match(label) if period == "game" else _REG.match(label))
        before = len(out)
        for o in outs:
            dec, line = _f(o.get("odds"), 1000.0), _f(o.get("line"), 1000.0)
            status = {"OPEN": "open", "SUSPENDED": "suspended"}.get(o.get("status"))
            lab = (o.get("label") or o.get("englishLabel") or "").lower()
            if not dec or not status:
                continue
            if ladder and lab == "yes":
                stat = stats.get(ladder.group("stat").lower())
                if stat:
                    out.append(make_offer(**common, player=o["participant"], provider_player_id=o.get("participantId"),
                                          market=stat, stat_label=label, period=period,
                                          line=int(ladder.group("n")) - 0.5, side="over",
                                          price_american=o.get("oddsAmerican"), price_decimal=dec,
                                          market_type=PROMO if promo else ALTERNATE, status=status,
                                          provider_market_id=b.get("id"), provider_selection_id=o.get("id"),
                                          provider_updated_at=utc_iso(o.get("changedDate"))))
            elif ou and lab in ("over", "under") and line is not None:
                stat = stats.get(ou.group("stat").lower())
                if stat:
                    out.append(make_offer(**common, player=o["participant"], provider_player_id=o.get("participantId"),
                                          market=stat, stat_label=label, period=period, line=line, side=lab,
                                          price_american=o.get("oddsAmerican"), price_decimal=dec,
                                          market_type=PROMO if promo else STANDARD, status=status,
                                          provider_market_id=b.get("id"), provider_selection_id=o.get("id"),
                                          provider_updated_at=utc_iso(o.get("changedDate"))))
        if (len(out) > before and out[before]["market"] in _NFL_YARDS
                and lg["key"] == event.league == "nfl" and provider == book == "betrivers"
                and common["jurisdiction"] == "oh" and period == "game" and not promo):
            a = out[before]
            yardage.setdefault((a["player_key"], a["market"], a["line"]), []).append((b, out[before:]))
    # Most yardage products have no collision. Only inspect an O/U and a
    # milestone at precisely the same player/stat/line in this response.
    for products in yardage.values():
        if len(products) == 2 and {(rows[0]["market_type"], len(rows)) for _, rows in products} == {
                (STANDARD, 2), (ALTERNATE, 1)}:
            for market, rows in products:
                _check_yardage_product(market, event, seen, rows)
    if extra:
        present = {(q["player_key"], q["market"], q["line"]) for q in out if q["period"] == "game"}
        for k, pair in extra.items():
            if pair and k not in present:
                out.extend(pair)
    return out


class BetRivers(Provider):
    name = "betrivers"
    books = ("betrivers",)

    def events(self, lg):
        res = FetchResult()
        try:
            body = net.get_json(f"{BASE}/{operator()}/listView/{PATHS[lg['key']]}.json", params=PARAMS, tries=1)
            res.requests, res.http_status, res.events = 1, 200, parse_events(body, lg)
        except net.HttpError as e:
            res.requests, res.http_status, res.error, res.blocked = int(not e.held), e.status, str(e), e.status in (401, 403)
            res.not_before = e.not_before_iso
        except (ValueError, KeyError, TypeError, AttributeError) as e:   # non-JSON 200 / unexpected shape (bug #37)
            res.requests, res.error = 1, f"answer not readable: {type(e).__name__}: {str(e)[:120]}"
        return res

    def props(self, lg, event):
        res = FetchResult()
        try:
            body = net.get_json(f"{BASE}/{operator()}/betoffer/event/{event.provider_event_id}.json",
                                params={**PARAMS, "includeParticipants": "true"}, tries=1)
            res.requests, res.http_status, res.offers = 1, 200, parse_props(body, lg, event)
            from . import extra_markets
            extra_markets.note(self.name, lg["key"], event, body, res.offers)             # all-props-1222
        except net.HttpError as e:
            if e.status == 404 and not e.held and kambi_404_withdrawn():     # this event is gone, the book is fine
                res.requests, res.http_status, res.offers, res.withdrawn = 1, 404, [], True
                return res
            res.requests, res.http_status, res.error, res.blocked = int(not e.held), e.status, str(e), e.status in (401, 403)
            res.not_before = e.not_before_iso
        except (ValueError, KeyError, TypeError, AttributeError) as e:   # non-JSON 200 / bad odds (make_offer) (bug #37)
            res.requests, res.offers = 1, []
            res.error = f"answer not readable: {type(e).__name__}: {str(e)[:120]}"
        return res
