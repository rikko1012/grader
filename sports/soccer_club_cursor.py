"""Current-generation FotMob proof for the four verified English club links."""
import json
import os
import re

from .contracts import parse_utc
from .soccer_club_links import LINKS, PLAYERS

FILE = "detail-club-links.json"
VERSION = "club-links-1226-v1"
MAX_ROWS = 64  # per player, over three times the gate's 20-appearance window
CLUBS = {"soccer:player:espn:" + x[6]: (x[0], "soccer:team:espn:" + x[2], x[7]) for x in LINKS.values()}


def _load(directory):
    try:
        with (directory / FILE).open("rb") as f:
            raw = f.read(32769)
        if len(raw) <= 32768:
            doc = json.loads(raw)
            if (doc.get("version") == VERSION and doc.get("on") is True and parse_utc(doc["since"])
                    and isinstance(doc["players"], dict) and doc["players"].keys() <= PLAYERS
                    and all(isinstance(v, dict) and len(v) <= MAX_ROWS for v in doc["players"].values())):
                return doc
    except (AttributeError, OSError, TypeError, ValueError, KeyError, OverflowError):
        pass
    return {}


def begin(directory, enabled, stamp):
    """A deployment without these identities cannot supply their activation date."""
    from .expansion_history import atomic_json
    old = _load(directory)
    if not enabled:
        if old:
            atomic_json(directory / FILE, dict(version=VERSION, on=False))
        return {}
    if old and parse_utc(old["since"]) <= parse_utc(stamp):
        return old
    doc = dict(version=VERSION, on=True, since=stamp, players={})
    atomic_json(directory / FILE, doc)
    return doc


def cursor(directory, player, before):
    """Only this player's accepted post-activation minutes can verify an appearance."""
    try:
        d = _load(directory)
        since, cutoff = parse_utc(d["since"]), parse_utc(before)
        if since <= cutoff and player in PLAYERS:
            return d["since"], {k: v for k, (t, v) in d["players"].get(player, {}).items()
                                 if since <= parse_utc(t) <= cutoff and type(v) in (int, float) and 0 < v <= 90}
    except (AttributeError, TypeError, ValueError, KeyError, OverflowError):
        pass
    return None, {}


def players_for(match):
    comp = match.get("competition")
    if (comp not in ("eng.1", "eng.2") or not re.fullmatch(
            "soccer:espn:" + re.escape(comp) + ":[0-9]+:[0-9]+", match.get("event_id") or "")):
        return set()
    return {p["id"] for p in match.get("players") or [] if p.get("id") in CLUBS
            and (comp, p.get("team_id"), p.get("name")) == CLUBS[p["id"]]}


def priority(due, doc, now, days, state):
    """Promote at most one already-due final. Never request another page or break a retry hold."""
    if not doc or os.getenv("SCOUT_SOCCER_CLUB_PRIORITY", "1") != "1":
        return
    latest = {}
    for i, match in enumerate(due):
        players = players_for(match)
        if not players:
            continue
        try:
            age = (now - parse_utc(match["start"])).total_seconds()
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if not 0 <= age <= days * 86400:
            continue
        eid = match["event_id"]
        for player in players:
            if eid not in doc["players"].get(player, {}):
                # The least recently read club first, then its newest outstanding match.
                old = state.get(eid) or ""
                latest[player] = min(latest.get(player, (age, old, i)), (age, old, i))
    if latest:
        _, _, index = min(latest.values(), key=lambda item: (item[1], item[0]))
        due.insert(0, due.pop(index))


def record(doc, match, feed, accepted, stamp):
    """Failed reads and skipped writes cannot certify stored rows from an older deployment."""
    if not doc or accepted is not True:
        return
    eid = match["event_id"]
    roster = players_for(match)
    if not roster:
        return
    confirmed = {r.participant_id:r.value for r in feed.records if r.stat == "minutes" and r.source == "fotmob"
                 and r.scope == "regulation" and r.final is True and r.event_id == eid
                 and r.participation == "played" and type(r.value) in (int, float) and 0 < r.value <= 90}
    for pid in roster:
        rows = doc["players"].setdefault(pid, {})
        rows.pop(eid, None)
        if pid in confirmed:
            rows[eid] = [stamp, confirmed[pid]]
        while len(rows) > MAX_ROWS:
            rows.pop(next(iter(rows)))
    return True
