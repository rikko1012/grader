"""Fit serve/return matchup inputs for the point simulator; never promote grades.

One competition and verified surface per artifact. Training targets are point
counts known by fitting time, not source comparison percentages. Server and
receiver effects are learned jointly, with registered L2 regularization.
"""
import hashlib
import json
import math

import numpy as np

from .soccer import time
from .tennis import Rates


def digest(artifact):
    return hashlib.sha256(json.dumps(artifact, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _logistic(X, successes, trials, ridge):
    y, n = np.asarray(successes, float), np.asarray(trials, float)
    beta = np.zeros(X.shape[1])
    beta[0] = math.log((y.sum()+.5)/(n.sum()-y.sum()+.5))
    penalty = np.full(X.shape[1], ridge); penalty[0] = 0
    # A single Jeffreys pseudo-observation on the population intercept keeps
    # all-zero ace/fault samples finite. It is not a player-specific bonus.
    def loss(b):
        z = X@b
        return float(np.sum(n*np.logaddexp(0, z)-y*z) + .5*np.sum(penalty*b*b)
                     + np.logaddexp(0, b[0])-.5*b[0])
    for _ in range(100):
        p = 1/(1+np.exp(-np.clip(X@beta, -40, 40)))
        prior = 1/(1+math.exp(-float(np.clip(beta[0], -40, 40))))
        gradient = X.T@(n*p-y)+penalty*beta
        gradient[0] += prior-.5
        if np.max(np.abs(gradient)) < 1e-6*(1+n.sum()):
            return beta.tolist()
        hessian = X.T@(X*(n*p*(1-p))[:,None])+np.diag(penalty)
        hessian[0,0] += prior*(1-prior)
        step = np.linalg.solve(hessian, gradient)
        old, scale = loss(beta), 1.
        while scale > 1e-9 and loss(beta-scale*step) > old:
            scale *= .5
        if scale <= 1e-9:
            raise ValueError('tennis point fit did not converge')
        beta -= scale*step
    raise ValueError('tennis point fit did not converge')


def fit(rows, *, competition, surface, fitted_at, ridge=10.):
    return _fit(rows, competition, surface, fitted_at, ridge, False)


def fit_large(rows, *, competition, surface, fitted_at):
    """PG-05C: a separate, non-promotable artifact for cohorts above 128 players."""
    from datetime import timedelta
    at = time(fitted_at)
    if at != at.replace(hour=0, minute=0, second=0, microsecond=0):
        raise ValueError("prior UTC day evidence only")
    if not 2 <= len(rows) <= 20000:
        raise ValueError("bounded point cohort required")
    for row in rows:
        if any(not isinstance(row.get(k), str) or not row[k].strip() for k in
               ("event_id", "player_id", "opponent_id")):
            raise ValueError("explicit identities required")
        if (time(row['start_at']) < at - timedelta(days=180) or time(row['known_at']) >= at
                or time(row['surface_known_at']) >= at):
            raise ValueError("outside training window")
        if any(type(row.get(k)) is not int or not 0 <= row[k] <= 4000 for k in
               ("service_points", "service_points_won", "aces", "double_faults")):
            raise ValueError("bounded point counts required")
    ordered = sorted(rows, key=lambda r: (r["event_id"], r["player_id"]))
    return _fit(ordered, competition, surface, fitted_at, 10., True)


def _fit(rows, competition, surface, fitted_at, ridge, large):
    if not competition or surface not in ('Hard', 'Clay', 'Grass', 'Carpet'):
        raise ValueError('exact competition and verified surface required')
    if isinstance(ridge, bool) or not isinstance(ridge, (int,float)) or not math.isfinite(ridge) or ridge <= 0:
        raise ValueError('positive registered regularization required')
    if not 2 <= len(rows) <= 20000:
        raise ValueError('bounded nonempty point-count cohort required')
    at, seen, pairs = time(fitted_at), set(), {}
    for row in rows:
        if row.get('competition') != competition or row.get('surface') != surface:
            raise ValueError('mixed competition or surface')
        if not time(row['start_at']) < time(row['known_at']) <= at or time(row['surface_known_at']) > at:
            raise ValueError('future or undated point counts/surface')
        key = (row['event_id'], row['player_id'])
        if key in seen or not row['player_id'] or row['player_id'] == row['opponent_id']:
            raise ValueError('duplicate or invalid player identity')
        seen.add(key); pairs.setdefault(row['event_id'], []).append(row)
        values = [row[k] for k in ('service_points','service_points_won','aces','double_faults')]
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v)
               or v < 0 or int(v) != v for v in values):
            raise ValueError('integer point counts required; percentages are not counts')
        n, w, a, d = values
        if not n > 0 or not a <= w <= n or d > n-w:
            raise ValueError('inconsistent service outcomes')
    for pair in pairs.values():
        if len(pair) != 2 or pair[0]['opponent_id'] != pair[1]['player_id'] or pair[1]['opponent_id'] != pair[0]['player_id']:
            raise ValueError('both exact opponents required')
        if time(pair[0]['start_at']) != time(pair[1]['start_at']):
            raise ValueError('mixed event starts')
    players = sorted({r['player_id'] for r in rows})
    if len(players) > (4096 if large else 128):
        raise ValueError('fit cohort exceeds bounded matrix size')
    index = {p:i for i,p in enumerate(players)}
    if large:
        from .tennis_sparse import coefficients
        server = np.array([1+index[r['player_id']] for r in rows])
        receiver = np.array([1+len(players)+index[r['opponent_id']] for r in rows])

        def solve(y, n):
            return coefficients(server, receiver, len(players), y, n, ridge)
    else:
        X = np.zeros((len(rows),1+2*len(players))); X[:,0] = 1
        for i,r in enumerate(rows):
            X[i,1+index[r['player_id']]] = 1
            X[i,1+len(players)+index[r['opponent_id']]] = 1

        def solve(y, n):
            return _logistic(X, y, n, ridge)
    n = np.array([r['service_points'] for r in rows])
    w = np.array([r['service_points_won'] for r in rows])
    artifact = {'version':'tennis-point-matchup-1-cg1' if large else 'tennis-point-matchup-1', 'competition':competition, 'surface':surface,
                'fitted_at':fitted_at, 'ridge':ridge, 'players':players, 'events':len(pairs),
                'training_sha256':digest(sorted(rows, key=lambda r:(r['event_id'],r['player_id']))),
                'serve':solve(w,n),
                'ace_given_win':solve([r['aces'] for r in rows],w),
                'fault_given_loss':solve([r['double_faults'] for r in rows],n-w),
                'release_allowed':False}
    artifact['sha256'] = digest(artifact)
    return artifact


def matchup(artifact, player, opponent, *, competition, surface, context_known_at, forecast_at, start_at):
    if digest({k:v for k,v in artifact.items() if k!='sha256'}) != artifact.get('sha256'):
        raise ValueError('fitted artifact changed')
    if competition != artifact['competition'] or surface != artifact['surface']:
        raise ValueError('wrong competition or surface')
    if not time(artifact['fitted_at']) <= time(forecast_at) < time(start_at) or time(context_known_at) > time(forecast_at):
        raise ValueError('future fit/context or started match')
    players = artifact['players']
    if player == opponent or player not in players or opponent not in players:
        raise ValueError('exact fitted players required')
    X = np.zeros(1+2*len(players)); X[0] = 1
    X[1+players.index(player)] = X[1+len(players)+players.index(opponent)] = 1
    def chance(key):
        return float(1/(1+np.exp(-np.clip(X@artifact[key],-40,40))))
    p = chance('serve')
    result = Rates(p, p*chance('ace_given_win'), (1-p)*chance('fault_given_loss'))
    result.validate()
    return result
