"""Official NBA daily starters, positive team snapshots for research only.

One bounded public read for the current Eastern slate. ESPN's existing roster
cache supplies identity, never starting status. There is no generic lineup,
availability or injury flag here. A missing starter has no implied role.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from . import cache, config, identity, listed_roster, names, net

KIND = "nba_starters_v1"
PROVIDER = "stats.nba.com"
URL = "https://stats.nba.com/js/data/leaders/00_daily_lineups_{}.json"
POSITIONS = {"PG", "SG", "SF", "PF", "C"}
AGE = timedelta(minutes=25)  # one 15-minute cycle plus 10 minutes of scheduling margin
WINDOW = timedelta(minutes=60)


def enabled():
    return os.environ.get("SPORTS_NBA_STARTERS_1215", "1").strip().lower() in ("1", "true", "on", "yes")


def now():
    return datetime.now(UTC)


def iso(t):
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc(value):
    t = datetime.fromisoformat(value)
    if not t.tzinfo:
        raise ValueError("missing offset")
    return t.astimezone(UTC)


def eastern(t):
    return t.astimezone(timezone(timedelta(hours=identity.eastern_offset_hours(t))))


def _player_clock(value, start):
    # The file's offset-free player timestamps are the Eastern wall clock.
    # Never infer a time from the HTTP refresh or the forecast date.
    t = datetime.fromisoformat(value)
    if t.tzinfo is None:
        t = t.replace(tzinfo=eastern(start).tzinfo)
        if eastern(t).utcoffset() != t.utcoffset():
            raise ValueError("ambiguous source time")
    return t.astimezone(UTC)


def _id(value):
    s = str(value)
    if not re.fullmatch(r"[1-9][0-9]{0,11}", s):
        raise ValueError("invalid identity")
    return s


def _name(s):
    """Keep every name component including generational suffixes."""
    if not isinstance(s, str) or not 1 <= len(s) <= 160:
        return ""
    s = "".join(c for c in unicodedata.normalize("NFKD", s.casefold()) if not unicodedata.combining(c))
    s = re.sub(r"[.'\u2019]", "", s)
    return " ".join(re.sub(r"[-,]", " ", s).split())


def _index(entries):
    by_name = defaultdict(list)
    counts = Counter()
    for team, name, pid, tid, at in entries:
        counts[pid] += 1
        by_name[_name(name)].append((team, tid, pid, at))
    return by_name, counts


def _resolve(player, side, index, players):
    # Some sources invert the full first/last fields. No token sorting,
    # nickname guesses, initial expansion, or partial/prefix matching.
    first, last = _name(player["firstName"]), _name(player["lastName"])
    forms = {first + " " + last, last + " " + first}
    if (
        min(len(first), len(last)) < 2
        or _name(player["playerName"]) not in forms
        or sum(_name(p["playerName"]) in forms for p in players) != 1
    ):
        raise ValueError("weak name")
    by_name, counts = index
    matches = [r for key in forms for r in by_name.get(key, ())]
    if len(matches) != 1:
        raise ValueError("ambiguous or missing name")
    club, tid, pid, at = matches[0]
    if counts[pid] != 1 or club != side["abbr"] or _id(tid) != _id(side["id"]):
        raise ValueError("roster mismatch")
    return _id(pid), iso(datetime.fromtimestamp(at, UTC))


def _pair(game):
    return tuple(game[k + "Team"]["teamAbbreviation"] for k in ("home", "away"))


def _scheduled(game, start):
    # Status 1 alone is insufficient. The NBA schedule clock must also
    # agree with the ESPN fixture, including on the other side of UTC midnight.
    clock = re.fullmatch(
        r"\s*(\d{1,2}):(\d{2})\s*([AP])M\s+E([DS]?)T\s*", game.get("gameStatusText") or "", re.IGNORECASE
    )
    if not clock or type(game.get("gameStatus")) is not int or game["gameStatus"] != 1:
        return False
    h, m, meridiem, offset = clock.groups()
    tip = eastern(start)
    if offset and offset.upper() != ("D" if identity.eastern_offset_hours(start) == -4 else "S"):
        return False
    return (
        1 <= int(h) <= 12
        and int(h) % 12 + 12 * (meridiem.upper() == "P") == tip.hour
        and int(m) == tip.minute
        and tip.second == 0
    )


def _http_clock(value):
    t = parsedate_to_datetime(value)
    if not t.tzinfo:
        raise ValueError("missing HTTP offset")
    return t.astimezone(UTC)


def _feed(day, at, counts):
    """Short cache hits retain the original fetch, response and change clocks."""
    record = cache.get(KIND, day, 60)
    if (
        record is not None
        and record.get("day") == day
        and at - timedelta(seconds=60) <= utc(record["scraped_at"]) <= at
    ):
        counts["cache_hit"] += 1
        return record
    url = URL.format(day)
    counts["requested"] = 1
    r = net.get(url, tries=1, timeout=(2, 4), max_bytes=524288)
    if r.url != url or r.history or r.status_code != 200:
        raise ValueError("not the requested resource")
    games = r.json()["games"]
    read = now()
    response = _http_clock(r.headers["Date"])
    modified = _http_clock(r.headers["Last-Modified"])
    age = int(r.headers.get("Age", 0))
    if (
        not isinstance(games, list)
        or not 1 <= len(games) <= 16
        or len({g["gameId"] for g in games}) != len(games)
        or not read - AGE <= modified <= response <= read
        or not 0 <= age <= AGE.total_seconds()
    ):
        raise ValueError("invalid slate or stale source")
    # Cache only the pregame records. Keep other pair keys to reject ambiguity.
    record = {
        "day": day,
        "scraped_at": iso(read),
        "response_at": iso(response),
        "modified_at": iso(modified),
        "games": [g for g in games if g.get("gameStatus") == 1],
        "pairs": [list(_pair(g)) for g in games],
    }
    cache.put(KIND, day, record)
    return record


def _starters(team, side, index, start, feed):
    nba_team = _id(team["teamId"])
    if names.team_abbr("nba", side["abbr"]) != team["teamAbbreviation"]:
        raise ValueError("wrong team")
    players = team["players"]
    if not isinstance(players, list) or not 5 <= len(players) <= 30:
        raise ValueError("invalid roster")
    # Reserves can be Confirmed and Active, but have a blank position.
    five = [p for p in players if p["position"]]
    if len(five) != 5 or {p["position"] for p in five} != POSITIONS:
        raise ValueError("incomplete five")
    result = []
    for p in five:
        if p["lineupStatus"] != "Confirmed" or p["rosterStatus"] != "Active" or _id(p["teamId"]) != nba_team:
            raise ValueError("not a confirmed starter")
        source = _player_clock(p["timestamp"], start)
        if not utc(feed["scraped_at"]) - AGE <= source <= utc(feed["modified_at"]):
            raise ValueError("invalid player clock")
        pid, roster_at = _resolve(p, side, index, players)
        result.append(
            {
                "espn": pid,
                "nba": _id(p["personId"]),
                "position": p["position"],
                "source_at": iso(source),
                "roster_at": roster_at,
            }
        )
    if len({p["espn"] for p in result}) != 5 or len({p["nba"] for p in result}) != 5:
        raise ValueError("duplicate starter")
    return sorted(result, key=lambda p: p["espn"])


def _snapshot(feed, start, event, index, counts):
    pair = [names.team_abbr("nba", event[k]["abbr"]) for k in ("home", "away")]
    games = [g for g in feed["games"] if list(_pair(g)) == pair]
    if feed["pairs"].count(pair) != 1:
        return None
    if not games or not _scheduled(games[0], start):
        # An exact game now marked live, final or delayed must invalidate a
        # prior confirmation while ESPN still shows the original future tip.
        return {}
    game = games[0]
    if not re.fullmatch(r"[0-9]{10}", game["gameId"]) or int(game["gameId"]) == 0:
        return None
    teams = [game[k + "Team"] for k in ("home", "away")]
    ids = [_id(p["personId"]) for team in teams for p in team["players"]]
    if len(ids) != len(set(ids)) or _id(teams[0]["teamId"]) == _id(teams[1]["teamId"]):
        return None
    result = {k: feed[k] for k in ("day", "scraped_at", "response_at", "modified_at")}
    result.update(platform=PROVIDER, version=KIND, game=game["gameId"], status=1, start=iso(start))
    for k, team in zip(("home", "away"), teams):
        side = event[k]
        result[k] = {"abbr": side["abbr"], "id": _id(side["id"]), "nba": _id(team["teamId"])}
        try:
            result[k]["starters"] = _starters(team, side, index, start, feed)
        except (TypeError, KeyError, ValueError, AttributeError, OverflowError):
            counts["teams_unverified"] += 1
    return result


def capture(con, due, observe, *, archive=None):
    """Run independently of ESPN summary success. Never write generic lineup rows."""
    counts = Counter(requested=0, games=0, teams_verified=0, teams_unverified=0, written=0, errors=0)
    if not enabled():
        return {"disabled": True}
    from . import nba_swaps
    swaps = []

    def finish(**extra):
        try:
            counts["active_swaps"] = nba_swaps.publish(swaps, now())
        except Exception:  # Keep the archive usable even if the cache is unavailable.
            counts["swap_errors"] += 1
        return dict(counts, **extra)

    at = now()
    day = eastern(at).strftime("%Y%m%d")
    eligible = []
    for start, e in due:
        if (
            e.get("state") != "pre"
            or e.get("completed") is not False
            or start.tzinfo is None
            or not at < start <= at + WINDOW
            or eastern(start).strftime("%Y%m%d") != day
        ):
            continue
        try:
            if utc(e["start"]) != start:
                continue
            pair = tuple((e[k]["abbr"], _id(e[k]["id"])) for k in ("home", "away"))
            if (
                pair[0][0] == pair[1][0]
                or pair[0][1] == pair[1][1]
                or not all(re.fullmatch("[A-Z]{2,4}", p[0]) for p in pair)
            ):
                continue
            eligible.append((start, e, _id(e["id"]), pair))
        except (KeyError, ValueError, TypeError):
            continue
    if not eligible:
        return finish()
    by_event = Counter(eid for _, _, eid, _ in eligible)
    by_pair = Counter(pair for _, _, _, pair in eligible)
    roster = listed_roster.entries(config.CACHE_DB, at.timestamp(), publish_ttl=WINDOW.total_seconds())
    if not roster:
        return finish(roster_unavailable=True)
    index = _index(roster)
    feed = _feed(day, at, counts)
    for start, e, eid, pair in eligible:
        try:
            if by_event[eid] != 1 or by_pair[pair] != 1:
                continue
            snap = _snapshot(feed, start, e, index, counts)
            if snap is None:
                counts["unmatched"] += 1
                continue
            counts["games"] += 1
            teams = sum("starters" in snap.get(k, {}) for k in ("home", "away"))
            subject, scope = "nba:espn:" + eid, "event:nba:" + eid
            last = con.execute(
                "SELECT payload FROM news WHERE sport='sports' AND event=? AND kind=? "
                "AND scope=? AND subject=? ORDER BY observed_at DESC,id DESC LIMIT 1",
                (eid, KIND, scope, subject),
            ).fetchone()
            prior = json.loads(last[0]) if last else {}
            if prior and any(prior[k] > feed[k] for k in ("modified_at", "scraped_at")):
                counts["superseded"] += 1
                continue
            if not teams:
                # A newer matched game can withdraw earlier evidence. This
                # carries no player, bench, injury, or inactivity assertion.
                if not prior or prior.get("withdrawn"):
                    continue
                snap = {"withdrawn": True, "modified_at": feed["modified_at"], "scraped_at": feed["scraped_at"]}
            elif prior and all(snap[k] == prior.get(k) for k in ("home", "away", "game", "day", "start")):
                # A second HTTP request alone is not a new starter report.
                # Preserve the first observation and the original cache clocks.
                snap = prior
            # Round UP to avoid treating a sub-second read as already known
            # to a forecast whose cutoff was the start of that same second.
            wall = now()
            observed = wall.replace(microsecond=0) + timedelta(seconds=bool(wall.microsecond))
            if not utc(feed["scraped_at"]) <= observed < start or observed - utc(feed["modified_at"]) > AGE:
                continue
            counts["teams_verified"] += teams
            r = observe(
                con,
                "sports",
                "nba",
                KIND,
                scope,
                {(subject, eid): snap},
                source=PROVIDER,
                observed_at=iso(observed),
                start_at=iso(start),
                full=False,
            )
            counts["written"] += r["new"] + r["changed"]
            counts["budget_skipped"] += r["budget_skipped"]
            if archive is not None and teams and last and (r.get("new") or r.get("changed") or r.get("unchanged")):
                try:
                    swaps.extend(nba_swaps.changes(con, eid, pair, start, observed, snap, archive))
                except Exception:  # A cache refresh cannot invalidate a committed observation.
                    counts["swap_errors"] += 1
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            counts["errors"] += 1
    return finish()
