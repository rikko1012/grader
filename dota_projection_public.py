"""Small read-only card bridge. No training, numpy, DB source scans or auto-promotion."""
import json
import os
from pathlib import Path
import sqlite3
from datetime import datetime,timezone


def context(record):
    configured=os.environ.get('DOTA_CANDIDATE_JOURNAL')
    if not configured: return []
    path=Path(configured)
    if not path.is_file(): return []
    try:
        with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.1) as con:
            # Journal index gives bounded latest records; candidates never replace
            # member probabilities, grades, stakes or immutable offer identities.
            rows=con.execute('SELECT body FROM dota_candidates ORDER BY made_at DESC LIMIT 500').fetchall()
        for (body,) in rows:
            saved=json.loads(body); identity=saved['identity'];offer=record['offer']
            if any(identity.get(k)!=v for k,v in {
                'offer_id':offer['offer_id'],'revision':offer['revision'],
                'event_id':record['event']['id'],'player_id':record['player']['id'],
                'stat':record['market']['stat'],'scope':record['market']['period'],'line':offer['line']}.items()): continue
            made=datetime.fromisoformat(saved['made_at'])
            if not 0<=(datetime.now(timezone.utc)-made).total_seconds()<1800: continue
            lane=saved['facts']['lane_matchup']
            return [{'label':'Expected opposing lane','value':', '.join(p.get('nickname') or str(p['player_id']) for p in lane['opponents']),
                     'group':'Lane matchup'},
                    {'label':'Lane pairing','value':f"{lane['lane']} vs {lane['opposing_lane']}",'group':'Lane matchup'}]
    except (sqlite3.Error,ValueError,KeyError,TypeError,OSError):
        return []
    return []
