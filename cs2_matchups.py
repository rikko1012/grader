"""Member research only. A board event is the allowlist for both players.

Read finished HLTV maps, never forecasts. Current team labels are for the
upcoming fixture. Historical team IDs stay on each map so a transfer,
stand-in or former teammate cannot manufacture a head-to-head result.
"""
import datetime as dt
import hashlib
import json
import math
import re
from collections import Counter

import hltv
import hltv_source as source
from two_map_history import best_of_3, verified_hs

MAX_MAPS = 400
MAX_ROSTER_AGE = 35
FIELDS = ("date match mapId map team opponent opponentName score against k d hs adr kast rating "
          "ok od assists flash multi clutches swing ecoKills ecoAdr rank lan number statsId ct t bo3").split()

_SQL = """
WITH history AS MATERIALIZED (
    SELECT roster.pid, p.*
    FROM unnest(%(ids)s::int[]) AS roster(pid)
    CROSS JOIN LATERAL (
        SELECT ps.matchid, ps.mapid, ps.teamid, ps.k, ps.d, ps.adr, ps.kast, ps.rating, ps.roundswing, ps.ek,
               ps.eadr, mo.date, mo.lan, mo.forfeited_maps
        FROM player_stats ps JOIN match_overview mo USING (matchid)
        WHERE ps.playerid=roster.pid AND ps.sideid=0 AND ps.mapid<>0 AND mo.source='hltv'
          AND mo.date BETWEEN %(since)s AND %(today)s AND ps.matchid<>%(skip)s
          AND ps.k IS NOT NULL AND ps.d IS NOT NULL
        ORDER BY mo.date DESC, ps.matchid DESC, ps.mapid
        LIMIT %(limit)s
    ) p
)
SELECT h.pid, h.date, h.matchid, h.mapid, mp.name, h.teamid, opp.teamid, ot.name,
       own.score, opp.score, h.k, h.d, coalesce(ms.hs, mh.hs), h.adr, h.kast, h.rating,
       ms.ok, ms.od, ms.a, ms.fa, ms.mk, ms.clutches, h.roundswing, h.ek, h.eadr,
       tr.rank, h.lan, mm.number, mm.mapstatsid, ct.rating, tt.rating,
       sq.format, sw.score, sl.score, h.forfeited_maps,
       (SELECT array_agg(x.number ORDER BY x.number) FROM match_maps x WHERE x.matchid=h.matchid)
FROM history h
JOIN maps mp ON mp.mapid=h.mapid
JOIN matches own ON own.matchid=h.matchid AND own.mapid=h.mapid AND own.teamid=h.teamid AND own.sideid=0
JOIN matches opp ON opp.matchid=h.matchid AND opp.mapid=h.mapid AND opp.teamid<>h.teamid AND opp.sideid=0
JOIN teams ot ON ot.teamid=opp.teamid
LEFT JOIN matches sw ON sw.matchid=h.matchid AND sw.mapid=0 AND sw.teamid=h.teamid AND sw.sideid=0
LEFT JOIN matches sl ON sl.matchid=h.matchid AND sl.mapid=0 AND sl.teamid=opp.teamid AND sl.sideid=0
LEFT JOIN scrape_queue sq ON sq.matchid=h.matchid
LEFT JOIN match_maps mm ON mm.matchid=h.matchid AND mm.mapid=h.mapid
LEFT JOIN map_player_stats ms ON ms.mapstatsid=mm.mapstatsid AND ms.playerid=h.pid AND ms.teamid=h.teamid AND ms.sideid=0
LEFT JOIN map_headshots mh ON mh.mapstatsid=mm.mapstatsid AND mh.playerid=h.pid
LEFT JOIN player_stats ct ON ct.matchid=h.matchid AND ct.playerid=h.pid AND ct.teamid=h.teamid AND ct.mapid=h.mapid AND ct.sideid=1
LEFT JOIN player_stats tt ON tt.matchid=h.matchid AND tt.playerid=h.pid AND tt.teamid=h.teamid AND tt.mapid=h.mapid AND tt.sideid=2
LEFT JOIN team_rankings tr ON tr.teamid=opp.teamid AND tr.date=h.date-1
WHERE own.score>=0 AND opp.score>=0 AND greatest(own.score,opp.score)>=13 AND abs(own.score-opp.score)>=2
ORDER BY h.pid,h.date DESC,h.matchid DESC,mm.number DESC NULLS LAST
"""


def _id(value):
    if isinstance(value, bool) or not re.fullmatch(r"[1-9][0-9]{0,8}", str(value)):
        return None
    return int(value)


def _text(value):
    return str(value or "").strip()[:96]


def fixture(event, rows):
    """Build a stable, book-independent roster. Reject contradictory IDs, teams and names."""
    if not re.fullmatch(r"hltv:[1-9][0-9]{0,8}", event):
        return None
    rows = list(rows)
    teams, players, unknown = {}, {}, set()
    variants = {}
    # An offer can use the book name ("Chicken Coop Esports") instead of
    # the canonical display name ("Chicken Coop") within the same HLTV ID.
    labels = Counter(_text(t) for row in rows for t in row[2:4] if _text(t))
    for label in sorted(labels, key=lambda t: (-labels[t], t)):
        same = [t for t in teams.values() if hltv.same_team(label, t)]
        if len(same) > 1:
            return None
        variants[label] = same[0] if same else label
        teams.setdefault(variants[label].casefold(), variants[label])
    for pid, nick, team, opp, role in rows:
        pid, nick, team, opp, role = _id(pid), _text(nick), _text(team), _text(opp), _text(role)
        if not team or not opp:
            continue
        team, opp = variants[team], variants[opp]
        if team.casefold() == opp.casefold():
            return None
        if not pid or not nick:
            unknown.add(team.casefold())
            continue
        old = players.get(pid)
        if old and (old["side"] != team.casefold() or not set(hltv.player_nicks(old["name"])).intersection(hltv.player_nicks(nick))):
            return None
        roles = old["roles"] if old else set()
        if role:
            roles.add(role)
        players[pid] = {"id": pid, "name": nick, "side": team.casefold(), "roles": roles}
    if len(teams) != 2 or not players or any(n > 5 for n in Counter(p["side"] for p in players.values()).values()):
        return None
    listed = []
    for pid, p in sorted(players.items()):
        listed.append(dict(id=pid, name=p["name"], team=teams[p["side"]],
                           role=next(iter(p["roles"])) if len(p["roles"]) == 1 else "", source="board"))
    return {"event": event, "teams": sorted(teams.values()), "listed": listed,
            "incomplete": sorted(unknown)}


def _recent(team, today, skip):
    tid = source.resolve_team(team)
    if not tid:
        return []
    series = source._team_series(tid)
    if not series or series[0][0] == skip:
        return []
    last = dt.date.fromisoformat(series[0][1])
    if not 0 <= (today - last).days <= MAX_ROSTER_AGE:
        return []
    result = []
    for p in source._roster(tid):
        pid, nick = _id(p["id"]), _text(p.get("nickname"))
        if pid and nick and not p.get("is_coach") and p.get("status") == 1:
            result.append(dict(id=pid, name=nick, team=team, role="", source="recent", seen=last.isoformat()))
    return result


def _complete(fx, today, skip):
    """Never displace a listed player with an old teammate or pick five from six."""
    people = [dict(p) for p in fx["listed"]]
    occupied = {p["id"] for p in people}
    extras = []
    for team in fx["teams"]:
        count = sum(p["team"] == team for p in people)
        if count >= 5 or team.casefold() in fx["incomplete"]:
            continue
        try:
            candidates = [p for p in _recent(team, today, skip) if p["id"] not in occupied]
        except Exception:
            continue  # optional previous lineup. A board matchup can stand on its own.
        if len(candidates) <= 5 - count:
            extras.extend(candidates)
    freq = Counter(p["id"] for p in extras)
    for p in extras:
        if freq[p["id"]] != 1:
            continue
        people.append(p)
    return people


def _number(n):
    if n is None or isinstance(n, (int, bool)):
        return n
    return round(float(n), 4) if math.isfinite(float(n)) else None


def _read(cur, people, today, skip):
    cur.execute("SELECT playerid, name FROM players WHERE playerid = ANY(%s)", ([p["id"] for p in people],))
    names = dict(cur.fetchall())
    verified = {p["id"]: dict(p, maps=[]) for p in people
                if names.get(p["id"]) and hltv._norm(names[p["id"]]) in hltv.player_nicks(p["name"])}
    if not verified:
        return []
    cur.execute(_SQL, dict(ids=list(verified), since=today-dt.timedelta(days=364), today=today,
                           skip=skip, limit=MAX_MAPS+1))
    rows = cur.fetchall()
    counts = Counter((r[0], r[2], r[3]) for r in rows)
    for row in rows:
        pid, day, mid, mapid, name, team, opp, versus = row[:8]
        if (mid == skip or not team or not opp or team == opp or not name or not mapid
                or counts[pid, mid, mapid] != 1 or min(row[10], row[11]) < 0):
            continue
        p = verified[pid]
        if len(p["maps"]) >= MAX_MAPS:
            p["limited"] = True
            continue
        values = [day.isoformat(), mid, mapid, name, team, opp, versus] + [_number(v) for v in row[8:31]]
        values[11] = verified_hs(values[9], values[11]) if values[11] is not None and 0 <= values[11] <= values[9] else None
        # The current-line replay requires a complete, non-forfeited BO3.
        # Other genuinely played maps can still contribute to individual form.
        values.append(row[34] == 0 and best_of_3(*row[31:36])[0])
        p["maps"].append(values)
    return list(verified.values())


def job(fx, *, role_label=None):
    """Same bounded computation for every offered player, book, stat and side of this fixture."""
    today = dt.datetime.now(dt.timezone.utc).date()
    key = ("ws_cs2_compare", today.isoformat(), hashlib.sha256(json.dumps(fx, sort_keys=True).encode()).hexdigest())

    def compute():
        skip = int(fx["event"].split(":")[1])
        people = _complete(fx, today, skip)
        verified = source._run(lambda cur: _read(cur, people, today, skip))
        # Only decorate verified roster additions. Reuse the server's card label
        # after reading the numbers so a display role can never affect a stat.
        for p in verified:
            if role_label is None or p.get("source") != "recent":
                continue
            try:
                block = {"player": {"nick": p["name"]}, "playing_for": p["team"]}
                p["role"] = _text(role_label({"player_block": block}))
            except Exception:
                p["role"] = ""  # a missing role never blocks a comparison
        doc = {"event": fx["event"], "teams": fx["teams"], "players": verified, "fields": FIELDS,
               "asOf": today.isoformat(), "maxMaps": MAX_MAPS}
        return 200, json.dumps(doc, allow_nan=False, separators=(",", ":")).encode("utf-8")

    return key, compute
