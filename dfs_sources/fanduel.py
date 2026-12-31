"""Parse a FanDuel Players List without uploading it to a provider.

The Game field contains two teams and no date. Resolve those matchups against
the intended slate before attaching projections or building a lineup.
"""

import csv
import datetime as dt
import io
import re


_POSITIONS = {
    "nba": {"PG", "SG", "SF", "PF", "C"},
    "nfl": {"QB", "RB", "WR", "TE", "DST", "K"},
    "nhl": {"C", "LW", "RW", "W", "D", "G"},
    "cbb": {"F", "G", "C"},
    "cfb": {"QB", "RB", "WR", "TE"},
}
_OUT = {"O", "OUT", "IR", "IR-LT", "OUT FOR SEASON", "SUSPENDED", "SUSP", "SUS",
        "PUP", "INACTIVE", "NFI", "COVID", "IL", "DNP", "NA", "N/A"}
_MAX_BYTES = 1_000_000
_REQUIRED = {"id", "position", "salary", "game", "team", "opponent", "nickname"}


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _utc(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:Z|[+-]\d\d:[0-5]\d)", value, re.ASCII):
        raise ValueError("Missing a game time.")
    try:
        stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo:
            return stamp.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    except (OverflowError, ValueError):
        pass
    raise ValueError("Use a game time with a timezone.")


def _team(value):
    code = value.strip().upper() if isinstance(value, str) else ""
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9&. '()-]{0,15}", code):
        raise ValueError("Invalid team in FanDuel list.")
    return code


def _name(value):
    value = value.strip() if isinstance(value, str) else ""
    if not value or len(value) > 96 or value[0] in "=+@-" or not value.isprintable() or re.search(r"[<>]", value):
        raise ValueError("Invalid player or slate name.")
    return value


def _salary(value):
    if not re.fullmatch(r"\$?(?:[1-9]\d{2,4}|[1-9]\d?,\d{3})", str(value), re.ASCII):
        raise ValueError("Invalid FanDuel salary.")
    salary = int(str(value).lstrip("$").replace(",", ""))
    if salary > 60000:
        raise ValueError("Salary exceeds the cap.")
    return salary


def _positions(value, sport):
    raw = str(value).strip().upper().replace("D/ST", "DST")
    positions = [s.strip() for s in raw.split("/")]
    if sport == "nfl" and len(positions) == 1 and positions[0] in {"DEF", "D"}:
        return ["DST"]
    if sport == "cfb":
        positions = ["WR" if p == "TE" else p for p in positions]
    if not 1 <= len(positions) <= 3 or not set(positions) <= _POSITIONS[sport]:
        raise ValueError("Position outside this sport's roster.")
    return list(dict.fromkeys(positions))


def _slot_positions(positions, roster, sport):
    """When the export limits a dual-role player to one position, honor that."""
    if not roster:
        return positions
    allowed = {s.strip() for s in roster.upper().replace("D/ST", "DST").split("/")}
    if sport == "nfl":
        allowed.discard("FLEX")
    if sport == "cfb":
        allowed -= {"SFLX", "SFLEX", "SUPERFLEX"}
        if "TE" in allowed:
            allowed.add("WR")
    if sport in {"nhl", "cbb"}:
        allowed.discard("UTIL")
    if sport == "nhl" and "W" in allowed:
        allowed |= {"LW", "RW"}
    if sport == "nfl" and allowed & {"DEF", "D"}:
        allowed.add("DST")
    eligible = [p for p in positions if p in allowed]
    if not eligible:
        raise ValueError("Incompatible FanDuel roster position.")
    return eligible


def _pool(rows):
    unique = {}
    seen = set()
    for row in rows:
        if row["id"] in unique and row == unique[row["id"]]:
            continue
        key = (row["team"], " ".join(row["name"].casefold().split()))
        if row["id"] in unique or key in seen:
            raise ValueError("Conflicting player in FanDuel list.")
        unique[row["id"]] = row
        seen.add(key)
    if not unique or len(unique) > 2500:
        raise ValueError("Unsupported FanDuel player count.")
    return list(unique.values())


def _rows(text):
    if (not isinstance(text, str) or not text or len(text) > _MAX_BYTES
            or len(text.encode("utf-8")) > _MAX_BYTES or "\x00" in text):
        raise ValueError("Use a FanDuel Players List CSV under 1 MB.")
    try:
        reader = csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""), strict=True)
        headers = [s.strip().lower() for s in next(reader, [])]
        # Current Players Lists leave two spacer columns between Tier and
        # Roster Position. Accept only this shape and verify both cells below.
        spacers = headers[-4:] == ["tier", "", "", "roster position"]
        named = headers[:-3] + headers[-1:] if spacers else headers
        if (not _REQUIRED <= set(named) or len(set(named)) != len(named)
                or len(headers) > 42 or "" in named):
            raise ValueError("Use the original FanDuel Players List CSV with column names.")
        for cells in reader:
            if not cells:
                continue
            if len(cells) != len(headers) or reader.line_num > 2501:
                raise ValueError("Invalid length or incomplete row in FanDuel file.")
            if spacers and any(s.strip() for s in cells[-3:-1]):
                raise ValueError("Unexpected data in a FanDuel spacer column.")
            yield {name: value.strip() for name, value in zip(headers, cells) if name}
    except csv.Error as exc:
        raise ValueError("Invalid FanDuel CSV.") from exc


def import_csv(text, sport, *, start=None):
    """Return one (slate, players) from a Players List. Never guess game dates.

    start accepts a {AWAY@HOME: ISO time} mapping or the slate lock alone.
    Without a full mapping, game starts stay empty until independently matched.
    """
    if not isinstance(sport, str) or sport not in _POSITIONS:
        raise ValueError("Unsupported FanDuel sport.")
    per_game = isinstance(start, dict)
    lock = _utc(start) if start is not None and not per_game else None
    players_out, games, teams = [], {}, {}
    slate_id = kind = None
    for row in _rows(text):
        ident = re.fullmatch(r"([1-9]\d{0,11})-([1-9]\d{0,11})", row["id"], re.ASCII)
        if not ident or (slate_id and slate_id != ident[1]):
            raise ValueError("Each file must contain one FanDuel slate.")
        slate_id = ident[1]
        team, opponent = _team(row["team"]), _team(row["opponent"])
        away, sep, home = row["game"].partition("@")
        away, home = _team(away), _team(home)
        if not sep or home == away or {team, opponent} != {away, home}:
            raise ValueError("Player and fixture do not match.")
        game = away + "@" + home
        if any(teams.setdefault(t, game) != game for t in (away, home)):
            raise ValueError("A team appears in multiple matchups.")
        if game not in games:
            games[game] = {"id": game, "away": away, "home": home,
                           "start": _utc(start.get(game)) if per_game else None}
        status = row.get("injury indicator", "").upper()
        if not re.fullmatch(r"[A-Z0-9 ./_-]{0,24}", status):
            raise ValueError("Invalid injury indicator.")
        positions = _positions(row["position"], sport)
        roster = row.get("roster position", "").upper().replace("D/ST", "DST")
        slots = {s.strip() for s in roster.split("/")}
        mvp = slots in ({"MVP", "FLEX"}, {"MVP", "ANYFLEX"})
        if mvp and sport not in {"nba", "nfl"}:
            raise ValueError("Unsupported single-game sport.")
        if not mvp and (slots & {"MVP", "STAR", "PRO", "CPT", "ANYFLEX"} or "K" in positions):
            raise ValueError("Unsupported FanDuel contest format.")
        if not mvp:
            positions = _slot_positions(positions, roster, sport)
        fmt = "showdown" if mvp else "classic"
        if kind and fmt != kind:
            raise ValueError("Mixed FanDuel roster rules.")
        kind = fmt
        salary = _salary(row["salary"])
        player = {"id": row["id"], "name": _name(row["nickname"]), "team": team,
                  "opponent": opponent, "game": game, "positions": positions, "salary": salary,
                  "status": "OUT" if status in {"O", "OUT"} else status, "out": status in _OUT}
        if mvp:
            if salary % 2:
                raise ValueError("Invalid MVP salary.")
            player.update(captain_salary=salary * 3 // 2, captain_id=row["id"])
        fppg = row.get("fppg", "")
        if re.fullmatch(r"-?\d{1,3}(?:\.\d{1,16})?", fppg) and row.get("played") != "0":
            player["average"] = float(fppg)
        players_out.append(player)
    if not games or len(games) > 64 or (kind == "showdown") != (len(games) == 1):
        raise ValueError("Use a multi-game FanDuel list or a supported MVP/FLEX list.")
    if per_game:
        if set(start) != set(games):
            raise ValueError("Fixture list differs from FanDuel games.")
        lock = min(g["start"] for g in games.values())
    if lock and lock <= _now():
        raise ValueError("This FanDuel slate has locked.")
    slate = {"site": "fanduel", "sport": sport, "id": slate_id, "name": "Player list",
             "format": kind, "start": lock, "games": list(games.values())}
    return slate, _pool(players_out)
