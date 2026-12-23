"""Sportsbook player prices of every league beside NBA / NFL (all-props-1222: NHL, soccer, college football and basketball, WNBA
and MLB in season), bounded by the existing sports books job.

This is not a new scheduler. Only tick() may contact an existing provider,
under the normal worker lease, jurisdiction, refusal and Retry-After rules.
Every book requires a successful primary read in this same job; turn() accepts the last job's, still fresh. Unibet AU shares Kambi
with BetRivers.
A pass gives each book its share of MAX_WALL_S, one request at a time under the host's own spacing (sports/net.py), and reads the
matches whose prices are the oldest (league_store). The service reads only the resulting small, atomic files.
Switches: SCOUT_ALL_PROPS=0 (NHL / MLB / WNBA only), SPORTS_SUPPLEMENTAL_BOOKS=0 (nothing), SPORTS_<BOOK>=0 / SCOUT_BOOK_<BOOK>=0.
"""
import json
import os
import time
from datetime import datetime, timezone
from itertools import islice

from price_contracts import player_prices as quotes
from scout_flags import all_props
from .. import flags
from . import league_store

SOURCES = quotes.SPORTSBOOKS
CAP = 1024 * 1024
ROWS = 6000                     # rows of one league's published panel, all books
READ_ROWS = 4000                # rows taken from one answer
MAX_WALL_S = 25
MIN_LEFT_S = 2
READS = 8                       # requests per book per pass
INTERVAL = 60
TURN_S = 240                    # no pass for this long: the next books job starts with one (turn)
TURN_WALL_S = 20
SEEN_OK_S = 2700                # that job's books: their ordinary reader answered this recently and has not failed since
PANEL_S = 20                    # one built panel is reused this long while its files are unchanged
STATUS_KEY = "supplemental:status"


def successful_primary(report):
    """An actual complete refresh in this job, not yesterday's health check or a stale disk row."""
    done, failed = set(), set()
    for league in ("nba", "nfl"):
        summary = report.get(league) or {}
        for batch in (summary.get("books") or {}, summary.get("books_other") or {}):
            if batch.get("lease_lost") or batch.get("busy"):
                return set()
            for book, info in (batch.get("providers") or {}).items():
                if book not in SOURCES:
                    continue
                if info.get("error") or info.get("cooling_down_until") or info.get("time_skipped"):
                    failed.add(book)
                elif info.get("fetched", 0) > 0 and info.get("offers", 0) > 0:
                    done.add(book)
    return done - failed


def leagues():
    return tuple(s for s in quotes.LEAGUES if s != "tennis") if all_props.on() else quotes.PRO


def _lists(book, sport):
    """What to read for this league's open matches at this book; () = the book has no readable page for it."""
    from . import supplemental_sources as parser
    if book == "fanduel":
        return (parser.FANDUEL_PAGES.get(sport, sport),)
    if book == "bovada":
        return (parser.PATHS[sport],) if sport in parser.PATHS else ()
    return parser.KAMBI_PATHS[sport]


def _enabled(book, sport):
    return (sport in leagues() and book in SOURCES and bool(_lists(book, sport)) and os.getenv("SPORTS_SUPPLEMENTAL_BOOKS") != "0"
            and os.getenv("SCOUT_RESEARCH_1220") != "0" and os.getenv("SPORTS_" + book.upper()) != "0"
            and os.getenv("SCOUT_BOOK_" + book.upper()) != "0"
            and (sport == "soccer" or os.getenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper()) == "1"))


def _read(path, limit):
    try:
        if path.stat().st_size > limit:
            return {}
        obj = json.loads(path.read_bytes())
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


def active(approved, now=None):
    """No offseason litter or new work when there is no current board to match."""
    if (not approved or not flags.on("SPORTS_INGEST") or os.getenv("SPORTS_BOOKS_JOB") == "0"
            or os.getenv("SCOUT_RESEARCH_1220") == "0"):
        return ()
    from ..new_sports import member
    now = time.time() if now is None else now
    eligible = []
    for sport in leagues():
        if not any(_enabled(book, sport) for book in approved):
            continue
        if sport == "soccer":
            try:
                from .. import expansion_board
                if (expansion_board.enabled(sport)
                        and 0 <= now - (expansion_board.root(sport) / "board.json").stat().st_mtime <= 3600):
                    eligible.append(sport)
            except (OSError, ValueError):
                pass
            continue
        doc = _read(member._default_root() / sport / member.STATUS_NAME, 4096)
        built = quotes.epoch(doc.get("built_at"))
        if (doc.get("schema") == "ns-member-status-1" and doc.get("status") == "written"
                and doc.get("sport") == sport and type(doc.get("rows")) is int and doc["rows"] > 0
                and built and 0 <= now - built <= member.SNAPSHOT_MAX_AGE_S):
            eligible.append(sport)
    return tuple(eligible)


def _path(book, sport):
    from .. import config
    if book not in SOURCES or sport not in quotes.LEAGUES:
        raise ValueError("unsupported sport")
    return config.DATA_DIR / "snapshots" / "supplemental_books" / f"{book}-{sport}.json"


def _compact(batch, limit, now):
    chunks, size = [], 0
    # A rejected source row should not consume a published slot. Bound work
    # separately so a malformed or unlimited iterator cannot hold this reader.
    for r in islice(batch, ROWS * 2):
        if len(chunks) >= ROWS:
            break
        value = quotes._public(r, r.get("sport"), now) if isinstance(r, dict) else None
        if not value:
            continue
        encoded = json.dumps(value, separators=(",", ":"), allow_nan=False).encode()
        size += len(encoded) + 1
        if size > limit:
            break
        chunks.append(encoded)
    return chunks


_PANELS = {}                    # sport -> (file stamps, switches, built at, body)


def _stamp(path):
    try:
        st = path.stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def panel(sport, now=None):
    """Called on the existing authenticated member board only. No collector or external request."""
    if (sport not in leagues() or os.getenv("SCOUT_RESEARCH_1220") == "0"
            or (sport != "soccer" and os.getenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper()) != "1")):
        return None
    now = time.time() if now is None else now
    active = [book for book in SOURCES if _enabled(book, sport)]
    exchanges = {k for k in quotes.EXCHANGES if os.getenv("SCOUT_BOOK_" + k.upper()) != "0"}
    if os.getenv("SCOUT_SUPPLEMENTAL_EXCHANGES") == "0" or sport not in quotes.PRO:
        exchanges = set()
    key = tuple(_stamp(_path(b, sport)) for b in active), tuple(active), tuple(sorted(exchanges))
    held = _PANELS.get(sport)
    if held and held[0] == key and 0 <= now - held[1] < PANEL_S:
        return held[2]
    chunks = []
    for book in active:
        doc = league_store.load(_path(book, sport))
        try:
            # one book's share: a full slate of one never takes the others' place
            batch = league_store.fit(league_store.valid(doc, book, sport, now), ROWS // max(1, len(active)))
            chunks.extend(_compact(batch, league_store.FILE_CAP, now))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        finally:
            doc = None
    if exchanges:
        try:
            from sports.supplemental_exchanges import offers
            batch = (r for r in islice(offers(sport, now), ROWS * 2)
                     if r.get("sport") == sport and r.get("book") in exchanges)
            chunks.extend(_compact(batch, CAP, now))
        except Exception:
            pass  # The exchange source is independently optional.
    body = b'{"at":' + str(now).encode() + b',"offers":[' + b",".join(chunks) + b"]}" if chunks else None
    _PANELS[sport] = key, now, body
    return body


def _read_book(book, sport, listing, event, tab, timeout):
    """Use the same endpoints, location and headers as the existing worker. No retries or alternate hosts."""
    from .. import net
    from . import betrivers, bovada, fanduel, unibet_au, supplemental_sources as parser
    from .base import FetchResult
    params, headers = {}, None
    if book in ("betrivers", "unibet_au"):
        own = betrivers if book == "betrivers" else unibet_au
        base = f"{betrivers.BASE}/{betrivers.operator()}" if book == "betrivers" else unibet_au.BASE
        url = f"{base}/betoffer/event/{event.id}.json" if event else f"{base}/listView/{listing}.json"
        params = dict(own.PARAMS)
        if event:
            params["includeParticipants"] = "true"
    elif book == "fanduel":
        headers = fanduel.HEADERS
        if event:
            url = fanduel._base() + "/event-page"
            params = {"eventId": event.id, "_ak": fanduel.AK, **({"tab": tab} if tab else {})}
        else:
            url = fanduel._base() + "/content-managed-page"
            page, _, kind = listing.partition(":")
            params = ({"page": page, "eventTypeId": kind, "_ak": fanduel.AK} if kind else
                      {"page": "CUSTOM", "customPageId": listing, "_ak": fanduel.AK})
    elif book == "bovada":
        url = bovada.BASE + (event.link if event else listing)
        if not event:
            params = {"marketFilterId": "def", "preMatchOnly": "true", "lang": "en"}
    else:
        raise ValueError("unsupported book")
    drops = {}
    try:
        doc = net.get_json(url, params=params, headers=headers, tries=1, timeout=timeout, max_bytes=2 * CAP)
        seen = time.time()
        if event is None:
            games = parser.events(book, sport, doc, seen)
            rows = list(islice(parser.listed(book, sport, games, doc, seen, drops), READ_ROWS))
            result = FetchResult(requests=1, http_status=200, events=games, offers=rows)
        else:
            rows = parser.detail(book, sport, event, doc, seen, drops)[:READ_ROWS]
            result = FetchResult(requests=1, http_status=200, offers=rows)
            if book == "fanduel":
                result.tabs = parser.tabs(sport, doc)
        result.drops = drops
        return result
    except net.HttpError as exc:
        result = FetchResult(requests=int(not exc.held), http_status=exc.status, error="provider unavailable",
                             blocked=exc.status in (401, 403), not_before=exc.not_before_iso)
        # One match's page is gone (withdrawn or started): this match only, never a book that is down.
        result.gone = event is not None and exc.status == 404 and not exc.held
        return result
    except Exception as exc:
        return FetchResult(requests=1, error=type(exc).__name__)


def status(db):
    """Admin-only counters. Never expose URLs, response bodies, market data or error text."""
    from . import store
    try:
        raw = store.setting(db, STATUS_KEY, "{}")
        if not isinstance(raw, str) or len(raw) > 32768:
            return {}
        obj = json.loads(raw)
        clean = {}
        for book in SOURCES:
            for sport in quotes.LEAGUES:
                key = book + ":" + sport
                v = obj.get(key)
                if not isinstance(v, dict) or v.get("state") not in ("cooling_down", "budget", "unavailable",
                                                                     "blocked", "checked"):
                    continue
                clean[key] = {"state": v["state"], **{k: v[k] for k in
                              ("checked_at", "events", "requests", "quotes", "http", "listed", "left_out", "matches_priced")
                              if type(v.get(k)) is int and 0 <= v[k] < 10**11}}
                # the book's own market names this app has no stat for (all-props-1222): words only, no price, no player
                names = v.get("unmapped")
                if isinstance(names, dict):
                    clean[key]["unmapped"] = {str(k)[:90]: n for k, n in list(names.items())[:12] if type(n) is int}
        return clean
    except (AttributeError, ValueError, TypeError):
        return {}


def _visit(db, book, sport, budget, end, state, entry):
    """This book's due reads of one league until its time or request share ends. False = stop this book for this pass."""
    from . import store, supplemental_sources as parser, worker
    path = _path(book, sport)
    doc, names, dirty = league_store.load(path), {}, False
    go_on = True
    try:
        while entry["reads"] < READS:
            left = budget.left(end)
            if left < MIN_LEFT_S:
                go_on = False
                break
            now = time.time()
            listing = next((p for p in _lists(book, sport)
                            if now - (doc["lists"].get(p) or {}).get("at", 0) >= league_store.LIST_S), None)
            event = tab = key = None
            if listing is None:
                wanted = league_store.due(doc, parser.FANDUEL_TABS[sport] if book == "fanduel" else (), now)
                if wanted is None:
                    break
                key, row, tab = wanted
                event = parser.Event(row[0], row[1], tuple(row[2]), row[3], row[4])
            started, timeout = budget.clock(), min(5., left - .5)
            result = worker._bounded(_read_book, book, sport, listing, event, tab, timeout, timeout=timeout + .25)
            entry["requests"] += result.requests
            entry["reads"] += 1
            budget.spent(book, sport, fetch_s=budget.clock() - started, reads=result.requests)
            entry["http"] = result.http_status
            for (_, _, label), n in (getattr(result, "drops", None) or {}).items():
                names[label] = names.get(label, 0) + n
            if result.error and not getattr(result, "gone", False):
                # Do not overwrite the main provider's timestamps or failure state.
                at = datetime.now(timezone.utc)
                until = worker._cooldown(min(state["failures"], 8), result.blocked, at, result.not_before)
                entry["state"] = "blocked" if result.blocked else "unavailable"
                result.error = entry["state"]
                store.note_result(db, "supplemental:" + book, result, now=at, cooldown_until=store.iso(until))
                if result.blocked:
                    for s in quotes.LEAGUES:
                        if _path(book, s).exists():
                            league_store.clear(_path(book, s))
                    doc, dirty = None, False
                return False
            now, dirty, entry["state"] = time.time(), True, "checked"
            if listing is not None:
                doc["lists"][listing] = {"at": int(now), "events": [[e.id, e.start, list(e.teams), e.competition, e.link]
                                                                    for e in result.events]}
                priced = {}
                for r in result.offers:
                    priced.setdefault((tuple(r["teams"]), r["start"]), []).append(r)
                for k in [k for k in doc["groups"] if k.startswith("list|" + listing + "|")]:
                    del doc["groups"][k]
                for e in result.events:
                    rows = priced.get((e.teams, e.start))
                    if rows:
                        league_store.put(doc, f"list|{listing}|{e.id}", e.start, rows, now)
                        entry["listed"] += len(rows)
            else:
                # A withdrawn match page has no prices: its old ones leave with it.
                league_store.put(doc, key, event.start, [] if result.error else result.offers, now)
                if getattr(result, "tabs", None) is not None:
                    doc.setdefault("tabs", {})[event.id] = list(result.tabs)
            if not result.error:
                store.note_result(db, "supplemental:" + book, result, now=datetime.now(timezone.utc))
    finally:
        if doc is not None:
            now = time.time()
            if dirty:
                entry["quotes"], entry["left_out"] = league_store.save(path, doc, now)
            entry["events"] = len(league_store.events(doc, now))
            entry["matches_priced"] = len({k.rpartition("|")[2] if k.startswith("list|") else k.partition("|")[0]
                                           for k, g in doc["groups"].items() if g.get("rows")})
        if names:
            entry["unmapped"] = dict(sorted(names.items(), key=lambda x: -x[1])[:12])
    return go_on


def _pass(db, sports, approved, budget, end):
    """Each approved book gets an equal share of the time left; inside it the league visited longest ago goes first."""
    from . import providers, store
    log = {}
    waiting = [b for b in SOURCES if b in approved and any(_enabled(b, s) for s in sports) and providers.PROVIDERS[b].configured()[0]]
    for i, book in enumerate(waiting):
        if budget.left(end) < MIN_LEFT_S:
            break
        stop = budget.clock() + budget.left(end) / (len(waiting) - i)
        key = "supplemental:" + book
        last = {s: store.setting(db, key + ":" + s, "") for s in sports if _enabled(book, s)}
        entries = log.setdefault(book, [])
        reads = 0
        for sport in sorted(last, key=lambda s: last[s]):
            if time.time() - (quotes.epoch(last[sport]) or 0) < INTERVAL:
                continue
            state = store.provider_state(db, key)
            if any((quotes.epoch(row["cooldown_until"]) or 0) > time.time() for row in (state, store.provider_state(db, book))):
                entries.append({"state": "cooling_down", "sport": sport, "requests": 0})
                break
            if reads >= READS or budget.left(stop) < MIN_LEFT_S:
                break
            now = datetime.now(timezone.utc)
            store.set_setting(db, key + ":" + sport, store.iso(now), now=now)
            entry = {"sport": sport, "state": "current", "requests": 0, "events": 0, "quotes": 0, "listed": 0, "reads": reads}
            entries.append(entry)
            going = _visit(db, book, sport, budget, stop, state, entry)
            reads = entry.pop("reads")
            if not going:
                break
    log = {book: entries for book, entries in log.items() if entries}
    if log:
        summary = status(db)
        for book, entries in log.items():
            for entry in entries:
                if entry["state"] not in ("cooling_down", "current"):
                    summary[book + ":" + entry["sport"]] = dict(entry, checked_at=int(time.time()))
        store.set_setting(db, STATUS_KEY, json.dumps(summary, separators=(",", ":")))
    # one league read: that entry itself (the job report's shape since 2026-12-20); more: the first, with the rest beside it
    return {book: dict(entries[0], **({"more": entries[1:]} if len(entries) > 1 else {})) for book, entries in log.items()}


def turn(budget):
    """The other leagues' pass at the START of a job when none ran for TURN_S (books-turn-1223). On a night full of NBA and NFL games
    the ordinary passes use the whole job, so the time left over for tick() never came and those prices went unread for hours.
    Same lease, spacing, Retry-After, jurisdiction and refusal rules; a book takes part only while its ordinary reader is well."""
    from . import store
    if not active(SOURCES):
        return None
    db, now = store.connect(), time.time()
    try:
        last = max((quotes.epoch(store.setting(db, f"supplemental:{b}:{s}", "")) or 0 for b in SOURCES for s in quotes.LEAGUES), default=0)
        if now - last < TURN_S:
            return None
        well = {b for b in SOURCES if _well(store.provider_state(db, b), now)}
    finally:
        db.close()
    return tick(budget, None, approved=well, wall=TURN_WALL_S) if well else None


def _well(state, now):
    ok = quotes.epoch(state["last_ok_at"]) if state["last_ok_at"] else None
    return (bool(ok) and 0 <= now - ok <= SEEN_OK_S and not state["failures"] and not state["blocked"]
            and (quotes.epoch(state["cooldown_until"]) or 0 if state["cooldown_until"] else 0) <= now)


def tick(budget, report, approved=None, wall=MAX_WALL_S):
    """Run after both ordinary passes, never concurrently with another books collector."""
    from . import store, worker
    approved = successful_primary(report) if approved is None else approved
    sports = active(approved)
    if (not sports or budget.skipped or budget.over() or
            (budget.left() is not None and budget.left() < MIN_LEFT_S + 1)):
        return {"state": "skipped"}
    end = budget.clock() + wall
    if budget.end is not None:
        end = min(end, budget.end - 1)
    db = store.connect()
    try:
        now = datetime.now(timezone.utc)
        if not store.take_lease(db, worker.HOLDER, worker.LEASE_TTL_S, now=now):
            return {"state": "busy"}
        try:
            worker.load_holds(db, now)
            return _pass(db, sports, approved, budget, end)
        finally:
            try:
                worker.save_holds(db, datetime.now(timezone.utc))
            finally:
                store.release_lease(db, worker.HOLDER)
    finally:
        db.close()
