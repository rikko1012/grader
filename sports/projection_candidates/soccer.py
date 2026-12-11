"""Unpromoted minutes × per-minute count model, with fitted matchup effects.

Features must be supplied from dated pregame records (for example prior minutes,
starter probability, role, possession and opponent allowance). No feature name
alone proves collection, and no hand-written factor multiplier is applied.
Training outcomes include actual minutes; prediction uses estimated minutes.
"""
import hashlib
import json
import math
from datetime import datetime, timezone
import numpy as np


def time(value):
    dt=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if dt.tzinfo is None:raise ValueError('timezone required')
    return dt.astimezone(timezone.utc)


def vector(features,columns):
    values=[features.get(k) for k in columns]
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in values):
        raise ValueError('missing or invalid pregame feature; do not zero-fill')
    return values


def _poisson(X,y,offset,ridge):
    penalty=np.eye(X.shape[1])*ridge;penalty[0,0]=0
    beta=np.zeros(X.shape[1]);beta[0]=math.log(y.sum()/np.exp(offset).sum())
    def loss(b):
        eta=offset+X@b
        if np.max(eta)>50:return float('inf')
        return float(np.sum(np.exp(eta)-y*eta)+.5*b@penalty@b)
    for _ in range(100):
        eta=offset+X@beta;mu=np.exp(eta)
        gradient=X.T@(mu-y)+penalty@beta
        if np.max(np.abs(gradient))<1e-6*(1+len(y)):return beta
        hessian=X.T@(X*mu[:,None])+penalty
        step=np.linalg.solve(hessian,gradient);old=loss(beta);scale=1.
        while scale>1e-9 and loss(beta-scale*step)>old:scale*=.5
        if scale<=1e-9:raise ValueError('rate fit failed to converge')
        beta-=scale*step
    raise ValueError('rate fit failed to converge')


def fit(rows, *, market, period, columns, fitted_at, max_minutes, ridge=1.):
    """One frozen market/period cohort. Hyperparameters chosen on development only."""
    if not columns or len(set(columns))!=len(columns):raise ValueError('explicit unique feature columns required')
    if len(columns)>32 or not 1<=len(rows)<=100000:raise ValueError('training batch exceeds memory bound')
    if period not in ('regulation','first_half','second_half','regulation_plus_extra_time'):
        raise ValueError('exact verified soccer period required')
    allowed={'regulation':90,'first_half':45,'second_half':45,'regulation_plus_extra_time':120}
    if max_minutes!=allowed[period]:raise ValueError('minute support does not match period')
    if not isinstance(ridge,(int,float)) or not math.isfinite(ridge) or ridge<=0:raise ValueError('positive registered ridge required')
    at=time(fitted_at);seen=set();features=[];minutes=[];actual=[]
    for r in rows:
        if r.get('sport')!='soccer' or r.get('market')!=market or r.get('period')!=period:
            raise ValueError('mixed training population')
        key=(r['event_id'],r['player_id'])
        if key in seen:raise ValueError('duplicate player outcome')
        seen.add(key)
        if not time(r['features_known_at'])<=time(r['forecast_at'])<time(r['start_at'])<=time(r['result_known_at'])<=at:
            raise ValueError('training input or target availability violation')
        features.append(vector(r['features'],columns))
        m,y=r['minutes'],r['actual']
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in (m,y)):
            raise ValueError('finite observed minutes/count required')
        if not 0<m<=max_minutes or y<0 or int(y)!=y:
            raise ValueError('model is conditional on participation and exact-period counts')
        minutes.append(m);actual.append(y)
    if len(rows)<=len(columns)+1 or not sum(actual):raise ValueError('rate fit is not identifiable')
    raw=np.asarray(features,float);center=raw.mean(axis=0);scale=raw.std(axis=0);scale[scale==0]=1
    X=np.column_stack([np.ones(len(rows)),(raw-center)/scale]);m=np.asarray(minutes);y=np.asarray(actual)
    penalty=np.eye(X.shape[1])*ridge;penalty[0,0]=0
    minute_beta=np.linalg.solve(X.T@X+penalty,X.T@m)
    rate_beta=_poisson(X,y,np.log(m),ridge)
    mu=m*np.exp(X@rate_beta)
    alpha=max(0.,float(np.sum((y-mu)**2-mu)/np.sum(mu**2)))
    artifact={'version':'soccer-exposure-candidate-1','market':market,'period':period,'columns':list(columns),
              'fitted_at':fitted_at,'max_minutes':max_minutes,'ridge':ridge,'training_rows':len(rows),
              'center':center.tolist(),'scale':scale.tolist(),'minute_beta':minute_beta.tolist(),
              'rate_beta':rate_beta.tolist(),
              'minute_residuals':np.quantile(m-X@minute_beta,np.linspace(0,1,min(len(rows),257))).tolist(),
              'dispersion':alpha,'release_allowed':False}
    artifact['sha256']=hashlib.sha256(json.dumps(artifact,sort_keys=True,allow_nan=False).encode()).hexdigest()
    return artifact


def project(artifact, features, *, known_at, forecast_at, start_at, draws=10000, seed=7):
    frozen={k:v for k,v in artifact.items() if k!='sha256'}
    if hashlib.sha256(json.dumps(frozen,sort_keys=True,allow_nan=False).encode()).hexdigest()!=artifact.get('sha256'):
        raise ValueError('candidate artifact changed after fitting')
    if not time(artifact['fitted_at'])<=time(forecast_at)<time(start_at) or time(known_at)>time(forecast_at):
        raise ValueError('future model/input or started event')
    if isinstance(draws,bool) or not isinstance(draws,int) or not 100<=draws<=100000:
        raise ValueError('draws must be 100..100000')
    raw=np.asarray(vector(features,artifact['columns']))
    X=np.r_[1.,(raw-artifact['center'])/artifact['scale']]
    expected_minutes=float(X@artifact['minute_beta']);rate=float(np.exp(X@artifact['rate_beta']))
    if not math.isfinite(rate) or rate>100:raise ValueError('unsupported extrapolation')
    rng=np.random.default_rng(seed)
    minutes=np.clip(expected_minutes+rng.choice(artifact['minute_residuals'],size=draws),0,artifact['max_minutes'])
    mu=minutes*rate;alpha=artifact['dispersion']
    # Mixture preserves the effect of playing-time uncertainty on count tails.
    latent=rng.gamma(1/alpha,mu*alpha) if alpha>1e-9 else mu
    counts=rng.poisson(latent)
    return {'projection':float(mu.mean()),'expected_minutes':float(minutes.mean()),'rate_per_minute':rate,
            'samples':counts,'artifact_sha256':artifact['sha256'],'grade':None,'eligible':False,
            'release_allowed':False,'basis':'candidate conditional on participation'}
