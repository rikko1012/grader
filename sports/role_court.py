"""Offline league/position and singles tour benchmarks, isolated by canonical store.

Read archived and current observations. Never mix book lines into the population.
Newest ten valid appearances per player, each player's mean gets equal weight.
Partial competition reads are never published.
"""
from collections import defaultdict
from contextlib import closing
from heapq import heappush, heapreplace
import json
import math
import sqlite3
import time

from . import archive, expansion_board, expansion_formats, expansion_history, listed, store
from .expansion import COMPETITIONS
from .expansion_forecasts import position_group

POSITIONS = {"G": "Goalkeepers", "D": "Defenders", "M": "Midfielders", "F": "Forwards"}
CACHE_AGE = 6 * 3600
KEEP_AGE = 24 * 3600
CACHE_VERSION = 1


def _check(deadline):
    if time.monotonic() >= deadline:
        raise TimeoutError("league history deadline")


def _payloads(db, ids, end):
    """Load only one batch of latest revisions. Stream cold files without the full archive LRU."""
    for i in range(0, len(ids), 500):
        _check(end)
        batch = ids[i:i + 500]
        params = ",".join("?" for _ in batch)
        for rid, raw in db.execute(f"SELECT rid,payload FROM records WHERE rid IN ({params})", batch):
            yield rid, store._unpack(raw)
    for rid, raw in archive.stream_payloads(db, ids, deadline=end):
        yield rid, store._unpack(raw)


def _observations(db, league, now, events, end):
    # The identity is event|player|scope|stat within a source. Grouping by this
    # exact key avoids counting duplicate providers or a superseded correction.
    rows = db.execute("""SELECT source_key,source,rid,event_id FROM records_meta_all
        WHERE kind='stat' AND league=? AND late=0 AND known_at<=?
        ORDER BY source_key,source,revision DESC""", (league, now))
    batch = []
    previous = None

    def emit(keys):
        payload = dict(_payloads(db, [rid for _, rid in keys], end))
        last, values = None, []
        for key, rid in keys:
            if last != key and values:
                yield values
                values = []
            values.append(payload[rid])
            last = key
        if values:
            yield values

    for key, source, rid, eid in rows:
        if eid not in events or (key, source) == previous:
            continue
        if len(batch) >= 4000 and previous[0] != key:
            yield from emit(batch)
            batch = []
        previous = (key, source)
        batch.append((key, rid))
    if batch:
        yield from emit(batch)


def _contexts(comp, match, at):
    yield ""
    info = expansion_formats.context(comp, match)
    bo = info.get("best_of") or (expansion_formats.tour_rule(comp, match) or {}).get("best_of")
    if bo not in (3, 5):
        return
    yield f"bo{bo}"
    surface = str(info.get("surface") or "").strip().lower()
    when = info.get("surface_known_at")
    if surface in {"clay", "hard", "grass", "carpet"} and (not when or (listed.timestamp(when) or math.inf) <= at):
        yield f"bo{bo}|{surface}"


def _collect(db, path, sport, comp, at, end):
    league = COMPETITIONS[comp][1]
    now = listed.iso(at)
    db.execute("PRAGMA busy_timeout=50")
    db.execute("PRAGMA cache_size=-1024")
    # Never reset temp_store after store.connect installs the archive views.
    db.set_progress_handler(lambda: int(time.monotonic() >= end), 5000)
    db.execute("BEGIN")
    roles, events, catalog = {}, {}, {}
    if sport == "soccer":
        for pid, blob in db.execute("""SELECT player_id,payload FROM records
            WHERE kind='player' AND league=? AND late=0 AND known_at<=? ORDER BY known_at DESC,revision DESC""",
                                    (league, now)):
            if pid not in roles:
                group = position_group(store._unpack(blob).get("position"))
                if group in POSITIONS:
                    roles[pid] = group
    else:
        catalog = expansion_history.load_formats(path.parent)
        file = path.parent / "matches.json"
        if file.is_file() and file.stat().st_size <= 5_000_000:
            catalog.update(json.loads(file.read_text(encoding="utf-8")))
    seen = set()
    for eid, blob in db.execute("""SELECT event_id,payload FROM records
        WHERE kind='event' AND league=? AND late=0 AND known_at<=? ORDER BY revision DESC""", (league, now)):
        if not eid or eid in seen or not eid.startswith(f"{league}:espn:{comp}:"):
            continue
        seen.add(eid)
        event = store._unpack(blob)
        start = listed.timestamp(event.get("start_utc"))
        if event.get("status") != "final" or not start or not at - 365 * 86400 <= start < at:
            continue
        contexts = tuple(_contexts(comp, catalog.get(eid) or {}, at)) if sport == "tennis" else ("",)
        events[eid] = start, contexts
    if not events:
        return {}
    samples = defaultdict(list)
    for observations in _observations(db, league, now, events, end):
        obs = observations[0]
        pid = obs["participant_id"]
        if sport == "soccer" and pid not in roles:
            continue
        if not pid.startswith(league + ":player:") or obs.get("participant_type") != "player":
            continue
        scope, stat = obs["scope"], obs["stat"]
        if sport == "soccer" and scope not in ("regulation", "first_half", "second_half"):
            continue  # soccer full_game history here is extra-time games only
        if not all(o.get("final") is True and o.get("participation") == "played"
                   and type(o.get("value")) in (int, float) and math.isfinite(o["value"])
                   and o["value"] == obs["value"] for o in observations):
            continue
        eid = obs["event_id"]
        start, contexts = events[eid]
        item = (start, eid, obs["value"])
        for ctx in contexts:
            heap = samples[ctx, pid, stat + "|" + scope]
            if len(heap) < 10:
                heappush(heap, item)
            elif heap[0] < item:
                heapreplace(heap, item)
    tables = {}
    for (ctx, pid, market), games in samples.items():
        key = roles[pid] if sport == "soccer" else comp
        label = POSITIONS[key] if sport == "soccer" else " · ".join(
            [comp.replace("_", " ").upper()] + [part.upper() for part in ctx.split("|") if part])
        table = tables.setdefault(ctx, dict(players={}, cohorts={}))
        table["players"][pid] = key
        group = table["cohorts"].setdefault(key, dict(
            label=label, kind="position" if sport == "soccer" else "tour", markets={}))
        cell = group["markets"].setdefault(market, dict(avg=0, players=0, games=0))
        cell["players"] += 1
        cell["games"] += len(games)
        cell["avg"] += sum(v for _, _, v in games) / len(games)
    for table in tables.values():
        for group in table["cohorts"].values():
            for cell in group["markets"].values():
                cell["avg"] = round(cell["avg"] / cell["players"], 4)
    base = tables.pop("", {})
    if base:
        base["as_of"] = now
        if tables:
            base["contexts"] = tables
    return base


def _signature(path):
    # A read-only open can create an empty WAL. No source data changed.
    return [CACHE_VERSION, *[list(x) if x[1] else [0, 0] for x in expansion_history._file_signature(path)],
            *[p.stat().st_mtime_ns if p.exists() else 0 for p in
              (path.parent / "matches.json", path.parent / "formats.json")]]


def build(sport, at=None, *, seconds=10.0):
    if sport not in ("soccer", "tennis") or seconds <= 0:
        return None
    root = expansion_board.root(sport)
    at = int(time.time() if at is None else at)
    end = time.monotonic() + seconds
    result, pending = {}, []
    cursor = root / "role-league" / "resume.json"
    try:
        resume = json.loads(cursor.read_text(encoding="utf8"))
    except (OSError, ValueError):
        resume = None
    for comp, (game, _) in COMPETITIONS.items():
        if sport != game:
            continue
        path = root / comp / "canonical.db"
        if not path.is_file():
            continue
        cache = root / "role-league" / (comp + ".json")
        try:
            sig = _signature(path)
            age = 0
            if cache.is_file() and cache.stat().st_size <= 5_000_000:
                saved = json.loads(cache.read_text(encoding="utf-8"))
                age = int(saved["at"])
                if 0 <= at - age < KEEP_AGE:
                    # Retain the last complete, dated competition if the
                    # current pass runs out of time before reaching it.
                    if saved["table"]:
                        result[comp] = saved["table"]
                    if at - age < CACHE_AGE and saved["signature"] == sig:
                        continue
        except (OSError, ValueError, TypeError, KeyError):
            age = 0
        pending.append((age, comp, path, cache))
    # A large league reached near the end of a cold pass gets the *whole*
    # budget on the next call. A repeatedly interrupted scan then yields to
    # the next pending league, so no single source can starve its neighbours.
    pending.sort()
    index = next((i for i, item in enumerate(pending) if item[1] == resume), 0)
    pending = pending[index:] + pending[:index]
    next_comp = None
    for i, (_, comp, path, cache) in enumerate(pending):
        if time.monotonic() >= end:
            next_comp = comp
            break
        try:
            sig = _signature(path)
            with closing(store.connect(path, read_only=True)) as db:
                table = _collect(db, path, sport, comp, at, end)
            _check(end)
            if table:
                result[comp] = table
            else:
                result.pop(comp, None)
            expansion_history.atomic_json(cache, dict(signature=sig, at=at, table=table))
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            if time.monotonic() >= end:
                next_comp = comp if i else pending[1 % len(pending)][1]
                break
            continue
    if next_comp != resume:
        try:
            expansion_history.atomic_json(cursor, next_comp)
        except OSError:
            pass
    if result:
        return dict(sport=sport, as_of=min(v["as_of"] for v in result.values()), competitions=result)
