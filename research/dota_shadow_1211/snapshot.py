"""Frozen, read-only snapshot for the dota-shadow-1211 walk-forward (MAP 3 Kills + Underdog fantasy).

Reads (forced read-only session, dota_capture.ro_connect; DSN from DOTA_READ_DSN, never printed):
  - the engine's own 6-month maps export (dota_projection_data.export_maps, the live worker's read),
  - every map's own DLTV start (dota.games.started_at; the export dates every map at its SERIES start),
  - last hits of the same maps (game_players.last_hits), the finished/live series records (score, status),
  - PrizePicks MAP 3 Kills line snapshots (dota.prop_line_snapshots).
Underdog fantasy lines are not in Postgres: the locally saved boards (ops logs) are read by walkforward.py.
Writes one gzip JSON + its sha256 into the output folder. Nothing is written anywhere else.

usage: python research/dota_shadow_1211/snapshot.py <out_dir>
"""
import gzip
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def iso(v):
    return v.isoformat() if isinstance(v, datetime) else v


def main(out_dir):
    import dota_capture as cap
    from psycopg2.extras import RealDictCursor
    from dota_projection_data import export_maps
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    con = cap.ro_connect()
    try:
        with con.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute('SHOW transaction_read_only')
            ro = list(cur.fetchone().values())[0]
            maps = export_maps(cur, 120000)
        with con.cursor() as cur:
            ids = [g['map_id'] for g in maps]
            cur.execute('SELECT map_id,started_at,duration_seconds FROM dota.games WHERE map_id = ANY(%s)', (ids,))
            game_start = {str(m): [iso(s), d] for m, s, d in cur.fetchall()}
            cur.execute('''SELECT p.map_id,p.player_id,p.last_hits FROM dota.game_players p WHERE p.map_id = ANY(%s)
                           AND p.player_id IS NOT NULL''', (ids,))
            lh = [list(r) for r in cur.fetchall()]
            cur.execute('''SELECT series_id,status,best_of,score1,score2,started_at,ended_at,team1_id,team1_name,team2_id,team2_name
                           FROM dota.series WHERE started_at >= now()-interval '7 months' ''')
            series = [[iso(x) for x in r] for r in cur.fetchall()]
            cur.execute('SELECT team_id,name,tag FROM dota.teams')
            teams = [list(r) for r in cur.fetchall()]
            cur.execute('''SELECT projection_id,observed_at,pp_player_id,player_name,stat_type,period,line,odds_type,start_time,
                           raw::json->'attributes'->>'description',raw::json->'relationships'->'game'->'data'->>'id'
                           FROM dota.prop_line_snapshots WHERE stat_type='MAP 3 Kills' ORDER BY observed_at''')
            pp = [[iso(x) if not hasattr(x, 'as_integer_ratio') or isinstance(x, (int, float)) else float(x) for x in r]
                  for r in cur.fetchall()]
    finally:
        con.close()
    doc = {'read_at': datetime.now(timezone.utc).isoformat(), 'transaction_read_only': ro, 'maps': maps,
           'game_start': game_start, 'last_hits': lh, 'series': series, 'teams': teams, 'pp_map3_lines': pp}
    raw = json.dumps(doc, default=str).encode()
    path = out / 'snapshot.json.gz'
    with gzip.open(path, 'wb') as f:
        f.write(raw)
    sha = hashlib.sha256(raw).hexdigest()
    (out / 'snapshot.sha256').write_text(sha + '  snapshot.json (uncompressed)\n')
    print(json.dumps({'maps': len(maps), 'last_hits': len(lh), 'series': len(series), 'pp_map3_lines': len(pp),
                      'read_only': ro, 'sha256': sha}))


if __name__ == '__main__':
    main(sys.argv[1])
