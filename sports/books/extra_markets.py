"""all-props-1222: the NBA / NFL player markets the books' own answers hold and the main adapters leave out (first half, first quarter,
touchdown scorers, longest gains, interceptions, "N+" ladders, double-doubles, ...). Read from the SAME answer: no extra request.

They are for the cards and the books' own tabs, not for the board: the NFL board is at its row cap and every board row is graded,
stored and moved with it. So they live in one small file per book and league (league_store: soonest games first, FILE_CAP, each row
its own 20-minute life) and travel to the web service beside soccer's (api_book_lines). Nothing here can fail a book's read.
Off: SCOUT_ALL_PROPS=0 or SPORTS_EXTRA_MARKETS=0."""
import json
import os
import time

from price_contracts import player_prices as quotes
from scout_flags import all_props
from . import league_store, supplemental_sources as parser

SPORTS = ("nba", "nfl")
BOOKS = ("fanduel", "betrivers", "unibet_au")
KEEP = 3                        # rungs per player, stat and period (the adapters already carry the main ladders)
EVENTS = 24                     # games held between two flushes per book and league
_HELD = {}                      # (book, league) -> {event id: (Event, {part: rows}, read at)}
_PANELS = {}


def on():
    return all_props.on() and os.getenv("SPORTS_EXTRA_MARKETS") != "0"


def note(book, league, event, body, own, part=""):
    """Keep what this one answer holds beyond the adapter's own offers (own: base.make_offer dicts of the same answer)."""
    try:
        if not on() or league not in SPORTS or book not in BOOKS:
            return
        now, start = time.time(), quotes.epoch(event.start)
        if not start or start <= now or not quotes.pair((event.away, event.home)):
            return
        have = {(o["player"], o["market"], float(o["line"])) for o in own if o["period"] == "game"}
        eid, rows = str(event.provider_event_id), []
        if book == "fanduel":
            for m in ((body.get("attachments") or {}).get("markets") or {}).values():
                e = parser.Event(eid, start, (event.away, event.home), str(m.get("competitionId")))
                rows.extend(parser._fd(m, league, e, now))
        else:
            e = parser.Event(eid, start, (event.away, event.home), "")
            for m in body.get("betOffers") or ():
                rows.extend(parser._br(m, league, e, now, book=book))
        rows = [r for r in rows if r["period"] != "full_game" or (r["player"], r["stat"], r["line"]) not in have]
        held = _HELD.setdefault((book, league), {})
        if eid not in held and len(held) >= EVENTS:
            return
        old = held.get(eid)
        held[eid] = (event, dict(old[1] if old else {}, **{part: league_store.rungs(rows, KEEP)}), now)
    except Exception:                            # noqa: BLE001 - optional rows never cost the book its own read
        pass


def _path(book, league):
    from .. import config
    return config.DATA_DIR / "snapshots" / "supplemental_books" / f"{book}-{league}.json"


def flush():
    """Write this run's rows (one write per book and league) -> {book:league: rows held}. Called once, after the league passes."""
    out = {}
    for (book, league), held in list(_HELD.items()):
        _HELD.pop((book, league), None)
        try:
            path, now = _path(book, league), time.time()
            doc = league_store.load(path)
            for eid, (event, parts, at) in held.items():
                start = quotes.epoch(event.start)
                doc["lists"][eid] = {"at": int(at), "events": [[eid, start, [event.away, event.home], "", ""]]}
                for part, rows in parts.items():
                    league_store.put(doc, f"{eid}|{part}", start, rows, at, KEEP)
            doc["lists"] = {k: v for k, v in doc["lists"].items() if v["events"] and v["events"][0][1] > now}
            out[f"{book}:{league}"] = league_store.save(path, doc, now)[0]
        except Exception as exc:                 # noqa: BLE001 - as above
            out[f"{book}:{league}"] = type(exc).__name__
    return out


def panel(league, now=None):
    """The league's rows as one JSON section, or None. Reads this service's own files only."""
    from .supplemental_leagues import PANEL_S, _compact, _stamp
    if league not in SPORTS or not on():
        return None
    now = time.time() if now is None else now
    books = [b for b in BOOKS if os.getenv("SPORTS_" + b.upper()) != "0" and os.getenv("SCOUT_BOOK_" + b.upper()) != "0"]
    key = tuple(books), tuple(_stamp(_path(b, league)) for b in books)
    held = _PANELS.get(league)
    if held and held[0] == key and 0 <= now - held[1] < PANEL_S:
        return held[2]
    chunks = []
    for b in books:
        try:
            rows = league_store.fit(league_store.valid(league_store.load(_path(b, league)), b, league, now), 2500)
            chunks.extend(_compact(rows, league_store.FILE_CAP, now))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    body = b'{"at":' + json.dumps(now).encode() + b',"offers":[' + b",".join(chunks) + b"]}" if chunks else None
    _PANELS[league] = key, now, body
    return body
