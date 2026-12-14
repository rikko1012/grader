"""CS2 Maps 1-2 kills. Run on the board JSON before kickoff, outside web serving."""
import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from gradecore import forward_receipts, release, projection_study
from gradecore.forward_receipts import instant, number, seal, digest, evaluate

VERSION = 'cs2-peer-volume-1'
RULE = {'version':VERSION, 'source':digest(Path(__file__).read_text(encoding='utf8')),
        'evaluation': [digest(Path(module.__file__).read_text(encoding='utf8'))
                       for module in (forward_receipts, release, projection_study)],
        'scope':'CS2 BO3 standard Maps 1-2 kills, same book, first observation',
        'primary':'MAE including baseline fallback, whole-match intervals',
        'review':'500 played offers, seven days and 60 events per cohort, no automatic release'}


def predict(records, at):
    now = instant(at)
    eligible = []
    groups = defaultdict(list)
    excluded = defaultdict(int)
    for x in records:
        if x.get('sport') != 'cs2':
            continue
        m,o,e,p,s = (x.get(k) or {} for k in ('market','offer','event','player','scout'))
        if (m.get('stat'),m.get('period'),m.get('line_type'),e.get('best_of')) != ('kills','maps12','standard',3):
            excluded['outside_scope'] += 1
            continue
        if (e.get('status')!='scheduled' or e.get('id_kind')!='canonical'
                or not all((o.get(k) or {}).get('offered') is True for k in ('over','under'))
                or not all([e.get('id'),p.get('id'),p.get('team'),o.get('platform'),
                            o.get('offer_id'),o.get('revision'),s.get('model_version')])
                or not all(number(v) and v>0 for v in (o.get('line'),s.get('projection')))):
            excluded['identity_side_or_projection'] += 1
            continue
        try:
            seen, made, start, lock = [instant(t) for t in
                (o.get('seen_at'),s.get('forecast_at'),e.get('start_utc'),e.get('lock_utc'))]
        except (TypeError,ValueError):
            excluded['unknown_time'] += 1
            continue
        if not (0 <= (now-seen).total_seconds() <= 1800 and
                0 <= (now-made).total_seconds() <= 3600 and now < min(start,lock)):
            excluded['timing'] += 1
            continue
        key = (e['id'],p['team'],o['platform'],s['model_version'],start)
        row = dict(sport='cs2',event=e['id'],player=str(p['id']),stat='kills',period='maps12',
                   platform=o['platform'],offer=str(o['offer_id']),revision=o['revision'],
                   line=o['line'],version=s['model_version'],candidate_version=VERSION,
                   issued=at,baseline_at=made.isoformat(),known=max(seen,made).isoformat(),
                   start=start.isoformat(),baseline=s['projection'],team=p['team'])
        eligible.append((key,row))
        groups[key].append(row)
    for key,r in eligible:
        members = groups[key]
        peers = [q for q in members if q['player']!=r['player']]
        r['candidate'] = None
        if len({q['player'] for q in members})!=len(members) or len(members)>5:
            r['missing']='ambiguous lineup'
        elif len(peers)<3:
            r['missing']='under three teammates'
        else:
            # The target player's line never contributes to their own multiplier.
            gap = median((q['line']-q['baseline'])/q['baseline'] for q in peers)
            adjustment = min(.08,max(-.08,gap*.5))
            r.update(candidate=round(r['baseline']*(1+adjustment),5),
                     peers=sorted(q['offer'] for q in peers),adjustment=adjustment,
                     known=max(instant(q['known']) for q in members).isoformat())
    return [r for k,r in eligible],dict(excluded)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['register','capture','score'])
    p.add_argument('path',type=Path)
    p.add_argument('--input',type=Path)
    p.add_argument('--registration',type=Path)
    p.add_argument('--receipt')
    p.add_argument('--manifest',action='store_true',help='score JSON list of path and receipt pairs')
    a=p.parse_args()
    if a.action=='register':
        reg=dict(plan=RULE, registered=datetime.now(timezone.utc).isoformat())
        with a.path.open('x',encoding='utf8') as f:
            json.dump(reg,f)
        print(digest(reg))
    elif a.action=='capture':
        reg=json.loads(a.registration.read_text(encoding='utf8'))
        if reg['plan']!=RULE or digest(reg)!=a.receipt:
            raise ValueError('registration mismatch')
        data=json.loads(a.input.read_text(encoding='utf8'))
        rows,excluded=predict(data['records'],datetime.now(timezone.utc).isoformat())
        for row in rows:
            row['protocol']=a.receipt
        print(json.dumps(dict(receipt=seal(rows,a.path,registration=reg['registered']),
                             evaluated=len(rows),predicted=sum(r['candidate'] is not None for r in rows),
                             excluded=excluded)))
    else:
        results=json.loads(a.input.read_text(encoding='utf8'))
        paths,receipts=a.path,a.receipt
        if a.manifest:
            batches=json.loads(a.path.read_text(encoding='utf8'))
            paths=[a.path.parent/b['path'] for b in batches]
            receipts=[b['receipt'] for b in batches]
        print(json.dumps(evaluate(paths,receipts,results),indent=2))


if __name__=='__main__':
    main()
