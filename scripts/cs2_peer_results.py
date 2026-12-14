"""Read only. Resolve sealed CS2 kill forecasts from the grader's picks ledger."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from contextlib import closing
from gradecore.forward_receipts import IDENTITY, digest, instant, evaluate


def settled(batch, source):
    predictions = {}
    for r in batch['forecasts']:
        if (r['sport'],r['stat'],r['period'])!=('cs2','kills','maps12'):
            raise ValueError('unsupported forecast')
        k=(r['platform'],r['offer'],r['player'],r['line'],r['event'])
        if k in predictions:
            raise ValueError('ambiguous offer')
        predictions[k]=r
    results={}
    conflicts=set()
    reasons=Counter()
    for p in source:
        if (p['scope']!='12' or p['prop']!='kills' or p['line_type']!='standard'
                or p['test'] not in (0,2) or p['status'] not in ('settled','push','void')):
            continue
        try:
            detail=json.loads(p['result'] or '{}')
        except (ValueError,TypeError):
            reasons['invalid result record']+=1
            continue
        if not isinstance(detail,dict) or detail.get('source')!='hltv':
            continue
        offer = str(p['market_id'])
        if p['book']=='prizepicks':
            offer = 'pp:' + offer.removeprefix('pp:')
        k=(p['book'],offer,str(p['player_id']),p['line'],'hltv:'+str(detail.get('hltv_match')))
        r=predictions.get(k)
        if not r:
            continue
        if detail.get('identity') not in ('canonical match','hltv id') or detail.get('rule_pending'):
            reasons['unverified identity or pending rule']+=1
            continue
        try:
            clocks_ok = instant(p['match_start'])==instant(r['start']) and instant(p['settled_at'])>=instant(r['start'])
        except (TypeError,ValueError):
            clocks_ok=False
        if not clocks_ok:
            reasons['clock conflict']+=1
            continue
        actual = p['actual']
        void = p['status']=='void'
        if not void:
            maps = detail.get('per_map') or []
            if (detail.get('maps_used')!=[1,2] or len(maps)<2
                    or not all(isinstance(m,list) and m and type(m[0]) is int and m[0]>=0 for m in maps[:2])
                    or sum(m[0] for m in maps[:2])!=actual
                    or (p['status']=='push')!=(actual==r['line'])):
                reasons['unverified maps or result']+=1
                continue
        outcome=dict({f:r[f] for f in IDENTITY},line=r['line'],available=p['settled_at'],
                     status='void' if void else 'played',actual=None if void else actual)
        prev=results.get(k)
        if prev and (prev['status'],prev['actual'])!=(outcome['status'],outcome['actual']):
            conflicts.add(k)
        if not prev or instant(prev['available'])<instant(outcome['available']):
            results[k]=outcome
    reasons['conflicts']=len(conflicts)
    return [v for k,v in results.items() if k not in conflicts],dict(reasons)


def from_database(path, batch):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
        db.row_factory=sqlite3.Row
        since=min(instant(r['start']) for r in batch['forecasts'])
        if since>datetime.now(timezone.utc):
            return [],{'all_before_start':len(batch['forecasts'])}
        rows=db.execute("""SELECT book,market_id,player_id,prop,scope,line,line_type,test,status,
                            result,actual,match_start,settled_at FROM picks
                            WHERE settled_at>=? AND prop='kills' AND scope='12'
                            AND status IN ('settled','push','void') AND test IN (0,2)""",
                        (since.date().isoformat(),))
        return settled(batch,rows)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('capture',type=Path)
    p.add_argument('receipt')
    p.add_argument('database',type=Path)
    a=p.parse_args()
    batch=json.loads(a.capture.read_text(encoding='utf8'))
    if digest(batch)!=a.receipt:
        raise ValueError('changed capture')
    results,reasons=from_database(a.database,batch)
    print(json.dumps(dict(results=results,exclusions=reasons,
                          cohorts=evaluate(a.capture,a.receipt,results)),indent=2))


if __name__=='__main__':
    main()
