"""Keep only the original player records when a second observation confirms them.

Price ladders only. No source fetch, cross-build cache, forecast, time extension
or stored quote. The normal exact identity and history proof still run.
"""
from collections import Counter
import json
from .identity import instant

BAD = (AttributeError, ValueError, TypeError, IndexError, KeyError, OverflowError, RecursionError)


def unique_fields(items):
    data = dict(items)
    if len(data) != len(items):
        raise ValueError("repeated source field")
    return data


def _same(doc, team):
    # Compare the entire official team and player payload, including aliases,
    # context and order. The only permitted differences are the two clocks.
    stamp = doc["observed_at"]
    rows = doc["players"]
    if (set(doc) != {"team", "observed_at", "players"} or doc["team"] != team
            or type(team["id"]) is not int or team["id"] < 1
            or type(doc["team"]["id"]) is not int
            or not all(isinstance(a, str) and a.strip() for a in team["aliases"])
            or not isinstance(rows, list) or not 0 < len(rows) <= 64):
        raise ValueError("expected a complete official roster")
    for row in rows:
        key = row["id"]
        if (set(row) != {"id", "sport", "team_id", "name", "aliases", "role", "observed_at", "context"}
                or not key.startswith("nhl:nhl:") or not key[8:].isdecimal()
                or row["sport"] != "nhl" or type(row["team_id"]) is not int or row["team_id"] != team["id"]
                or row["observed_at"] != stamp or row["role"] not in ("C", "L", "R", "D", "G")
                or row["aliases"] != [] or not isinstance(row["context"], dict)
                or not isinstance(row["name"], str) or not row["name"].strip()):
            raise ValueError("incomplete skater identity")
    return json.dumps([doc["team"], [dict(r, observed_at=None) for r in rows]], sort_keys=True, allow_nan=False)


def confirm(original, after, live, players, wall, stats):
    """A missing, changed, stale, ambiguous or withdrawn roster cannot come back."""
    at, before, slate, _ = original
    if stats is not None:
        stats["nhl_rosters_later"] = len(after)
    if not 0 < (wall - at).total_seconds() <= 60 or not before or None in after.values():
        return
    try:
        if slate != json.dumps(live, sort_keys=True, allow_nan=False):
            return
        teams = {}
        for event in live:
            start = instant(event["start"])
            if start <= at:
                continue
            valid = start > wall and 0 <= (wall - instant(event["observed_at"])).total_seconds() <= 21600
            for team in event["teams"]:
                tid = str(team["id"])
                # A new, eligible game cannot vouch for an earlier game
                # that aged out during this same read.
                teams[tid] = team if valid and tid not in teams else None
        counts = Counter(pid for pid, _ in players)
        updates = {}
        for path, raw in after.items():
            doc = json.loads(raw, object_pairs_hook=unique_fields)
            counts.update(row["id"] for row in doc["players"])
            updates[path] = doc
    except BAD:
        return
    for path, doc in updates.items():
        if path not in before or not teams.get(path.stem):
            continue
        try:
            cutoff, raw = before[path]
            first = json.loads(raw, object_pairs_hook=unique_fields)
            seen = instant(first["observed_at"])
            team = teams[path.stem]
            if (cutoff != at or seen > at or (wall - seen).total_seconds() > 21600
                    or not at < instant(doc["observed_at"]) <= wall
                    or _same(first, team) != _same(doc, team)
                    or any(counts[p["id"]] != 1 for p in first["players"])):
                continue
        except BAD:
            continue
        for player in first["players"]:
            players[player["id"], path.stem] = seen, player
        if stats is not None:
            stats["nhl_rosters_confirmed"] = stats.get("nhl_rosters_confirmed", 0) + 1
