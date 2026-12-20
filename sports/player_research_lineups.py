"""Optional ESPN match lineups. Use leftover research file space after every existing field."""
from collections import defaultdict
import json
import os

from .listed import timestamp


def enabled():
    return os.environ.get("SCOUT_RESEARCH_1220") != "0"


def _label(value):
    if isinstance(value, str) and len(value) <= 90:
        return " ".join(value.split())
    return ""


def roster(match, facts, before):
    """parse_context accepts exactly eleven source-listed starters per side. Recheck the
    named match roster too. Never treat a team roster, prediction or missing status as a start.
    """
    eid = match["event_id"]
    start, cutoff = timestamp(match["start"]), timestamp(before)
    if not start or not cutoff or not cutoff < start <= cutoff + 6 * 3600:
        return None
    teams = {p["id"]: _label(p.get("name")) for p in match.get("participants", ())}
    if len(teams) != 2 or not all(teams.values()) or len(set(teams.values())) != 2:
        return None
    players = {p["id"]: p for p in match.get("players", ()) if p.get("team_id") in teams}
    if len(players) != len(match.get("players", ())):
        return None
    by_team, roles, stamps = defaultdict(dict), {}, []
    for f in facts:
        if (f.league != "soccer" or f.source != "espn" or f.status != "source_listed"
                or f.event_id != eid or f.subject_id not in players or f.present not in ("yes", "no")):
            continue
        at, seen = timestamp(f.known_at), timestamp(f.observed_at)
        if not at or not seen or not start - 6 * 3600 <= min(at, seen) <= max(at, seen) <= cutoff:
            continue
        pid = f.subject_id
        if f.kind == "role" and f.present == "yes":
            roles[pid] = _label(f.detail)
        if f.kind == "starter":
            pool = by_team[players[pid]["team_id"]]
            if pid in pool:
                return None
            pool[pid] = f.present == "yes"
            stamps.append(at)
    sides = []
    for tid, statuses in by_team.items():
        if sum(statuses.values()) != 11 or len(statuses) > 32:
            continue
        names = [[_label(players[pid].get("name")), roles.get(pid, ""), int(active)]
                 for pid, active in statuses.items()]
        if not all(p[0] for p in names) or len({p[0] for p in names}) != len(names):
            continue
        sides.append([teams[tid], sorted(names, key=lambda r: (-r[2], r[1], r[0]))])
    if sides:
        return {"source": "espn", "xi": sides, "start": start, "seen": max(stamps)}


def _size(obj):
    return len(json.dumps(obj, separators=(",", ":")))


def append(doc, players, lineups, old, limit, events_limit):
    """Use space left after publication. No removal, replacement or truncation of existing markets."""
    if not enabled():
        return
    at = timestamp(doc.get("at"))
    if not at:
        return
    wanted = {}
    for x in players.values():
        e = x.get("event") or {}
        start = timestamp(e.get("start"))
        eid = (x.get("identity") or {}).get("event_id")
        if eid and eid == e.get("event_id") and start and at < start <= at + 6 * 3600:
            wanted[eid] = start
    if not wanted:
        return
    events = dict(doc.get("events") or {})
    room = min(64000, events_limit - _size(events), limit - 1024 - _size(doc))
    changed = False
    for eid in sorted(wanted, key=wanted.get):
        row = lineups.get(eid)
        if eid not in lineups:
            # The ordinary worker can carry a fresh, unchanged research entry.
            row = next((r for r in old.get(eid, ()) if r.get("xi")), None)
        if (not row or row.get("source") != "espn" or row.get("start") != wanted[eid]
                or not 0 <= at - row.get("seen", 0) <= 6 * 3600):
            continue
        cost = _size({eid: [row]}) + 1
        if cost <= room:
            events[eid] = [*events.get(eid, ()), row]
            room -= cost
            changed = True
    if changed:
        doc["events"] = events


def _percentages(raw, fixture, when, athlete):
    """Team possession is a match-level percentage, never a player's time on the ball."""
    if (raw.get("source") != "espn" or raw.get("event") != fixture or raw.get("start") != when
            or not fixture.startswith("soccer:espn:" + str(raw.get("competition")) + ":")):
        return None
    teams = (raw["home"], raw["away"])
    if (len(set(teams)) != 2 or set(raw["players"]) != set(teams) or set(raw["teams"]) != set(teams)
            or sum(p.count(athlete) for p in raw["players"].values()) != 1):
        return None
    pct = [raw["teams"][t].get("possession") for t in teams]
    if (not all(type(v) in (int, float) and 0 < v < 1 for v in pct)
            or abs(sum(pct) - 1) > .001000001):
        return None
    side = int(athlete in raw["players"][teams[1]])
    return [fixture, when, round(pct[side] * 100, 1), round(pct[1-side] * 100, 1), 1-side]


def possession(doc, players, active, root, limit, events_limit, deadline):
    """A bounded read of *observed finals only*. Neither the forecast trial nor its
    leaderboard is read. Never displace a game, price, player, lineup or forecast.
    """
    from contextlib import closing
    import sqlite3
    import time
    from . import soccer_team_boxes as boxes

    path = root / boxes.FILE
    if (not enabled() or not path.is_file() or path.is_symlink() or not boxes.enabled(root)
            or time.monotonic() >= deadline):
        return
    at = timestamp(doc["at"])
    events = dict(doc.get("events") or {})
    room = min(90000, events_limit - _size(events), limit - 1024 - _size(doc))
    if not at or room < 180:
        return
    memo, checked, blocks = {}, set(), defaultdict(dict)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.02)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA cache_size=-1024")
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 500)
        db.execute("BEGIN")
        for key, entry in players.items():
            if time.monotonic() >= deadline or len(checked) >= 1024:
                break
            if key not in active or entry.get("scope") != "regulation":
                continue
            identity = entry.get("identity") or {}
            target, pid = identity.get("event_id"), identity.get("player_id")
            if (not target or not boxes.valid_id(pid, boxes.PLAYER) or
                    not at < (timestamp((entry.get("event") or {}).get("start")) or 0)):
                continue
            for g in (entry.get("games") or ())[:20]:
                eid, when = g.get("event_id"), timestamp(g.get("date"))
                if (not eid or not when or eid == target or not when < at or not eid.startswith("soccer:espn:")
                        or (target, pid, eid) in checked or time.monotonic() >= deadline):
                    continue
                checked.add((target, pid, eid))
                if eid not in memo:
                    if len(memo) >= 256:
                        continue
                    row = db.execute("""SELECT start,known,saved,body,home,away FROM boxes INDEXED BY by_event
                        WHERE event=? AND saved<=? ORDER BY id DESC LIMIT 1""", (eid, at)).fetchone()
                    memo[eid] = {}
                    if row and row[0] < row[1] <= row[2] <= at and len(row[3]) <= 8192:
                        body = json.loads(row[3])
                        if (body["start"], body["home"], body["away"]) == (row[0], row[4], row[5]):
                            memo[eid] = body
                record = _percentages(memo[eid], eid, when, pid)
                if record:
                    blocks[target].setdefault(pid, []).append(record)
    changed = False
    for target, players_found in blocks.items():
        item = {"source": "espn", "shares": players_found}
        cost = _size({target: [item]}) + 1
        if cost <= room:
            events[target] = [*events.get(target, ()), item]
            room -= cost
            changed = True
    if changed:
        doc["events"] = events
