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
    raw = np.empty((len(examples), len(keys)), dtype=float)
    for i, example in enumerate(examples):
        values = example['facts']['values']
        raw[i] = [values[k] if number(values.get(k)) else np.nan for k in keys]
    med = np.array([np.median(col[np.isfinite(col)]) if np.isfinite(col).any() else 0 for col in raw.T])
    filled = np.where(np.isfinite(raw),raw,med)
    scale = np.std(filled,axis=0); scale[scale<1e-8]=1
    x = np.column_stack([np.ones(len(raw)),(filled-med)/scale,~np.isfinite(raw)])
    del raw, filled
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
    del x, y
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


def evaluate(examples, prop_lines=None):
    """One chronological, series-grouped holdout; no tuning on it and no in-sample residual reuse.

    prop_lines: rows of dota.prop_line_snapshots when that table exists (None otherwise);
    then probabilities are scored at real PrizePicks lines, else at clearly labelled
    synthetic lines (player's own pre-forecast median)."""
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
                       'baseline_mae':float(np.mean([abs(e['target'][i]-e['baseline'][i]) for e in scored if e['baseline'][i] is not None])),
                       'bias':float(np.mean([e['prediction'][i]-e['target'][i] for e in scored]))}
        team=[e for e in scored if e.get('team_layer')]
        if team:
            metrics[stat]['team_layer_mae']=float(np.mean([abs(e['target'][i]-e['team_layer']['means'][i]) for e in team]))
            metrics[stat]['team_layer_bias']=float(np.mean([e['team_layer']['means'][i]-e['target'][i] for e in team]))
            # candidate_mae covers every scored row, team_layer_mae only rows with a team
            # layer: compare the two models only on the shared rows.
            cand=float(np.mean([abs(e['target'][i]-e['prediction'][i]) for e in team]))
            metrics[stat]['common']={'n':len(team),'candidate_mae':cand,'team_layer_mae':metrics[stat]['team_layer_mae'],
                                     'paired_mae_diff':cand-metrics[stat]['team_layer_mae']}
    return artifact,scored,{'train_series':len({e['series_id'] for e in train}),
                           'test_series':len({e['series_id'] for e in test}),'boundary':boundary.isoformat(),
                           'metrics':metrics,'line_evaluation':line_evaluation(artifact,scored,prop_lines),
                           'release_allowed':False,
                           'reason':'Development comparison only; prospective calibration required. Nothing is promoted.'}


MIN_RESIDUAL_SERIES = 10


def count_pmf(samples):
    """Weighted continuous non-negative totals -> integer PMF, mean-preserving.

    Explicit rule for counts (replaces Python's half-to-even round()): a value v is
    split between floor(v) with weight (1-frac) and ceil(v) with weight frac, so the
    PMF mean equals the continuous mean exactly and no value is biased up or down."""
    pmf = {}
    for v, w in samples:
        lo = math.floor(v); frac = v - lo
        pmf[lo] = pmf.get(lo, 0.0) + w*(1-frac)
        if frac > 0:
            pmf[lo+1] = pmf.get(lo+1, 0.0) + w*frac
    total = sum(pmf.values())
    return {k: p/total for k, p in sorted(pmf.items()) if p > 0}


def pmf_summary(pmf, line):
    probs = {'p_over': sum(p for v, p in pmf.items() if v > line),
             'p_under': sum(p for v, p in pmf.items() if v < line),
             'p_push': sum(p for v, p in pmf.items() if v == line)}
    def quantile(q):
        total = 0
        for v, p in pmf.items():
            total += p
            if total >= q-1e-12: return v
        return max(pmf)
    return {**probs, 'projection': sum(v*p for v, p in pmf.items()), 'median': quantile(.5),
            'range80': [quantile(.1), quantile(.9)]}


def residual_groups(scored, as_of, maps, role=None, training_series=(), exclude_series=None):
    """Complete out-of-sample (series, player) residual vectors over the scoped maps.

    Pooled within the player's role; falls back to all roles only when the role pool
    has fewer than MIN_RESIDUAL_SERIES series."""
    groups = {}
    for e in scored:
        if timestamp(e['available_at']) >= timestamp(as_of) or e['series_id'] == exclude_series:
            continue
        if str(e['series_id']) in training_series:
            raise ValueError('in-sample residual rejected')
        groups.setdefault((e['series_id'], e['player_id']), {})[e['number']] = e
    complete = [g for g in groups.values() if all(m in g for m in maps)]
    pool = 'all_roles'
    if role is not None:
        same = [g for g in complete if g[maps[0]]['facts']['values'].get('role') == role]
        if len({g[maps[0]]['series_id'] for g in same}) >= MIN_RESIDUAL_SERIES:
            complete, pool = same, 'role'
    return complete, pool


def poisson_cdf(mu, kmax):
    """[F(0), ..., F(kmax)] of Poisson(mu), computed in log space."""
    mu = max(mu, 1e-9)
    out, total = [], 0.0
    for k in range(kmax+1):
        total += math.exp(k*math.log(mu) - mu - math.lgamma(k+1))
        out.append(min(total, 1.0))
    return out


def _support(mu):
    return int(mu + 12*math.sqrt(mu) + 25)


def pit_interval(y, pred):
    """Randomised-PIT interval [F(y-1), F(y)] of a count y under Poisson(pred)."""
    y = max(int(round(y)), 0)
    cdf = poisson_cdf(pred, max(y, 1))
    return (cdf[y-1] if y > 0 else 0.0), cdf[y]


def map_interval(lo, hi, cdf):
    """Count PMF at the target scale for a uniform u on [lo, hi]: the share of the
    interval falling in each Poisson(base) quantile cell [F(k-1), F(k)]."""
    out = {}
    width = hi - lo
    prev = 0.0
    for k, c in enumerate(cdf):
        c = 1.0 if k == len(cdf)-1 else c
        if width <= 1e-12:
            if c >= lo:
                return {k: 1.0}
        else:
            share = max(0.0, min(hi, c) - max(lo, prev))/width
            if share > 0:
                out[k] = share
        prev = c
    return out or {len(cdf)-1: 1.0}


def _convolve(a, b):
    out = {}
    for i, p in a.items():
        for j, q in b.items():
            out[i+j] = out.get(i+j, 0.0) + p*q
    return out


def tilt_to_mean(pmf, target):
    """Exponential tilt p_k*exp(t*k) that sets the PMF mean to target (shape kept)."""
    keys = sorted(pmf)
    def mean(t):
        # Exponents shifted by their maximum (log-sum-exp): the weights' ratios, and so the tilted PMF, are unchanged,
        # and exp never overflows on a wide support (t < 0 with more than ~35 counts used to raise OverflowError).
        e = [t*(k-keys[-1]) for k in keys]
        top = max(e)
        w = [pmf[k]*math.exp(x-top) for k, x in zip(keys, e)]
        return sum(k*x for k, x in zip(keys, w))/sum(w), w
    if target <= keys[0] or target >= keys[-1]:
        return pmf
    lo, hi = -20.0, 20.0
    for _ in range(100):
        mid = (lo+hi)/2
        if mean(mid)[0] < target: lo = mid
        else: hi = mid
    w = mean((lo+hi)/2)[1]; total = sum(w)
    return {k: x/total for k, x in zip(keys, w) if x/total > 0}


def bootstrap(base, groups, maps, columns):
    """Paired-map PIT (quantile) residual bootstrap on the player's own scale.

    Each pooled observation y with prediction pred becomes a scale-free residual: its
    randomised PIT interval [F_pred(y-1), F_pred(y)] under Poisson(pred). That interval
    is mapped back through Poisson(base) (exactly, as a PMF, no random draws), so a
    support drawing on carry residuals gets a support-shaped spread and vice versa. A
    calibrated Poisson pool reproduces Poisson(base) exactly; an over/under-dispersed pool
    transfers its dispersion through U-shaped / peaked PIT values. The maps and columns
    of one (series, player) group stay together (paired), keeping map-to-map and
    kills/assists correlation. Each series has equal weight. A final exponential tilt keeps
    the mean at the base projection (unbiased-model assumption, as before)."""
    series_n = len({g[maps[0]]['series_id'] for g in groups})
    counts = {}
    for g in groups:
        sid = g[maps[0]]['series_id']; counts[sid] = counts.get(sid, 0)+1
    cdfs = {i: poisson_cdf(base[i], _support(base[i])) for i in columns}
    pmf = {}
    for g in groups:
        w = 1/(series_n*counts[g[maps[0]]['series_id']])
        total = {0: 1.0}
        for m in maps:
            for i in columns:
                lo, hi = pit_interval(g[m]['target'][i], max(g[m]['prediction'][i], 1e-6))
                total = _convolve(total, map_interval(lo, hi, cdfs[i]))
        for k, p in total.items():
            pmf[k] = pmf.get(k, 0.0) + w*p
    norm = sum(pmf.values())
    pmf = {k: p/norm for k, p in sorted(pmf.items()) if p > 0}
    return tilt_to_mean(pmf, sum(base[i] for i in columns)*len(maps)), series_n


def distribution(artifact, facts, scored, maps, stat, line):
    """Resample complete same-player series residual vectors, never independent maps.

    Keeps empirical kills/assists/deaths and map-to-map correlation. Probabilities are
    CONDITIONAL on every scoped map being played (void handled by the caller)."""
    if not maps or len(maps)!=len(set(maps)) or any(m not in range(1,6) for m in maps):
        raise ValueError('invalid map scope')
    columns={'kills':(0,),'assists':(1,),'deaths':(2,),'kills_assists':(0,1)}.get(stat)
    if columns is None or not number(line) or line<0:
        raise ValueError('unsupported market')
    if timestamp(facts['as_of']) <= timestamp(artifact['trained_through']):
        raise ValueError('model trained after forecast')
    complete, pool = residual_groups(scored, facts['as_of'], maps, facts.get('values', {}).get('role'),
                                     artifact['training_series'])
    series_n=len({g[maps[0]]['series_id'] for g in complete})
    if series_n<MIN_RESIDUAL_SERIES:
        raise ValueError('too few complete out-of-sample series for uncertainty')
    base=predict_map(artifact,facts)
    pmf, series_n = bootstrap(base, complete, maps, columns)
    return {**pmf_summary(pmf, line),'base_projection':sum(base[i] for i in columns)*len(maps),
            'residual_series':series_n,'residual_pool':pool,'residual_kind':'poisson_pit_paired_map',
            'conditional_on_played':True,
            'model_version':VERSION,'artifact_id':artifact['id'],'release_allowed':False}


STAT_COLUMNS={'kills':(0,),'assists':(1,),'deaths':(2,),'kills_assists':(0,1)}


def _line_index(prop_lines):
    """Latest standard pre-match line per (player name, stat, scope, start)."""
    from dota_history import norm_name, scope_numbers
    from dota_projection_candidate import stat_key
    index={}
    for r in prop_lines or ():
        if (r.get('odds_type') or 'standard')!='standard' or r.get('line') is None or not r.get('start_time'):
            continue
        key=stat_key(r.get('stat_type') or '');maps=scope_numbers(r.get('period') or '')
        if key is None or not maps or timestamp(r['observed_at'])>=timestamp(r['start_time']):
            continue
        k=(norm_name(r.get('player_name')),key,tuple(maps))
        index.setdefault(k,[]).append(r)
    return index


def _items(scored, prop_lines):
    """(group, maps, stat, line, source) to score. Real lines when the snapshot table exists."""
    from dota_history import norm_name
    groups={}
    for e in scored:
        groups.setdefault((e['series_id'],e['player_id']),{})[e['number']]=e
    if prop_lines is not None:
        index=_line_index(prop_lines)
        for g in groups.values():
            first=next(iter(g.values()))
            start=timestamp(first['started_at'])
            for (name,stat,maps),rows in index.items():
                if name!=norm_name(first.get('nickname')) or not all(m in g for m in maps):
                    continue
                near=[r for r in rows if abs((timestamp(r['start_time'])-start).total_seconds())<=900]
                if near:
                    line=max(near,key=lambda r:timestamp(r['observed_at']))['line']
                    yield g,list(maps),stat,float(line),'prizepicks_line_snapshot'
        return
    for g in groups.values():
        scopes=[[m] for m in sorted(g)]+([[1,2]] if 1 in g and 2 in g else [])
        for maps in scopes:
            med=g[maps[0]].get('medians')
            if not med: continue
            for stat,cols in STAT_COLUMNS.items():
                if any(med[i] is None for i in cols): continue
                yield g,maps,stat,math.floor(sum(med[i] for i in cols)*len(maps))+.5,'synthetic_player_median'


def _empty():
    return {'n':0,'abs':0.,'err':0.,'brier':0.,'logloss':0.,'decided':0,'covered':0,'push':0}


def _line_score(f, actual, line):
    sc={'abs':abs(f['projection']-actual),'err':f['projection']-actual,
        'covered':f['range80'][0]<=actual<=f['range80'][1],'push':actual==line,'decided':False}
    decided=f['p_over']+f['p_under']
    if actual!=line and decided>0:
        p=min(max(f['p_over']/decided,1e-6),1-1e-6);y=1.0 if actual>line else 0.0
        sc.update(decided=True,brier=(p-y)**2,logloss=-(y*math.log(p)+(1-y)*math.log(1-p)))
    return sc


def _accumulate(a, sc):
    a['n']+=1;a['abs']+=sc['abs'];a['err']+=sc['err'];a['covered']+=sc['covered'];a['push']+=sc['push']
    if sc['decided']:
        a['decided']+=1;a['brier']+=sc['brier'];a['logloss']+=sc['logloss']


def _summary(a):
    return {'n':a['n'],'mae':a['abs']/a['n'],'bias':a['err']/a['n'],
            'coverage80':a['covered']/a['n'],'pushes':a['push'],'decided':a['decided'],
            'brier':a['brier']/a['decided'] if a['decided'] else None,
            'log_loss':a['logloss']/a['decided'] if a['decided'] else None}


def line_evaluation(artifact, scored, prop_lines=None):
    """MAE, bias, Brier, log loss and 80% coverage at lines on the holdout.

    Regression candidate: the served paired-map residual bootstrap, with residuals only
    from holdout series available before the scored series started (never its own).
    Team-kill layer: its negative-binomial forecast. Push outcomes are excluded from
    Brier/log loss (chances are conditional on a decided result)."""
    import dota_projection_team as team_layer
    acc={};common={}
    skipped={'too_few_prior_residuals':0,'no_team_layer':0}
    source=None
    for g,maps,stat,line,source in _items(scored,prop_lines):
        first=g[maps[0]];cols=STAT_COLUMNS[stat]
        actual=sum(g[m]['target'][i] for m in maps for i in cols)
        outs={}
        pool,_=residual_groups(scored,first['started_at'],maps,first['facts']['values'].get('role'),
                               artifact['training_series'],exclude_series=first['series_id'])
        if len({x[maps[0]]['series_id'] for x in pool})>=MIN_RESIDUAL_SERIES:
            pmf,_=bootstrap(first['prediction'],pool,maps,cols)
            outs['regression']=pmf_summary(pmf,line)
        else:
            skipped['too_few_prior_residuals']+=1
        tl=first.get('team_layer')
        if tl:
            outs['team_layer']=team_layer.probabilities(sum(tl['means'][i] for i in cols),tl['size'],line,len(maps))
        else:
            skipped['no_team_layer']+=1
        scores={model:_line_score(f,actual,line) for model,f in outs.items()}
        for model,sc in scores.items():
            _accumulate(acc.setdefault((model,stat),_empty()),sc)
        if len(scores)==2:
            # Same items for both models: the only like-for-like comparison.
            for model,sc in scores.items():
                _accumulate(common.setdefault((model,stat),_empty()),sc)
    results={}
    for (model,stat),a in sorted(acc.items()):
        results.setdefault(model,{})[stat]=_summary(a)
    paired={}
    for (model,stat),a in sorted(common.items()):
        paired.setdefault(stat,{})[model]=_summary(a)
    for stat,both in paired.items():
        r,t=both.get('regression'),both.get('team_layer')
        both['n']=r['n']
        both['paired_diff_regression_minus_team_layer']={k:(r[k]-t[k] if r[k] is not None and t[k] is not None else None)
                                                          for k in ('mae','brier','log_loss','coverage80')}
    label=('prizepicks_line_snapshot' if prop_lines is not None else
           'synthetic_player_median: NOT real lines (floor(player pre-forecast median x maps)+0.5)')
    return {'line_source':label,'models':results,'common':paired,
            'models_note':'Per-model blocks use different item sets (not comparable); compare models in common only.',
            'skipped':skipped,'release_allowed':False,
            'note':'Research evaluation only; nothing is promoted by this report.'}
