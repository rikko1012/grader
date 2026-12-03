"""Bounded, read-only DLTV history for Dota cards. Never reads HLTV tables."""
import os
import re
import json
import unicodedata
from datetime import datetime, timezone


FRESH_SECONDS = 1800      # a snapshot this young is a current read ("ok")


def board(max_age=FRESH_SECONDS):
    """Read the collector's complete snapshot; never retry a blocked provider from Render."""
    import hltv
    import psycopg2
    con = psycopg2.connect(os.environ.get('DOTA_READ_DSN') or hltv.dsn(), connect_timeout=5)
    con.set_session(readonly=True)
    try:
        with con.cursor() as c:
            c.execute('SET statement_timeout=5000')
            c.execute("SELECT value FROM dota.scraper_state WHERE key='prizepicks_board_v1'")
            row = c.fetchone()
        return unpack_board(row[0] if row else None, datetime.now(timezone.utc), max_age)
    finally:
        con.close()


def unpack_board(raw, now, max_age=FRESH_SECONDS):
    if not raw:
        raise ValueError('Dota PrizePicks snapshot unavailable')
    saved = json.loads(raw)
    observed = datetime.fromisoformat(saved['observed_at'].replace('Z','+00:00'))
    age = (now-observed).total_seconds()
    if not 0 <= age <= max_age:
        raise ValueError('Dota PrizePicks snapshot expired')
    return saved['body'], saved['observed_at']


def feed_state(observed, now):
    """"ok" while the snapshot is a current read, then "stale" - the same words as the CS2 PrizePicks feed."""
    age = (now - datetime.fromisoformat(observed.replace('Z', '+00:00'))).total_seconds()
    return 'ok' if age <= FRESH_SECONDS else 'stale'


def scope_numbers(label):
    m = re.search(r'maps?\s*(\d)(?:\s*[-–]\s*(\d))?', label, re.I)
    if not m:
        return None
    lo, hi = int(m[1]), int(m[2] or m[1])
    return list(range(lo, hi + 1)) if 1 <= lo <= hi <= 5 else None


def norm_name(name):
    """One normalisation for both sides of nickname matching (NFKC + casefold + trim).

    SQL lower() and Python casefold() disagree (e.g. 'ß' -> 'ss', Greek final sigma),
    so matching is never split between the database and Python."""
    return unicodedata.normalize('NFKC', name or '').casefold().strip()


def match_players(names, candidates):
    """names: normalised record names; candidates: (player_id, nickname, role) rows."""
    identities = {}
    for pid, nickname, role in candidates:
        key = norm_name(nickname)
        if key in names:
            identities.setdefault(key, []).append((pid, role))
    return identities


# Card history window: the Dota collector keeps a year of every active player's series (one-year
# player backfill, 2026-12-03), so cards show up to a year; the L5/L10/L20 tallies use the newest
# games of it. HISTORY_ROWS bounds one player's rows (about 100 series x 3 maps a year).
HISTORY_WINDOW = '12 months'
HISTORY_ROWS = 600


def read(records):
    import hltv
    import psycopg2
    dsn = os.environ.get('DOTA_READ_DSN') or hltv.dsn()
    if not dsn or not records:
        return {}
    con = psycopg2.connect(dsn, connect_timeout=5)
    con.set_session(readonly=True)
    out = {}
    try:
        with con.cursor() as c:
            c.execute('SET statement_timeout=5000')
            names = {norm_name(r['player']['name']) for r in records}
            # Bounded candidate set; the name comparison itself happens in Python.
            c.execute('SELECT player_id,nickname,role FROM dota.players WHERE nickname IS NOT NULL LIMIT 50000')
            identities = match_players(names, c.fetchall())
            for name, matches in identities.items():
                if len(matches) != 1:
                    continue
                pid, role = matches[0]
                c.execute('''SELECT g.series_id,g.number,s.ended_at,p.kills,p.deaths,p.assists,
                    p.hero,p.gpm,p.xpm,p.team_id,s.team1_id,s.team1_name,s.team2_name
                    FROM dota.game_players p JOIN dota.games g USING(map_id)
                    JOIN dota.series s ON s.series_id=g.series_id
                    WHERE p.player_id=%s AND s.status='finished'
                      AND s.ended_at < now() AND s.ended_at >= now()-%s::interval
                    ORDER BY s.ended_at DESC,g.number LIMIT %s''',(pid,HISTORY_WINDOW,HISTORY_ROWS))
                out[name] = {'id':pid,'role':role,'rows':c.fetchall()}
    finally:
        con.close()
    return out


def attach(record, saved):
    entry = saved.get(norm_name(record['player']['name']))
    maps = scope_numbers(record['market']['period'])
    stat = record['market']['stat'].casefold()
    columns = (3,5) if 'kills' in stat and 'assists' in stat else ((3,) if 'kills' in stat else (5,) if 'assists' in stat else (4,) if 'deaths' in stat else ())
    if not entry or not maps or not columns:
        return []
    groups = {}
    for row in entry['rows']:
        if row[1] in maps:
            groups.setdefault(row[0],{})[row[1]]=row
    games=[]
    for sid, rows in groups.items():
        if set(rows) != set(maps) or any(rows[m][col] is None for m in maps for col in columns):
            continue
        first=rows[maps[0]]
        games.append({'id':str(sid),'date':first[2].isoformat(),'value':sum(rows[m][col] for m in maps for col in columns),
                      'opponent':first[12] if first[9]==first[10] else first[11], 'source':'DLTV',
                      'heroes':[rows[m][6] for m in maps]})
    games=sorted(games,key=lambda x:x['date'],reverse=True)[:20]
    record['player']['role']={1:'Carry',2:'Mid',3:'Offlane',4:'Soft support',5:'Hard support'}.get(entry['role'],'')
    record['player']['source_id']=str(entry['id'])
    from workspace_expansion import _tally
    record['history'].update({f'l{n}':_tally(games,record['offer']['line'],n) for n in (5,10,20)})
    record['history']['avg']=sum(g['value'] for g in games[:10])/len(games[:10]) if games else None
    return games
