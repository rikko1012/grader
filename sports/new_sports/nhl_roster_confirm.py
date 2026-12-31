"""Keep only the original player records when a second observation confirms them.

History only. No source fetch, cross-build cache, forecast, time extension
or stored quote. The normal exact identity and history proof still run.
"""
from collections import Counter
import json
import re
from .identity import instant, team_keys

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


def start(directory, pages, at, stop, clock):
    """Save a bounded first observation in the time left on the calendar read.

    Reading offers can span a collector refresh. A later file is never a
    source of player facts. It can only confirm this exact earlier roster
    against the identical schedule, inside this single build.
    """
    if not pages or clock() >= stop:
        return
    teams, live = set(), []
    try:
        for path, (cutoff, raw) in sorted(pages.items()):
            doc = json.loads(raw, object_pairs_hook=unique_fields)
            if cutoff != at or set(doc) != {"events", "observed_at"} or not isinstance(doc["events"], list):
                return
            if not 0 <= (at - instant(doc["observed_at"])).total_seconds() <= 21600:
                continue
            live.extend(doc["events"])
            if len(live) > 32:
                return
            for event in doc["events"]:
                for team in event["teams"]:
                    tid = team["id"]
                    if type(tid) is not int or not 0 < tid < 100000:
                        return
                    teams.add(tid)
        if not 0 < len(teams) <= 32:
            return
        slate = json.dumps(live, sort_keys=True, allow_nan=False)
    except BAD:
        return
    before, room = {}, 256 * 1024
    for tid in sorted(teams):
        if room <= 0 or clock() >= stop:
            break
        path = directory / "rosters" / (str(tid) + ".json")
        try:
            with path.open("rb") as f:
                raw = f.read(min(32768, room) + 1)
        except OSError:
            continue
        if 0 < len(raw) <= min(room, 32768) and clock() <= stop:
            before[path] = at, raw
        room -= len(raw)
    if len(before) == len(teams):
        pages.early = at, before, slate


def unchanged(early, before, changed, live, wall):
    """The opening slate must be unambiguous even if a transfer later disappears."""
    at, opening, slate = early
    if (len(opening) != len(before) + len(changed) or opening.keys() != before.keys() | changed.keys()
            or not 0 < (wall - at).total_seconds() <= 60):
        return False
    try:
        if slate != json.dumps(live, sort_keys=True, allow_nan=False):
            return False
        seen, teams = set(), {}
        for event in live:
            if not re.fullmatch(r"nhl:nhl:[1-9][0-9]{0,14}", event["id"]):
                return False
            labels = [team_keys(event, team) for team in event["teams"]]
            if not all(labels) or labels[0] & labels[1]:
                return False
            for team in event["teams"]:
                if teams.setdefault(str(team["id"]), team) != team:
                    return False
        for path, (_, raw) in opening.items():
            first = json.loads(raw, object_pairs_hook=unique_fields)
            team = teams[path.stem]
            stamp = instant(first["observed_at"])
            if stamp > at or (wall - stamp).total_seconds() > 21600:
                return False
            proof = _same(first, team)
            for player in first["players"]:
                if player["id"] in seen or not re.fullmatch(r"nhl:nhl:[1-9][0-9]{0,14}", player["id"]):
                    return False
                seen.add(player["id"])
            if path in before:
                if before[path][1] != raw:
                    return False
            else:
                new = json.loads(changed[path], object_pairs_hook=unique_fields)
                if not at < instant(new["observed_at"]) <= wall or proof != _same(new, team):
                    return False
        return True
    except BAD:
        return False


def confirm(original, after, live, players, wall, stats, *, accepted=None):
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
        if accepted is not None:
            # The price pass still rereads the team and must prove it again.
            accepted[path] = before[path]
        if stats is not None:
            stats["nhl_rosters_confirmed"] = stats.get("nhl_rosters_confirmed", 0) + 1
