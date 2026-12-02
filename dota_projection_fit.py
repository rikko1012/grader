"""Bounded Dota candidate fitting and paired-map uncertainty, outside HTTP workers.

Coefficients are fitted, not manually assigned. This first candidate uses count
regression; it is not the later team-constrained joint simulator. Never promotes
itself to member grades. Existing gradecore supplies policy for shadow evaluation.
"""
import math
import numpy as np
from dota_projection import VERSION, STATS, number, timestamp, digest


def fit(examples, alpha=20.0):
    if len(examples) < 50 or alpha <= 0:
        raise ValueError('at least 50 examples and positive regularization required')
    keys = sorted({k for e in examples for k,v in e['facts']['values'].items() if number(v)})
    raw = np.array([[e['facts']['values'].get(k) if number(e['facts']['values'].get(k)) else np.nan for k in keys] for e in examples])
    med = np.array([np.median(col[np.isfinite(col)]) if np.isfinite(col).any() else 0 for col in raw.T])
    filled = np.where(np.isfinite(raw),raw,med)
    scale = np.std(filled,axis=0); scale[scale<1e-8]=1
    x = np.column_stack([np.ones(len(raw)),(filled-med)/scale,~np.isfinite(raw)])
    y = np.array([e['target'] for e in examples],dtype=float)
    if not np.isfinite(y).all() or (y<0).any():
        raise ValueError('invalid targets')
    penalty=np.eye(x.shape[1])*alpha; penalty[0,0]=0
    # Poisson quasi-likelihood estimates the COUNT MEAN directly. Exponentiating
    # a log1p least-squares target estimates neither its mean nor a calibrated PMF.
    coefficients=np.zeros((x.shape[1],len(STATS)))
    coefficients[0]=np.log(np.maximum(y.mean(axis=0),1e-6))
    for target in range(len(STATS)):
        beta=coefficients[:,target]
        for _ in range(60):
            eta=np.clip(x@beta,-15,7)
            mu=np.exp(eta)
            gradient=x.T@(mu-y[:,target])+penalty@beta
            hessian=x.T@(mu[:,None]*x)+penalty
            delta=np.linalg.solve(hessian,gradient)
            # Backtracking prevents unstable exponentials on sparse inputs.
            objective=float(np.sum(mu-y[:,target]*eta)+.5*beta@penalty@beta)
            step=1.
            while step>1e-6:
                proposed=beta-step*delta
                pe=x@proposed
                if np.max(pe)<20 and float(np.sum(np.exp(pe)-y[:,target]*pe)+.5*proposed@penalty@proposed)<=objective+1e-8:
                    break
                step*=.5
            beta=beta-step*delta
            if np.max(np.abs(step*delta))<1e-7: break
        coefficients[:,target]=beta
    artifact={'version':VERSION,'keys':keys,'median':med.tolist(),'scale':scale.tolist(),
              'coefficients':coefficients.tolist(),'alpha':alpha,
              'trained_through':max(timestamp(e['available_at']) for e in examples).isoformat(),
              'training_series':sorted({str(e['series_id']) for e in examples}),
              'training_digest':digest(examples),'release_allowed':False}
    artifact['id']=digest(artifact)
    return artifact


def predict_map(artifact, facts):
    if artifact['version'] != VERSION:
        raise ValueError('model version mismatch')
    vals=facts['values']; keys=artifact['keys']
    missing=np.array([not number(vals.get(k)) for k in keys])
    raw=np.array([vals[k] if not missing[i] else artifact['median'][i] for i,k in enumerate(keys)])
    x=np.r_[1.,(raw-np.array(artifact['median']))/np.array(artifact['scale']),missing]
    log=x@np.array(artifact['coefficients'])
    if not np.isfinite(log).all() or (log>math.log1p(300)).any():
        raise ValueError('out-of-domain projection')
    return np.exp(log).tolist()


def evaluate(examples):
    """One chronological holdout; no tuning on it and no in-sample residual reuse."""
    series={}
    for e in examples:
        series.setdefault(e['series_id'],timestamp(e['started_at']))
    ordered=sorted(series,key=series.get)
    if len(ordered)<20:
        raise ValueError('at least 20 eligible series required')
    boundary=series[ordered[int(len(ordered)*.7)]]
    train=[e for e in examples if series[e['series_id']]<boundary and timestamp(e['available_at'])<boundary]
    test=[e for e in examples if series[e['series_id']]>=boundary]
    artifact=fit(train)
    scored=[]
    for e in test:
        pred=predict_map(artifact,e['facts'])
        baseline=[e['facts']['values']['player_'+s] for s in STATS]
        scored.append({**e,'prediction':pred,'baseline':baseline,
                       'residual':[a-b for a,b in zip(e['target'],pred)]})
    metrics={}
    for i,stat in enumerate(STATS):
        metrics[stat]={'candidate_mae':float(np.mean([abs(e['target'][i]-e['prediction'][i]) for e in scored])),
                       'baseline_mae':float(np.mean([abs(e['target'][i]-e['baseline'][i]) for e in scored])),
                       'bias':float(np.mean([e['prediction'][i]-e['target'][i] for e in scored]))}
    return artifact,scored,{'train_series':len({e['series_id'] for e in train}),
                           'test_series':len({e['series_id'] for e in test}),'boundary':boundary.isoformat(),
                           'metrics':metrics,'release_allowed':False,
                           'reason':'Development comparison only; prospective calibration and real-line evaluation required.'}


def distribution(artifact, facts, scored, maps, stat, line):
    """Resample complete same-player series residual vectors, never independent maps.

    Keeps empirical kills/assists/deaths correlation. Map-specific refinements and
    team-constrained allocation are not represented by this baseline candidate.
    """
    if not maps or len(maps)!=len(set(maps)) or any(m not in range(1,6) for m in maps):
        raise ValueError('invalid map scope')
    columns={'kills':(0,),'assists':(1,),'deaths':(2,),'kills_assists':(0,1)}.get(stat)
    if columns is None or not number(line) or line<0:
        raise ValueError('unsupported market')
    if timestamp(facts['as_of']) <= timestamp(artifact['trained_through']):
        raise ValueError('model trained after forecast')
    groups={}
    for e in scored:
        if timestamp(e['available_at']) >= timestamp(facts['as_of']):
            continue
        if str(e['series_id']) in artifact['training_series']:
            raise ValueError('in-sample residual rejected')
        groups.setdefault((e['series_id'],e['player_id']),{})[e['number']]=e
    complete=[g for g in groups.values() if all(m in g for m in maps)]
    series_n=len({g[maps[0]]['series_id'] for g in complete})
    if series_n<10:
        raise ValueError('too few complete out-of-sample series for uncertainty')
    base=predict_map(artifact,facts)
    # Each series has equal weight, regardless of how many players were eligible.
    counts={}
    for g in complete:
        sid=g[maps[0]]['series_id']; counts[sid]=counts.get(sid,0)+1
    samples=[]
    for g in complete:
        value=sum(sum(max(0,round(base[i]+g[m]['residual'][i])) for i in columns) for m in maps)
        samples.append((value,1/(series_n*counts[g[maps[0]]['series_id']])))
    probs={key:sum(w for v,w in samples if predicate(v)) for key,predicate in
           [('p_over',lambda v:v>line),('p_under',lambda v:v<line),('p_push',lambda v:v==line)]}
    def quantile(q):
        total=0
        for v,w in sorted(samples):
            total+=w
            if total>=q-1e-12: return v
        return max(v for v,w in samples)
    return {**probs,'projection':sum(v*w for v,w in samples),'median':quantile(.5),
            'range80':[quantile(.1),quantile(.9)],'residual_series':series_n,
            'model_version':VERSION,'artifact_id':artifact['id'],'release_allowed':False}
