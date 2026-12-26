"""Additional post-match identity evidence. Never resolve a participant by date or a similar name.

Only open, directly keyed Underdog selections may use these checks. Both the
player and match must already carry HLTV IDs. The checks neither change the
forecast-time opponent nor write to the source database.

fix-cs2-1220 (DEF-1 / D1): the complete-absence check (missed_series) also covers
PrizePicks rows (PrizePicks' verified 'player_dnp_match' void: no map of the match
played) and rows with no platform at all (member research picks, a blank book).
The bracket-winner check (finalist) stays Underdog-only. Rollback flags:
CS2_DNP_PP_1220=0 (PrizePicks) and CS2_DNP_NOBOOK_1220=0 (no-platform rows).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import os
import re

import platform_rules


def _norm(value):
    return " ".join(str(value or "").casefold().split())


def _date_consistent(r, day):
    try:
        return abs((date.fromisoformat(r["match_start"][:10]) - day).days) <= 1
    except (KeyError, ValueError, IndexError, TypeError):
        return False


def _keys(r, mid, scope, platforms=("underdog",)):
    if os.getenv("CS2_EXACT_FINISHES_1214", "1") != "1":
        return None
    try:
        pid = int(r["player_id"])
        if (
            pid <= 0
            or str(r["player_id"]) != str(pid)
            or type(mid) is not int
            or mid <= 0
            or r["slug"] != f"hltvp-{pid}"
            or r["match_slug"] != f"hltv-{mid}"
            or not r["team"]
            or not r["opponent"]
            or not r["player"]
            or r["scope"] != scope
            or r["status"] != "open"
            or r["prop"] not in ("kills", "hs")
            or _platform(r["book"]) not in platforms
        ):
            return None
        return pid
    except (IndexError, ValueError, KeyError, TypeError):
        return None


NO_BOOK = "no_platform"


def _platform(book):
    """The row's platform ('underdog' / 'prizepicks'); NO_BOOK only for a truly blank book (a member research pick);
    None for an unknown book name, which is never treated as 'no platform' (as picklog._bo2_map3_void)."""
    p = platform_rules.platform_of(book)
    if p is None and str(book or "").strip() == "":
        return NO_BOOK
    return p


def _dnp_platforms():
    """Which rows missed_series may decide: Underdog always; PrizePicks and no-platform rows unless switched off."""
    out = ("underdog",)
    if os.getenv("CS2_DNP_PP_1220", "1").strip() != "0":
        out += ("prizepicks",)
    if os.getenv("CS2_DNP_NOBOOK_1220", "1").strip() != "0":
        out += (NO_BOOK,)
    return out


def _complete_score(x, y):
    """MR12 regulation, or a completed six-round overtime period (including repeated overtime)."""
    if type(x) is not int or type(y) is not int or min(x, y) < 0:
        return False
    lo, hi = sorted((x, y))
    return (hi == 13 and lo <= 11) or (hi >= 16 and (hi - 16) % 3 == 0 and 2 <= hi - lo <= 4)


def _fixture(cur, mid, scope, *, participant=None):
    # Check the selected player's exact earlier team while reading the fixture. A failed link ends this
    # fallback after one read, before fetching individual maps, player rows or any performance details.
    prior, args = "", (mid,)
    if participant:
        prior = """, (SELECT min(ps.teamid) FROM player_stats ps JOIN players p USING(playerid)
                       JOIN teams t USING(teamid) JOIN match_overview hist ON hist.matchid=ps.matchid
                       WHERE ps.playerid=%s AND p.name=%s AND lower(t.name)=lower(%s) AND ps.sideid=0
                       AND hist.date>=mo.date-60 AND hist.date<mo.date HAVING count(DISTINCT ps.teamid)=1)"""
        args = (*participant, mid)
    cur.execute(
        """SELECT mo.date,mo.event,q.team1,q.team2,q.score1,q.score2,q.format""" + prior + """
                   FROM match_overview mo JOIN scrape_queue q USING(matchid)
                   WHERE mo.matchid=%s AND mo.forfeited_maps=0 AND q.status='done'""",
        args,
    )
    game = cur.fetchone()
    if not game or (participant and not game[7]):
        return
    day, event, a, b, x, y, fmt = game[:7]
    goal = {"bo3": 2, "bo5": 3}.get(fmt)
    single = None
    if participant and scope == "1" and fmt == "bo1":
        goal = 1
    if participant and scope == "1" and fmt == "d2" and _complete_score(x, y):
        # HLTV lists a single Dust 2 by map code and round totals. Verify the map and both scores below.
        single = {_norm(a): x, _norm(b): y}
        goal, x, y = 1, int(x > y), int(y > x)
    if (
        not day
        or not event
        or not a
        or not b
        or _norm(a) == _norm(b)
        or not goal
        or type(x) is not int
        or type(y) is not int
        or max(x, y) != goal
        or not 0 <= min(x, y) < goal
        or x + y < len(scope)
    ):
        return
    cur.execute(
        """SELECT mm.number,mm.mapid,mm.mapstatsid,
                  (SELECT count(*) FROM map_rounds mr WHERE mr.mapstatsid=mm.mapstatsid)
                  FROM match_maps mm WHERE mm.matchid=%s ORDER BY mm.number""",
        (mid,),
    )
    maps = cur.fetchall()
    if (
        [m[0] for m in maps] != list(range(1, x + y + 1))
        or len({m[1] for m in maps}) != len(maps)
        or len({m[2] for m in maps}) != len(maps)
        or any(any(type(v) is not int or v <= 0 for v in m[:3]) or type(m[3]) is not int
               or m[3] < (0 if participant else 1) for m in maps)
    ):
        return
    if single:
        cur.execute("SELECT name FROM maps WHERE mapid=%s", (maps[0][1],))
        map_name = cur.fetchone()
        if not map_name or _norm(map_name[0]) not in ("dust 2", "dust2"):
            return
    cur.execute(
        """SELECT m.mapid,m.teamid,t.name,m.score FROM matches m
                   JOIN teams t USING(teamid) WHERE m.matchid=%s AND m.sideid=0 AND m.mapid<>0""",
        (mid,),
    )
    scores = cur.fetchall()
    names = {_norm(n): tid for _, tid, n, _ in scores}
    if (
        set(names) != {_norm(a), _norm(b)}
        or (participant and names.get(_norm(participant[2])) != game[7])
        or len(set(names.values())) != 2
        or len(scores) != 2 * len(maps)
        or any(type(tid) is not int or tid <= 0 for tid in names.values())
    ):
        return
    wins = {_norm(a): 0, _norm(b): 0}
    for _, mapid, _, nround in maps:
        totals = {_norm(n): k for m, tid, n, k in scores if m == mapid and names[_norm(n)] == tid}
        if (
            set(totals) != set(names)
            or any(type(k) is not int or k < 0 for k in totals.values())
            or (nround and sum(totals.values()) != nround)
            or len(set(totals.values())) != 2
            or max(totals.values()) < 13
            or max(totals.values()) - min(totals.values()) < 2
            or (participant and not _complete_score(*totals.values()))
            or (single and totals != single)
        ):
            return
        if max(wins.values()) == goal:
            return
        wins[max(totals, key=totals.get)] += 1
    if wins[_norm(a)] != x or wins[_norm(b)] != y:
        return
    return day, event, names, maps


def _roster(cur, mid, fixture, *, participation=False):
    """Two independent tables must agree on all ten players on each map."""
    _, _, teams, maps = fixture
    cur.execute(
        """SELECT ps.mapid, ps.teamid, ps.playerid, p.name, ps.k
                   FROM player_stats ps JOIN players p USING(playerid)
                   WHERE ps.matchid=%s AND ps.sideid=0 AND ps.mapid<>0""",
        (mid,),
    )
    overview = cur.fetchall()
    cur.execute(
        """SELECT s.mapstatsid,s.teamid,s.playerid,s.k,s.hs FROM map_player_stats s
                   WHERE s.mapstatsid=ANY(%s) AND s.matchid=%s AND s.sideid=0""",
        ([m[2] for m in maps], mid),
    )
    details = cur.fetchall()
    if participation and not details:
        # The collector stores independently validated map scoreboards in map_headshots, including when the
        # detailed round page is unavailable. The exact IDs and kills must match both complete rosters.
        cur.execute(
            """SELECT h.mapstatsid, ps.teamid, h.playerid, h.k, h.hs
               FROM map_headshots h LEFT JOIN match_maps mm
                 ON mm.matchid=h.matchid AND mm.mapstatsid=h.mapstatsid
               LEFT JOIN player_stats ps ON ps.matchid=h.matchid AND ps.mapid=mm.mapid
                 AND ps.playerid=h.playerid AND ps.sideid=0
               WHERE h.mapstatsid=ANY(%s) AND h.matchid=%s""", ([m[2] for m in maps], mid))
        details = cur.fetchall()
    elif any(not m[3] for m in maps):
        return                                    # missing rounds require a separate complete corroborating feed
    if len(overview) != len(details) or len(details) != 10 * len(maps):
        return
    matched = {}
    for number, mapid, statsid, _ in maps:
        roster = {p: (t, n, k) for m, t, p, n, k in overview if m == mapid}
        stats = {p: (t, k, h) for m, t, p, k, h in details if m == statsid}
        if (
            len(roster) != 10
            or set(roster) != set(stats)
            or any(sum(x[0] == tid for x in roster.values()) != 5 for tid in teams.values())
            or (participation and (not any(x[2] for x in stats.values())
                                   or any(type(p) is not int or p <= 0 for p in roster)
                                   or len({_norm(x[1]) for x in roster.values()}) != 10))
        ):
            return
        for p, (t, n, k) in roster.items():
            tid, kills, hs = stats[p]
            if (
                not p
                or not n
                or tid != t
                or type(kills) is not int
                or type(hs) is not int
                or k != kills
                or not 0 <= hs <= kills
            ):
                return
            matched[number, p] = (tid, n, kills, hs)
    return matched


def _qualifier(cur, mid, event, day, options, other, *, listed=None):
    """Exactly one completed qualifier, with the same event and the right winner before this match."""
    end = day
    if listed is not None:
        try:
            start = datetime.fromisoformat(listed.replace("Z", "+00:00"))
        except (ValueError, AttributeError, TypeError):
            return
        if start.tzinfo is None or start.astimezone(timezone.utc).date() != day:
            return
        end += timedelta(days=1)
    cur.execute(
        """SELECT mo.matchid,q.team1,q.team2,q.score1,q.score2,q.format,mo.date,q.updated_at
                   FROM match_overview mo JOIN scrape_queue q USING(matchid)
                   WHERE mo.event=%s AND mo.date>=%s::date-3 AND mo.date<%s
                   AND q.status='done' AND mo.forfeited_maps=0
                   AND lower(q.team1)=ANY(%s) AND lower(q.team2)=ANY(%s) LIMIT 2""",
        (event, day, end, sorted(options), sorted(options)),
    )
    q = cur.fetchall()
    if len(q) != 1:
        return
    prior, a, b, x, y, fmt = q[0][:6]
    if listed is not None:
        prior_day, completed = q[0][6:]
        if prior_day == day and (not isinstance(completed, datetime) or completed.tzinfo is None
                                 or completed.astimezone(timezone.utc).date() != day or completed >= start):
            return
    if (
        not prior
        or prior == mid
        or {_norm(a), _norm(b)} != options
        or type(x) is not int
        or type(y) is not int
        or max(x, y) != {"bo1": 1, "bo3": 2, "bo5": 3}.get(fmt)
        or not 0 <= min(x, y) < max(x, y)
        or _norm(a if x > y else b) != other
    ):
        return
    return prior


def finalist(cur, r, mid, ids, rows):
    """Resolve only an explicit A/B winner, with a completed prior fixture in the same competition.

    Exact player/team proof on all three scoped maps is mandatory. Return the
    original map rows unchanged so all normal status and timing checks still run.
    """
    pid = _keys(r, mid, "123")
    if not pid or set(ids) != {pid} or not rows:
        return
    match = re.fullmatch(r"([^/]{1,48})/([^/]{1,48}) winner", _norm(r["opponent"]))
    if not match:
        return
    options = {_norm(part) for part in match.groups()}
    own = _norm(r["team"])
    if len(options) != 2 or "" in options or own in options:
        return
    f = _fixture(cur, mid, "123")
    if not f:
        return
    day, event, teams, maps = f
    if not _date_consistent(r, day) or own not in teams or len(options & teams.keys()) != 1:
        return
    other = next(iter(options & teams.keys()))
    if (
        len(rows) != 3
        or {v["number"] for v in rows} != {1, 2, 3}
        or any(
            v.get("hltv_match") != mid
            or v.get("opponent_id") != teams[other]
            or _norm(v.get("opponent")) != other
            or _norm(v.get("team")) != own
            or v.get("partial")
            for v in rows
        )
    ):
        return
    prior = _qualifier(cur, mid, event, day, options, other)
    if not prior:
        return
    roster = _roster(cur, mid, f)
    if not roster:
        return
    for v in rows:
        if (
            roster.get((v["number"], pid)) != (teams[own], r["player"], v["kills"], v["headshots"])
            or v.get("rounds") != maps[v["number"] - 1][3]
        ):
            return
    return {
        "rule": "confirmed_bracket_winner",
        "opponent_id": teams[other],
        "opponent": rows[0]["opponent"],
        "qualifier": prior,
        "player_id": pid,
        "mapstats": [m[2] for m in maps[:3]],
    }


def scoped_absence(cur, r, mid, ids=None):
    """Only a confirmed missing appearance can reach the existing platform rule. Never compute a player total here."""
    import cs2_policy_hold
    if os.getenv("CS2_SCOPE_ABSENCE_1226", "1").strip() == "0" or cs2_policy_hold.pending(r):
        return
    try:
        scope = r["scope"]
    except (KeyError, IndexError, TypeError):
        return
    if scope not in ("1", "12"):
        return
    pid = _keys(r, mid, scope, _dnp_platforms())
    if not pid or (ids is not None and list(ids) != [pid]):
        return
    plat = _platform(r["book"])
    if plat not in ("underdog", "prizepicks"):
        return
    fixture = _fixture(cur, mid, scope, participant=(pid, r["player"], r["team"]))
    if not fixture:
        return
    day, event, teams, maps = fixture
    own, opponent = _norm(r["team"]), _norm(r["opponent"])
    if not _date_consistent(r, day) or own not in teams or opponent == own:
        return
    prior = None
    if opponent not in teams:
        match = re.fullmatch(r"([^/]{1,48})/([^/]{1,48}) winner", opponent)
        options = {_norm(part) for part in match.groups()} if match else set()
        if plat != "underdog" or len(options) != 2 or "" in options or own in options or len(options & teams.keys()) != 1:
            return
        prior = _qualifier(cur, mid, event, day, options, next(iter(options & teams.keys())), listed=r["match_start"])
        if not prior:
            return
    # A same-name player or a stand-in on the other side cannot prove absence.
    roster = _roster(cur, mid, fixture, participation=True)
    if not roster:
        return
    played = set()
    for (number, person), (team, nick, _, _) in roster.items():
        if (person == pid) != (_norm(nick) == _norm(r["player"])):
            return
        if person == pid:
            if team != teams[own]:
                return
            played.add(number)
    selected = {1} if scope == "1" else {1, 2}
    absent = selected - played
    if not absent:
        return
    decision = platform_rules.dnp_decision(plat, scope, played, {m[0] for m in maps})
    if not decision or not (decision["action"] == "pending" or
                            (decision["action"] == "void" and decision.get("verified") is True)):
        return
    return {**decision, "platform": plat, "player_id": pid, "match": mid, "date": day.isoformat(), "maps_absent": sorted(absent),
            "maps_played": sorted(played), "mapstats": [m[2] for m in maps], "qualifier": prior}


def _prior_team(cur, pid, team, player, day):
    cur.execute(
        """SELECT 1 FROM player_stats ps JOIN match_overview mo USING(matchid)
                   JOIN players p USING(playerid) WHERE ps.playerid=%s AND ps.teamid=%s
                   AND p.name=%s AND ps.sideid=0 AND mo.date>=%s::date-60 AND mo.date<%s LIMIT 1""",
        (pid, team, player, day, day),
    )
    return cur.fetchone() is not None


def missed_series(cur, r, mid):
    """A missing player on two *complete* maps can be a DNP, never zero kills.

    The player must be absent from EVERY map the finished series played (full ten-player rosters from two tables), so
    this is a did-not-play-the-match case for every platform: Underdog 'player_missed_map_in_scope' and PrizePicks
    'player_dnp_match' (both verified voids, platform_rules). A row with no platform has no published rule; it gets the
    same roster-proven void, recorded as 'no_platform_dnp' (verified False, like legacy_any_forfeit) - CS2_DNP_NOBOOK_1220."""
    pid = _keys(r, mid, "12", _dnp_platforms())
    if not pid:
        return
    f = _fixture(cur, mid, "12")
    if not f:
        return
    day, _, teams, maps = f
    own = _norm(r["team"])
    if own == _norm(r["opponent"]) or {own, _norm(r["opponent"])} != set(teams):
        return
    if not _date_consistent(r, day):
        return
    # The player link must be real for the listed team before this match.
    if not _prior_team(cur, pid, teams[own], r["player"], day):
        return
    roster = _roster(cur, mid, f)
    if not roster or any(p == pid or _norm(v[1]) == _norm(r["player"]) for (_, p), v in roster.items()):
        return
    plat = _platform(r["book"])
    if plat == NO_BOOK:
        return {
            "rule": "no_platform_dnp",
            "platform": None,
            "player_id": pid,
            "match": mid,
            "maps_absent": [m[0] for m in maps],
            "mapstats": [m[2] for m in maps],
            "verified": False,
        }
    d = platform_rules.dnp_decision(plat, "12", set(), {m[0] for m in maps})
    if d and d.get("action") == "void" and d.get("verified") is True:
        return {
            "rule": d["rule"],
            "platform": plat,
            "player_id": pid,
            "match": mid,
            "maps_absent": [m[0] for m in maps],
            "mapstats": [m[2] for m in maps],
            "verified": True,
        }
