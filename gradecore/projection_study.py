"""Paired projection evaluation for any sport; research only, no promotion.

The input is one frozen prediction pair per exact offered line. Repeated captures
are errors, not extra evidence. Different stat/period populations are never pooled.
This evaluates point forecasts, not betting profit or calibrated probabilities.
"""
from collections import defaultdict
from datetime import datetime, timezone
import math
import re
import numpy as np
from .projection_review import review


def instant(value):
    dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError('timezone required')
    return dt.astimezone(timezone.utc)


def validate(rows, *, registered_at, test_start):
    registration, beginning = instant(registered_at), instant(test_start)
    if beginning < registration:
        raise ValueError('forward test cannot start before registration')
    seen, versions, clean = set(), {}, []
    for r in rows:
        # Exact quote identity prevents alternate lines, map positions, platforms,
        # or two different players being treated as repeated observations.
        names = ('sport','event_id','player_id','market','period','platform','offer_id')
        if any(not isinstance(r.get(k),str) or not r[k].strip() for k in names):
            raise ValueError('complete immutable offer identity required')
        key = tuple(r[k] for k in names)
        if key in seen:
            raise ValueError('duplicate offered-line prediction')
        seen.add(key)
        made, start, settled = map(instant, (r['forecast_at'],r['start_at'],r['settled_at']))
        if not registration <= made < start <= settled or start < beginning:
            raise ValueError('prediction is not in the registered forward window')
        if instant(r['quote_known_at']) > made:
            raise ValueError('offered line was captured after prediction')
        if r.get('status') not in ('played','void'):
            raise ValueError('resolved participation status required')
        pair = []
        for model in ('baseline','candidate'):
            p = r[model]
            if not isinstance(p.get('version'),str) or not p['version'].strip():
                raise ValueError('frozen model version required')
            if not re.fullmatch(r'[0-9a-f]{64}',str(p.get('artifact_sha256',''))):
                raise ValueError('model artifact hash required')
            if instant(p['fitted_through']) > registration:
                raise ValueError('model fitted after registration')
            if instant(p['inputs_known_through']) > made:
                raise ValueError('future input leakage')
            if isinstance(p['projection'],bool) or not isinstance(p['projection'],(int,float)) or not math.isfinite(p['projection']):
                raise ValueError('finite projection required')
            pair.append((p['version'],p['artifact_sha256']))
        group = (r['sport'],r['market'],r['period'])
        if group in versions and versions[group] != pair:
            raise ValueError('model versions mixed within evaluation cohort')
        versions[group] = pair
        # Even voids must carry a real finite line; they are excluded from errors.
        review(0,0,r['line'])
        if r['line'] is None:
            raise ValueError('actual offered line required')
        if r['status']=='played':
            review(r['baseline']['projection'],r['actual'],r['line'])
            review(r['candidate']['projection'],r['actual'],r['line'])
        clean.append(r)
    return clean


def interval(values, events, *, reps, seed):
    """Resample whole events in bounded chunks, never allocate reps × all events."""
    x=np.asarray(values,dtype=float)
    if not len(x):return {'mean':None,'ci95':None}
    _,inv=np.unique(np.asarray(events,dtype=str),return_inverse=True)
    count=int(inv.max())+1
    if count<2:return {'mean':float(x.mean()),'ci95':None}
    sums=np.bincount(inv,weights=x,minlength=count)
    sizes=np.bincount(inv,minlength=count)
    rng=np.random.default_rng(seed); samples=[]
    batch=max(1,min(64,1_000_000//count))
    for i in range(0,reps,batch):
        idx=rng.integers(0,count,size=(min(batch,reps-i),count))
        samples.extend((sums[idx].sum(axis=1)/sizes[idx].sum(axis=1)).tolist())
    return {'mean':float(x.mean()),'ci95':np.quantile(samples,[.025,.975]).tolist()}


def compare(rows, *, registered_at, test_start, reps=2000, seed=7):
    if isinstance(reps,bool) or not isinstance(reps,int) or not 100<=reps<=10000:
        raise ValueError('bootstrap repetitions must be 100..10000')
    groups=defaultdict(list)
    for r in validate(rows,registered_at=registered_at,test_start=test_start):
        groups[(r['sport'],r['market'],r['period'])].append(r)
    out=[]
    for key,records in sorted(groups.items()):
        played=[r for r in records if r['status']=='played']
        # A player result appearing at several books/lines is ONE projection
        # observation when both model estimates are identical. Different saved
        # predictions remain separately inspectable, with event clustering.
        unique={};actuals={}
        for r in played:
            result_key=(r['event_id'],r['player_id'])
            if result_key in actuals and actuals[result_key]!=r['actual']:
                raise ValueError('conflicting actual results')
            actuals[result_key]=r['actual']
            projection_key=(r['event_id'],r['player_id'],r['baseline']['projection'],r['candidate']['projection'])
            previous=unique.get(projection_key)
            if previous and previous['actual']!=r['actual']:
                raise ValueError('conflicting actual results')
            unique[projection_key]=r
        pairs=[(r,review(r['baseline']['projection'],r['actual'],r['line']),
                   review(r['candidate']['projection'],r['actual'],r['line'])) for r in unique.values()]
        events=[r['event_id'] for r,_,_ in pairs]
        delta=[c['absolute_error']-b['absolute_error'] for _,b,c in pairs]
        metrics={'sport':key[0],'market':key[1],'period':key[2],
                 'offers':len(records),'voids':len(records)-len(played),
                 'projection_pairs':len(pairs),'events':len(set(events)),
                 'mae_delta':interval(delta,events,reps=reps,seed=seed)}
        for label,pos in (('baseline',1),('candidate',2)):
            values=[pair[pos] for pair in pairs]
            metrics[label]={'mae':float(np.mean([v['absolute_error'] for v in values])) if values else None,
                            'bias':float(np.mean([v['error'] for v in values])) if values else None}
        # A side implied by a point forecast is a diagnostic, never a claim that
        # it was the displayed or offered recommendation. Pushes stay separate.
        side={}
        for model in ('baseline','candidate'):
            details=[review(r[model]['projection'],r['actual'],r['line']) for r in played]
            side[model]={s:{'n':sum(d['projected_side']==s and d['crossed_correctly'] is not None for d in details),
                           'correct':sum(d['projected_side']==s and d['crossed_correctly'] is True for d in details)}
                         for s in ('over','under')}
            side[model]['equal_results']=sum(d['observed_side']=='equal' for d in details)
        metrics['point_side_diagnostics']=side;out.append(metrics)
    return {'cohorts':out,'release_allowed':False,
            'basis':'registered forward paired projection errors; not payout or probability validation'}
