"""A-League final identity, successful pass receipts and a read-only settlement nudge.

ESPN 401892128 / FotMob 1000017591 and 401892131 / 1000017588 showed Adelaide United FC
vs Adelaide United. ESPN 401892125 / 1000017594 and 401892132 / 1000017587 showed Central
Coast Mariners FC vs Central Coast Mariners. Both ESPN IDs AND both source IDs are required.
"""

import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from .contracts import parse_utc, utc

VERSION = "aus-pass-1215-1"
ALIAS_FILE = "detail-alias-rechecks.json"
EVENT = re.compile(r"soccer:espn:aus\.1:[0-9]+:[0-9]+")
AFFECTED = {"soccer:team:espn:5321", "soccer:team:espn:5325"}
# Both provider IDs, official ESPN name, optional different FotMob name. Other opponents
# checked on the same exact kick-offs and final scores in fixtures 401892124,126,127,130.
CLUBS = {
    8008: (5321, "Adelaide United FC", "Adelaide United"),
    8164: (5325, "Central Coast Mariners FC", "Central Coast Mariners"),
    1209973: (19340, "Macarthur FC"),
    78785: (8352, "Wellington Phoenix"),
    8118: (5326, "Brisbane Roar FC"),
    1642068: (22344, "Auckland FC"),
    10164: (5327, "Sydney FC"),
    323834: (13696, "Western Sydney Wanderers FC"),
    203576: (11143, "Melbourne City FC"),
    7961: (5322, "Perth Glory FC", "Perth Glory"),
    6454: (5323, "Newcastle Jets"),
    6230: (5328, "Melbourne Victory"),
}
# 1635566 and 368573 independently verified on both Central Coast squad pages by
# unique shirt #9 and matching DOB. Still require the exact ESPN match roster and team.
PLAYERS = {
    "1635566": ("soccer:team:espn:5325", "Oli Lavale", "soccer:player:espn:368573", "Oliver Lavale"),
    "588426": ("soccer:team:espn:19340", "Liam Rose", "soccer:player:espn:101127", "Liam Rose"),
}


def enabled():
    return os.environ.get("SOCCER_FM_AUS_PASS", "1") != "0"


def affected(match):
    return (
        match.get("competition") == "aus.1"
        and enabled()
        and any(p.get("id") in AFFECTED for p in match.get("participants") or [])
    )


def same_time(a, b):
    try:
        return bool(a and b and utc(a) == utc(b))
    except (ValueError, TypeError):
        return False


def exact_pair(match, teams, start):
    clubs = match["participants"]
    if (
        not EVENT.fullmatch(match.get("event_id") or "")
        or len(clubs) != 2
        or clubs[0].get("id") == clubs[1].get("id")
        or not same_time(start, match["start"])
    ):
        return False
    for team, espn in zip(teams, clubs):
        club = CLUBS.get(team.get("id"))
        if (
            not club
            or team.get("name") != club[-1]
            or espn.get("name") != club[1]
            or espn.get("id") != f"soccer:team:espn:{club[0]}"
        ):
            return False
    return True


def detail_matches(general, teams, match):
    if not str(general["matchId"]).isdigit():
        return False
    if general.get("matchTimeUTCDate") and not same_time(general["matchTimeUTCDate"], match["start"]):
        return False
    return all(
        all((general.get(side) or {}).get(k) == t.get(k) for k in ("id", "name"))
        for side, t in zip(("homeTeam", "awayTeam"), teams)
    )


def candidates(row_id, player, team, roster, exact):
    """Require a valid provider row ID. Never fuzzy-match nicknames or transfer a link."""
    key = str(player.get("id") or "")
    if not key.isdigit() or key != str(row_id) or not team:
        return []
    link = PLAYERS.get(key)
    if link:
        if team != link[0] or player.get("name") != link[1]:
            return []
        found = [p for p in roster if p["team_id"] == team and p["id"] == link[2] and p["name"] == link[3]]
        return found if not exact or exact == found else []
    return [p for p in exact if all(p["id"] != link[2] for link in PLAYERS.values())]


def valid_fraction(player, fraction, attempts):
    from .expansion import _number

    complete = _number(fraction.get("value"))
    entries = [
        v
        for group in player.get("stats") or []
        for v in (group.get("stats") or {}).values()
        if v.get("key") == "accurate_passes"
    ]
    return (
        len(entries) == 1
        and fraction.get("type") == "fractionWithPercentage"
        and complete is not None
        and complete.is_integer()
        and complete <= attempts
    )


def stamp(receipt):
    if not isinstance(receipt, dict) or receipt.get("version") != VERSION:
        return None
    if not re.fullmatch("[a-f0-9]{64}", str(receipt.get("digest"))):
        return None
    try:
        return utc(receipt.get("at"))
    except (TypeError, ValueError):
        return None


def committed_at():
    # checked.at has second precision. A commit later in that second must still wake the next sweep.
    return utc(datetime.now(UTC))


def receipt(previous, feed, event_id):
    """Only called after persistence. A daily identical read must not reset the queue."""
    rows = sorted(
        (r.participant_id, r.source_ref, r.value)
        for r in feed.records
        if r.event_id == event_id
        and r.stat == "passes_attempted"
        and r.scope == "regulation"
        and r.final
        and r.participation == "played"
        and r.source == "fotmob"
        and not r.validate()
    )
    if not rows:
        return previous
    digest = hashlib.sha256(json.dumps([event_id, rows], separators=(",", ":")).encode()).hexdigest()
    if stamp(previous) and previous["digest"] == digest:
        return previous
    return {"version": VERSION, "digest": digest, "at": committed_at()}


def pending(c):
    """Bounded metadata read, no DB or filesystem writes. The existing writer still checks
    exact stat identity, revisions, known_at, conflict and participation in the canonical store.
    Its normal checked clock acknowledges a receipt only after visiting the event.
    """
    if not enabled() or os.environ.get("SOCCER_FM_TEAM_REREAD", "1") == "0":
        return {}
    db = Path(c.execute("PRAGMA database_list").fetchone()[2])
    if db.name != "forecasts.db" or db.parent.name != "soccer":
        return {}
    try:
        with (db.parent / ALIAS_FILE).open("rb") as handle:
            data = handle.read(256_001)
        if len(data) > 256_000:
            return {}
        receipts = json.loads(data)
        if not isinstance(receipts, dict):
            return {}
        return {
            eid: parse_utc(at) for eid, r in receipts.items() if EVENT.fullmatch(eid) and (at := stamp(r))
        }
    except (OSError, ValueError, RecursionError):
        return {}


def register(c):
    waiting = pending(c)

    def due(eid, checked, now):
        if eid not in waiting or not checked:
            return False
        try:
            return parse_utc(checked) < waiting[eid] <= parse_utc(now)
        except (TypeError, ValueError, AttributeError):
            return False

    c.create_function("soccer_pass_due", 3, due)
