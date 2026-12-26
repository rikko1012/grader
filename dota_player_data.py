"""Dota card player data: pure functions over rows read in ONE batched read per board refresh (dota_history.read).

Nothing here touches a database, a member request or the scout block. dota_history.read runs a fixed number of SELECT
statements (capabilities, players, history, team early game, lanes) whatever the number of players, and stores per-player
rows once (shared by every offer of that player). card() turns one player's rows into the card block for one offer.

Availability (owner addendum d, g): every row shown for an offer comes from a game that ENDED strictly before the offer's
start; a game row with a collector first_seen_at must also have been first stored before the start; an OpenDota lane result
must have been fetched before the start (its own fetched_at, never the game's first_seen_at). The 10:00 chart columns have no
timestamp of their own: they are shown as display-only team tendencies (never a model input, never a reason).

Units: a multi-map scope ("Maps 1-2") is one SERIES TOTAL over exactly those maps, only for series where every scoped map was
played with the stat recorded; a single-map scope is that map's value. Shares are ratios of window totals (the engine's own
definitions, dota_projection.RATIOS), never means of per-map ratios.
"""
import sys
from datetime import datetime, timezone

# Base history tuple (dota_history.read), indexes 0-12 are the original contract (attach() and older fakes rely on them):
SERIES, NUMBER, ENDED, KILLS, DEATHS, ASSISTS, HERO, GPM, XPM, TEAM, TEAM1, TEAM1_NAME, TEAM2_NAME = range(13)
# Appended columns (absent in older saved rows / fakes: read with col()):
MAP_ID, ROLE, SEEN, TEAM_KILLS, OPP_KILLS, FULL_BOARD, PLAYER_ID, LAST_HITS = range(13, 21)
FANTASY_COLUMNS = (KILLS, DEATHS, ASSISTS, LAST_HITS)

ROLE_NAMES = {1: 'Carry', 2: 'Mid', 3: 'Offlane', 4: 'Soft support', 5: 'Hard support'}
SHARE_MAPS = 40          # newest full-scoreboard maps for the ratio-of-totals shares (the engine's player window size)
EARLY_MAPS = 20          # newest maps with a 10:00 value for the team early-game tendency
LANE_GAMES = 10          # newest past lane results shown on a card
LANE_MAPS = 20           # newest maps with lane data read per player (the lane average's window; ~10 rows a map)
EARLY_ROWS = 60          # rows read per team (>= EARLY_MAPS; a map can lack one of the values)
LANE_ROWS = 40000        # whole-board safety budget (players x LANE_MAPS x 10 rows stays under it for ~150 players)

EARLY_COLUMNS = ('radiant_gold_lead_10', 'radiant_kills_10', 'dire_kills_10')
SEEN_COLUMNS = (('games', 'first_seen_at'), ('game_players', 'first_seen_at'))


def col(row, i):
    return row[i] if len(row) > i else None


def ts(value):
    """tz-aware UTC datetime from a datetime or ISO text; None when absent or unparseable."""
    if value is None:
        return None
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else None


def iso_date(value):
    dt = ts(value)
    return dt.date().isoformat() if dt else None


# ------------------------------------------------------------------------------------------------------------ SQL (SELECT only)

CAPS_SQL = """SELECT 'table' AS kind, 'game_player_lanes' AS name WHERE to_regclass('dota.game_player_lanes') IS NOT NULL
UNION ALL
SELECT 'column', table_name || '.' || column_name FROM information_schema.columns
 WHERE table_schema='dota' AND (
   (table_name='games' AND column_name IN ('radiant_gold_lead_10','radiant_kills_10','dire_kills_10','first_seen_at'))
   OR (table_name='game_players' AND column_name='first_seen_at')
   OR (table_name='game_player_lanes' AND column_name='fetched_at'))"""

PLAYERS_SQL = 'SELECT player_id,nickname,role,team_id FROM dota.players WHERE nickname IS NOT NULL LIMIT 50000'


def caps_from(rows):
    """Capability rows -> {'lanes': bool, 'early': bool, 'seen': bool}. No rows (old database, or a fake) = nothing optional."""
    tables = {r[1] for r in rows or () if r and r[0] == 'table'}
    cols = {r[1] for r in rows or () if r and r[0] == 'column'}
    return {'lanes': 'game_player_lanes' in tables and 'game_player_lanes.fetched_at' in cols,
            'early': all('games.' + c in cols for c in EARLY_COLUMNS),
            'seen': all(f'{t}.{c}' in cols for t, c in SEEN_COLUMNS)}


def history_sql(caps):
    """Every matched player's newest map rows in ONE statement (row_number cap per player), with the player's team and
    opponent kill totals (sums of the players' kills, as the engine) and whether the map has a full 5 v 5 scoreboard with
    every player identified and every kill count recorded (the engine's share rule). Team totals come from one grouped pass
    over the selected maps (measured live 2026-12-03, 98 players / 25k rows: ~0.5 s server time vs ~0.6-1.6 s per-row)."""
    seen = ('CASE WHEN g.first_seen_at IS NULL OR p.first_seen_at IS NULL THEN NULL '
            'ELSE GREATEST(g.first_seen_at,p.first_seen_at) END') if caps.get('seen') else 'NULL::timestamptz'
    return f'''WITH h AS MATERIALIZED (SELECT * FROM (
        SELECT g.series_id,g.number,s.ended_at,p.kills,p.deaths,p.assists,p.hero,p.gpm,p.xpm,p.team_id,
            s.team1_id,s.team1_name,s.team2_name,g.map_id,p.role,{seen} AS seen_at,p.player_id,p.last_hits,
            row_number() OVER (PARTITION BY p.player_id ORDER BY s.ended_at DESC,g.number) AS rn
        FROM dota.game_players p JOIN dota.games g USING(map_id)
        JOIN dota.series s ON s.series_id=g.series_id
        WHERE p.player_id = ANY(%(ids)s) AND s.status='finished'
          AND s.ended_at < %(at)s AND s.ended_at >= %(at)s - %(window)s::interval) w WHERE w.rn <= %(cap)s),
    t AS (SELECT q.map_id,q.team_id,sum(q.kills) AS k,count(*) AS n,count(q.kills) AS kn,count(q.player_id) AS pn
        FROM dota.game_players q WHERE q.map_id IN (SELECT DISTINCT map_id FROM h) GROUP BY q.map_id,q.team_id),
    a AS (SELECT map_id,sum(k) AS k,sum(n) AS n,sum(kn) AS kn,sum(pn) AS pn FROM t GROUP BY map_id)
    SELECT h.series_id,h.number,h.ended_at,h.kills,h.deaths,h.assists,h.hero,h.gpm,h.xpm,h.team_id,
        h.team1_id,h.team1_name,h.team2_name,h.map_id,h.role,h.seen_at,own.k::int,(a.k-own.k)::int,
        COALESCE(own.n=5 AND own.kn=5 AND own.pn=5 AND a.n=10 AND a.kn=10 AND a.pn=10,false),h.player_id,h.last_hits
    FROM h LEFT JOIN t own ON own.map_id=h.map_id AND own.team_id=h.team_id
    LEFT JOIN a ON a.map_id=h.map_id
    ORDER BY h.player_id,h.ended_at DESC,h.number'''


EARLY_SQL = '''SELECT team_id,map_id,ended_at,radiant,gold_lead,radiant_kills_10,dire_kills_10,series_id,number FROM (
    SELECT x.*, row_number() OVER (PARTITION BY x.team_id ORDER BY x.ended_at DESC,x.number) AS rn FROM (
        SELECT g.radiant_team_id AS team_id,g.map_id,s.ended_at,true AS radiant,g.radiant_gold_lead_10 AS gold_lead,
               g.radiant_kills_10,g.dire_kills_10,g.series_id,g.number
        FROM dota.games g JOIN dota.series s ON s.series_id=g.series_id
        WHERE g.radiant_team_id = ANY(%(teams)s) AND s.status='finished'
          AND s.ended_at < %(at)s AND s.ended_at >= %(at)s - %(window)s::interval
          AND (g.radiant_gold_lead_10 IS NOT NULL OR g.radiant_kills_10 IS NOT NULL OR g.dire_kills_10 IS NOT NULL)
        UNION ALL
        SELECT g.dire_team_id,g.map_id,s.ended_at,false,g.radiant_gold_lead_10,
               g.radiant_kills_10,g.dire_kills_10,g.series_id,g.number
        FROM dota.games g JOIN dota.series s ON s.series_id=g.series_id
        WHERE g.dire_team_id = ANY(%(teams)s) AND s.status='finished'
          AND s.ended_at < %(at)s AND s.ended_at >= %(at)s - %(window)s::interval
          AND (g.radiant_gold_lead_10 IS NOT NULL OR g.radiant_kills_10 IS NOT NULL OR g.dire_kills_10 IS NOT NULL)) x) y
    WHERE rn <= %(cap)s ORDER BY team_id,ended_at DESC,number'''

LANES_SQL = '''WITH pm AS (SELECT DISTINCT map_id FROM (
        SELECT l2.map_id, row_number() OVER (PARTITION BY l2.player_id ORDER BY s2.ended_at DESC,l2.map_id DESC) AS rn
        FROM dota.game_player_lanes l2 JOIN dota.games g2 ON g2.map_id=l2.map_id
        JOIN dota.series s2 ON s2.series_id=g2.series_id
        WHERE l2.player_id = ANY(%(ids)s) AND s2.status='finished'
          AND s2.ended_at < %(at)s AND s2.ended_at >= %(at)s - %(window)s::interval) x WHERE x.rn <= %(per)s)
    SELECT l.map_id,l.player_id,l.lane,l.lane_role,l.is_roaming,l.gold_10,l.xp_10,l.lh_10,l.kills_10,l.deaths_10,
        l.fetched_at,q.team_id,q.nickname,q.role,s.ended_at,g.series_id,g.number
    FROM dota.game_player_lanes l JOIN pm ON pm.map_id=l.map_id JOIN dota.games g ON g.map_id=l.map_id
    JOIN dota.series s ON s.series_id=g.series_id
    LEFT JOIN dota.game_players q ON q.map_id=l.map_id AND q.player_id=l.player_id
    ORDER BY s.ended_at DESC,l.map_id LIMIT %(cap)s'''

LANE_COLS = ('map_id', 'player_id', 'lane', 'lane_role', 'is_roaming', 'gold_10', 'xp_10', 'lh_10', 'kills_10', 'deaths_10',
             'fetched_at', 'team_id', 'nickname', 'role', 'ended_at', 'series_id', 'number')


# ------------------------------------------------------------------------------------------------------------ read-side shaping

def _intern(v):
    return sys.intern(v) if isinstance(v, str) else v


def compact(rows):
    """History rows (any iterable, consumed once) -> {player_id: [tuple, ...]} newest first. Repeated strings are interned and
    equal timestamps share one object (a series' end time repeats on every map of every player), so a year x ~100 players
    stays small; fed in chunks (dota_history._select_iter) the raw rows never sit in memory twice."""
    out, stamps = {}, {}
    for r in rows:
        r = tuple(_intern(v) if not isinstance(v, datetime) else stamps.setdefault(v, v) for v in r)
        out.setdefault(r[PLAYER_ID] if len(r) > PLAYER_ID else None, []).append(r)
    return out


def early_by_team(rows):
    """EARLY_SQL rows -> {team_id: [dict newest first]}: the team's own sign (radiant lead, flipped for dire) and kills at 10."""
    out = {}
    for team, map_id, ended, radiant, lead, rk, dk, sid, number in rows:
        own_k, opp_k = (rk, dk) if radiant else (dk, rk)
        out.setdefault(team, []).append({'map_id': map_id, 'ended_at': ended, 'series_id': sid, 'map': number,
                                         'gold_lead': None if lead is None else (lead if radiant else -lead),
                                         'kills': own_k, 'opponent_kills': opp_k})
    return out


def lane_results(rows, player_ids):
    """LANES_SQL rows -> {player_id: [past lane result newest first]} via the engine's own _lane_outcomes (safe vs the opposing
    offlane, mid vs mid; lane core = most lh_10). A map is used only when all ten lane rows resolve to a DLTV player with a
    team (otherwise its lane core could be the wrong player); skipped maps are counted. Each result carries its own
    availability (the latest fetched_at of the map's lane rows, never the game's first_seen_at)."""
    from dota_projection import LANES, _lane_outcomes
    maps = {}
    for r in rows:
        r = dict(zip(LANE_COLS, r))
        maps.setdefault(r['map_id'], []).append(r)
    wanted = set(player_ids)
    out, skipped = {}, 0
    for map_id, rs in maps.items():
        ids = [r['player_id'] for r in rs]
        if (len(rs) != 10 or None in ids or len(set(ids)) != 10 or any(r['team_id'] is None for r in rs)
                or len({r['team_id'] for r in rs}) != 2 or any(r['fetched_at'] is None for r in rs)):
            skipped += 1
            continue
        first = rs[0]
        fetched = max(ts(r['fetched_at']) for r in rs)
        game = {'ended_at': first['ended_at'], 'observed_at': first['ended_at'], 'lanes_available': fetched,
                'players': [{'player_id': r['player_id'], 'team_id': r['team_id'], 'nickname': r['nickname'],
                             'role': r['role']} for r in rs],
                'lanes': {str(r['player_id']): {k: r[k] for k in ('lane', 'lane_role', 'is_roaming', 'gold_10', 'xp_10',
                                                                     'lh_10', 'kills_10', 'deaths_10')} for r in rs}}
        names = {p['player_id']: p['nickname'] or str(p['player_id']) for p in game['players']}
        for p in game['players']:
            if p['player_id'] not in wanted:
                continue
            own = [q for q in game['players'] if q['team_id'] == p['team_id']]
            enemies = [q for q in game['players'] if q['team_id'] != p['team_id']]
            o = _lane_outcomes(game, p, own, enemies)
            out.setdefault(p['player_id'], []).append({
                'ended_at': ts(first['ended_at']), 'available': o['lane_available'],
                'date': iso_date(first['ended_at']), 'series_id': first['series_id'], 'map': first['number'],
                'lane': o.get('actual_lane'), 'expected_lane': LANES.get(p['role']),
                'allies': [names.get(i) for i in o.get('lane_allies', [])],
                'opponents': list(o.get('lane_opponent_names', [])),
                'gold_diff10': o.get('lane_gold_diff'), 'xp_diff10': o.get('lane_xp_diff'),
                'lh_10': o.get('lh_10'), 'kills_10': o.get('kills_10'), 'deaths_10': o.get('deaths_10')})
    for v in out.values():
        v.sort(key=lambda x: x['ended_at'], reverse=True)
    return out, skipped


# ------------------------------------------------------------------------------------------------------------ per offer

def reference(record):
    """The offer's start: nothing that ended (or was first stored / fetched) at or after it is used for this offer."""
    try:
        return ts(record['event']['start_utc'])
    except (KeyError, TypeError):
        return None


def available(row, ref):
    """A history row is usable for an offer starting at ref: the series ended before ref and, when the collector recorded a
    first-store time, the row was first stored before ref (the grader read it before the start otherwise)."""
    if ref is None:
        return True
    ended, seen = ts(row[ENDED]), ts(col(row, SEEN))
    return ended is not None and ended < ref and (seen is None or seen < ref)


def map_fantasy_cents(row):
    """One map row's Underdog fantasy points in integer hundredths (dota_history.UD_FANTASY, the owner-confirmed formula);
    None when kills, deaths, assists or last hits is NULL / not read."""
    from dota_history import ud_fantasy_cents
    return ud_fantasy_cents(row[KILLS], row[DEATHS], row[ASSISTS], col(row, LAST_HITS))


def fantasy_total(by_map, maps):
    """Series total of Underdog fantasy points over exactly `maps` ({map: row}); None unless every scoped map is there with all
    four inputs recorded (a series is not counted, never zero-filled). Summed in hundredths, divided once."""
    from dota_history import fantasy_value
    if not maps or set(by_map) != set(maps):
        return None
    cents = [map_fantasy_cents(by_map[m]) for m in maps]
    return None if None in cents else fantasy_value(sum(cents))


def stat_columns(stat):
    s = (stat or '').casefold()
    if 'kills' in s and 'assists' in s:
        return (KILLS, ASSISTS)
    return (KILLS,) if 'kills' in s else (ASSISTS,) if 'assists' in s else (DEATHS,) if 'deaths' in s else ()


def player_rows(entry, ref):
    """Only the requested player's records known before this offer started."""
    pid = entry.get('id')
    return (r for r in entry.get('rows', ()) if available(r, ref)
            and (pid is None or col(r, PLAYER_ID) in (None, pid)))


def scope_series(rows, maps, columns):
    """One result for each required map, for one player and side. A duplicate
    cannot win by arriving last. Old 13-column history has no map or player IDs."""
    if not maps or not columns:
        return {}
    groups, blocked = {}, set()
    for row in rows:
        if row[NUMBER] not in maps:
            continue
        sid, pid = row[SERIES], col(row, PLAYER_ID)
        group = groups.setdefault(sid, {})
        if (row[NUMBER] in group
                or any(r[TEAM] != row[TEAM]
                       or (pid is not None and col(r, PLAYER_ID) not in (None, pid))
                       or (col(row, MAP_ID) is not None and col(row, MAP_ID) == col(r, MAP_ID)) for r in group.values())):
            blocked.add(sid)
        group[row[NUMBER]] = row
    return {sid: g for sid, g in groups.items() if sid not in blocked and len(g) == len(maps)
            and all(col(r, c) is not None for r in g.values() for c in columns)}


def opponent(row):
    return row[TEAM2_NAME] if row[TEAM] == row[TEAM1] else row[TEAM1_NAME]


def shares(rows):
    """Kill share, assist share (assists / teammates' kills) and kill participation as ratios of totals over the newest
    SHARE_MAPS full-scoreboard maps (all map numbers), the engine's definitions (dota_projection.ratio_totals)."""
    from dota_projection import ratio_totals
    use = [{'kills': r[KILLS], 'assists': r[ASSISTS], 'deaths': r[DEATHS], 'team_kills': col(r, TEAM_KILLS),
            'opponent_kills': col(r, OPP_KILLS)} for r in rows if col(r, FULL_BOARD)][:SHARE_MAPS]
    out = {'maps': len(use), 'window': f'newest {SHARE_MAPS} maps with a full scoreboard, all map numbers',
           'basis': 'ratio of totals'}
    for key in ('kill_share', 'assist_share', 'kill_participation'):
        value, den = ratio_totals(use, key)
        out[key] = value
        out[key + '_denominator'] = den
    return out


def early_summary(rows, ref, team_id):
    """The team's average gold lead and kills at 10:00 over its newest EARLY_MAPS maps with a value, before ref.
    NULL values are left out (a real 0 counts); each figure has its own sample count. Display only: not an engine input."""
    if team_id is None:
        return {'status': 'no_team'}
    use = [r for r in rows if ref is None or (ts(r['ended_at']) and ts(r['ended_at']) < ref)][:EARLY_MAPS]
    def avg(key):
        vals = [r[key] for r in use if r[key] is not None]
        return (sum(vals) / len(vals) if vals else None), len(vals)
    gold, n_gold = avg('gold_lead')
    kills, n_kills = avg('kills')
    opp, n_opp = avg('opponent_kills')
    return {'status': 'ok' if use else 'no_data', 'team_id': team_id, 'maps': len(use),
            'gold_lead_10': gold, 'gold_lead_10_n': n_gold, 'kills_10': kills, 'kills_10_n': n_kills,
            'opponent_kills_10': opp, 'opponent_kills_10_n': n_opp,
            'newest': iso_date(use[0]['ended_at']) if use else None, 'oldest': iso_date(use[-1]['ended_at']) if use else None,
            'display_only': True}


def lanes_summary(results, ref):
    use = [r for r in results if ref is None or (r['ended_at'] and r['ended_at'] < ref and r['available'] < ref)]
    diffs = [r['gold_diff10'] for r in use if r['gold_diff10'] is not None]
    return {'status': 'ok' if use else 'no_data', 'n': len(use), 'gold_diff10_n': len(diffs),
            'window': f'newest {LANE_MAPS} maps with lane data in the history window',
            'avg_gold_diff10': sum(diffs) / len(diffs) if diffs else None,
            'games': [{k: v for k, v in r.items() if k not in ('ended_at', 'available')} for r in use[:LANE_GAMES]]}


_OLDEST = datetime.min.replace(tzinfo=timezone.utc)


def newest_first(rows):
    """The card's per-game order: newest series first and, inside a series (one end time for every map), the later map first.
    Display order only: the read's own order (ended_at DESC, map ASC) still decides the row cap, shares and tallies."""
    return sorted(rows, key=lambda r: (ts(r[ENDED]) or _OLDEST, r[NUMBER] if isinstance(r[NUMBER], int) else -1), reverse=True)


def card(record, entry, scope_maps):
    """The card's player data for one offer from that player's shared rows (built at most once per row per cache window).
    An Underdog fantasy-point line (dota_history.is_ud_fantasy) is scored with dota_history.UD_FANTASY: each per-game row also
    carries last_hits and fp, and the tallies / averages are series totals of fantasy points over the scoped maps."""
    from workspace_expansion import _tally
    from dota_history import is_ud_fantasy, fantasy_value
    ref = reference(record)
    rows = list(player_rows(entry, ref))
    fantasy = bool(scope_maps) and is_ud_fantasy(record)
    columns = () if fantasy else stat_columns(record['market']['stat'])
    groups = scope_series(rows, scope_maps, FANTASY_COLUMNS if fantasy else columns)
    if fantasy:
        eligible = {sid: (g, v) for sid, g in groups.items() for v in (fantasy_total(g, scope_maps),) if v is not None}
    else:
        eligible = {sid: (g, sum(g[m][c] for m in scope_maps for c in columns))
                    for sid, g in groups.items()}
    games = []
    for r in newest_first(rows):
        g = {'date': iso_date(r[ENDED]), 'series_id': r[SERIES], 'map': r[NUMBER], 'opponent': opponent(r),
             'hero': r[HERO], 'role': ROLE_NAMES.get(col(r, ROLE)), 'kills': r[KILLS], 'deaths': r[DEATHS],
             'assists': r[ASSISTS], 'gpm': r[GPM], 'xpm': r[XPM],
             'counts_for_scope': bool(scope_maps) and r[NUMBER] in scope_maps and r[SERIES] in eligible}
        if fantasy:
            g.update(last_hits=col(r, LAST_HITS), fp=fantasy_value(map_fantasy_cents(r)))
        games.append(g)
    totals = sorted(({'value': v, 'ended_at': ts(g[scope_maps[0]][ENDED])} for g, v in eligible.values()),
                    key=lambda x: x['ended_at'], reverse=True)
    line = record['offer']['line']
    supported = bool(scope_maps) and bool(columns or fantasy)
    tallies = {f'l{n}': _tally(totals, line, n) for n in (5, 10, 20)} if supported else None
    averages = ({f'l{n}': (sum(t['value'] for t in totals[:n]) / len(totals[:n]) if totals[:n] else None) for n in (5, 10, 20)}
                if tallies is not None else None)
    if fantasy and averages:
        averages = {k: None if v is None else round(v, 2) for k, v in averages.items()}
    unit = (None if not supported else
            f'series total of maps {"+".join(map(str, scope_maps))}' if len(scope_maps) > 1 else f'map {scope_maps[0]} value')
    early = entry.get('early')
    lanes = entry.get('lanes')
    return {'source': 'DLTV', 'window': {'span': entry.get('window'), 'maps': len(rows),
                                         'series': len({r[SERIES] for r in rows}),
                                         'newest': games[0]['date'] if games else None,
                                         'oldest': games[-1]['date'] if games else None,
                                         'row_cap_reached': len(entry.get('rows', ())) >= (entry.get('cap') or 10**9)},
            'scope': {'maps': scope_maps, 'unit': unit, 'counted': len(totals), 'stat_supported': bool(columns) or fantasy,
                      **({'stat': 'fantasy_points'} if fantasy else {})},
            'games': games, 'tallies': tallies, 'averages': averages, 'shares': shares(rows),
            'early': early_summary(early, ref, entry.get('team_id')) if early is not None else {'status': entry.get('early_status', 'absent')},
            'lanes': lanes_summary(lanes, ref) if lanes is not None else {'status': entry.get('lane_status', 'absent')}}
