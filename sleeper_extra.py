"""Supplemental Sleeper candidates from the existing scheduled lines read.

Unlinked research inputs only. An active quote does not prove a board event,
its start, the player identity on that event or the market's eligibility.
No member lookup makes a request. No candidate enters the graded offer list.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict, deque
from datetime import datetime
import os
import re

import pickem_extra

STATS = {
    # NHL "shots" matched official shots on goal on three 10-game player logs.
    "nhl": {"assists": "assists", "goals": "goals", "points": "points",
            "powerplay_points": "power_play_points", "shots": "shots_on_goal"},
    "cbb": {"points": "points", "points_and_assists": "pa", "rebounds": "rebounds",
            "pts_reb_ast": "pra", "threes_made": "threes", "assists": "assists"},
    "cfb": {"receiving_yards": "rec_yds", "receptions": "rec", "rushing_yards": "rush_yds",
            "passing_yards": "pass_yds", "passing_touchdowns": "pass_td",
            "interceptions": "pass_int", "field_goal_made": "field_goals"},
    "nba": {"points_and_rebounds": "pr", "points_and_assists": "pa", "pts_reb_ast": "pra",
            "rebounds_and_assists": "ra", "blocks": "blocks", "steals": "steals"},
    "nfl": {"receiving_targets": "targets", "longest_reception": "longest_reception",
            "longest_rush": "longest_rush", "longest_passing_completion": "longest_completion",
            "tackles_and_assists": "tackles", "sacks": "sacks", "field_goal_made": "field_goals",
            "extra_point_made": "extra_points", "kicking_points": "kicking_points"},
}
_PRIMARY = ("nba", "nfl")
MAX_ROWS = 1024                     # per league, before stat filtering
MAX_INACTIVE = 1024                 # additional verified roster entries, in memory only
MAX_SECONDS = 18                    # no extra name lookups after this poll budget
MAX_FETCH = 4                       # one attempt, sharing the existing player cap
_ID = re.compile(r"[1-9][0-9]{0,23}")
_TEAM = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*")
_DATED = re.compile(r"([0-9]{8})_([A-Z0-9-]{1,12})_([A-Z0-9-]{1,12})")
_STAT = re.compile(r"[a-z][a-z0-9_]{0,63}")


def leagues():
    if not pickem_extra.enabled("sleeper"):
        return ()
    import book_providers as bp
    current = bp.providers()["sleeper"]["sports"]
    return tuple(s for s in STATS if (s in current if s in _PRIMARY else
                                     os.getenv("SCOUT_NEWSPORT_MEMBER_" + s.upper(), "").strip() == "1"))


def lines_url(st, base, active):
    """Conditional requests are valid for exactly one original sports[] scope."""
    if active != st.get("_extra_scope", ()):
        st["etag"] = None
        for key in ("_body", "_extra_source", "extra_rows", "extra_status"):
            st.pop(key, None)
        st["_extra_scope"] = active
        if not active:
            st.pop("_extra_names", None)
    return base + "".join("&sports[]=" + s for s in active if s not in _PRIMARY)


def _text(v, limit=96):
    return isinstance(v, str) and 0 < len(v) <= limit and v == v.strip() and v.isprintable()


def _number(v):
    return type(v) in (float, int) and 0 < v < 1e14


def _price(v):
    if isinstance(v, str) and len(v) <= 16 and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", v):
        v = float(v)
    return float(v) if _number(v) and 1 < v < 1e5 else None


def _teams_ok(sport, gid, teams):
    if sport in ("cfb", "nba"):
        return bool(re.fullmatch(r"[1-9][0-9]{18}", gid)) and len(teams) == 2
    if sport == "nfl":
        return bool(re.fullmatch(r"[1-9][0-9]{8}", gid)) and len(teams) == 2
    match = _DATED.fullmatch(gid)
    if (not match or match[2] == match[3] or not _TEAM.fullmatch(match[2]) or not _TEAM.fullmatch(match[3])
            or not teams or not teams <= {match[2], match[3]}):
        return False
    try:
        datetime.strptime(match[1], "%Y%m%d")
    except ValueError:
        return False
    return True


def _parse(row, sport):
    gid, sid, raw = row.get("game_id"), row.get("subject_id"), row.get("wager_type")
    season = row.get("season")
    if not (_text(gid, 48) and _text(sid, 24) and _ID.fullmatch(sid) and _text(raw, 64) and _STAT.fullmatch(raw)
            and row.get("period", "full_game") in ("game", "full_game")
            and row.get("season_type") == "regular" and type(season) in (int, str) and re.fullmatch(r"20[0-9]{2}", str(season))
            and row.get("market_type") == raw + "_over_under_player_" + sid):
        return None
    options = row.get("options")
    if not isinstance(options, list) or not 1 <= len(options) <= 2:
        return None
    line, team, prices = None, None, {}
    for opt in options:
        if not isinstance(opt, dict):
            return None
        if opt.get("status") != "active":
            continue
        if opt.get("period", "full_game") not in ("game", "full_game") or any(opt.get(k) != row.get(k) for k in (
                "sport", "subject_id", "game_id", "market_type", "wager_type", "line_type",
                "outcome_type", "subject_type", "game_status", "season", "season_type")):
            return None
        side, value, code = opt.get("outcome"), opt.get("outcome_value"), opt.get("subject_team")
        if (side not in ("over", "under") or side in prices or not _text(opt.get("line_id"), 200)
                or not _text(code, 12) or not _TEAM.fullmatch(code) or not _number(value) or value >= 1e5
                or (team and (team != code or line != value))):
            return None
        team, line = code, value
        prices[side] = _price(opt.get("payout_multiplier"))
    if not team:
        return None
    return {"sport": sport, "book": "sleeper", "source_id": f"sleeper:{sport}:{gid}:{row['market_type']}",
            "game_id": gid, "subject_id": sid, "team": team, "season": str(season), "raw_stat": raw,
            "stat": STATS[sport].get(raw), "period": "full_game", "kind": "multiplier", "line": line,
            "over": prices.get("over"), "under": prices.get("under")}


def _league(sport, rows, now, primary):
    # If a primary map later covers this raw wager or canonical scope, it wins.
    covered = {stat for stat, period in primary.values() if period in ("game", "full_game")}
    by_id, teams, seasons, subjects = {}, defaultdict(set), defaultdict(set), defaultdict(set)
    for row in rows:
        r = _parse(row, sport)
        if not r:
            continue
        gid, sid, team = r["game_id"], r["subject_id"], r["team"]
        # Even unsupported markets can be the only player quote on one side.
        teams[gid].add(team)
        subjects[gid, sid].add(team)
        seasons[gid].add(r["season"])
        if (not r["stat"] or r["raw_stat"] in primary or r["stat"] in covered
                or (r["over"] is None and r["under"] is None)):
            continue
        ts = row.get("updated_at")
        if ts is not None and (not _number(ts) or ts / 1000 > now + 60):
            continue
        r["source_at"] = ts / 1000 if ts else None
        key = r["source_id"]
        by_id[key] = r if key not in by_id or by_id[key] == r else None
    games = {gid: tuple(sorted(codes)) for gid, codes in teams.items()
             if len(seasons[gid]) == 1 and _teams_ok(sport, gid, codes)}
    return tuple(dict(r, teams=games[r["game_id"]]) for r in by_id.values()
                 if r and r["game_id"] in games and len(subjects[r["game_id"], r["subject_id"]]) == 1)


def capture(st, body, active, now, primary):
    """Replace even on an empty board. Hold only compact identities and quotes for 304."""
    grouped = {s: [] for s in active}
    for row in body if isinstance(body, list) else ():
        if not isinstance(row, dict) or row.get("sport") not in active:
            continue
        bucket = grouped[row["sport"]]
        if (len(bucket) <= MAX_ROWS and row.get("status") == "active" and row.get("game_status") == "pre_game"
                and row.get("subject_type") == "player" and row.get("outcome_type") == "over_under"
                and row.get("line_type") == "normal"):
            bucket.append(row)
    # Never build the opponent pair from a truncated league.
    st["_extra_source"] = {s: _league(s, rows, now, primary.get(s, {})) if len(rows) <= MAX_ROWS else ()
                           for s, rows in grouped.items()}
    # During slow name reads, keep only unchanged prices at their original
    # observation time. Withdrawals, moves and team corrections take effect now.
    unchanged = {}
    for sport, rows in st["_extra_source"].items():
        current = {r["source_id"]: r for r in rows}
        unchanged[sport] = tuple(r for r in st.get("extra_rows", {}).get(sport, ())
                                 if r["source_id"] in current and all(
                                     r[k] == v for k, v in current[r["source_id"]].items() if k != "source_at"))
    st["extra_rows"] = unchanged


def lookup_order(st, now, keep, primary, cap):
    """Give each league a turn, rotating within it even when lookups fail."""
    subjects = {(s, r["subject_id"]): r["team"]
                for s, rows in st["_extra_source"].items() for r in rows}
    names, inactive = {}, deque(maxlen=MAX_INACTIVE)
    for k, p in st.get("_extra_names", {}).items():
        if k in primary or k[0] not in st["_extra_source"] or not 0 <= now - p["at"] < keep:
            continue
        if k not in subjects:
            inactive.append((k, p))
        elif p["team"] == subjects[k]:
            names[k] = p
    names.update(inactive)
    st["_extra_names"] = names
    free = cap - len(primary)
    if free <= 0 or now < (st.get("lookups_until") or 0):
        return []
    pending = defaultdict(list)
    for s, sid in sorted(subjects.keys() - names.keys() - primary):
        pending[s].append(sid)
    cursor = st.get("_extra_cursor", {})
    sports = deque()
    for s in STATS:
        if s in pending:
            pos = bisect_right(pending[s], cursor.get(s, ""))
            pending[s] = deque(pending[s][pos:] + pending[s][:pos])
            sports.append(s)
    if cursor.get("last") in sports:
        sports.rotate(-1 - sports.index(cursor["last"]))
    order = []
    while sports and len(order) < free:
        s = sports.popleft()
        order.append((s, pending[s].popleft()))
        if pending[s]:
            sports.append(s)
    return order


def attempt(st, sport, sid):
    cursor = st.setdefault("_extra_cursor", {})
    cursor["last"], cursor[sport] = sport, sid


def remember(st, sport, sid, doc, now):
    """Retain only a confirmed public roster identity, never the player document."""
    if (not isinstance(doc, dict) or doc.get("sport") != sport or doc.get("player_id") != sid
            or doc.get("active") is not True):
        return False
    team, first, last = doc.get("team"), doc.get("first_name"), doc.get("last_name")
    if (not _text(first, 64) or not _text(last, 64) or not _text(team, 12) or not _TEAM.fullmatch(team)
            or not any(r["subject_id"] == sid and r["team"] == team for r in st["_extra_source"][sport])):
        return False
    espn = doc.get("espn_id")
    if espn is not None:
        if type(espn) not in (str, int) or not _ID.fullmatch(str(espn)):
            return False
        espn = str(espn)
    st["_extra_names"][sport, sid] = {"player": first + " " + last, "espn_id": espn, "team": team,
                                       "qb": doc.get("position") == "QB", "at": now}
    return True


def publish(st, now, feed):
    """Publish one generation. A 304 refreshes observed time, never provider update time."""
    output = {}
    for sport, rows in st["_extra_source"].items():
        ready = []
        for r in rows:
            name = st["_extra_names"].get((sport, r["subject_id"]))
            if (name and name["team"] == r["team"] and (r["stat"] != "pass_int" or name["qb"])):
                expires = min(now + feed["stale_after_s"], name["at"] + feed["player_cache_days"] * 86400)
                ready.append(dict(r, player=name["player"], espn_id=name["espn_id"], seen=now, expires=expires))
        output[sport] = tuple(sorted(ready, key=lambda r: r["expires"]))
    st.update(extra_rows=output, extra_status="unmatched candidates")


def _fresh(sport, now):
    if not _number(now) or sport not in leagues():
        return ()
    import book_providers as bp
    st, feed = bp.state("sleeper"), bp.providers()["sleeper"]["feed"]
    rows = st.get("extra_rows", {}).get(sport, ())
    if rows and st["at"] == rows[0]["seen"] <= now < rows[-1]["expires"] <= st["at"] + feed["stale_after_s"]:
        if rows[0]["expires"] <= now:
            return rows[bisect_right(rows, now, key=lambda r: r["expires"]):]
        return rows
    return ()


def publication(sport, now):
    """Immutable cache key. A withdrawal, expiry or disabled read yields ()."""
    rows = _fresh(sport, now)
    return ("sleeper", sport, rows[0]["seen"], rows[0]["expires"], len(rows)) if rows else ()


def candidates(sport, now):
    """Detached inputs for a subsequent exact board + schedule join, never a grade."""
    return [dict(r, teams=list(r["teams"])) for r in _fresh(sport, now)]
