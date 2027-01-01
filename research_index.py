"""Pregame research supplements. Slow archive reads run serially outside the request path."""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from itertools import groupby, islice
import json
import math
import os
from pathlib import Path
import re
import sys
import threading
import time

from offer_contracts.research import Catalog, MAX_APPEARANCES, MAX_BYTES, pack


_MIN_MEMBERS = 10
_MAX_RECENT = 20000
_MAX_BYTES = MAX_BYTES
_CACHE_BYTES = 40 * 1024 * 1024
_MAX_AGE = 24 * 3600
_ESPORTS = ("cs2", "lol", "dota")
_SPORTS = _ESPORTS + ("nba", "nfl", "soccer", "tennis", "wnba", "nhl", "mlb", "cbb", "cfb", "valorant", "cod")
_LOADED = {}
_STATUS = {}
_REFRESH = threading.Lock()
_RUN = threading.Lock()
_WORK = threading.BoundedSemaphore(1)
_KEEP = threading.Lock()
_HEAD = re.compile(rb'\{"sport":"([a-z0-9]+)","at":([0-9.]+),')
_KEPT = None        # the folder whose saved answers this process has read


def _stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds")


def community(store, allowed, at):
    """Anonymous tracked picks only. No member id, receipt or slip leaves the aggregate."""
    # Bound the read with the rowid index. Filter AFTER limiting the walk so an idle
    # board cannot search all past years. A member can contribute once per offer.
    cutoff, now = _stamp(at - 86400), _stamp(at)
    if not allowed:
        return {"at": int(at), "minimum": _MIN_MEMBERS, "kind": "tracked", "rows": []}
    if not _WORK.acquire(blocking=False):
        raise TimeoutError("community busy")
    try:
        with store.reader(wait=0.2) as db:
            # Readers are pooled, so always restore the normal progress handler.
            end = time.monotonic() + .5
            db.set_progress_handler(lambda: int(time.monotonic() >= end), 5000)
            try:
                rows = db.execute("""
           SELECT sport,platform,row_id,line,match_key,side,member,tracked_at,start_utc,line_type
             FROM (SELECT rowid AS seq,sport,platform,row_id,line,match_key,side,member,tracked_at,start_utc,line_type,scratch
                   FROM receipts ORDER BY rowid DESC LIMIT ?)
            WHERE scratch=0 AND tracked_at>=? AND start_utc>?
         ORDER BY tracked_at DESC,seq DESC""", (_MAX_RECENT, cutoff, now)).fetchall()
            finally:
                db.set_progress_handler(None, 0)
    finally:
        _WORK.release()
    picks = defaultdict(dict)
    for sp, platform, rid, line, event, side, user, tracked, start, typ in rows:
        if (sp not in allowed or side not in ("over", "under") or not all((event, rid, platform, user))
                or type(line) not in (int, float) or not math.isfinite(line)):
            continue
        try:
            start_s = datetime.fromisoformat(start.replace("Z", "+00:00"))
            read_s = datetime.fromisoformat(tracked.replace("Z", "+00:00"))
            if not (start_s.tzinfo and read_s.tzinfo and at-86400 <= read_s.timestamp() <= at < start_s.timestamp()):
                continue
        except (AttributeError, TypeError, ValueError, OverflowError):
            continue
        picks[(sp, platform, str(rid), line, event, typ)].setdefault(user, side)
    result = []
    for key, votes in picks.items():
        if len(votes) < _MIN_MEMBERS:
            continue
        over = sum(v == "over" for v in votes.values())
        result.append([*key, over, len(votes)-over])
    result.sort(key=lambda v: -(v[-2]+v[-1]))
    return {"at": int(at), "minimum": _MIN_MEMBERS, "kind": "tracked", "rows": result}


def _cs_sql():
    """Verified HLTV scoreboards. This is per map, including 4/5 of completed Bo5s."""
    return """
 WITH played AS MATERIALIZED (
    SELECT mm.matchid,mm.mapid,mm.mapstatsid,mm.number,mo.date,
           q.format AS fmt,q.score1 AS s1,q.score2 AS s2,
           (SELECT count(*) FROM map_rounds r WHERE r.mapstatsid=mm.mapstatsid) AS nr
      FROM match_overview mo JOIN scrape_queue q USING(matchid) JOIN match_maps mm USING(matchid)
     WHERE mo.date >= %s AND mo.date <= %s AND mo.source='hltv' AND mo.forfeited_maps=0 AND q.status='done'
       AND mm.number BETWEEN 1 AND 5 AND mm.mapstatsid IS NOT NULL
       AND ((q.format IS NULL AND q.score1 IS NULL AND q.score2 IS NULL)
         OR (q.format IN ('mrg','anc','nuke','d2','inf','cch','anb','ovp','trn','bo1')
             AND mm.number=1 AND NOT EXISTS (SELECT 1 FROM match_maps other
                                              WHERE other.matchid=mm.matchid AND other.number>1))
         OR (mm.number <= q.score1+q.score2 AND (
              (q.format='bo2' AND q.score1+q.score2=2 AND q.score1 BETWEEN 0 AND 2)
           OR (q.format='bo3' AND ((q.score1=2 AND q.score2 IN (0,1)) OR (q.score2=2 AND q.score1 IN (0,1))))
           OR (q.format='bo5' AND ((q.score1=3 AND q.score2 IN (0,1,2)) OR (q.score2=3 AND q.score1 IN (0,1,2))))))))
 SELECT m.mapstatsid, ps.playerid, p.name, a.teamid, t.name, b.teamid, z.name, m.date,
        NULL, ps.k, ps.d, ms.a, coalesce(ms.hs,h.hs)
 FROM played m JOIN player_stats ps ON ps.matchid=m.matchid AND ps.mapid=m.mapid AND ps.sideid=0
 JOIN players p ON p.playerid=ps.playerid JOIN teams t ON t.teamid=ps.teamid
 JOIN matches a ON a.matchid=m.matchid AND a.mapid=m.mapid AND a.teamid=ps.teamid AND a.sideid=0
 JOIN matches b ON b.matchid=m.matchid AND b.mapid=m.mapid AND b.teamid<>ps.teamid AND b.sideid=0
 JOIN teams z ON z.teamid=b.teamid
 LEFT JOIN map_headshots h ON h.mapstatsid=m.mapstatsid AND h.playerid=ps.playerid
 LEFT JOIN map_player_stats ms ON ms.mapstatsid=m.mapstatsid AND ms.playerid=ps.playerid AND ms.sideid=0
 WHERE (m.nr=0 OR m.nr>=a.score+b.score)
   AND (m.fmt IS NULL OR m.fmt IN ('bo2','bo3','bo5') OR (m.fmt='bo1' AND m.s1+m.s2=1)
        OR (m.s1=a.score AND m.s2=b.score) OR (m.s1=b.score AND m.s2=a.score))
   AND ((a.score=13 AND b.score BETWEEN 0 AND 11) OR (b.score=13 AND a.score BETWEEN 0 AND 11)
        OR (a.score>=16 AND (a.score-16)/3*3=a.score-16 AND a.score-b.score BETWEEN 2 AND 4)
        OR (b.score>=16 AND (b.score-16)/3*3=b.score-16 AND b.score-a.score BETWEEN 2 AND 4))
 ORDER BY m.mapstatsid, ps.playerid"""


_DOTA = """
 SELECT g.map_id,p.player_id,coalesce(nullif(p.nickname,''),u.nickname),p.team_id,
        CASE WHEN p.team_id=s.team1_id THEN s.team1_name ELSE s.team2_name END,
        CASE WHEN p.team_id=s.team1_id THEN s.team2_id ELSE s.team1_id END,
        CASE WHEN p.team_id=s.team1_id THEN s.team2_name ELSE s.team1_name END,
        s.ended_at,p.role,p.kills,p.deaths,p.assists,p.last_hits
 FROM dota.game_players p JOIN dota.games g ON g.map_id=p.map_id
 JOIN dota.series s ON s.series_id=g.series_id LEFT JOIN dota.players u ON u.player_id=p.player_id
 WHERE s.status='finished' AND s.ended_at>=%s AND s.ended_at<%s AND g.number BETWEEN 1 AND 5
       AND p.team_id IN (s.team1_id,s.team2_id)
 ORDER BY g.map_id,p.player_id"""

_LOL = """
 SELECT p.gid,p.pid,coalesce(nullif(p.name_shown,''),u.label),p.tid,
        coalesce(CASE WHEN p.tid=s.team1 THEN s.team1_name ELSE s.team2_name END,t.label), p.opp_tid,
        coalesce(CASE WHEN p.opp_tid=s.team1 THEN s.team1_name ELSE s.team2_name END,o.label),
        p.start_utc,p.role,p.kills,p.deaths,p.assists,p.cs
 FROM c_games g INDEXED BY cg_time
 CROSS JOIN c_player_games p ON p.gid=g.gid AND p.sid=g.sid AND p.game_n=g.game_n AND p.start_utc=g.start_utc
 JOIN c_series s ON s.sid=g.sid
 LEFT JOIN entities u ON u.eid=p.pid AND u.kind='player'
 LEFT JOIN entities t ON t.eid=p.tid AND t.kind='team'
 LEFT JOIN entities o ON o.eid=p.opp_tid AND o.kind='team'
 WHERE s.status='complete' AND NOT coalesce(s.ff,0) AND NOT coalesce(s.nullified,0)
   AND NOT coalesce(g.remake,0) AND NOT coalesce(g.ff,0)
   AND g.start_utc>=? AND g.start_utc<? AND coalesce(s.first_game_utc,g.start_utc)<? AND g.game_n BETWEEN 1 AND s.n_games
   AND p.tid IN (s.team1,s.team2) AND p.opp_tid IN (s.team1,s.team2)
 ORDER BY g.start_utc,g.gid,p.pid"""


def _canonical(value, aliases):
    """Follow the League worker's merge chain. Ambiguous aliases are unusable."""
    visited = set()
    while value and value in aliases:
        if value in visited or len(visited) >= 32:
            return None
        visited.add(value)
        value = aliases[value]
    return value


def _bounded(rows, deadline):
    for n, row in enumerate(rows, 1):
        if n > MAX_APPEARANCES:
            raise OverflowError("esports row budget")
        if not n % 256 and time.monotonic() >= deadline:
            raise TimeoutError("esports row deadline")
        yield row


def _collect(rows, catalog, deadline, aliases=None):
    sport = catalog.sport
    # Keep the worker boundaries intact. A CS2-only deployment can build its
    # directory without loading the Dota, League, or member HTTP stacks.
    if sport == "lol":
        import workspace_lol
        hashed = lru_cache(maxsize=12000)(workspace_lol._hash)
    elif sport == "dota":
        from dota_player_data import ROLE_NAMES
    stat4 = {"cs2": "headshots", "lol": "cs", "dota": "last_hits"}[sport]
    for game, appearance in groupby(_bounded(rows, deadline), key=lambda r: r[0]):
        if time.monotonic() >= deadline:
            raise TimeoutError("research index")
        players = list(islice(appearance, 11))
        if not game or len(players) != 10:
            continue
        if aliases:
            # The League worker merges team identities too. Resolve both sides
            # before the two-roster check, so a collision cannot rank a team
            # against itself or split its history across multiple labels.
            players = [(r[0], _canonical(r[1], aliases), r[2], _canonical(r[3], aliases), r[4],
                        _canonical(r[5], aliases), *r[6:]) for r in players]
        if len({r[1] for r in players}) != 10 or any(not r[1] or not r[3] or not r[5] for r in players):
            continue
        teams = Counter(r[3] for r in players)
        if (sorted(teams.values()) != [5, 5] or any({r[3], r[5]} != set(teams) for r in players)
                or len({r[7] for r in players}) != 1 or len({(r[3], r[4]) for r in players}) != 2):
            continue
        stats = [key for j,key in enumerate(("kills", "deaths", "assists", stat4), 9)
                 if all(type(r[j]) in (int, float) and 0 <= r[j] <= 1e6 and r[j] == int(r[j]) for r in players)]
        if (sport == "cs2" and "headshots" in stats and
                ("kills" not in stats or any(r[12] > r[9] or (r[9] >= 12 and r[12] == 0) for r in players))):
            stats.remove("headshots")
        for _, pid, name, team_id, team, opp_id, opp, when, role, k, d, a, four in players:
            values = {"kills": k, "deaths": d, "assists": a, stat4: four}
            key = ""
            if sport == "lol":
                pid = "p" + hashed(pid)
                key = pid
                team_id, opp_id = "t" + hashed(team_id), "t" + hashed(opp_id)
                role = {"Top": "Top", "Jungle": "Jungle", "Mid": "Mid", "Bot": "ADC", "Support": "Support"}.get(role)
            elif sport == "cs2":
                key = re.sub("[^a-z0-9]", "", str(name or "").lower())
            else:
                role = ROLE_NAMES.get(role)
            catalog.add(pid, name, team, opp, role, game, when, {s: values[s] for s in stats},
                        key=key, team_id=team_id, opponent_id=opp_id)


class _Deferred(RuntimeError):
    """An interactive reader or a competing archive refresh has priority."""


def esports(srv, sport, now):
    if sport not in ("cs2", "dota"):
        return _read_esports(srv, sport, now)
    from research_capacity import archive_slot
    with archive_slot() as acquired:
        if not acquired:
            raise _Deferred()
        # Older versions of the other background reader may not use the
        # shared lock yet. Never import either optional module to check it.
        if (getattr(sys.modules.get("research_cs2"), "_LEAGUE", None) or {}).get("running"):
            raise _Deferred()
        import hltv
        pool = hltv._CONNS.stats()
        room = pool["max"] - pool["open"] + pool["idle"]
        if room < min(4, pool["max"]):
            raise _Deferred()
        return _read_esports(srv, sport, now)


def _read_esports(srv, sport, now):
    at = datetime.fromtimestamp(now, timezone.utc)
    since = at - timedelta(days=120)
    deadline = time.monotonic() + 32
    cat = Catalog(sport, now, {"cs2": "HLTV", "lol": "LoL game logs", "dota": "DLTV"}[sport], deadline=deadline)
    limit = " LIMIT " + str(MAX_APPEARANCES + 1)
    if sport == "lol":
        import workspace_lol
        with closing(workspace_lol._open(srv)) as db:
            db.execute("PRAGMA busy_timeout=120")
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA cache_size=-2048")
            db.execute("BEGIN")
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 5000)
            aliases = {}
            for k, v in db.execute("SELECT k,v FROM meta WHERE k>='merged:' AND k<'merged;' LIMIT 20001"):
                if len(aliases) >= 20_000 or len(v) > 1024:
                    raise OverflowError("league aliases")
                target = json.loads(v)
                aliases[k[7:]] = target if isinstance(target, str) else None
            _collect(db.execute(_LOL + limit, (since.isoformat(), at.isoformat(), at.isoformat())),
                     cat, deadline, aliases)
    else:
        import hltv
        if sport == "cs2":
            if not hltv.dsn():
                return None
            sql, args = _cs_sql(), (since.date(), at.date())
            # A background archive cursor must never occupy one of the small
            # shared player-card pool's slots. This reader closes after one run.
            con = hltv._raw_connect()
        else:
            import dota_history
            dsn = os.environ.get("DOTA_READ_DSN") or hltv.dsn()
            if not dsn:
                return None
            con, sql, args = dota_history._connect_ro(dsn), _DOTA, (since, at)
        with closing(con), con as tx:
            with tx.cursor() as session:
                session.execute("SET LOCAL statement_timeout = 18000")
                session.execute("SET LOCAL lock_timeout = 500")
            with tx.cursor(name="research_teams", withhold=True) as cur:
                cur.itersize = 1000
                cur.execute(sql + limit, args)
                _collect(cur, cat, deadline)
    return cat.finish()


def refresh(srv, sport):
    """One background producer. Member lookups never wait for this lock."""
    import membudget
    if sport not in _SPORTS or os.environ.get("SCOUT_RESEARCH_1220") == "0" or not _REFRESH.acquire(False):
        return False
    try:
        with membudget.optional_turn() as allowed:
            if not allowed:
                raise _Deferred()
            return _refresh(srv, sport)
    finally:
        _REFRESH.release()


def _refresh(srv, sport):
    now, deadline = time.time(), time.monotonic() + 36
    for key, (stamp, _) in list(_LOADED.items()):
        if not 0 <= now - stamp < _MAX_AGE:
            _LOADED.pop(key, None)
    if sport in _ESPORTS:
        doc = esports(srv, sport, now)
    else:
        import workspace_sports
        doc, _ = workspace_sports.call(srv, "/api/sports/research-catalog", {"sport": sport}, timeout=8)
    if (not isinstance(doc, dict) or doc.get("sport") != sport or not doc.get("players") or
            type(doc.get("at")) not in (int, float) or not 0 <= time.time()-doc["at"] < _MAX_AGE
            or doc.get("days") != 120 or not isinstance(doc.get("defense"), list)):
        return False
    if sport == "soccer" and isinstance(doc.get("labels"), dict):
        # The page names a competition with these. The sports service sends its code only.
        import expansion_leagues
        doc["labels"].update({code: name for code in {row[9] for row in doc["defense"] if isinstance(row, list) and len(row) == 11 and isinstance(row[9], str)}
                              if (name := expansion_leagues.label(code))})
    blob = pack(doc, max_bytes=_MAX_BYTES, deadline=deadline)
    old = _LOADED.get(sport)
    if old and old[0] > doc["at"]:
        return False
    # Independently limit the number of serialized bytes retained across
    # sports. All state changes are atomic dictionary operations by one writer.
    pending = [(stamp, k, len(value)) for k, (stamp, value) in list(_LOADED.items()) if k != sport]
    used = sum(n for _, _, n in pending) + len(blob)
    if len(blob) > _CACHE_BYTES:
        raise OverflowError("catalog cache budget")
    for stamp, key, size in sorted(pending):
        if used <= _CACHE_BYTES and 0 <= now - stamp < _MAX_AGE:
            continue
        _LOADED.pop(key, None)
        used -= size
    _LOADED[sport] = doc["at"], blob
    _save(sport, blob)
    return True


_FORMAT = "1"       # raise it when the numbers in an index are made differently: files of the earlier kind are then not shown


def _name(sport):
    return f"{sport}.v{_FORMAT}.json"


def _folder():
    """Finished answers stay on the deployed volume, so a restart shows them at once: the first new build came 8 minutes after a start
    (Dec 24, 2026) and every board card had no opponent number until then. A dev checkout keeps nothing. SCOUT_RESEARCH_KEEP=0 = off."""
    root = os.environ.get("CS2_DATA_DIR")
    return Path(root) / ".cache" / "research_index" if root and os.environ.get("SCOUT_RESEARCH_KEEP") != "0" else None


def _save(sport, blob):
    folder = _folder()
    if not folder:
        return
    new = folder / (sport + ".tmp")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        new.write_bytes(blob)
        os.replace(new, folder / _name(sport))
    except OSError as exc:
        print("research index not kept", sport, type(exc).__name__, flush=True)


def _restore(now):
    """Once per process, by the first reader. A saved answer keeps its own time: older than a day is not shown, a newer build wins."""
    global _KEPT
    folder = _folder()
    if folder is None or _KEPT == folder:
        return
    with _KEEP:
        if _KEPT == folder:
            return
        used = sum(len(v) for _, v in list(_LOADED.values()))
        for sport in _SPORTS:
            try:
                path = folder / _name(sport)
                if sport in _LOADED or not path.is_file() or path.stat().st_size > min(_MAX_BYTES, _CACHE_BYTES - used):
                    continue
                blob = path.read_bytes()
                # pack() writes sport and time first, and a file is only ever swapped in whole: nothing is parsed while a member waits
                head = _HEAD.match(blob)
                if head and head[1].decode() == sport and blob.endswith(b"}") and 0 <= now - float(head[2]) < _MAX_AGE:
                    used += len(_LOADED.setdefault(sport, (float(head[2]), blob))[1])
            except (OSError, ValueError):
                continue
        _KEPT = folder


def snapshot(sport, now):
    _restore(now)
    hit = _LOADED.get(sport)
    if hit and os.environ.get("SCOUT_RESEARCH_1220") != "0" and 0 <= now-hit[0] < _MAX_AGE:
        return hit[1]
    return json.dumps({"sport": sport, "at": None, "players": [], "defense": [], "labels": {}}).encode()


def run(srv):
    """One reader at a time. No per-member history scans, no network traffic to books."""
    if os.environ.get("SCOUT_RESEARCH_1220") == "0" or not _RUN.acquire(False):
        return
    try:
        _worker(srv)
    finally:
        _RUN.release()


def _worker(srv):
    import workspace_api
    due = {}
    time.sleep(90)
    while os.environ.get("SCOUT_RESEARCH_1220") != "0":
        for sport in workspace_api.read_sports():
            if os.environ.get("SCOUT_RESEARCH_1220") == "0":
                return
            if sport in ("dota", "soccer", "tennis") and os.getenv("SCOUT_" + sport.upper() + "_ENABLED") != "1":
                _LOADED.pop(sport, None)
                continue
            if sport not in _ESPORTS and not any(os.getenv(k, "").strip().lower() in
                    ("1", "true", "yes", "on", "owner") for k in ("SPORTS_UI", "SPORTS_API")):
                _LOADED.pop(sport, None)
                continue
            if due.get(sport, 0) > time.monotonic():
                continue
            try:
                ok = refresh(srv, sport)
                status = "ready" if ok else "pending"
            except _Deferred:
                status, ok = "deferred", False
            except Exception as exc:
                status, ok = type(exc).__name__, False
            if not ok and _STATUS.get(sport) != status:
                print("research index", sport, status, flush=True)
            _STATUS[sport] = status
            due[sport] = time.monotonic() + (3600 if ok else 60 if status == "deferred" else 600)
            time.sleep(3)
        time.sleep(60)
