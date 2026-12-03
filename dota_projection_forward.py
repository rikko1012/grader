"""Scheduled/offline candidate writer; never called in a member request.

python -m dota_projection_forward --bundle candidate.json --journal dota_candidates.db
Uses existing saved PP feed and DLTV DB. No provider requests and no source writes.
"""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
from collections import Counter
from dota_projection import History,timestamp
from dota_projection_candidate import project,save
from dota_projection_data import load_maps,load_fixtures
import dota_history
import workspace_dota


def run(bundle, journal):
    now=datetime.now(timezone.utc)
    import dota_pp_direct
    body,observed=dota_pp_direct.research_board()
    records=workspace_dota.normalize(body,now.timestamp())
    names=dota_history.read(records)
    maps=load_maps();fixtures=load_fixtures();history=History(maps)
    reasons=Counter();written=0
    for r in records:
        dota_history.attach(r,names)
        r['offer']['seen_at']=observed
        pid=r['player'].get('source_id')
        matching=[f for f in fixtures if abs((timestamp(f['started_at'])-timestamp(r['event']['start_utc'])).total_seconds())<=900
                  and pid and any(str(p['player_id'])==pid for p in f['players'])]
        if len(matching)!=1:
            reasons['missing_or_ambiguous_fixture']+=1
            continue
        try:
            forecast=project(r,matching[0],history,bundle,now.isoformat())
            save(journal,forecast);written+=1
        except ValueError as exc:
            reasons[str(exc)]+=1
    return {'offers':len(records),'candidate_forecasts':written,'excluded':dict(reasons),
            'release_allowed':False,'made_at':now.isoformat()}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--bundle',required=True);parser.add_argument('--journal',required=True)
    args=parser.parse_args()
    print(json.dumps(run(json.loads(Path(args.bundle).read_text()),args.journal),indent=2))
