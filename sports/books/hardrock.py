"""Hard Rock Bet - its own public sportsbook API (api.hardrocksportsbook.com), the JSON app.hardrock.bet's pages read.
No login, key, cookie, location override or browser: a plain GET with the normal honest client (net.py, sports_scout UA)
answered 200 from a US address on 2026-12-09 (again 22:28Z). Default ON in books-on-1209 (owner 2026-12-09: "Turn on
all these we are partnered with all DFS & sports books"), OFF again since hardrock-1210: from the Render service the same
request answered HTTP 403 every time (never one line collected; see sports.books.hardrock_on). SPORTS_HARDROCK=1 turns
this unchanged reader back on (no SPORTS_INGEST fallback); a 403 is recorded as blocked and never worked around.
Book id "hardrockbet" = The Odds API's key for the same book, so a relay "oddsapi:hardrockbet" is this book.

Endpoints (read from the site's own app bundle, app.hardrock.bet/dist/bundle.*.js, 2026-12-09):
  /java-graphql/operation/GetEvents?compIds=<competition>&segment=<state>&region=us&language=enus&offset=k&limit=1
        one game per page with ALL its markets (~0.6-1.4 MB an NFL game); "count" = the competition's games
  /sportsbook/v1/api/getRootLadder
        the price ladder: every selection carries rootIdx, its price is rootLadder[rootIdx].decimal (14 KB)
Price check (2026-12-09, MIN @ NE, same lines as BetRivers/Kambi): no-vig Over chance within 0.04 of Kambi's on all 14
shared two-sided lines (median 0.025), so rootIdx -> ladder decimal is the quoted price.

Kept: NFL and relay-only NBA full-game player Over/Under "multiline" markets whose type AND name suffix both match STATS (e.g.
"Justin Jefferson - Receiving Yards", type AMERICAN_FOOTBALL:FT:PROPRCYDSMULTILINE). Per the house rules every football
market includes overtime unless stated, so period = "game". Every line of a market is the book's own two prices at that
line; a market listing several lines has no main-line marker, so (as Bovada) its lines are alternates (bridge variant
"ladder_rung"), never an invented main line; a market with one line is standard. Only lines whose two sides are both
listed and whose own no-vig chance is inside BAND are stored (no side is invented). Selection hidden / price index not on the
ladder = left out. NBA types verified against the 2026-12-09 saved event page and root ladder. A field-goals-made market
has no matching canonical stat and stays out. The NBA competition is never fetched by the sports service.
Other player types (halves, quarters, ladders "X+", most-yards, touchdowns ...) are not imported; unmapped full-game
MULTILINE types are listed in FetchResult.unmapped for review.

House rules (Ohio, Hard Rock's own Google-Docs rulebook embedded at hardrock.bet/oh/house-rules, page modified
2025-12-26, read 2026-12-09; gradecore/book_rules.py): football player props need one snap, else cancelled; all football
markets include overtime; push rules apply. Special-teams stats are not counted (settlement note).
"""
import os
import re
from collections import Counter
from datetime import datetime, timezone

from .. import net
from .base import ALTERNATE, STANDARD, Event, FetchResult, Provider, make_offer

BASE = "https://api.hardrocksportsbook.com"
EVENTS_PATH = "/java-graphql/operation/GetEvents"
LADDER_PATH = "/sportsbook/v1/api/getRootLadder"
# competition ids from the public event tree (/sportsbook/api/public/events/tree?segment=oh, 2026-12-09):
# AMERICAN_FOOTBALL / USA / "NFL"; BASKETBALL / USA / "NBA" (relay only)
COMP = {"nfl": "2295257447167426824", "nba": "7594438161586061565"}
SPORT = {"nfl": "AMERICAN_FOOTBALL", "nba": "BASKETBALL"}
RELAY_LEAGUES = ("nfl", "nba")


def relay_leagues(env=None):
    """The relay leagues this service accepts now. SPORTS_HARDROCK_NBA (prices-fix-1221): default on; "0" = NFL only - NBA leaves
    the relay status (so the GitHub collector stops paging it), capture decoding and ingestion, and therefore EV / Market edge
    (stored NBA rows age out under the normal freshness rules). Read per call, never cached."""
    env = os.environ if env is None else env
    return tuple(lg for lg in RELAY_LEAGUES if lg != "nba" or (env.get("SPORTS_HARDROCK_NBA") or "1").strip() != "0")
# market type -> (name suffix after "<player> - ", canonical stat). Both must match. Observed on the live feed 2026-12-09.
# Not mapped: "Interceptions" (PROPINTMULTILINE) - the name does not say thrown or caught, so it is never guessed.
STATS = {
    "nfl": {
        "AMERICAN_FOOTBALL:FT:PROPRCYDSMULTILINE": ("Receiving Yards", "rec_yds"),
        "AMERICAN_FOOTBALL:FT:PROPRECMULTILINE": ("Receptions", "rec"),
        "AMERICAN_FOOTBALL:FT:PROPRSYDSMULTILINE": ("Rushing Yards", "rush_yds"),
        "AMERICAN_FOOTBALL:FT:PROPPSYDSMULTILINE": ("Passing Yards", "pass_yds"),
        "AMERICAN_FOOTBALL:FT:PROPPSTDMULTILINE": ("Passing TDs", "pass_td"),
        "AMERICAN_FOOTBALL:FT:PROPPSCMPMULTILINE": ("Pass Completions", "pass_cmp"),
        "AMERICAN_FOOTBALL:FT:PROPPSATTMULTILINE": ("Pass Attempts", "pass_att"),
    },
    "nba": {
        "BASKETBALL:FT:PROPPTSMULTILINE": ("Points", "points"),
        "BASKETBALL:FT:PROPREBMULTILINE": ("Rebounds", "rebounds"),
        "BASKETBALL:FT:PROPASTMULTILINE": ("Assists", "assists"),
        "BASKETBALL:FT:PROP3PMMULTILINE": ("Threes Made", "threes"),
        "BASKETBALL:FT:PROPPPRMULTILINE": ("Points + Rebounds", "pr"),
        "BASKETBALL:FT:PROPPPAMULTILINE": ("Points + Assists", "pa"),
        "BASKETBALL:FT:PROPAPRMULTILINE": ("Assists + Rebounds", "ra"),
        "BASKETBALL:FT:PROPPPAPMULTILINE": ("Points + Assists + Rebounds", "pra"),
    },
}
STATUS = {"OPEN": "open", "SUSPENDED": "suspended"}
_SIDE = re.compile(r"(Over|Under) (\d+(?:\.\d+)?)")
_GAME = re.compile(r"(.+?) vs (.+)")            # "Patriots vs Vikings" = home vs away (MIN @ NE on 2026-12-09)
MAX_PAGES = 40                                  # a competition's games, one page each; never an unbounded walk
MAX_BYTES = 8 * 1024 * 1024                     # one game page (largest seen 1.4 MB); bigger = refused, not held
INTERVAL_MIN = 5                                # league re-read: stays inside the 15-min market-chance / Tools rules
# Stored lines: both sides listed and the pair's own no-vig Over chance inside BAND. A Hard Rock market lists every
# yard / catch line (an NFL game: ~4,100 priced sides, ~1,900 two-sided lines on 2026-12-09); the far rungs priced
# 1.01 / 21.0 are no comparison for a pick'em line and would multiply the immutable quote history. Inside 0.35-0.65 an
# NFL game kept ~470 two-sided lines (MIN @ NE) / ~160 (HOU @ WAS). One-sided rungs are not stored.
BAND = (0.35, 0.65)


def enabled(env=None):
    """SPORTS_HARDROCK: "1" = on; default OFF (hardrock-1210). One reader of the flag: sports.books.hardrock_on."""
    from . import hardrock_on
    return hardrock_on(env)


def state():
    s = (os.environ.get("SPORTS_HARDROCK_STATE") or "oh").strip().lower()
    return s if re.fullmatch(r"[a-z]{2}", s) else "oh"


def ladder(body):
    """getRootLadder answer -> {rootIndex: decimal price}; raises ValueError when it is not the ladder."""
    rows = (body or {}).get("PriceAdjustmentDetailsResponse", {}).get("rootLadder")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Hard Rock price ladder missing")
    out = {}
    for r in rows:
        d = float(r["decimal"])
        if d > 1:
            out[int(r["rootIndex"])] = d
    if len(out) < 50:
        raise ValueError("Hard Rock price ladder too short")
    return out


def page_events(body):
    ev = ((body or {}).get("data") or {}).get("betSync", {}).get("events")
    if not isinstance(ev, dict) or not isinstance(ev.get("data"), list):
        raise ValueError("Hard Rock events page did not match the verified schema")
    return ev.get("count"), ev["data"]


def event_of(e, league, now):
    """A pre-game fixture -> Event, else None (live, outright, hidden, unsupported league or started)."""
    if league not in RELAY_LEAGUES or (league == "nba" and e.get("displayed") is not True):
        return None
    if str(e.get("compId")) != COMP[league] or e.get("sport") != SPORT[league] or e.get("inplay") is not False \
            or e.get("outright") is not False:
        return None
    g = _GAME.fullmatch((e.get("name") or "").strip())
    if not g or g[1] == g[2] or not e.get("id") or e.get("eventTime") is None:
        return None
    start = datetime.fromtimestamp(float(e["eventTime"]) / 1000, timezone.utc)
    if start <= now:
        return None
    return Event(str(e["id"]), league, e["name"], g[1], g[2], start.strftime("%Y-%m-%dT%H:%M:%SZ"))


def parse_props(e, ev, league, lad, unmapped=None):
    """One game's markets -> offers. Only STATS types with their exact name suffix; prices from the ladder."""
    st = state()
    out = []
    for m in e.get("markets") or []:
        typ = m.get("type") or ""
        spec = STATS.get(league, {}).get(typ)
        player, sep, suffix = (m.get("name") or "").partition(" - ")
        if spec is None:
            u = f"{typ}: {suffix or m.get('name')}"
            if (unmapped is not None and typ.startswith(SPORT[league] + ":FT:") and typ.endswith("MULTILINE")
                    and u not in unmapped):
                unmapped.append(u)
            continue
        status = STATUS.get(m.get("state"))
        if not sep or suffix != spec[0] or not player.strip() or status is None or m.get("displayed") is not True:
            continue
        sides = []
        for s in m.get("selection") or []:
            g = _SIDE.fullmatch((s.get("name") or "").strip())
            price = lad.get(s.get("rootIdx")) if isinstance(s.get("rootIdx"), int) else None
            if not g or s.get("displayed") is not True or s.get("suspended") is True or price is None:
                continue
            sides.append((g[1].lower(), float(g[2]), price, s.get("id")))
        lines = {x[1] for x in sides}
        mtype = STANDARD if len(lines) == 1 else ALTERNATE
        listed = Counter((x[0], x[1]) for x in sides)
        by_line = {}
        for x in sides:
            if listed[(x[0], x[1])] == 1:               # the same side and line listed twice: ambiguous, keep neither
                by_line.setdefault(x[1], {})[x[0]] = x
        for line in sorted(by_line):
            pair = by_line[line]
            if set(pair) != {"over", "under"}:
                continue                                # one-sided rung: not stored (BAND needs both prices)
            io, iu = 1.0 / pair["over"][2], 1.0 / pair["under"][2]
            if not BAND[0] <= io / (io + iu) <= BAND[1]:
                continue                                # far rung of the ladder (see BAND)
            for side, _line, price, sid in (pair["over"], pair["under"]):
                out.append(make_offer(
                    provider="hardrockbet", book="hardrockbet", jurisdiction=st, league=league,
                    provider_event_id=ev.provider_event_id, event_name=ev.name, home=ev.home, away=ev.away,
                    start=ev.start, player=player.strip(), market=spec[1], stat_label=m.get("name"), period="game",
                    line=line, side=side, price_decimal=price, market_type=mtype, status=status,
                    provider_market_id=str(m.get("id")), provider_selection_id=str(sid), provider_updated_at=None))
    return out


class HardRock(Provider):
    name, books, kind = "hardrockbet", ("hardrockbet",), "feed_league"

    @property
    def leagues(self):
        return relay_leagues() if os.environ.get("SPORTS_HARDROCK_RELAY") == "1" else ("nfl",)

    def configured(self):
        return enabled(), "SPORTS_HARDROCK is off"

    def interval_min(self, db, leagues_today, now):
        return 1 if os.environ.get("SPORTS_HARDROCK_RELAY") == "1" else INTERVAL_MIN

    def read_batches(self, db, lg, now=None):
        """The league's games one page (= one complete game) at a time. The ladder is read first; a failed ladder or
        listing read fails the league read (nothing is stored, the provider backs off)."""
        now = now or datetime.now(timezone.utc)
        league = lg["key"]
        if os.environ.get("SPORTS_HARDROCK_RELAY") == "1":
            from .hardrock_relay import read_batches
            yield from read_batches(db, league, now)
            return
        if league != "nfl":
            return  # no local/server fallback request for relay-only competitions
        res = FetchResult()
        params = {"compIds": COMP[league], "segment": state(), "region": "us", "language": "enus",
                  "outright": "false", "inplay": "false", "limit": 1}
        try:
            res.requests += 1
            lad = ladder(net.get(BASE + LADDER_PATH, tries=1, timeout=12, max_bytes=MAX_BYTES).json())
            seen, offset, count = set(), 0, None
            while offset < MAX_PAGES and (count is None or offset < count):
                res.requests += 1
                r = net.get(BASE + EVENTS_PATH, params={**params, "offset": offset}, tries=1, timeout=20,
                            max_bytes=MAX_BYTES)
                count, rows = page_events(r.json())
                if not isinstance(count, int) or count < 0:
                    raise ValueError("Hard Rock events page carries no count")
                offset += 1
                res.http_status = 200
                for e in rows:
                    ev = event_of(e, league, now)
                    if ev is None or ev.provider_event_id in seen:
                        continue                        # listing shifted between pages: never read one game twice
                    seen.add(ev.provider_event_id)
                    res.events = [ev]
                    res.offers = parse_props(e, ev, league, lad, res.unmapped)
                    yield res
                    res = FetchResult()
                if not rows:
                    break
            res.http_status = 200
        except net.HttpError as e:
            res.events, res.offers = [], []
            res.http_status, res.error, res.blocked = e.status, str(e), e.status in (401, 403)
            res.not_before = e.not_before_iso
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as e:
            res.events, res.offers = [], []
            res.error = "Hard Rock answer did not match the verified schema: " + type(e).__name__
        yield res

    def read(self, db, lg, now=None):
        """Verification helper (books-verify): every batch of one league read, summed."""
        total = FetchResult()
        for batch in self.read_batches(db, lg, now):
            total.requests += batch.requests
            if batch.error:
                batch.requests = total.requests
                return batch
            total.events.extend(batch.events)
            total.offers.extend(batch.offers)
            total.unmapped.extend(batch.unmapped)
            total.http_status = batch.http_status
        return total
