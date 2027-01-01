"""What each soccer team allowed, match by match, for the team facts in the research index (sports/research_catalog.py).

A competition store moves the stat rows of matches older than seven days into archive files. The index reads live rows
only, so it had a few recent days of such a competition and rightly ranked nobody. This step reads the archive too: a few
matches per idle turn, one competition at a time, and saves one small sum per match, team and stat. A finished match is
read once more after its correction days and then never again.

Counted is exactly what the index counts from live rows (counted / squads below): ESPN boxes of players who played, over
regulation time, in this competition. Two competitions are never added up.

A competition is ranked only when every finished match of the last 120 days on its list is there, in the sums or still
live (lost(), sums()), and most of them have a box. A team is ranked only when most of its own matches have one too.
Otherwise the players are listed and not ranked, as before.

SPORTS_SOCCER_ALLOWED_1231 ("1" by default). "0" = no reading and no use of the saved sums.
"""
from contextlib import closing
import json
import math
import os
import sqlite3
import time

from . import expansion_board, expansion_soccer, listed, store
from .expansion import COMPETITIONS

DAY = 86400
WINDOW = 120 * DAY
LIVE = 3 * DAY              # a match this young may still come from live rows (they stay live for seven days)
SETTLED = 4 * DAY           # corrections arrive in the first days: a match read earlier is read once more
AGAIN = 12 * 3600
CHECK = 6 * 3600            # a competition with nothing left to read is not opened again before that
KEPT = 98 * DAY             # the match lists keep 100 days; older matches count from the sums alone
BOXES = .75                 # with fewer boxes than this among its matches a competition, or a team, is not ranked
VERSION = 1
MAX_BYTES = 3_000_000
_BATCH = 8
# An outfield player has no saves, so an average over all players would fit no goalkeeper's line.
LISTED = frozenset(expansion_soccer.STATS.values())
STATS = LISTED - {"saves"}
_BAD = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, sqlite3.Error)


def on():
    return os.environ.get("SPORTS_SOCCER_ALLOWED_1231", "1") != "0"


def squads(match):
    """({team id: name}, {player id: listed player}) of one match, or None when its box cannot be tied to two teams."""
    teams = {t["id"]: t.get("name") for t in match["participants"]}
    if len(teams) != 2 or any(not t.startswith("soccer:team:espn:") for t in teams):
        return None
    players = match.get("players") or []
    by_pid = {p["id"]: p for p in players}
    if not by_pid or len(by_pid) != len(players) or match.get("summary_status") == "pending_box":
        return None
    return teams, by_pid


def counted(v, eid, pid, stat):
    """A played ESPN box value over regulation time, for this match, player and stat."""
    x = v.get("value")
    return (v.get("event_id") == eid and v.get("participant_id") == pid and pid.startswith("soccer:player:espn:")
            and v.get("stat") == stat and v.get("source") == "espn" and v.get("scope") == "regulation"
            and v.get("includes_overtime") == "no" and v.get("participation") == "played"
            and v.get("final") is True and type(x) in (int, float) and math.isfinite(x) and x >= 0)


def folder():
    return expansion_board.root("soccer") / "allowed-120d"


def _load(comp):
    path = folder() / (comp + ".json")
    try:
        if path.stat().st_size <= MAX_BYTES:
            doc = json.loads(path.read_bytes())
            if doc["version"] == VERSION and doc["comp"] == comp and isinstance(doc["events"], dict):
                return doc["events"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {}


def _state():
    """{"next": the competition a turn stopped at or None, "checked": {competition: when nothing was left to read}}"""
    try:
        doc = json.loads((folder() / "state").read_bytes())
        if isinstance(doc["checked"], dict) and all(type(v) is int for v in doc["checked"].values()):
            return doc
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {"next": None, "checked": {}}


def pending():
    """Whether matches are still to be read, so that the next idle turn comes sooner."""
    return on() and _state().get("next") is not None


def _finals(comp, matches, at):
    out = []
    for eid, m in matches.items():
        start = listed.timestamp(m.get("start"))
        if (m.get("competition") == comp and m.get("status") == "final" and m.get("event_id") == eid and start
                and eid.startswith(f"soccer:espn:{comp}:") and at - WINDOW <= start < at and len(m.get("participants") or ()) == 2):
            out.append((start, eid, m))
    return sorted(out, key=lambda x: x[:2], reverse=True)


def _due(row, start, at):
    if at - start < DAY:
        return False
    if row is None or row["start"] != int(start):
        return True
    return at - row["read"] >= AGAIN and (row["read"] - start < SETTLED or not row["box"] and not row.get("extra"))


def _read(db, batch, at, end):
    """{match: saved row} of a few matches. Raises rather than leave a value out."""
    from .role_court import _payloads
    out, latest = {}, {}
    for start, eid, m in batch:
        teams = squads(m)
        out[eid] = dict(start=int(start), read=int(at), box=0, teams=teams[0] if teams else {}, allowed={})
    marks = ",".join("?" * len(batch))
    for eid, pid, stat, key, rev, rid in db.execute(
            f"""SELECT event_id,player_id,stat,source_key,revision,rid FROM records_meta_all
                WHERE kind='stat' AND league='soccer' AND source='espn' AND late=0 AND known_at<=?
                AND event_id IN ({marks})""", (listed.iso(at), *(eid for _, eid, _ in batch))):
        if stat in STATS and (key not in latest or rev > latest[key][0]):
            latest[key] = rev, rid, eid, pid, stat
    values = dict(_payloads(db, [x[1] for x in latest.values()], end))
    lists = {eid: squads(m) for _, eid, m in batch}
    for _, rid, eid, pid, stat in latest.values():
        v, row = values[rid], out[eid]              # a row that the archive cannot give ends this read
        if v.get("scope") == "full_game":
            row["extra"] = 1                        # went to extra time: no regulation box exists
        teams, by_pid = lists[eid] or ({}, {})
        own = (by_pid.get(pid) or {}).get("team_id")
        if own not in teams or not counted(v, eid, pid, stat):
            continue
        rival = next(t for t in teams if t != own)
        cell = row["allowed"].setdefault(rival, {}).setdefault(stat, [0, 0])
        cell[0] += v["value"]
        cell[1] += 1
        row["box"] = 1
    return out


def _competition(comp, at, end):
    """Reads what is missing of one competition. -> (matches still missing, matches read now)"""
    from .expansion_history import atomic_json
    path = expansion_board.root("soccer") / comp / "canonical.db"
    schedule = path.with_name("matches.json")
    if not path.is_file() or not schedule.is_file() or schedule.stat().st_size > 5_000_000:
        return 0, 0
    with closing(store.connect(path, read_only=True)) as db:
        if "stat" not in store.archived_kinds(db):
            return 0, 0                             # every row is live: the index reads them itself
        saved = _load(comp)
        due = [x for x in _finals(comp, json.loads(schedule.read_bytes()), at) if _due(saved.get(x[1]), x[0], at)]
        if not due:
            return 0, 0
        db.execute("PRAGMA cache_size=-1024")
        db.set_progress_handler(lambda: int(time.monotonic() >= end), 5000)
        db.execute("BEGIN")
        done, size = 0, 1                           # one match first: a slow archive still moves on every turn
        try:
            while done < len(due) and time.monotonic() < end:
                batch, size = due[done:done + size], min(2 * size, _BATCH)
                saved.update(_read(db, batch, at, end))
                done += len(batch)
        except _BAD:
            if time.monotonic() < end:
                raise
        finally:
            if done:
                keep = {eid: row for eid, row in saved.items() if row["start"] >= at - WINDOW}
                atomic_json(folder() / (comp + ".json"), dict(version=VERSION, comp=comp, events=keep))
        return len(due) - done, done


def update(seconds, at=None):
    """One idle turn. -> {competition: matches read now, or the error's name}"""
    if not on() or seconds < 1:
        return {}
    from .expansion_history import atomic_json
    at, end = int(time.time() if at is None else at), time.monotonic() + seconds
    state = _state()
    checked = state["checked"]
    comps = [c for c, (sport, _) in COMPETITIONS.items() if sport == "soccer"]
    first = comps.index(state["next"]) if state.get("next") in comps else 0
    report, after = {}, None
    order = comps[first:] + comps[:first]
    for i, comp in enumerate(order):
        if 0 <= at - checked.get(comp, 0) < CHECK:
            continue
        if time.monotonic() >= end:
            after = comp
            break
        try:
            left, done = _competition(comp, at, end)
        except _BAD as exc:
            report[comp] = type(exc).__name__       # its competition stays unranked, the others go on
            continue
        if done:
            report[comp] = done
        if left:
            # Go on here next time, unless this turn was too short for a single step of it.
            after = comp if done else order[(i + 1) % len(order)]
            break
        checked[comp] = at
    folder().mkdir(parents=True, exist_ok=True)
    atomic_json(folder() / "state", {"next": after, "checked": checked})
    return report


def lost(comp, finals, known, at):
    """How many matches on the list were played and are not in `finals`: the index refused the stored final, or the list still
    says it is to come or under way days after the kick-off. The newest ones have time to arrive."""
    n = 0
    for eid, m in known.items():
        start = listed.timestamp(m.get("start"))
        if (eid not in finals and m.get("competition") == comp and m.get("status") in ("final", "scheduled", "in_progress")
                and start and at - WINDOW <= start < at - LIVE):
            n += 1
    return n


def sums(comp, finals, known, at):
    """({match: saved row}, matches to count from live rows, teams without enough boxes) of a competition whose old stat rows
    are archived, or None when it is not complete. finals: {match: start} of the finished matches the index accepts; known:
    every match on the current list. A match with a saved row never counts from live rows: a correction alone can be live."""
    if not on():
        return None
    saved, out, live, boxes, total = _load(comp), {}, set(), 0, 0
    teams = {}
    for eid, start in finals.items():
        row = saved.get(eid)
        if row is None:
            if at - start >= LIVE:
                return None
            live.add(eid)
        elif row["start"] != int(start):
            return None
        elif row["box"]:
            out[eid] = row
        box = row is None or bool(row["box"])
        if not box and row.get("extra"):
            continue                                # extra time: no regulation box exists
        boxes += box
        total += 1
        for side in known[eid]["participants"]:
            cell = teams.setdefault(side["id"], [0, 0])
            cell[0] += box
            cell[1] += 1
    for eid, row in saved.items():
        if eid not in known and at - WINDOW <= row["start"] < at - KEPT and row["box"]:
            out[eid] = row
    if not total or boxes < BOXES * total:
        return None
    return out, live, {tid for tid, (have, n) in teams.items() if have < BOXES * n}
