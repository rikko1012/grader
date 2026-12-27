"""Previous maps only when a complete PrizePicks lineup precedes the VLR time.

An earlier provider lock cannot establish that these are the same fixture.
Use the current VLR five on each side to identify players only. Never attach
a forecast, canonical event, settlement identity or price to a prior log.
For 30 minutes a verified 5v5 can retain the same nine identities after one
withdrawal. Every remaining quote, the full VLR roster and logs are reread.
"""
from collections import defaultdict
import hashlib
import json
import math
import os
import sqlite3
import time

from . import esports_discover, store
from .identity import instant

BOOK = "valorant:prizepicks:"
VLR = "valorant:vlr:"
SEEN = ".vlr-pp-rosters-v1.json"
MAX_BYTES = 8192


def _name(value):
    # Exact handle including punctuation. Team labels must also match in full.
    return value.strip().casefold() if isinstance(value, str) else ""


def _id(value, prefix):
    return isinstance(value, str) and value.startswith(prefix) and value[len(prefix):].isascii() and value[len(prefix):].isdigit()


def _key(fields):
    return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _read(directory):
    try:
        with (directory / SEEN).open("rb") as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) <= MAX_BYTES:
            data = json.loads(raw)
            slots = data["slots"]
            if isinstance(slots, dict) and len(slots) <= 6 and _key(slots) == data["checksum"]:
                return slots
    except (KeyError, TypeError, OSError, ValueError, RecursionError):
        pass
    return {}


def _match(group, events, players, now, *, saved=None, keep=None):
    if len(group) not in (9, 10):
        return
    first = group[0]["offer"]
    start = instant(first["start"])
    clubs = {_name(first["team"]), _name(first["opponent"])}
    if len(clubs) != 2 or "" in clubs or not now < start:
        return
    candidates = [e for e in events if abs((instant(e["start"]) - start).total_seconds()) <= 86400
                  and {_name(t["aliases"][0]) for t in e["teams"]} == clubs]
    if len(candidates) != 1:
        return
    e, = candidates
    when = instant(e["start"])
    if (e["sport"] != "valorant" or e["source"] != "vlr" or e["status"] != "scheduled"
            or not _id(e["id"], VLR) or len(e["teams"]) != 2 or e["context"].get("best_of") not in (3, 5)
            or not 900 < (when - start).total_seconds() <= 6 * 3600
            or not 0 <= (now - instant(e["observed_at"])).total_seconds() <= 21600):
        return
    teams = {t["id"]: (_name(t["aliases"][0]), t["history_tag"]) for t in e["teams"]}
    # The same pair may play twice. A nearby rematch on either clock, even
    # under a changed team name, invalidates continuity of a partial book.
    repeat = any(other is not e and
            (set(teams) == {t["id"] for t in other["teams"]} or
             {_name(t["aliases"][0]) for t in other["teams"]} == clubs) and
            min(abs((instant(other["start"])-t).total_seconds()) for t in (start, when)) <= 86400
            for other in events)
    if len(group) == 9 and repeat:
        return
    roster = [p for p in players if p["event_id"] == e["id"]]
    if (len(teams) != 2 or not all(teams) or len({_name(t[1]) for t in teams.values()} - {""}) != 2
            or len(roster) != 10 or len({p["id"] for p in roster}) != 10
            or any(sum(p["team_id"] == k for p in roster) != 5 for k in teams)):
        return
    by_name = {}
    for p in roster:
        club, tag = teams[p["team_id"]]
        handle = _name(p["name"])
        if (p["sport"] != "valorant" or p["observed_at"] != e["observed_at"] or not _id(p["id"], VLR)
                or not handle or (club, handle) in by_name):
            return
        by_name[club, handle] = p["id"], tag
    seen = set()
    for row in group:
        o = row["offer"]
        own = _name(o["team"])
        if (any(k in row for k in ("identity", "forecast", "join", "source_lock", "research_log", "link"))
                or o["sport"] != "valorant" or o["platform"] != "prizepicks" or o["event_id"] != first["event_id"]
                or not _id(o["player_id"], BOOK) or o["player_id"] in seen or not o["revision"]
                or row.get("no_forecast") != "no_forecast" or o["scope"] != "maps1_3" or o["stat"] != "kills" or o["variant"] != "standard"
                or o["label"] != "MAPS 1-3 Kills" or not all(isinstance(o["sides"].get(s), dict) for s in ("over", "under"))
                or type(o["line"]) not in (float, int) or not math.isfinite(o["line"]) or o["line"] <= 0
                or not own or {own, _name(o["opponent"])} != clubs or instant(o["start"]) != start
                or (o.get("team_name") and _name(o["team_name"]) != own)
                or (o.get("opponent_name") and _name(o["opponent_name"]) != _name(o["opponent"]))
                or (row.get("quote") or {}).get("fresh") is not True
                or not instant(o["observed_at"]) == instant(row["quote"]["observed_at"]) <= now < instant(row["quote"]["expires_at"])
                or not 0 <= (now - instant(o["observed_at"])).total_seconds() <= 300):
            return
        seen.add(o["player_id"])
    names = {(_name(r["offer"]["team"]), _name(r["offer"]["player"])) for r in group}
    if len(names) != len(group) or not names.issubset(by_name):
        return
    # Only a previously complete PP sheet can establish the *same* player
    # bindings after a withdrawal. No prices or logs are retained or reused.
    key = _key([first["event_id"], start.isoformat(), e["id"], when.isoformat(),
                e["context"]["best_of"], sorted(teams.items()), sorted(by_name.items())])
    bound = {_key([o["player_id"], _name(o["player"]), _name(o["team"]), _name(o["opponent"])])
             for o in (r["offer"] for r in group)}
    if len(group) == 10:
        if not repeat and keep is not None:
            stamp = min(instant(r["offer"]["observed_at"]) for r in group)
            keep[key] = [stamp.isoformat(), sorted(bound)]
    else:
        stamp, known = (saved or {}).get(key, (None, []))
        if (not stamp or len(set(known)) != 10 or not bound.issubset(known)
                or not 0 < (now - instant(stamp)).total_seconds() <= 1800
                or any(instant(r["offer"]["observed_at"]) <= instant(stamp) for r in group)):
            return
        if keep is not None:
            keep[key] = [stamp, known]  # never extend the complete read
    return by_name, e["id"]


def _prime(read, directory, people, as_of, deadline):
    """Warm at most three adjacent, verified PP players on this batch's pinned source only."""
    if os.environ.get("SPORTS_VAL_PP_GROUP_1226", "1") != "1":
        return
    window = next(iter(getattr(read, "vlr_windows", ())), None)
    if (window is None or window.source != directory / "history.db" or window.sport != "valorant"
            or window.sample != 200 or not window.con.in_transaction):
        return
    ids = [pid for pid, _ in people if pid not in window.players]
    if not 2 <= len(ids) <= 3 or len(set(ids)) != len(ids) or any(not _id(p, VLR) for p in ids):
        return
    from . import nhl_sources, nhl_window
    # As in Window.single, keep ALL revisions and import stamps. The existing
    # reader still ranks each player at the current cutoff before decoding it.
    limit = len(ids) * nhl_sources.MAX_REVISIONS
    known = ("(SELECT imported_at FROM import_availability WHERE revision=o.revision)"
             if window.has_import else "NULL")
    # Skip payload pages entirely if any player needs the large-window reader.
    # These bounded tests use the same covering index as the rowid lookup.
    fits = " AND ".join("NOT EXISTS (SELECT 1 FROM observations INDEXED BY revision_latest "
                        "WHERE sport='valorant' AND player=? LIMIT 1 OFFSET ?)" for _ in ids)
    sql = f"""SELECT player,event,scope,start,observed,rowid,revision,payload,{known}
        FROM observations o WHERE {fits} AND rowid IN (
            SELECT rowid FROM observations INDEXED BY revision_latest
            WHERE sport='valorant' AND player IN ({','.join('?' * len(ids))}) LIMIT ?
        ) ORDER BY rowid"""
    values, sizes = {p: [] for p in ids}, defaultdict(int)
    con = window.con
    con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1024)
    try:
        checks = [value for pid in ids for value in (pid, nhl_sources.MAX_REVISIONS)]
        for i, raw in enumerate(con.execute(sql, (*checks, *ids, limit + 1))):
            pid, row = raw[0], raw[1:]
            if i >= limit or time.monotonic() >= deadline:
                return  # A partial player must never reach the cache.
            sizes[pid] += len(row[6])
            if sizes[pid] > window.player_bytes or len(values[pid]) >= nhl_sources.MAX_REVISIONS:
                return
            values[pid].append(row)
        if not any(values.values()):
            return  # Overflow and no hits both fall back to individual reads.
        cutoff = store._instant(as_of)
        ready = {}
        for pid, rows in values.items():
            if not con.in_transaction or time.monotonic() >= deadline:
                return
            window.cache(pid, rows, cutoff)
            if pid in window.players:
                # Consume this same source once without an immediate compression round trip.
                ready[pid] = nhl_window.select(rows, cutoff, limit=window.sample)
        return ready
    except (sqlite3.Error, TypeError, ValueError, KeyError):
        pass  # Unsupported index or damaged row. Fall through to the regular reader.
    finally:
        con.set_progress_handler(None, 0)


def attach(directory, rows, as_of, room, deadline):
    from .vlr_history import _log
    groups, slots, by_pair = defaultdict(list), defaultdict(int), defaultdict(set)
    for r in rows:
        o = r.get("offer") or {}
        if o.get("platform") == "prizepicks" and _id(o.get("event_id"), BOOK):
            slots[o["event_id"]] += 1
            by_pair[frozenset((_name(o.get("team")), _name(o.get("opponent"))))].add(o["event_id"])
            if o.get("scope") == "maps1_3":
                groups[o["event_id"]].append(r)
    if room < 256 or not any(len(g) in (9, 10) for g in groups.values()) or time.monotonic() >= deadline:
        return 0
    saved, keep = _read(directory), {}
    events, players = esports_discover.load(directory, as_of)
    count = 0
    with store.history_batch(reuse_vlr=True, vlr_sample=200) as read:
        page = {}

        def lookup(pid):
            packed = page.pop(pid, None)
            if packed is not None and not any(w.source == directory / "history.db" and w.con.in_transaction
                                               for w in read.vlr_windows):
                page.clear()
                packed = None  # The ordinary reader can recover a lost snapshot.
            logs = (store._unpack(packed) if packed is not None else
                    read(directory / "history.db", "valorant", pid, 200, as_of=as_of))
            for g in logs:
                if (g["sport"] != "valorant" or g["source"] != "vlr" or g["player_id"] != pid or g["event_id"] == current
                        or not _id(g["event_id"], VLR) or g["scope"] not in ("map1", "map2", "map3", "map4", "map5")
                        or g["context"].get("map_position") != int(g["scope"][-1])):
                    return []
            return logs

        candidates = [g for g in groups.values() if len(g) in (9, 10)]
        for group in sorted(candidates, key=len, reverse=True)[:6]:
            if time.monotonic() >= deadline:
                break
            try:
                first = group[0]["offer"]
                pair = frozenset((_name(first["team"]), _name(first["opponent"])))
                unique = slots[first["event_id"]] == len(group) and len(by_pair[pair]) == 1
                if not unique and len(group) != 10:
                    continue
                match = _match(group, events, players, instant(as_of), saved=saved,
                               keep=keep if unique else None)
                if not match:
                    continue
                ids, current = match
                page.clear()
                people = [ids[_name(r["offer"]["team"]), _name(r["offer"]["player"])] for r in group]
                for i, (row, (pid, tag)) in enumerate(zip(group, people)):
                    if room < 256 or time.monotonic() >= deadline:
                        return count
                    # The first usual read pins the WAL view and checks the on-disk stamp.
                    if i % 3 == 1 and room >= 768:
                        page = _prime(read, directory, people[i:i + 3], as_of, deadline) or {}
                        if time.monotonic() >= deadline:
                            return count
                    o = row["offer"]
                    log = _log(o, pid, tag, lookup, as_of, normalize=_name)
                    if not log:
                        continue
                    size = len(json.dumps(log, ensure_ascii=True, allow_nan=False).encode()) + 48
                    if size <= room and time.monotonic() < deadline:
                        row["research_log"] = log
                        room -= size
                        count += 1
            except (KeyError, ValueError, AttributeError, TypeError, IndexError):
                continue
    if keep != saved and time.monotonic() < deadline:
        try:
            from .member import write
            doc = dict(slots=keep, checksum=_key(keep))
            if len(json.dumps(doc)) <= MAX_BYTES:
                write(directory / SEEN, doc)
        except OSError:
            pass  # optional evidence must not disturb a normal 10-player pass
    return count
