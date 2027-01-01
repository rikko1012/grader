"""Resolve a private FanDuel Players List against a local Sports ui-snap-1 slate."""
from datetime import datetime
import re
from zoneinfo import ZoneInfo

from dfs_sources import fanduel


# Keep aliases aligned with desk-data.js. The CSV's original keys survive in the manifest.
_ALIASES = {
    "nba": {"PHO": "PHX", "BRK": "BKN", "GSW": "GS", "NYK": "NY", "NOP": "NO",
            "NOK": "NO", "SAS": "SA", "UTA": "UTAH", "WSH": "WAS"},
    "nfl": {"WSH": "WAS", "LA": "LAR", "JAC": "JAX"},
}
MAX_AGE = 30 * 60  # workspace_sports.STALE_S
_CACHE_S = 300  # sports.espn.scoreboard_raw current schedule cache
_EVENT_FIELDS = {"event_id", "record_id", "start_utc", "start_source", "status", "reschedules",
                 "observed_at", "last_seen_at", "home", "away", "started", "locked", "status_label", "coverage",
                 "game_lines", "injuries", "context_check"}


def _instant(value):
    # FanDuel stores whole seconds. Never round an input across a lock.
    stamp = fanduel._utc(value)
    if datetime.fromisoformat(value.replace("Z", "+00:00")).microsecond:
        raise ValueError
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def _code(sport, value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z]{2,4}", value):
        raise ValueError
    return _ALIASES[sport].get(value, value)


def _days(slate):
    return 7 if slate["sport"] == "nfl" and slate["format"] == "classic" else 1


def warning(slate):
    """Mirror the CSV Edit time checks without changing manual publication."""
    if any(game["start"] is None for game in slate["games"]):
        later = " Later NFL dates can require member confirmation." if _days(slate) == 7 else ""
        return ("First lock only. CSV Edit needs a verified game at that lock." + later
                + " Supply --games, or --fixture-slate with --start.")
    first = _instant(slate["start"])
    days = _days(slate)
    if any((_instant(g["start"]) - first).total_seconds() >= days*86400 for g in slate["games"]):
        return f"CSV Edit cannot export this schedule. Every game must start less than {days*24} hours after first lock."


def resolve(slate, doc, start, now):
    """Return the complete original-key map and oldest supporting observation, or refuse."""
    sport = slate["sport"]
    first = _instant(start)
    events, count = doc["events"], doc["counts"]["events"]
    as_of = _instant(doc["as_of"])
    if (set(doc) != {"version", "league", "built_at", "as_of", "events", "platforms", "counts"}
            or sport not in _ALIASES or slate["site"] != "fanduel" or doc["league"] != sport
            or doc["version"] != "ui-snap-1" or not isinstance(doc["platforms"], dict) or not isinstance(events, list)
            or type(count) is not int or count != len(events) or not 0 < count <= 256
            or not now-MAX_AGE < as_of.timestamp() <= _instant(doc["built_at"]).timestamp() <= now < first.timestamp()):
        raise ValueError

    zone = ZoneInfo("America/New_York")
    day = first.astimezone(zone).date()
    span = _days(slate)
    wanted, used = {}, set()
    for game in slate["games"]:
        pair = tuple(_code(sport, game[k]) for k in ("away", "home"))
        if pair[0] == pair[1] or used.intersection(pair):
            raise ValueError
        wanted[frozenset(pair)] = pair, game["id"]
        used.update(pair)

    ids, codes, seen, games, occupied = {}, {}, set(), {}, set()
    oldest = as_of.timestamp()
    for event in events:
        eid = event["event_id"]
        if (set(event) - _EVENT_FIELDS or eid in seen
                or not re.fullmatch(sport+r":espn:[1-9][0-9]{0,11}", eid)
                or not re.fullmatch(r"event:espn:"+re.escape(eid)+r":r[1-9][0-9]*:[0-9a-f]{10}", event["record_id"])):
            raise ValueError
        seen.add(eid)
        pair = []
        for side in ("away", "home"):
            team = event[side]
            code, key = _code(sport, team["abbr"]), team["team_id"]
            if (not re.fullmatch(sport+r":team:espn:[1-9][0-9]{0,11}", key)
                    or ids.setdefault(code, key) != key or codes.setdefault(key, code) != code):
                raise ValueError
            pair.append(code)
        tip = _instant(event["start_utc"])
        for code in pair:
            if (code, tip) in occupied:
                raise ValueError
            occupied.add((code, tip))
        match = wanted.get(frozenset(pair))
        if not match:
            continue
        expected, gid = match
        observed = _instant(event["observed_at"]).timestamp()
        # Only a later observation of this same ESPN revision supports renewal.
        sighting = observed
        if "last_seen_at" in event:
            sighting = _instant(event["last_seen_at"]).timestamp()
            if sighting <= observed:
                raise ValueError
        # The same pair twice, including in reverse order, is ambiguous without a CSV date.
        if (gid in games or tuple(pair) != expected or event["start_source"] != "espn"
                or event["status"] != "scheduled" or event["status_label"] != "Scheduled"
                or event["started"] is not False or event["locked"] is not False or event["reschedules"] != []
                or not now-(MAX_AGE-_CACHE_S) < sighting <= as_of.timestamp()
                or not 0 <= (tip-first).total_seconds() < span*86400
                or not 0 <= (tip.astimezone(zone).date()-day).days < span
                or (tip-as_of).total_seconds() > (8 if sport == "nfl" else 2)*86400):
            raise ValueError
        games[gid] = fanduel._utc(event["start_utc"])
        oldest = min(oldest, sighting-_CACHE_S)
    if len(games) != len(wanted) or min(games.values()) != slate["start"]:
        raise ValueError
    return games, int(oldest)*1_000_000_000
