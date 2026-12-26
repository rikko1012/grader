"""Previous maps only when a complete PrizePicks lineup precedes the VLR time.

An earlier provider lock cannot establish that these are the same fixture.
Use the current VLR five on each side to identify players only. Never attach
a forecast, canonical event, settlement identity or price to a prior log.
"""
from collections import defaultdict
import json
import math
import time

from . import esports_discover, store
from .identity import instant

BOOK = "valorant:prizepicks:"
VLR = "valorant:vlr:"


def _name(value):
    # Exact handle including punctuation. Team labels must also match in full.
    return value.strip().casefold() if isinstance(value, str) else ""


def _id(value, prefix):
    return isinstance(value, str) and value.startswith(prefix) and value[len(prefix):].isascii() and value[len(prefix):].isdigit()


def _match(group, events, players, now):
    if len(group) != 10:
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
    if {(_name(r["offer"]["team"]), _name(r["offer"]["player"])) for r in group} != set(by_name):
        return
    return by_name


def attach(directory, rows, as_of, room, deadline):
    from .vlr_history import _log
    groups = defaultdict(list)
    for r in rows:
        o = r.get("offer") or {}
        if o.get("platform") == "prizepicks" and _id(o.get("event_id"), BOOK) and o.get("scope") == "maps1_3":
            groups[o["event_id"]].append(r)
    if room < 256 or not any(len(g) == 10 for g in groups.values()) or time.monotonic() >= deadline:
        return 0
    events, players = esports_discover.load(directory, as_of)
    count = 0
    with store.history_batch() as read:
        def lookup(pid):
            logs = read(directory / "history.db", "valorant", pid, 200, as_of=as_of)
            for g in logs:
                if (g["sport"] != "valorant" or g["source"] != "vlr" or g["player_id"] != pid
                        or not _id(g["event_id"], VLR) or g["scope"] not in ("map1", "map2", "map3", "map4", "map5")
                        or g["context"].get("map_position") != int(g["scope"][-1])):
                    return []
            return logs

        for group in list(groups.values())[:6]:
            if time.monotonic() >= deadline:
                break
            try:
                ids = _match(group, events, players, instant(as_of))
                if not ids:
                    continue
                for row in group:
                    if room < 256 or time.monotonic() >= deadline:
                        return count
                    o = row["offer"]
                    pid, tag = ids[_name(o["team"]), _name(o["player"])]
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
    return count
