"""Offline role benchmarks. No quotes, grades, model inputs or network access.

Stream the year once in player order, including archived observations. A
correction supersedes an earlier game even when it removes a stat. Each
player contributes one mean per exact market from at most ten appearances.
"""
from collections import Counter, defaultdict
from contextlib import ExitStack, closing
from datetime import timedelta
from heapq import merge
from itertools import groupby
import json
from math import isfinite
from operator import itemgetter
from pathlib import Path
import re
import sqlite3
import time

from . import cod_extra, receipt_archive, research, source_archive as archive, splits
from .settle import STARTER_STATS, instant

_SOURCES = {"wnba": "espn", "cbb": "espn", "cfb": "espn", "nhl": "nhl",
            "mlb": "mlb", "valorant": "vlr", "cod": "breakingpoint"}
_HOOPS = {"PG": "Point guards", "SG": "Shooting guards", "G": "Guards", "F": "Forwards",
          "C": "Centers", "SF": "Small forwards", "PF": "Power forwards",
          "G-F": "Guard-forwards", "F-G": "Guard-forwards", "F-C": "Forward-centers", "C-F": "Forward-centers"}
_FOOTBALL = {"QB": "Quarterbacks", "RB": "Running backs", "WR": "Wide receivers", "TE": "Tight ends",
             "FB": "Fullbacks", "K": "Kickers", "PK": "Kickers", "P": "Punters", "DB": "Defensive backs",
             "DE": "Defensive ends", "DL": "Defensive linemen", "LB": "Linebackers", "CB": "Cornerbacks",
             "S": "Safeties", "DT": "Defensive tackles", "OLB": "Outside linebackers", "ILB": "Inside linebackers"}
_HOCKEY = {"C": "Centers", "L": "Left wings", "LW": "Left wings", "R": "Right wings", "RW": "Right wings",
           "D": "Defensemen", "G": "Starting goalies"}
_BATTING = {"C": "Catchers", "1B": "First basemen", "2B": "Second basemen", "3B": "Third basemen",
            "SS": "Shortstops", "LF": "Left fielders", "CF": "Center fielders", "RF": "Right fielders",
            "OF": "Outfielders", "DH": "Designated hitters"}
_POSITIONS = {"cbb": _HOOPS, "wnba": _HOOPS, "cfb": _FOOTBALL, "nhl": _HOCKEY, "mlb": _BATTING}


def _check(deadline):
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError("role history budget exhausted")


def _streams(stack, path, sport, start, end, deadline, segments, after):
    # Match store.history's observation/import cutoff and rowid precedence.
    # Reuse its manifest and verified segments without a sport-sized temp copy.
    live = stack.enter_context(closing(receipt_archive._ro(path)))
    live.execute("PRAGMA busy_timeout=500")
    live.execute("BEGIN")
    readers = [live]
    for entry in archive._relevant(live, "history", start):
        _check(deadline)
        segment = archive._open_segment(path.parent, entry)
        stack.callback(segment.close)
        segments.append(segment)
        readers.append(segment.con)
    for db in readers:
        db.execute("PRAGMA cache_size=-512")
        if deadline is not None:
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 5000)
        imported = "import_availability" in archive._names(db)
        condition = """ AND NOT EXISTS (SELECT 1 FROM import_availability i
            WHERE i.revision=o.revision AND i.imported_at>?)""" if imported else ""
        yield db.execute("""SELECT player,event,scope,observed,rowid,payload FROM observations o
            WHERE sport=? AND player>? AND start>=? AND start<? AND observed<=?""" + condition +
                         " ORDER BY player", (sport, after, start, end, end) + ((end,) if imported else ()))


def _observations(path, sport, at, deadline, page=None):
    prefix = sport + ":" + _SOURCES[sport] + ":"
    files = [path]
    extra = path.parent / "splits" / "history.db"
    if sport in splits.KEYS and extra.is_file():
        files.append(extra)
    lo, hi = (at - timedelta(days=365)).isoformat(), at.isoformat()
    segments = []
    with ExitStack() as stack:
        after = page.get("after", "") if page is not None else ""
        streams = [s for p in files for s in _streams(stack, p, sport, lo, hi, deadline, segments, after)]
        merged = stack.enter_context(closing(merge(*streams, key=itemgetter(0))))
        last = None
        for pid, rows in groupby(merged, itemgetter(0)):
            _check(deadline)
            if page is not None and last and time.monotonic() >= deadline - 2:
                page["next"] = last
                break
            last = pid
            if not pid.startswith(prefix):
                continue
            latest = {}
            for _, eid, scope, seen, rid, payload in rows:
                key = eid, scope
                if key not in latest or (seen, rid) > latest[key][:2]:
                    latest[key] = seen, rid, payload
            games = []
            for (eid, scope), (_, _, payload) in latest.items():
                row = json.loads(payload)
                ctx = row["context"]
                if (row["sport"] == sport and row["source"] == _SOURCES[sport] and row["player_id"] == pid
                        and eid.startswith(prefix) and row["event_id"] == eid and row["scope"] == scope
                        and ctx.get("completed") is True and not ctx.get("did_not_play")):
                    games.append(row)
            yield pid, sorted(games, key=itemgetter("start", "event_id", "scope"), reverse=True)
        for segment in segments:
            segment.check()


def _valid(value):
    return type(value) in (int, float) and isfinite(value)


def _positive(value):
    return _valid(value) and value > 0


def _values(stats, markets):
    for stat, parts in markets.items():
        if all(_valid(stats.get(k)) for k in parts):
            yield stat, sum(stats[k] for k in parts)


def _college_rosters(directory, at, deadline):
    """discover.py's atomic ESPN roster snapshots, never provider names or offer labels."""
    positions = {}
    for file in (directory / "rosters").glob("*.json"):
        _check(deadline)
        try:
            if not file.stem.isdigit() or file.stat().st_size > 2_000_000:
                continue
            raw = json.loads(file.read_bytes())
            stamp = instant(raw["observed_at"])
            team = raw["team"]
            if (str(team["id"]) != file.stem or not team.get("history_tag")
                    or not at - timedelta(days=365) <= stamp <= at):
                continue
            for p in raw["players"]:
                if (p["sport"] != "cfb" or not p["id"].startswith("cfb:espn:")
                        or str(p["team_id"]) != file.stem or instant(p["observed_at"]) != stamp):
                    continue
                key = (p["id"], team["history_tag"])
                pos = _FOOTBALL.get(p.get("role"))
                positions[key] = pos if key not in positions or positions[key] == pos else None
        except (OSError, KeyError, TypeError, AttributeError, ValueError, OverflowError):
            continue
    return positions


def _college_group(games, roster):
    """A usage label is not an inferred football position. Do not call a rushing QB a RB."""
    if not games:
        return None
    recent = games[0]
    role = roster.get((recent["player_id"], recent["team"]))
    if role:
        return role, "position"
    for r in games:
        pos = _FOOTBALL.get(r["context"].get("position"))
        if pos and r["team"] == recent["team"]:
            return pos, "position"
    usage = Counter()
    for row in games[:10]:
        stats = row["stats"]
        for key, label in (("pass_att", "Pass attempts lead"), ("rush_att", "Carries lead"),
                           ("rec", "Receptions lead")):
            if _positive(stats.get(key)):
                usage[label] += stats[key]
    top = usage.most_common(2)
    if top:
        return ("Mixed offensive usage" if len(top) > 1 and top[0][1] == top[1][1]
                else top[0][0]), "usage"
    for row in games[:10]:
        stats = row["stats"]
        if any(_valid(stats.get(k)) for k in ("field_goals", "extra_points", "kicking_points")):
            return "Kicking appearances", "usage"
        if any(_valid(stats.get(k)) for k in ("tackles", "solo_tackles", "sacks")):
            return "Defensive appearances", "usage"
    return None


def _box_groups(sport, games):
    positions = _POSITIONS[sport]
    for row in games:
        c, s = row["context"], row["stats"]
        if row["scope"] != "full_game":
            continue
        pos = str(c.get("position") or "").upper().replace("/", "-")
        if sport == "mlb":
            if c.get("pitcher_started") is True and _positive(s.get("batters_faced")):
                yield "Starting pitchers", row
            if not _positive(s.get("plate_appearances")):
                continue
            if pos not in positions:
                yield "Other batters", row
                continue
        elif sport == "nhl":
            if not _positive(s.get("minutes")):
                continue
            if pos == "G" or c.get("role") == "goalie":
                if c.get("goalie_started") is True:
                    yield "Starting goalies", row
                continue
        elif sport in ("cbb", "wnba") and not _positive(s.get("min")):
            continue
        if pos in positions:
            yield positions[pos], row


def _boxes(sport, games, roster):
    buckets = defaultdict(list)
    details = {r["event_id"]: r for r in games if r["scope"] == splits.SCOPE}
    kind = "position"
    if sport == "cfb":
        boxes = [r for r in games if r["scope"] == "full_game"]
        group = _college_group(boxes, roster)
        if not group:
            return
        label, kind = group
        buckets[label] = boxes
    else:
        for label, row in _box_groups(sport, games):
            buckets[label].append(row)
    # Use the most recently confirmed position. Two-way MLB players can
    # contribute independently as hitters and starting pitchers.
    markets = {**research.MARKETS[sport], **research.LOG_ONLY.get(sport, {})}
    used = set()
    for label, rows in buckets.items():
        pitching = label == "Starting pitchers"
        if pitching in used:
            continue
        used.add(pitching)
        samples = defaultdict(list)
        for row in rows:
            for stat, value in _values(row["stats"], markets):
                if sport == "mlb" and (stat in STARTER_STATS["mlb"]) != pitching:
                    continue
                if sport == "nhl" and (stat in STARTER_STATS["nhl"]) != (label == "Starting goalies"):
                    continue
                samples[stat + "|full_game"].append(value)
            extra = details.get(row["event_id"])
            if not extra or extra["start"] != row["start"] or extra["context"].get("base") != splits.binding(row):
                continue
            for scope, stat in splits.KEYS[sport]:
                if stat == "longest_completion" and stat in row["stats"]:
                    continue
                value = extra["stats"].get(scope + ":" + stat)
                if (splits.whole(value) and (not stat.endswith("_scorer") or value in (0, 1))
                        and (value >= 0 or stat.endswith("_yds") or stat == "longest_completion")):
                    samples[stat + "|" + scope].append(value)
        yield label, kind, samples


def _esport_role(sport, maps):
    if sport == "valorant":
        agents = Counter()
        for r in maps[:10]:
            a = r["context"].get("agents")
            if isinstance(a, list) and len(a) == 1 and isinstance(a[0], str):
                name = a[0].strip().casefold()
                if re.fullmatch(r"[a-z][a-z0-9 /-]{1,20}", name) and name not in ("unknown", "gamer", "none"):
                    agents[name] += 1
        top = agents.most_common(2)
        if top and top[0][1] >= 2 and (len(top) == 1 or top[0][1] > top[1][1]):
            return top[0][0].title() + " most played"
        return None
    # Opening engagements are observable. Weapon assignments are not.
    duels = rounds = count = 0
    for row in maps:
        if row["context"].get("mode") != "Search & Destroy":
            continue
        s = row["stats"]
        a, b, n = (s.get(k) for k in ("first_blood_count", "first_death_count", "rounds"))
        if all(splits.whole(v) for v in (a, b, n)) and n > 0 and min(a, b) >= 0 and a + b <= n:
            duels += a + b
            rounds += n
            count += 1
            if count == 10:
                break
    if count >= 3:
        return "S&D opening duels " + ("≥25%" if duels * 4 >= rounds else "<25%") + " of rounds"
    return None


def _maps(sport, games):
    series = defaultdict(dict)
    for row in games:
        c = row["context"]
        pos = c.get("map_position")
        if (type(pos) is int and 1 <= pos <= 7 and row["scope"] == f"map{pos}" and c.get("map_id")
                and (sport != "cod" or c.get("title_id"))):
            series[row["event_id"]][pos] = row
    samples = defaultdict(list)
    for maps in series.values():
        rows = list(maps.values())
        if (len({r["context"]["map_id"] for r in rows}) != len(rows)
                or any(len({r.get(k) for r in rows}) != 1 for k in ("start", "team", "opponent"))):
            continue
        for first in maps:
            totals = Counter()
            for last in range(first, 8):
                if last not in maps:
                    break
                s = maps[last]["stats"]
                scope = f"map{first}" if last == first else f"maps{first}_{last}"
                for stat in ("kills", "deaths", "assists", "damage" if sport == "cod" else "headshots"):
                    value = s.get(stat)
                    if stat in totals and totals[stat] is None:
                        continue
                    if not _valid(value) or value < 0:
                        totals[stat] = None
                        continue
                    totals[stat] += value
                    samples[stat + "|" + scope].append(totals[stat])
                if sport == "cod" and scope == "map3" and _positive(s.get("deaths")) and _valid(s.get("kills")):
                    samples["kd_ratio|map3"].append(s["kills"] / s["deaths"])
    return samples


def build(path, sport, as_of, *, deadline=None, page=None):
    """Produce one JSON-ready snapshot or raise. A partial scan is never published."""
    _check(deadline)
    if sport not in _SOURCES:
        raise ValueError("unsupported expansion sport")
    at = instant(as_of)
    doc = {"sport": sport, "as_of": at.isoformat(), "players": {}, "cohorts": {}}
    if sport == "mlb":
        doc["players_by_market"] = {}
    if page is not None:
        if sport == "cod" or deadline is None:
            raise ValueError("single-pass role group")
        if page.get("after"):
            doc = page["partial"]
            if doc["sport"] != sport or doc["as_of"] != at.isoformat():
                raise ValueError("inconsistent cursor")
    latest_title = {}
    titles = {}
    scores = cod_extra.read_scores(Path(path).parent) if sport == "cod" else {}
    roster = {}
    if sport == "cfb":
        if page is not None and "roster" in page:
            roster = {(pid, team): pos for pid, team, pos in page["roster"]}
        else:
            roster = _college_rosters(Path(path).parent, at, deadline)
            if page is not None:
                page["roster"] = [[pid, team, pos] for (pid, team), pos in roster.items()]
    try:
        for pid, games in _observations(Path(path), sport, at, deadline, page):
            if not games:
                continue
            if sport in ("valorant", "cod"):
                if sport == "cod":
                    title = games[0]["context"].get("title_id")
                    if not title:
                        continue
                    latest_title[title] = max(latest_title.get(title, ""), games[0]["start"])
                    titles[pid] = title
                    games = [r for r in games if r["context"].get("title_id") == title]
                label, kind = _esport_role(sport, games), "usage"
                if sport == "cod" and not label:
                    # Show the verified format rather than guessing a weapon role.
                    best = games[0]["context"].get("best_of")
                    if best in (3, 5, 7, 9):
                        label, kind = f"Best of {best}", "format"
                        games = [r for r in games if r["context"].get("best_of") == best]
                if not label:
                    continue
                samples = _maps(sport, games)
                if scores:
                    # Require a verified series score, never count a partial series.
                    log = cod_extra.card({"stat": "kd_ratio", "scope": "series"},
                                         {"player_id": pid, "event_id": None}, lambda _: games,
                                         title, at.isoformat(), scores)
                    if log:
                        samples["kd_ratio|series"] = [r["value"] for r in log]
                groups = [(label, kind, samples)]
            else:
                groups = _boxes(sport, games, roster)
            for label, kind, samples in groups:
                if not samples:
                    continue
                key = f"{titles[pid]}:{label}" if sport == "cod" else label
                doc["players"].setdefault(pid, key)
                group = doc["cohorts"].setdefault(key, {"label": label, "kind": kind, "markets": {}})
                for market, values in samples.items():
                    values = values[:10]
                    if sport == "mlb":
                        doc["players_by_market"].setdefault(pid, {})[market.split("|")[0]] = key
                    tally = group["markets"].setdefault(market, {"avg": 0., "players": 0, "games": 0})
                    tally["avg"] += sum(values) / len(values)
                    tally["players"] += 1
                    tally["games"] += len(values)
    except sqlite3.OperationalError:
        _check(deadline)
        raise
    if page is not None and page.get("next"):
        page["partial"] = doc
        return None
    if latest_title:
        current = max(latest_title, key=latest_title.get)
        doc["players"] = {p: k for p, k in doc["players"].items() if titles[p] == current}
        doc["cohorts"] = {k: doc["cohorts"][k] for k in set(doc["players"].values())}
    for group in doc["cohorts"].values():
        for tally in group["markets"].values():
            tally["avg"] = round(tally["avg"] / tally["players"], 6)
    _check(deadline)
    return doc
