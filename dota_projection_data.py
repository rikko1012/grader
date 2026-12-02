"""Read-only bounded DLTV export. No HLTV tables and no source mutations.

The grader's reader login only has SELECT on schema dota. Newer collector tables and
columns (game_meta, game_player_lanes, prop_line_snapshots, odds_snapshots,
series_lineup_snapshots, first_seen_at) may be ABSENT on an older database: they are
detected with to_regclass / information_schema and every reader falls back to the
earlier behaviour when they are missing.
"""
from datetime import datetime, timezone
import os
import re

from dota_projection import timestamp

NEW_TABLES = ('game_meta', 'game_player_lanes', 'prop_line_snapshots', 'odds_snapshots', 'series_lineup_snapshots')
TIMED_TABLES = ('series', 'games', 'game_players')
LANE_FIELDS = ('lane', 'lane_role', 'is_roaming', 'lane_efficiency_pct', 'gold_10', 'xp_10', 'lh_10', 'dn_10',
               'kills_10', 'deaths_10', 'assists_10')


def capabilities(cur):
    """Which optional collector tables/columns exist (dict cursor)."""
    cur.execute('SELECT ' + ','.join(f"to_regclass('dota.{t}') IS NOT NULL AS {t}" for t in NEW_TABLES))
    row = cur.fetchone() or {}
    caps = {t: bool(row.get(t)) for t in NEW_TABLES}
    cur.execute("""SELECT table_name FROM information_schema.columns WHERE table_schema='dota'
        AND column_name='first_seen_at' AND table_name IN ('series','games','game_players')""")
    timed = {r['table_name'] for r in cur.fetchall()}
    caps['first_seen_at'] = timed == set(TIMED_TABLES)
    return caps


def _connect():
    import hltv
    import psycopg2
    con = psycopg2.connect(os.environ.get('DOTA_READ_DSN') or hltv.dsn(), connect_timeout=5)
    con.set_session(readonly=True)
    return con


def maps_query(caps):
    timing = ',g.first_seen_at AS game_seen,p.first_seen_at AS player_seen' if caps.get('first_seen_at') else ''
    meta = ',m.patch,m.patch_name' if caps.get('game_meta') else ''
    join = ' LEFT JOIN dota.game_meta m ON m.map_id=g.map_id' if caps.get('game_meta') else ''
    return f'''SELECT g.map_id,g.series_id,g.number,g.started_at,g.radiant_team_id,g.dire_team_id,
        g.duration_seconds,g.winner_team_id,s.started_at AS series_start,s.best_of,s.score1,s.score2,
        s.ended_at,s.scraped_at AS observed_at,p.player_id,p.nickname,p.team_id,
        p.role,p.hero_id,p.hero,p.kills,p.assists,p.deaths,p.gpm,p.xpm,p.damage{timing}{meta}
        FROM dota.games g JOIN dota.series s USING(series_id)
        JOIN dota.game_players p USING(map_id){join}
        WHERE s.status='finished' AND s.ended_at < now()
        AND s.ended_at >= now()-interval '6 months'
        ORDER BY s.ended_at,g.map_id,p.slot LIMIT %s'''


def build_games(rows, timing=False):
    """Group exported rows into game dicts.

    With collector first_seen_at (timing=True) a map's availability is the latest
    first_seen_at of its game and player rows (never changed by re-scrapes) and the
    map is timing_verified. Otherwise scraped_at is used and timing_verified is False.

    first_seen_at proves only that the row was PRESENT, not that its final stats were:
    the collector also stores live series pages, and a re-scrape carries the first
    (live) time over. So a map is timing_verified only when every one of its rows was
    first stored at or after the series ended_at (the first store was already the
    finished page). A map first stored while live keeps the unverified path."""
    games = {}
    for row in rows:
        if not row['series_start'] or not row['ended_at'] or not row['observed_at']:
            continue
        # Use the SERIES start for pre-series scope, including Map 2 features.
        g = games.setdefault(row['map_id'], {k: row.get(k) for k in
            ('map_id', 'series_id', 'number', 'duration_seconds', 'winner_team_id', 'ended_at', 'observed_at',
             'best_of', 'radiant_team_id', 'dire_team_id', 'patch', 'patch_name')})
        g['started_at'] = row['series_start']
        if row.get('score1') is not None and row.get('score2') is not None:
            g['maps_played'] = row['score1'] + row['score2']
        g.setdefault('_seen', []).extend([row.get('game_seen'), row.get('player_seen')])
        g.setdefault('players', []).append({k: row.get(k) for k in
            ('player_id', 'nickname', 'team_id', 'role', 'hero_id', 'hero', 'kills', 'assists', 'deaths', 'gpm', 'xpm', 'damage')})
    for g in games.values():
        seen = g.pop('_seen')
        g['timing_verified'] = bool(timing and seen and None not in seen and min(seen) >= g['ended_at'])
        if g['timing_verified']:
            g['observed_at'] = max(seen)
    return [{k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in g.items()} for g in games.values()]


def hero_map(games, lane_rows):
    """DLTV hero id -> Valve hero id, learned from lane rows whose player_id is known.

    Only one-to-one consistent pairs are kept; when at least 20 pairs are observed and
    all are the identity, unseen heroes are assumed to share the id as well."""
    by_player = {(g['map_id'], p['player_id']): p.get('hero_id') for g in games for p in g['players']}
    pairs = {}
    for r in lane_rows:
        h = by_player.get((r['map_id'], r.get('player_id')))
        if r.get('player_id') is not None and h is not None and r.get('hero_id_valve') is not None:
            pairs.setdefault(h, set()).add(r['hero_id_valve'])
    mapping = {h: next(iter(v)) for h, v in pairs.items() if len(v) == 1}
    valve = {}
    for h, v in mapping.items():
        valve.setdefault(v, []).append(h)
    mapping = {h: v for h, v in mapping.items() if len(valve[v]) == 1}
    identity = len(mapping) >= 20 and all(h == v for h, v in mapping.items())
    return mapping, identity


def attach_lanes(games, lane_rows):
    """Attach observed (post-game) lanes per player: game['lanes'][player_id].

    Join by map_id + DLTV player_id; when player_id is null, match by side
    (is_radiant -> radiant/dire team) and Valve hero id, else skip the row.
    game['lanes_available'] is the latest fetched_at: lane facts are history only."""
    mapping, identity = hero_map(games, lane_rows)
    by_map = {g['map_id']: g for g in games}
    stats = {'rows': len(lane_rows), 'by_player_id': 0, 'by_hero': 0, 'skipped': 0}
    for r in lane_rows:
        g = by_map.get(r['map_id'])
        if not g:
            stats['skipped'] += 1
            continue
        pid = r.get('player_id')
        if pid is None or pid not in {p['player_id'] for p in g['players']}:
            team = g.get('radiant_team_id') if r.get('is_radiant') else g.get('dire_team_id')
            def valve(p):
                return mapping.get(p['hero_id']) if p['hero_id'] in mapping else (p['hero_id'] if identity else None)
            found = [p for p in g['players'] if team is not None and p.get('team_id') == team
                     and p.get('hero_id') is not None and valve(p) == r.get('hero_id_valve')]
            if len(found) != 1 or r.get('hero_id_valve') is None:
                stats['skipped'] += 1
                continue
            pid = found[0]['player_id']
            stats['by_hero'] += 1
        else:
            stats['by_player_id'] += 1
        g.setdefault('lanes', {})[pid] = {k: r.get(k) for k in LANE_FIELDS}
        fetched = r.get('fetched_at')
        if fetched is not None:
            fetched = fetched.isoformat() if isinstance(fetched, datetime) else fetched
            g['lanes_available'] = max(g.get('lanes_available') or fetched, fetched)
    return stats


def fallback_timing(g):
    """Availability reconstructed from match end for a map without verified timing.

    Only the match-result time is reconstructed: observed lane facts keep their real
    game_player_lanes.fetched_at (NOT NULL in the collector), never earlier."""
    lanes = g.get('lanes_available') if g.get('lanes') else None
    if lanes is not None and timestamp(lanes) < timestamp(g['ended_at']):
        lanes = g['ended_at']
    return {**g, 'observed_at': g['ended_at'], 'lanes_available': lanes if lanes is not None else
            (g['ended_at'] if g.get('lanes') else None)}


def lanes_query():
    return f'''SELECT l.map_id,l.account_id,l.player_id,l.is_radiant,l.hero_id_valve,l.fetched_at,
        {','.join('l.'+k for k in LANE_FIELDS)}
        FROM dota.game_player_lanes l JOIN dota.games g ON g.map_id=l.map_id
        JOIN dota.series s ON s.series_id=g.series_id
        WHERE s.status='finished' AND s.ended_at >= now()-interval '6 months'
        ORDER BY l.map_id LIMIT %s'''


def load_maps(limit=50000):
    from psycopg2.extras import RealDictCursor
    if not 10 <= limit <= 100000:
        raise ValueError('invalid row bound')
    con = _connect()
    try:
        with con.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('SET statement_timeout=15000')
            return export_maps(cur, limit)
    finally:
        con.close()


def export_maps(cur, limit=50000):
    caps = capabilities(cur)
    cur.execute(maps_query(caps), (limit+1,))
    rows = cur.fetchall()
    if len(rows) > limit:
        raise ValueError('export exceeds row budget; use paginated offline export')
    games = build_games(rows, caps['first_seen_at'])
    if caps['game_player_lanes']:
        cur.execute(lanes_query(), (limit+1,))
        lane_rows = cur.fetchall()
        if len(lane_rows) <= limit:
            attach_lanes(games, lane_rows)
    return games


def load_prop_lines(limit=200000):
    """Append-only PrizePicks line history, or None when the table does not exist."""
    from psycopg2.extras import RealDictCursor
    con = _connect()
    try:
        with con.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('SET statement_timeout=15000')
            return export_prop_lines(cur, limit)
    finally:
        con.close()


def export_prop_lines(cur, limit=200000):
    if not capabilities(cur)['prop_line_snapshots']:
        return None
    cur.execute('''SELECT projection_id,observed_at,pp_player_id,player_name,stat_type,period,line,
        odds_type,start_time,game_id,status FROM dota.prop_line_snapshots
        WHERE start_time >= now()-interval '6 months' AND start_time < now()
        ORDER BY observed_at LIMIT %s''', (limit+1,))
    rows = cur.fetchall()
    if len(rows) > limit:
        raise ValueError('prop line export exceeds row budget')
    return [{k: (v.isoformat() if isinstance(v, datetime) else float(v) if k == 'line' and v is not None else v)
             for k, v in r.items()} for r in rows]


def coverage(maps):
    people=[p for g in maps for p in g['players']]
    lanes=sum(len(g.get('lanes') or {}) for g in maps)
    timed=sum(bool(g.get('timing_verified')) for g in maps)
    limitations=[]
    if not lanes:
        limitations.append('Observed lanes (dota.game_player_lanes) unavailable: lane features use role-based lanes only.')
    if timed < len(maps):
        limitations.append('Some maps lack collector first_seen_at at or after match end (legacy or first stored live): their availability is reconstructed, not verified.')
    if not any(g.get('patch') is not None for g in maps):
        limitations.append('Patch (dota.game_meta) unavailable.')
    return {'maps':len(maps),'series':len({g['series_id'] for g in maps}),
            'players':len({p['player_id'] for p in people}),
            'complete_scoreboards':sum(len(g['players'])==10 for g in maps),
            'timing_verified_maps':timed,'observed_lane_players':lanes,
            'fields':{k:{'present':sum(p.get(k) is not None for p in people),'total':len(people)}
                      for k in ('role','hero_id','kills','assists','deaths','gpm','xpm','damage')},
            'captured_at':datetime.now(timezone.utc).isoformat(),
            'limitations':limitations}


def parse_format(text):
    m = re.search(r'bo\s*([1-5])', text or '', re.I)
    return int(m[1]) if m else None


def load_fixtures():
    from psycopg2.extras import RealDictCursor
    con = _connect()
    try:
        with con.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('SET statement_timeout=5000')
            cur.execute('''SELECT s.series_id,COALESCE(l.scheduled_at,s.started_at) AS started_at,s.scraped_at AS observed_at,
                s.best_of,l.format,p.player_id,p.nickname,p.team_id,p.role
                FROM dota.series s JOIN dota.series_players p USING(series_id)
                LEFT JOIN dota.listed_matches l USING(series_id)
                WHERE s.status='upcoming' AND COALESCE(l.scheduled_at,s.started_at)>now()
                AND COALESCE(l.scheduled_at,s.started_at)<now()+interval '7 days'
                ORDER BY COALESCE(l.scheduled_at,s.started_at),p.slot LIMIT 2001''')
            rows=cur.fetchall()
        if len(rows)>2000: raise ValueError('fixture budget exceeded')
        fixtures={}
        for r in rows:
            f=fixtures.setdefault(r['series_id'],{'series_id':r['series_id'],
                'started_at':r['started_at'].isoformat(),'observed_at':r['observed_at'].isoformat(),
                'best_of':r.get('best_of') or parse_format(r.get('format')),'players':[]})
            f['players'].append({k:r[k] for k in ('player_id','nickname','team_id','role')})
        return list(fixtures.values())
    finally:
        con.close()
