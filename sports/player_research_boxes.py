"""Optional context for the member history file, assembled in the Sports worker after its normal history read.

The installed history.db already carries ESPN's NBA boxes and nflverse's NFL stats. Never install, refresh or
migrate it here. Read one season-scale window via the player indexes and keep only the fields needed for
the member display. All joins require the same ESPN event AND athlete. Never resolve a player from a name.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import math
import os
import re
import sqlite3
import time

from . import config
from .names import team_abbr

MAX_PLAYERS = 640
MAX_ROWS = 18_000
MAX_GAMES = 70
MAX_SECONDS = 1.5
MAX_TEAMMATES = 12
_SELECT = """SELECT g.espn_id,g.home_score,g.away_score,g.spread_home,g.total_line,g.start_utc,g.known_at,
        g.home,g.away,p.team,p.opp,p.home AS at_home, """
# Defer the usage denominator lookup until after the per-player final-game
# limit. A multi-season indexed history can have hundreds of older appearances.
_NBA = """SELECT r.espn_id,r.home_score,r.away_score,r.spread_home,r.total_line,r.start_utc,r.known_at,
        r.home,r.away,r.team,r.opp,r.at_home,r.played,r.starter,r.min,r.fga,r.fg3a,r.fta,r.pf,r.tov,
        t.fga AS tfga,t.fta AS tfta,t.tov AS ttov,t.player_min
    FROM (""" + _SELECT + """
        p.played,p.starter,p.min,p.fga,p.fg3a,p.fta,p.pf,p.tov,p.game_id
    FROM nba_pg AS p INDEXED BY nba_pg_player
    JOIN games AS g ON g.league='nba' AND g.game_id=p.game_id
    WHERE p.player_id=? AND g.status='final' AND g.known_at<=?
    ORDER BY g.start_utc DESC LIMIT ?) AS r
    LEFT JOIN nba_tg t ON t.game_id=r.game_id AND t.team=r.team
"""
_NFL = _SELECT + """
        g.wind,g.temp,g.roof,p.rz_targets,p.rz_carries,p.offense_snaps,p.pass_air_yds
    FROM nfl_pg AS p INDEXED BY nfl_pg_player
    JOIN games AS g ON g.league='nfl' AND g.game_id=p.game_id
    WHERE p.player_id=? AND p.espn_id=? AND g.status='final' AND g.known_at<=?
    ORDER BY g.start_utc DESC LIMIT ?
"""


def _stamp(v):
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


def _num(v):
    return type(v) in (int, float) and math.isfinite(v)


def _ids(con, pids):
    # NFL's indexed player key is GSIS. ESPN IDs are mapped once per build, then checked on every row.
    ids = {pid.rsplit(":", 1)[1] for pid in pids}
    lookup = {}
    for index, (espn, gsis) in enumerate(con.execute(
            "SELECT espn_id,gsis_id FROM nfl_ids WHERE espn_id IS NOT NULL LIMIT 50001")):
        if index == 50000:
            return {}  # A duplicate in the unread tail could invalidate a join.
        if espn in ids:
            lookup[espn] = None if espn in lookup else gsis
    return lookup


def priority(league, players, injuries, events, markets, as_of, memberships):
    """Prioritize the soonest open markets within an unchanged one-slate read budget.

    Never sort the shared board or feed this display order to grading. NFL injury-only
    names have no box consumer. NBA teammates with a current injury report can
    contribute verified historical appearances for players on the upcoming slate.
    """
    cutoff = _stamp(as_of)
    starts = {}
    if cutoff:
        for eid, (_, game, _) in events.items():
            start = _stamp(game.start_utc)
            if start and start > cutoff:
                starts[eid] = start
    active, sides = {}, {}
    for row in markets.values():
        pid, at = row.get("player_id"), starts.get(row.get("event_id"))
        if not pid or not at:
            continue
        tier = 0 if row.get("quotes") else 1
        rank = (tier, at, 0 if row.get("primary") else 1)
        if pid not in active or rank < active[pid]:
            active[pid] = rank
        side = memberships.get(pid)
        if side and (side not in sides or rank < sides[side]):
            sides[side] = rank
    injury_only = []
    if league == "nba":
        for pid in injuries:
            if pid in active:
                continue
            side = memberships.get(pid)
            if side in sides:
                active[pid] = (*sides[side][:2], 2)
            else:
                injury_only.append(pid)
    ordered = sorted(active, key=lambda pid: (*active[pid], pid))
    return list(dict.fromkeys([*ordered, *players, *injury_only]))[:MAX_PLAYERS]


def named_teammates(pid, injured, roster, players):
    """Current roster names only, rechecked against the actual team in each past box."""
    candidates = {m["player_id"]: m.get("player") for m in injured if m.get("player_id") != pid}
    for other in sorted(roster):
        if other != pid and other in players:
            candidates.setdefault(other, players[other].name)
    names = {k: " ".join(v.split()) for k, v in candidates.items()
             if isinstance(v, str) and v.strip() and ":" not in v and len(v) <= 80}
    counts = Counter(label.casefold() for label in names.values())
    return [{"player_id": k, "player": v} for k, v in names.items() if counts[v.casefold()] == 1][:MAX_TEAMMATES]


def read(league, players, as_of):
    """One bounded read per snapshot build. A busy or unavailable database just leaves the old history intact."""
    path = config.DATA_DIR / "model" / "fwd" / "history.db"
    if os.environ.get("SCOUT_RESEARCH_1220") == "0" or league not in ("nba", "nfl") or not path.is_file():
        return {}
    cutoff = _stamp(as_of)
    if not cutoff:
        return {}
    pids = [p for p in dict.fromkeys(players) if re.fullmatch(league + r":player:espn:[0-9]{1,12}", str(p))][:MAX_PLAYERS]
    if not pids:
        return {}
    rows, budget = {}, MAX_ROWS
    end = time.monotonic() + MAX_SECONDS
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.1)) as con:
            con.row_factory = sqlite3.Row
            con.set_progress_handler(lambda: int(time.monotonic() > end), 1000)
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA cache_size=-2048")
            con.execute("BEGIN")
            aliases = _ids(con, pids) if league == "nfl" else {}
            when = cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")
            for i, pid in enumerate(pids):
                if budget <= 0 or time.monotonic() >= end:
                    break
                # Reserve a fair share for later players, including current
                # injury-list teammates, even when the early players have 70+ games.
                limit = min(MAX_GAMES, budget // (len(pids) - i))
                if league == "nfl":
                    espn = pid.rsplit(":", 1)[1]
                    if not aliases.get(espn):
                        continue
                    params = (aliases[espn], espn, when, limit)
                else:
                    params = (pid, when, limit)
                games = con.execute(_NBA if league == "nba" else _NFL, params).fetchall()
                budget -= len(games)
                counts = Counter(g["espn_id"] for g in games)
                for g in games:
                    eid = g["espn_id"]
                    start, known = _stamp(g["start_utc"]), _stamp(g["known_at"])
                    if not eid or counts[eid] != 1 or not (start and known and start < known <= cutoff):
                        continue
                    if g["at_home"] not in (0, 1) or not all(_num(g[k]) and g[k] >= 0 for k in ("home_score", "away_score")):
                        continue
                    if not g["team"] or not g["opp"] or g["team"] == g["opp"]:
                        continue
                    if (g["team"], g["opp"]) != ((g["home"], g["away"]) if g["at_home"] else (g["away"], g["home"])):
                        continue
                    rows[pid, f"{league}:espn:{eid}"] = g
    except sqlite3.OperationalError as exc:
        # SQLite may reach the progress deadline in the middle of a single
        # fetch. Previous players have already passed all checks in full.
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT and time.monotonic() >= end:
            return rows
        return {}
    except (OSError, ValueError, sqlite3.Error):
        return {}
    return rows


def _teammates(rows, pid, eid, team, current):
    with_, without = [], []
    names = [m.get("player") for m in current if isinstance(m, dict)]
    counts = Counter(n for n in names if isinstance(n, str))
    for mate in current:
        if not isinstance(mate, dict):
            continue
        key, label = mate.get("player_id"), mate.get("player")
        if (key == pid or not isinstance(label, str) or not label.strip() or counts[label] != 1
                or ":" in label or len(label) > 80):
            continue
        other = rows.get((key, eid))
        if not other or other["team"] != team:
            continue
        if other["played"] == 1 and _num(other["min"]) and other["min"] > 0:
            with_.append(label)
        elif other["played"] == 0 and other["min"] in (None, 0):
            without.append(label)
    return {k: v for k, v in (("with_teammates", with_), ("without_teammates", without)) if v}


def _nba(r):
    out = {}
    for k, col in (("shot_attempts", "fga"), ("free_throw_attempts", "fta"), ("three_attempts", "fg3a"), ("fouls", "pf")):
        if _num(r[col]) and r[col] >= 0:
            out[k] = r[col]
    if all(_num(r[k]) and r[k] >= 0 for k in ("fga", "fta", "tov", "tfga", "tfta", "ttov", "min", "player_min")):
        used = r["fga"] + .44 * r["fta"] + r["tov"]
        possessions = r["tfga"] + .44 * r["tfta"] + r["ttov"]
        if r["min"] > 0 and r["player_min"] > 0 and possessions > 0:
            usage = 100 * used * r["player_min"] / (5 * r["min"] * possessions)
            if 0 <= usage <= 100:
                out["usage_pct"] = round(usage, 2)
    return out


def block(league, pid, games, injury_list, rows):
    """A sidecar keyed by event. No edits to the original game rows or the forecast's inputs."""
    if not rows:
        return {}
    out = {}
    for game in games[:MAX_GAMES]:
        eid = game.get("event_id")
        r = rows.get((pid, eid))
        if r is None or game.get("participation") != "played":
            continue
        if league == "nba" and r["played"] != 1:
            continue
        home = bool(r["at_home"])
        if game.get("home") is not None and game["home"] != home:
            continue
        if any(team_abbr(league, (game.get(field) or {}).get("abbr")) not in (None, team_abbr(league, r[col]))
               for field, col in (("team", "team"), ("opponent", "opp"))):
            continue
        sign = 1 if home else -1
        margin = sign * (r["home_score"] - r["away_score"])
        stats = {"margin": margin, "final_total": r["home_score"] + r["away_score"]}
        item = {"stats": stats, "result": "W" if margin > 0 else "L" if margin < 0 else "D"}
        if _num(r["spread_home"]):
            stats["spread"] = sign * r["spread_home"]
        if _num(r["total_line"]) and r["total_line"] > 0:
            stats["game_total"] = r["total_line"]
        if league == "nba":
            stats.update(_nba(r))
            if r["starter"] in (0, 1):
                item["starter"] = bool(r["starter"])
            item.update(_teammates(rows, pid, eid, r["team"], injury_list[:MAX_TEAMMATES]))
        else:
            for k, col in (("wind_mph", "wind"), ("temperature_f", "temp"), ("red_zone_targets", "rz_targets"),
                           ("red_zone_carries", "rz_carries"), ("offense_snaps", "offense_snaps"), ("pass_air_yds", "pass_air_yds")):
                if _num(r[col]):
                    stats[k] = r[col]
            if r["roof"] in ("outdoors", "closed", "open", "dome"):
                item["roof"] = r["roof"]
        out[eid] = item
    return {"research_boxes": out} if out else {}
