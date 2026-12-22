"""Optional research-only pro-league quotes, bounded by the existing sports books job.

This is not a new scheduler. Only tick() may contact an existing provider,
under the normal worker lease, jurisdiction, refusal and Retry-After rules.
FanDuel and BetRivers require a successful primary read in this same job.
The optional legacy Bovada coupon path additionally requires explicit opt-in.
The service reads only the resulting small, atomic files.
"""
import json
import os
import time
from datetime import datetime, timezone
from itertools import islice

from price_contracts import player_prices as quotes
from .. import flags

SOURCES = quotes.SPORTSBOOKS
CAP = 1024 * 1024
ROWS = 2000
MAX_WALL_S = 15
MIN_LEFT_S = 2
INTERVAL = 180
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


def _enabled(book, sport):
    switch = os.getenv("SPORTS_SUPPLEMENTAL_BOOKS")
    return (sport in quotes.PRO and book in SOURCES and switch != "0"
            and (book in ("fanduel", "betrivers", "unibet_au") or switch == "1")
            and os.getenv("SCOUT_RESEARCH_1220") != "0" and os.getenv("SPORTS_" + book.upper()) != "0"
            and os.getenv("SCOUT_BOOK_" + book.upper()) != "0"
            and os.getenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper()) == "1")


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
    for sport in quotes.PRO:
        if not any(_enabled(book, sport) for book in approved):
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
    if book not in SOURCES or sport not in quotes.PRO:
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


def _save(book, sport, rows, now):
    """No raw responses, private data or odds history. An empty successful read withdraws previous lines."""
    path = _path(book, sport)
    path.parent.mkdir(exist_ok=True, parents=True)
    rows = _compact(rows, CAP // len(SOURCES) - 128, now)
    temp = path.with_suffix(".tmp")
    temp.write_bytes(b'{"offers":[' + b",".join(rows) + b"]}")
    os.replace(temp, path)
    return len(rows)


def panel(sport, now=None):
    """Called on the existing authenticated member board only. No collector or external request."""
    if (sport not in quotes.PRO or os.getenv("SCOUT_NEWSPORT_MEMBER_" + sport.upper()) != "1"
            or os.getenv("SCOUT_RESEARCH_1220") == "0"):
        return None
    now = time.time() if now is None else now
    chunks = []
    for book in SOURCES:
        if not _enabled(book, sport):
            continue
        data = _read(_path(book, sport), CAP // len(SOURCES))
        try:
            batch = (r for r in data.get("offers", []) if r.get("sport") == sport and r.get("book") == book)
            chunks.extend(_compact(batch, CAP // len(SOURCES) - 128, now))
        except (AttributeError, TypeError, ValueError):
            continue
    exchanges = {k for k in quotes.EXCHANGES if os.getenv("SCOUT_BOOK_" + k.upper()) != "0"}
    if exchanges and os.getenv("SCOUT_SUPPLEMENTAL_EXCHANGES") != "0":
        try:
            from sports.supplemental_exchanges import offers
            batch = (r for r in islice(offers(sport, now), ROWS * 2)
                     if r.get("sport") == sport and r.get("book") in exchanges)
            chunks.extend(_compact(batch, CAP, now))
        except Exception:
            pass  # The exchange source is independently optional.
    if not chunks:
        return None
    return b'{"at":' + str(now).encode() + b',"offers":[' + b",".join(chunks) + b"]}"


_FD_TABS = {
    "nhl": ("player-points", "player-shots", "player-assists", "player-goals"),
    "wnba": ("player-points", "player-rebounds", "player-assists", "player-threes", "player-combos"),
    "mlb": ("pitcher-props", "batter-props"),
}


def _read_book(book, sport, event, timeout, tab=None):
    """Use the same endpoints, location and headers as the existing worker. No retries or alternate hosts."""
    from .. import net
    from . import betrivers, bovada, fanduel, unibet_au, supplemental_sources as parser
    from .base import FetchResult
    params, headers = {}, None
    if book == "betrivers":
        base = f"{betrivers.BASE}/{betrivers.operator()}"
        url = (f"{base}/betoffer/event/{event.id}.json" if event else
               f"{base}/listView/{parser.KAMBI_PATHS[sport]}.json")
        params = dict(betrivers.PARAMS)
        if event:
            params["includeParticipants"] = "true"
    elif book == "unibet_au":
        base = unibet_au.BASE
        url = (f"{base}/betoffer/event/{event.id}.json" if event else
               f"{base}/listView/{parser.KAMBI_PATHS[sport]}.json")
        params = dict(unibet_au.PARAMS)
        if event:
            params["includeParticipants"] = "true"
    elif book == "fanduel":
        headers = fanduel.HEADERS
        if event:
            url = fanduel._base() + "/event-page"
            params = {"eventId": event.id, "_ak": fanduel.AK}
            chosen_tab = tab or (_FD_TABS.get(sport) or (None,))[0]
            if chosen_tab:
                params["tab"] = chosen_tab
        else:
            url = fanduel._base() + "/content-managed-page"
            params = {"page": "CUSTOM", "customPageId": sport, "_ak": fanduel.AK}
    elif book == "bovada":
        url = bovada.BASE + (event.link if event else parser.PATHS[sport])
        if not event:
            params = {"marketFilterId": "def", "preMatchOnly": "true", "lang": "en"}
    else:
        raise ValueError("unsupported book")
    try:
        doc = net.get_json(url, params=params, headers=headers, tries=1, timeout=timeout, max_bytes=2 * CAP)
        seen = time.time()
        if event is None:
            games = parser.events(book, sport, doc, seen)
            rows = list(islice(parser.listed(book, sport, games, doc, seen), ROWS))
            return FetchResult(requests=1, http_status=200, events=games, offers=rows)
        return FetchResult(requests=1, http_status=200, offers=parser.detail(book, sport, event, doc, seen))
    except net.HttpError as exc:
        return FetchResult(requests=int(not exc.held), http_status=exc.status, error="provider unavailable",
                           blocked=exc.status in (401, 403), not_before=exc.not_before_iso)
    except Exception as exc:
        return FetchResult(requests=1, error=type(exc).__name__)


def status(db):
    """Admin-only counters. Never expose URLs, response bodies, market data or error text."""
    from . import store
    try:
        raw = store.setting(db, STATUS_KEY, "{}")
        if not isinstance(raw, str) or len(raw) > 8192:
            return {}
        obj = json.loads(raw)
        clean = {}
        for book in SOURCES:
            for sport in quotes.PRO:
                key = book + ":" + sport
                v = obj.get(key)
                if not isinstance(v, dict) or v.get("state") not in ("cooling_down", "budget", "unavailable",
                                                                     "blocked", "checked"):
                    continue
                clean[key] = {"state": v["state"], **{k: v[k] for k in
                              ("checked_at", "events", "requests", "quotes", "http", "listed")
                              if type(v.get(k)) is int and 0 <= v[k] < 10**11}}
        return clean
    except (AttributeError, ValueError, TypeError):
        return {}


def _pass(db, sports, approved, budget, end):
    from . import providers, store, worker
    log = {}
    # At most one eligible league and one event per provider on this pass.
    # Revisit the least recent league first. The existing ladder runs first.
    for book in SOURCES:
        if budget.left(end) < MIN_LEFT_S:
            break
        chosen = [s for s in sports if _enabled(book, s)]
        if not chosen or book not in approved or not providers.PROVIDERS[book].configured()[0]:
            continue
        key = "supplemental:" + book
        state = store.provider_state(db, key)
        last = {s: store.setting(db, key + ":" + s, "") for s in chosen}
        sport = min(chosen, key=lambda s: last[s])
        if time.time() - (quotes.epoch(last[sport]) or 0) < INTERVAL:
            continue
        if any((quotes.epoch(row["cooldown_until"]) or 0) > time.time() for row in
               (state, store.provider_state(db, book))):
            log[book] = {"state": "cooling_down", "sport": sport, "requests": 0}
            continue
        now = datetime.now(timezone.utc)
        store.set_setting(db, key + ":" + sport, store.iso(now), now=now)
        log[book] = entry = {"sport": sport, "requests": 0, "events": 0, "quotes": 0}
        event, tab, listed_games, rows = None, None, set(), []
        for _ in range(2):
            left = budget.left(end)
            if left < MIN_LEFT_S:
                entry["state"] = "budget"
                break
            start = budget.clock()
            timeout = min(5., left - .5)
            result = worker._bounded(_read_book, book, sport, event, timeout, tab, timeout=timeout + .25)
            entry["requests"] += result.requests
            budget.spent(book, sport, fetch_s=budget.clock() - start, reads=result.requests)
            if result.error:
                # Do not overwrite the main provider's timestamps or failure state.
                now = datetime.now(timezone.utc)
                until = worker._cooldown(min(state["failures"], 8), result.blocked, now, result.not_before)
                entry.update(state="blocked" if result.blocked else "unavailable", http=result.http_status)
                result.error = entry["state"]
                store.note_result(db, key, result, now=now, cooldown_until=store.iso(until))
                if result.blocked:
                    _save(book, sport, [], time.time())
                break
            entry["http"] = result.http_status
            if event is None and result.events:
                entry["events"] = len(result.events)
                entry["listed"] = len(result.offers)
                listed_games = {(e.teams, e.start) for e in result.events}
                rows = result.offers
                priced = {(tuple(r["teams"]), r["start"]) for r in rows}
                missing = [e for e in result.events if (e.teams, e.start) not in priced]
                if missing and budget.left(end) >= MIN_LEFT_S:
                    cursor = key + ":cursor:" + sport
                    previous = store.setting(db, cursor, "")
                    tabs = _FD_TABS.get(sport, (None,)) if book == "fanduel" else (None,)
                    slots = [(e, t) for e in missing for t in tabs]
                    prev_pair = previous.split("|", 1) if "|" in previous else [previous, ""]
                    index = next((i + 1 for i, (e, t) in enumerate(slots)
                                  if e.id == prev_pair[0] and (t or "") == prev_pair[1]), 0)
                    event, tab = slots[index % len(slots)]
                    store.set_setting(db, cursor, f"{event.id}|{tab}" if tab else event.id)
                    continue
            elif event is None:
                rows = []
            else:
                prior = _read(_path(book, sport), CAP // len(SOURCES)).get("offers", []) if listed_games else []
                fresh_ids = {r.get("source_id") for r in result.offers if isinstance(r, dict)}
                same_game_keep = book == "fanduel" and tab is not None
                kept = [
                    r for r in prior
                    if isinstance(r, dict)
                    and r.get("sport") == sport
                    and r.get("book") == book
                    and (tuple(r.get("teams") or ()), r.get("start")) in listed_games
                    and (same_game_keep or (tuple(r.get("teams") or ()), r.get("start")) != (event.teams, event.start))
                    and r.get("source_id") not in fresh_ids
                ]
                rows = [*rows, *kept, *result.offers]
            entry.update(state="checked", quotes=_save(book, sport, rows, time.time()))
            store.note_result(db, key, result, now=datetime.now(timezone.utc))
            break
    if log:
        summary = status(db)
        for book, entry in log.items():
            if entry["state"] != "cooling_down":
                summary[book + ":" + entry["sport"]] = dict(entry, checked_at=int(time.time()))
        store.set_setting(db, STATUS_KEY, json.dumps(summary, separators=(",", ":")))
    return log


def tick(budget, report):
    """Run after both ordinary passes, never concurrently with another books collector."""
    from . import store, worker
    approved = successful_primary(report)
    sports = active(approved)
    if (not sports or budget.skipped or budget.over() or
            (budget.left() is not None and budget.left() < MIN_LEFT_S + 1)):
        return {"state": "skipped"}
    end = budget.clock() + MAX_WALL_S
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
