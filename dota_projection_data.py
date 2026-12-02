"""Read-only bounded DLTV export. No HLTV tables and no source mutations."""
from datetime import datetime, timezone
import os


def load_maps(limit=50000):
    import hltv
    import psycopg2
    from psycopg2.extras import RealDictCursor
    if not 10 <= limit <= 100000:
        raise ValueError('invalid row bound')
    con=psycopg2.connect(os.environ.get('DOTA_READ_DSN') or hltv.dsn(),connect_timeout=5)
    con.set_session(readonly=True)
    try:
        with con.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('SET statement_timeout=15000')
            cur.execute('''SELECT g.map_id,g.series_id,g.number,g.started_at,
                g.duration_seconds,g.winner_team_id,s.started_at AS series_start,
                s.ended_at,s.scraped_at AS observed_at,p.player_id,p.nickname,p.team_id,
                p.role,p.hero_id,p.kills,p.assists,p.deaths,p.gpm,p.xpm,p.damage
                FROM dota.games g JOIN dota.series s USING(series_id)
                JOIN dota.game_players p USING(map_id)
                WHERE s.status='finished' AND s.ended_at < now()
                AND s.ended_at >= now()-interval '6 months'
                ORDER BY s.ended_at,g.map_id,p.slot LIMIT %s''',(limit+1,))
            rows=cur.fetchall()
        if len(rows)>limit:
            raise ValueError('export exceeds row budget; use paginated offline export')
        games={}
        for row in rows:
            if not row['series_start'] or not row['ended_at'] or not row['observed_at']:
                continue
            # Use the SERIES start for pre-series scope, including Map 2 features.
            g=games.setdefault(row['map_id'],{k:row[k] for k in
                ('map_id','series_id','number','duration_seconds','winner_team_id','ended_at','observed_at')})
            g['started_at']=row['series_start']
            g.setdefault('players',[]).append({k:row[k] for k in
                ('player_id','nickname','team_id','role','hero_id','kills','assists','deaths','gpm','xpm','damage')})
        return [{k:(v.isoformat() if isinstance(v,datetime) else v) for k,v in g.items()} for g in games.values()]
    finally:
        con.close()


def coverage(maps):
    people=[p for g in maps for p in g['players']]
    return {'maps':len(maps),'series':len({g['series_id'] for g in maps}),
            'players':len({p['player_id'] for p in people}),
            'complete_scoreboards':sum(len(g['players'])==10 for g in maps),
            'fields':{k:{'present':sum(p.get(k) is not None for p in people),'total':len(people)}
                      for k in ('role','hero_id','kills','assists','deaths','gpm','xpm','damage')},
            'captured_at':datetime.now(timezone.utc).isoformat(),
            'limitations':['Patch and observed lanes are not stored in the current DLTV schema.',
                           'Re-scraped source rows do not preserve original pre-match availability.',
                           'Current odds table is not an immutable pre-match odds history.']}


def load_fixtures():
    import hltv
    import psycopg2
    from psycopg2.extras import RealDictCursor
    con=psycopg2.connect(os.environ.get('DOTA_READ_DSN') or hltv.dsn(),connect_timeout=5)
    con.set_session(readonly=True)
    try:
        with con.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('SET statement_timeout=5000')
            cur.execute('''SELECT s.series_id,COALESCE(l.scheduled_at,s.started_at) AS started_at,s.scraped_at AS observed_at,
                p.player_id,p.nickname,p.team_id,p.role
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
                'started_at':r['started_at'].isoformat(),'observed_at':r['observed_at'].isoformat(),'players':[]})
            f['players'].append({k:r[k] for k in ('player_id','nickname','team_id','role')})
        return list(fixtures.values())
    finally:
        con.close()
