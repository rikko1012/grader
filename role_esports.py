"""Read-only role comparison snapshots. One vote per tracked player per market.

Ordered streams bound memory to one player plus the small identity index.
Keep the main boards and the forecast workers completely out of these queries.
"""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from itertools import groupby
import json
import os
import re
import time


# Common row shape: player id, nickname, role (CS2 team), series, time, map number,
# maps played, kills, headshots, deaths, assists, CS / last hits.
# Fetch map completeness once per map, not once per player.
_CS2 = """
WITH played AS MATERIALIZED (
    SELECT mm.matchid,mm.mapid,mm.mapstatsid,mm.number,mo.date,q.score1+q.score2 AS played,
           q.format AS fmt,q.score1 AS s1,q.score2 AS s2,
           (SELECT count(*) FROM map_rounds r WHERE r.mapstatsid=mm.mapstatsid) AS nr
    FROM match_overview mo JOIN scrape_queue q USING(matchid) JOIN match_maps mm USING(matchid)
    WHERE mo.date >= %s AND mo.date <= %s AND mo.forfeited_maps=0 AND q.status='done'
      AND mm.number BETWEEN 1 AND 3 AND mm.mapstatsid IS NOT NULL
      -- New best-of-one records carry a map code and a round score.
      -- Older imports have no queue scores. Only count complete numbered
      -- maps from done, non-forfeited series with verified scores below.
      AND ((q.format IS NULL AND q.score1 IS NULL AND q.score2 IS NULL)
        OR (q.format IN ('mrg','anc','nuke','d2','inf','cch','anb','ovp','trn','bo1')
            AND mm.number=1 AND NOT EXISTS (SELECT 1 FROM match_maps other
                                           WHERE other.matchid=mm.matchid AND other.number>1))
        OR (q.format='bo3' AND ((q.score1=2 AND q.score2 IN (0,1)) OR (q.score2=2 AND q.score1 IN (0,1))))
        OR (q.format='bo5' AND ((q.score1=3 AND q.score2 IN (0,1,2)) OR (q.score2=3 AND q.score1 IN (0,1,2))))))
SELECT ps.playerid,p.name,t.name,m.matchid,m.date,m.number,m.played,ps.k,h.hs,NULL,NULL,NULL
FROM played m JOIN player_stats ps ON ps.matchid=m.matchid AND ps.mapid=m.mapid AND ps.sideid=0
JOIN players p ON p.playerid=ps.playerid JOIN teams t ON t.teamid=ps.teamid
JOIN matches a ON a.matchid=m.matchid AND a.mapid=m.mapid AND a.teamid=ps.teamid AND a.sideid=0
JOIN matches b ON b.matchid=m.matchid AND b.mapid=m.mapid AND b.teamid<>ps.teamid AND b.sideid=0
LEFT JOIN map_headshots h ON h.mapstatsid=m.mapstatsid AND h.playerid=ps.playerid
WHERE a.score<>b.score AND a.score+b.score>0 AND (m.nr=0 OR m.nr>=a.score+b.score)
  AND (m.fmt IN ('bo3','bo5') OR (
      (m.fmt IS NULL OR (m.fmt='bo1' AND m.played=1)
       OR (m.s1=a.score AND m.s2=b.score) OR (m.s1=b.score AND m.s2=a.score))
      AND ((a.score=13 AND b.score BETWEEN 0 AND 11) OR (b.score=13 AND a.score BETWEEN 0 AND 11)
        OR (a.score>=16 AND (a.score-16)/3*3=a.score-16 AND a.score-b.score BETWEEN 2 AND 4)
        OR (b.score>=16 AND (b.score-16)/3*3=b.score-16 AND b.score-a.score BETWEEN 2 AND 4))))
ORDER BY ps.playerid,m.date DESC,m.matchid DESC,m.number DESC
"""

_CS_MARKETS = [(stat, scope, n) for n, scope in enumerate(("map1", "maps12", "maps13"), 1)
               for stat in ("kills", "hs")]


def _compact_sql():
    # Resolve each map once. Rank non-null series independently, so missing
    # headshots, incomplete maps and short series never consume a sample slot.
    series, ranks, sums = [], [], []
    for i, (stat, _, n) in enumerate(_CS_MARKETS):
        good = f"number <= {n}"
        series.append(f"""CASE WHEN count(*) FILTER (WHERE {good}) = {n}
                  AND count(DISTINCT number) FILTER (WHERE {good}) = {n}
                  AND count({stat}) FILTER (WHERE {good}) = {n}
                  THEN sum({stat}) FILTER (WHERE {good}) END AS s{i}""")
        ranks.append(f"count(s{i}) OVER recent AS n{i}")
        sums.append(f"sum(s{i}) FILTER (WHERE n{i} <= 10),count(s{i}) FILTER (WHERE n{i} <= 10)")
    source = _CS2.split("ORDER BY ps.playerid", 1)[0]
    return f"""
    WITH raw(pid,nick,team,sid,played_on,number,played,kills,headshots,d,a,c) AS ({source}),
    clean AS (
        SELECT *, CASE WHEN headshots BETWEEN 0 AND kills THEN headshots END AS hs,
               first_value(team) OVER (PARTITION BY pid ORDER BY played_on DESC,sid DESC,number DESC) AS latest
        FROM raw
    ), series AS (
        SELECT pid,sid,played_on,max(nick) AS nick,max(latest) AS team,{','.join(series)}
        FROM clean GROUP BY pid,played_on,sid
    ), numbered AS (
        SELECT *,{','.join(ranks)} FROM series
        WINDOW recent AS (PARTITION BY pid ORDER BY played_on DESC,sid DESC ROWS UNBOUNDED PRECEDING)
    )
    SELECT pid,max(nick),max(team),{','.join(sums)}
    FROM numbered GROUP BY pid
    """


def _compact(rows, deadline, srv):
    players, observed, ambiguous = {}, set(), set()
    groups = {}
    for row in rows:
        if time.monotonic() > deadline or len(observed) > 50000:
            raise TimeoutError("CS2 role scan exceeded budget")
        if not row[0]:
            continue
        name = str(row[1] or "").strip().casefold()
        if name in observed:
            ambiguous.add(name)
        observed.add(name)
        role = _role("cs2", row, srv)
        if not name or not role:
            continue
        players[name] = role
        markets = groups.setdefault(role, {"label": role, "kind": "role", "markets": {}})["markets"]
        for i, (stat, scope, _) in enumerate(_CS_MARKETS):
            total, n = row[3 + 2*i:5 + 2*i]
            if n:
                cell = markets.setdefault(stat + "|" + scope, dict(avg=0., players=0, games=0))
                cell["avg"] += float(total) / n
                cell["players"] += 1
                cell["games"] += n
    for name in ambiguous:
        players.pop(name, None)
    for group in groups.values():
        for cell in group["markets"].values():
            cell["avg"] = round(cell["avg"] / cell["players"], 3)
    return players, groups


_DOTA = """
SELECT p.player_id,NULL,u.role,g.series_id,s.ended_at,g.number,NULL,p.kills,NULL,p.deaths,p.assists,p.last_hits
FROM dota.game_players p JOIN dota.games g ON g.map_id=p.map_id
JOIN dota.series s ON s.series_id=g.series_id JOIN dota.players u ON u.player_id=p.player_id
WHERE s.status='finished' AND s.ended_at >= %s AND s.ended_at < %s AND g.number BETWEEN 1 AND 5
  AND u.role IN (1,2,3,4,5)
ORDER BY p.player_id,s.ended_at DESC,g.series_id DESC,g.number DESC
"""

_LOL = """
SELECT p.pid,NULL,p.role,p.sid,s.first_game_utc,p.game_n,s.n_games,p.kills,NULL,p.deaths,p.assists,p.cs
FROM c_player_games p JOIN c_series s ON s.sid=p.sid
JOIN c_games g ON g.gid=p.gid AND g.sid=p.sid AND g.game_n=p.game_n
WHERE s.status='complete' AND NOT coalesce(s.ff,0) AND NOT coalesce(s.nullified,0)
  AND NOT coalesce(g.remake,0) AND NOT coalesce(g.ff,0)
  AND s.first_game_utc >= ? AND s.first_game_utc < ? AND p.start_utc < ?
  AND p.game_n BETWEEN 1 AND 3 AND s.n_games>=p.game_n
ORDER BY p.pid,s.first_game_utc DESC,p.sid DESC,p.game_n DESC
"""


def market_key(rec):
    """Normalize only the exact period and supported market of the current offer."""
    m, sport = rec.get("market") or {}, rec.get("sport")
    stat, period = str(m.get("stat") or ""), str(m.get("period") or "")
    if sport == "dota":
        import dota_history as dh
        scope = dh.scope_numbers(period)
        if not scope or not re.fullmatch(r"maps?\s*\d(?:\s*[-–]\s*\d)?", period.strip(), re.I):
            return None
        word = stat.casefold().strip()
        if word.startswith("map"):
            if dh.scope_numbers(word) != scope:
                return None
            word = re.sub(r"^maps?\s*\d(?:\s*[-–]\s*\d)?\s+", "", word)
        stat = {"kills": "kills", "deaths": "deaths", "assists": "assists",
                "kills + assists": "kills_assists", "kills+assists": "kills_assists",
                "fantasy points": "ud_fantasy"}.get(word)
        if not stat or (stat == "ud_fantasy" and not dh.is_ud_fantasy(rec)):
            return None
        period = "map" + str(scope[0]) if len(scope) == 1 else f"maps{scope[0]}{scope[-1]}"
    if sport == "lol" and period == "maps13":
        import workspace_lol
        if (workspace_lol._bo((rec.get("event") or {}).get("best_of")) or 0) >= 5:
            period += "_three"
    return f"{stat}|{period}"


def _role(sport, row, srv):
    if sport == "cs2":
        nick, team = row[1:3]
        label = srv.card_role_label({"player_block": {"player": {"nick": nick}, "current_team": team}})
        return label.split(" · ")[0] if label else None
    if sport == "dota":
        from dota_player_data import ROLE_NAMES
        return ROLE_NAMES.get(row[2])
    # The standalone LoL worker already normalized c_player_games.role.
    # Keep its import boundary intact, matching its display labels exactly.
    return {"Top": "Top", "Jungle": "Jungle", "Mid": "Mid", "Bot": "ADC", "Support": "Support"}.get(row[2])


def _one(sport, row):
    k, h, d, a, cs = row[7:]
    if sport == "cs2":
        return {"kills": k, "hs": h if k is not None and h is not None and 0 <= h <= k else None}
    stats = dict(kills=k, deaths=d, assists=a)
    if sport == "lol":
        import workspace_lol
        stats["cs"] = cs
        stats["fantasy_points"] = workspace_lol._value("fantasy_points", stats)
    else:
        import dota_history as dh
        if k is not None and a is not None:
            stats["kills_assists"] = k + a
        stats["ud_fantasy"] = dh.fantasy_value(dh.ud_fantasy_cents(k, d, a, cs))
    return stats


def _periods(sport, played):
    yield "map1", (1,)
    yield "maps12", (1, 2)
    yield "maps13", (1, 2) if sport == "lol" and played == 2 else (1, 2, 3)
    if sport == "lol":
        yield "maps13_three", (1, 2, 3)
    if sport == "dota":
        for n in range(2, 6):
            yield f"map{n}", (n,)
        yield "maps15", (1, 2, 3, 4, 5)


def _roll(sport, rows, deadline, aliases=None, srv=None):
    """Aggregate each player's newest ten complete results *per stat and period*."""
    players, collisions, observed = {}, set(), set()
    totals = defaultdict(lambda: defaultdict(lambda: [0.0, 0, 0]))
    for pid, stream in groupby(rows, key=lambda r: r[0]):
        if time.monotonic() > deadline or max(len(players), len(observed)) > 50000:
            raise TimeoutError("role scan exceeded budget")
        if not pid or (aliases and pid in aliases):
            continue
        personal, label, key = {}, None, None
        for index, (_, maps) in enumerate(groupby(stream, key=lambda r: r[3])):
            values, played = {}, None
            for r in maps:
                if index == 0 and not values:
                    label = _role(sport, r, srv)
                    key = str(pid)
                    if sport == "cs2":
                        key = str(r[1] or "").strip().casefold()
                        if key in observed:
                            collisions.add(key)
                        observed.add(key)
                    elif sport == "lol":
                        import workspace_lol
                        key = "p" + workspace_lol._hash(pid)
                if not label or not key:
                    break
                played = r[6]
                values[r[5]] = None if r[5] in values else _one(sport, r)
            if not label or not key:
                break
            for scope, numbers in _periods(sport, played):
                if not all(values.get(n) for n in numbers):
                    continue
                for stat in values[numbers[0]]:
                    market = stat + "|" + scope
                    acc = personal.setdefault(market, [0.0, 0])
                    if acc[1] >= 10:
                        continue
                    result = [values[n].get(stat) for n in numbers]
                    if None not in result:
                        acc[0] += sum(result)
                        acc[1] += 1
        if label and key:
            players[key] = label
            for market, (total, n) in personal.items():
                if n:
                    acc = totals[label][market]
                    acc[0] += total / n
                    acc[1] += 1
                    acc[2] += n
    for key in collisions:
        players.pop(key, None)
    cohorts = {label: {"kind": "role", "label": label,
                       "markets": {k: dict(avg=round(s/n, 3), players=n, games=g)
                                   for k, (s, n, g) in markets.items()}}
               for label, markets in totals.items()}
    return players, cohorts


def build(srv, sport, now):
    at = datetime.fromtimestamp(now, timezone.utc)
    since = at - timedelta(days=365)
    deadline = time.monotonic() + 35
    if sport == "lol":
        import workspace_lol
        with closing(workspace_lol._open(srv)) as db:
            db.set_progress_handler(lambda: int(time.monotonic() > deadline), 20000)
            aliases = {k[7:]: json.loads(v) for k, v in db.execute("SELECT k,v FROM meta WHERE k LIKE 'merged:%'")}
            args = (since.isoformat(), at.isoformat(), at.isoformat())
            players, cohorts = _roll(sport, db.execute(_LOL, args), deadline, aliases)
            for old, new in aliases.items():
                target = "p" + workspace_lol._hash(new)
                if target in players:
                    players["p" + workspace_lol._hash(old)] = players[target]
    elif sport in ("cs2", "dota"):
        import hltv
        if sport == "cs2":
            con, sql, args = hltv._connect(), _compact_sql(), (since.date(), at.date())
        else:
            import dota_history
            dsn = os.environ.get("DOTA_READ_DSN") or hltv.dsn()
            if not dsn:
                raise RuntimeError("Dota read source unavailable")
            con, sql, args = dota_history._connect_ro(dsn), _DOTA, (since, at)
        # psycopg2 >= 2.9 opens a transaction in a connection context even
        # with autocommit. Use the underlying HLTV connection here because
        # its pool wrapper's __exit__ only returns it to the pool. Close the
        # named cursor before commit so neither source materializes a year
        # in the client. The LOCAL timeout never follows a pooled connection.
        with closing(con), (con.raw if sport == "cs2" else con) as tx:
            with tx.cursor() as session:
                session.execute("SET LOCAL statement_timeout = 20000")
            with tx.cursor(name="role_comparison", withhold=True) as cur:
                cur.itersize = 2000
                cur.execute(sql, args)
                if sport == "cs2":
                    players, cohorts = _compact(cur, deadline, srv)
                else:
                    players, cohorts = _roll(sport, cur, deadline, srv=srv)
    else:
        raise ValueError("unsupported esports source")
    return dict(sport=sport, as_of=at.isoformat(), players=players, cohorts=cohorts)
