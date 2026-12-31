"""Strict in-memory DraftKings salaries import for single, pre-lock DFS slates.

Game times are Eastern in the source export. A file provides neither a live
injury report nor current availability. No file paths or network requests.
"""

import csv
import datetime as dt
import hashlib
import io
import re
import unicodedata
from zoneinfo import ZoneInfo

_SITE = "draftkings"
_POSITIONS = {
    "nba": {"PG", "SG", "SF", "PF", "C"},
    "nfl": {"QB", "RB", "TE", "WR", "DST"},
    "nhl": {"C", "LW", "RW", "W", "D", "G"},
    "cfb": {"QB", "RB", "WR"},
    "cbb": {"F", "G"},
}


def _utc(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:\.\d{1,7})?)?(?:Z|[+-]\d\d:[0-5]\d)", value):
        raise ValueError("Include a timezone with the slate start.")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    except (ValueError, OverflowError) as exc:
        raise ValueError("Invalid slate start.") from exc


def _now():
    return _utc(dt.datetime.now(dt.timezone.utc).isoformat())


# Salary sheets contain only draftable IDs, not cross-contest athlete IDs.
# A captain row and its matching base row represent one athlete.
_CSV_FIELDS = {"Position", "Name + ID", "Name", "ID", "Roster Position", "Salary",
               "Game Info", "TeamAbbrev", "AvgPointsPerGame"}
_GAME_INFO = re.compile(r"([A-Z0-9][A-Z0-9&.-]{0,11})\s*@\s*([A-Z0-9][A-Z0-9&.-]{0,11})\s+"
                        r"(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2})\s*(AM|PM)\s+(ET|EST|EDT)")
_MAX_UPLOAD = 512 * 1024


def _csv_event(info):
    match = _GAME_INFO.fullmatch(info)
    if not match or match[1] == match[2]:
        raise ValueError("Use the original Game Info column including the Eastern start time.")
    away, home, date, clock, ampm, zone = match.groups()
    try:
        when = dt.datetime.strptime(date + " " + clock + ampm, "%m/%d/%Y %I:%M%p")
        if not 2000 <= when.year <= 9998:
            raise ValueError("Invalid season")
    except ValueError as exc:
        raise ValueError("Invalid DraftKings game date.") from exc
    east = ZoneInfo("America/New_York")
    # Spring gaps do not round trip. At the fall fold, generic ET lacks the
    # information required to choose between two distinct lock times.
    instants = set()
    for fold in (0, 1):
        local = when.replace(tzinfo=east, fold=fold)
        instant = local.astimezone(dt.timezone.utc)
        if (zone == "ET" or local.tzname() == zone) and instant.astimezone(east).replace(tzinfo=None) == when:
            instants.add(_utc(instant.isoformat()))
    if len(instants) != 1:
        raise ValueError("The DraftKings local time and timezone do not identify one game start.")
    at = instants.pop()
    return {"id": f"{away}_{home}_{at[:10]}", "away": away, "home": home, "start": at}


def _csv_positions(sport, base, roster):
    base = base.replace("D/ST", "DST")
    roster = (roster.replace("D/ST", "DST").replace("SUPER FLEX", "SFLX")
              .replace("S-FLEX", "SFLX").replace("SUPERFLEX", "SFLX"))
    pos = base.split("/")
    special = roster in {"CPT", "UTIL", "FLEX"}
    allowed = _POSITIONS[sport] | ({"K"} if special and sport in ("nfl", "cfb") else set())
    if (not set(pos) <= allowed or len(set(pos)) != len(pos)
            or sport in ("cfb", "nfl") and len(pos) != 1
            or sport == "nhl" and "G" in pos and len(pos) != 1):
        raise ValueError("Player positions do not match that DraftKings sport.")
    if special:
        return pos, "captain" if roster == "CPT" else "base"
    slots = set(pos)
    if sport == "nba":
        if slots & {"PG", "SG"}:
            slots.add("G")
        if slots & {"SF", "PF"}:
            slots.add("F")
        slots.add("UTIL")
    elif sport == "cbb":
        slots.add("UTIL")
    elif sport == "nhl" and "G" not in slots:
        if slots & {"LW", "RW"}:
            slots = slots - {"LW", "RW"} | {"W"}
        slots.add("UTIL")
        roster = roster.replace("LW", "W").replace("RW", "W")
    elif sport == "nfl":
        if slots & {"RB", "WR", "TE"}:
            slots.add("FLEX")
    elif sport == "cfb":
        if slots & {"RB", "WR"}:
            slots.add("FLEX")
        slots.add("SFLX")
    if set(roster.split("/")) != slots or len(roster.split("/")) != len(slots):
        raise ValueError("Keep the original DraftKings Roster Position values.")
    return pos, "classic"


def _csv_row(row, sport, game):
    # A team name can have padding before the parenthesized ID in the export.
    name, pid, team = re.sub(" +", " ", row["Name"]), row["ID"], row["TeamAbbrev"]
    if (not re.fullmatch(r"[1-9][0-9]{0,11}", pid) or not name or len(row["Name"]) > 100 or not name[0].isalnum()
            or any(not (c.isalnum() or c in " '-.,’()" or unicodedata.category(c) == "Mn") for c in name)
            or re.sub(" +", " ", row["Name + ID"]) != f"{name} ({pid})"):
        raise ValueError("Use the original DraftKings player names and IDs.")
    if team not in (game["home"], game["away"]):
        raise ValueError("A DraftKings team does not match its game.")
    if not re.fullmatch(r"[1-9][0-9]{0,4}", row["Salary"]) or int(row["Salary"]) > 50000:
        raise ValueError("DraftKings salaries must be whole dollars within the cap.")
    pos, kind = _csv_positions(sport, row["Position"], row["Roster Position"])
    player = {"id": pid, "draft_id": pid, "name": name, "team": team, "game": game["id"],
              "opponent": game["home"] if team == game["away"] else game["away"],
              "salary": int(row["Salary"]), "positions": pos, "status": "", "out": False}
    avg = row["AvgPointsPerGame"]
    if avg not in ("", "-", "--", "N/A"):
        if not re.fullmatch(r"-?[0-9]{1,3}(?:\.[0-9]{1,6})?", avg) or not -100 <= float(avg) <= 300:
            raise ValueError("Invalid DraftKings fantasy average.")
        player["average"] = float(avg)
    return player, kind


def import_csv(text, sport, *, start=None):
    """Read a DraftKings salaries sheet in memory. No filenames or remote lookups."""
    if (not isinstance(text, str) or not text or not isinstance(sport, str) or sport not in _POSITIONS
            or len(text) > _MAX_UPLOAD or len(text.encode("utf-8")) > _MAX_UPLOAD or "\x00" in text):
        raise ValueError("Choose a DraftKings salaries CSV under 512 KB.")
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
    teams, starts, base, captains = set(), {}, {}, {}
    ids, kinds = set(), set()
    try:
        headers = [h.strip() for h in next(reader, [])]
        if set(headers) != _CSV_FIELDS or len(headers) != len(_CSV_FIELDS):
            raise ValueError("Choose the original DraftKings salaries CSV with all nine columns.")
        for cells in reader:
            if not cells:
                continue
            if (len(cells) != len(headers) or len(ids) >= 4096
                    or any(len(c) > 160 or not c.isprintable() for c in cells)):
                raise ValueError("Invalid or oversized DraftKings salaries sheet.")
            row = dict(zip(headers, (c.strip() for c in cells)))
            info = row["Game Info"]
            if info not in starts:
                if len(starts) >= 64:
                    raise ValueError("Too many games in one DraftKings slate.")
                event = _csv_event(info)
                if event["home"] in teams or event["away"] in teams:
                    raise ValueError("A team has conflicting DraftKings games or start times.")
                starts[info] = event
                teams.update((event["home"], event["away"]))
            player, kind = _csv_row(row, sport, starts[info])
            key = (player["team"], " ".join(unicodedata.normalize("NFC", player["name"]).casefold().split()))
            bucket = captains if kind == "captain" else base
            if key in bucket or player["id"] in ids:
                raise ValueError("Duplicate DraftKings player or ID.")
            ids.add(player["id"])
            kinds.add(kind)
            bucket[key] = player
    except csv.Error as exc:
        raise ValueError("Malformed DraftKings CSV.") from exc

    showdown = kinds == {"captain", "base"}
    if (showdown and (len(starts) != 1 or base.keys() != captains.keys())
            or not showdown and (kinds != {"classic"} or len(starts) < 2)):
        raise ValueError("Choose a single Classic or a complete Showdown salaries file.")
    for key, captain in captains.items():
        p = base[key]
        if (captain["positions"] != p["positions"] or captain["name"] != p["name"]
                or captain["salary"] * 2 != p["salary"] * 3):
            raise ValueError("The captain and utility rows do not match.")
        p.update(captain_id=captain["id"], captain_salary=captain["salary"])
    events = sorted(starts.values(), key=lambda g: (g["start"], g["id"]))
    lock = events[0]["start"]
    if lock <= _now() or (start is not None and _utc(start) != lock):
        raise ValueError("Check the slate start and choose an upcoming DraftKings slate.")
    sid = hashlib.sha256((sport + "|" + text).encode("utf-8")).hexdigest()[:24]
    name = events[0]["away"] + " @ " + events[0]["home"] if showdown else "Imported slate"
    slate = {"site": _SITE, "id": "csv-" + sid, "sport": sport, "name": name, "games": events,
             "format": "showdown" if showdown else "classic", "start": lock}
    return slate, list(base.values())
