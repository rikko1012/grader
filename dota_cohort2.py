"""dota_cohort2.py - Dota forecast cohort c2: the production fit with match-end (reconstructed) availability on every map.

Why (Leakage M2, gradecore/CHECKLIST.md): the cohort-1 production fit (dota_forecast_worker.fit_bundle -> dota_projection_job
.timed_maps) dates every timing-verified map at its collector first_seen_at. The collector backfilled ~89% of the 6-month
window on 2026-12-02/03, so a training example (a past game) sees only the ~1,050 maps that have no first_seen_at (stored
live, Oct 20 - Dec 2) as history, while serving (made_at >= Dec 3) sees the full 183-day history. The served artifact was
fitted on short histories and applied to long ones. Cohort c2 dates every map at its series ended_at (fallback_timing, the
DEV-1 rule) for training AND serving, so training features are built the way served features are. At serving the two rules
give the same history (every map read before made_at is available at made_at), so c2 reuses the cohort-1 History object.

What stays identical to cohort 1 (the replayed production configuration, REPLAY_PROTOCOL.md): the 6-month maps read
(dota_projection_data.maps_query, MAP_ROWS_LIMIT), the engine's own features (History.features), the 5-map minimum,
the Poisson fit with alpha 20 (same arithmetic as dota_projection_fit.fit, on a compact matrix), evaluate()'s chronological
70/30 series split with residuals from the holdout series only, the paired-map PIT residual bootstrap (distribution()), the
pre-draft hero rule, void as map-played probability. Training examples are kept as one float row each (no per-example dicts)
so the fit fits in the worker's memory envelope; the team-kill layer is not built for training examples (no fitted number
reads it).

Behind SCOUT_DOTA_FORECAST_C2=1 (default off, and only when SCOUT_DOTA_FORECAST_JOB=1). Off: nothing here runs, nothing is
written, cohort 1 is unchanged byte for byte. On: its own fit child (`python -m dota_cohort2 fit`, longer timeout, own
memory cap, own fit-state file), its own bundle cache (cache/c2/), its own append-only journal forecasts_c2.db (same schema
as forecasts.db). Cohort-1 files, cohort-1 readers (dota_estimates, the member board) and the cohort-1 model_version are
never touched. Every c2 forecast identity carries cohort 'c2' and the c2 model_version. Never a letter, stake or slip.
"""
import hashlib
import json
import math
import os
import time
from array import array
from collections import Counter
from datetime import datetime, timezone

import dota_capture as cap
import dota_forecast_worker as w

FLAG = 'SCOUT_DOTA_FORECAST_C2'
COHORT = 'c2'
SETTINGS = {'cohort': COHORT, 'window': '6 months (dota_projection_data.maps_query)', 'history_days': 183,
            'alpha': 20.0, 'map_rows_limit': w.MAP_ROWS_LIMIT,
            'timing': 'reconstructed: every map available at its series ended_at (fallback_timing), training and serving',
            'holdout': 'evaluate(): chronological 70/30 series split, residuals from holdout series only',
            'hero': 'pre-draft (confirmed heroes stripped before features)',
            'examples': 'lean: one float row per example; team layer not built for training examples',
            'protocol': 'DOTA-REL-1 + amendment A1 (gradecore/dota_protocol/EVAL_AMENDMENT_C2.md)'}
FILES = w.ENGINE_FILES + ('dota_cohort2.py',)
FIT_EVERY = 24 * 3600          # s: refit (cohort 1 refits every 6 h; the c2 fit builds ~5x the examples)
FIT_RETRY_S = 60 * 60
FIT_TIMEOUT = 90 * 60          # s: a c2 fit child still running after this is stopped (counted)
FIT_RESERVE_MB = 700           # membudget headroom to start the c2 fit child (measured peak in RESULT.md)
MAX_RSS_MB = 700               # the c2 fit child stops above this resident size
NEAR_START_S = 2 * 3600        # no c2 fit child while a listed offer starts within this (cohort-1 passes come first)
FORECAST_SOFT_BUDGET = w.FORECAST_SOFT_BUDGET


def enabled():
    return os.environ.get(FLAG) == '1' and w.enabled()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def model_version():
    """VERSION + sha256 of the engine files, this file, the worker's number-shaping functions and SETTINGS: 'dota-lane-2+c2-...'.
    Never equal to a cohort-1 model_version (the 'c2-' prefix)."""
    h = hashlib.sha256()
    for name in FILES:
        h.update(name.encode())
        h.update((w.BASE / name).read_bytes().replace(b'\r\n', b'\n'))
    for module, name in w.NUMBER_FUNCTIONS:
        h.update(f'{module}.{name}'.encode())
        h.update(w._source(module, name).replace('\r\n', '\n').encode())
    h.update(json.dumps(SETTINGS, sort_keys=True).encode())
    from dota_projection import VERSION
    return f'{VERSION}+{COHORT}-{h.hexdigest()[:12]}'


def timing(maps):
    """Every map available at its series ended_at; lane facts keep their real fetched_at (fallback_timing)."""
    from dota_projection_data import fallback_timing
    return [fallback_timing(g) for g in maps]


# --------------------------------------------------------------------------------------------------------- lean examples

class Examples:
    """dota_projection.training_examples(), kept compact: per example the identifiers, times, role, targets and one float
    row of facts['values'] (NaN = not a number). Same games, same players, same order, same feature values."""

    def __init__(self):
        self.keys = {}               # feature key -> column
        self.rows = []               # array('d') per example (shorter rows = later keys missing -> NaN)
        self.meta = []               # (series_id, map_id, number, player_id, started_at, available_at, role)
        self.targets = []            # [kills, assists, deaths]

    def __len__(self):
        return len(self.rows)

    def add(self, meta, values, target):
        from dota_projection import number
        for k in values:
            if k not in self.keys:
                self.keys[k] = len(self.keys)
        row = array('d', [math.nan]) * len(self.keys)
        for k, v in values.items():
            if number(v):
                row[self.keys[k]] = float(v)
        self.rows.append(row)
        self.meta.append(meta)
        self.targets.append(target)

    def matrix(self, idx, keys):
        import numpy as np
        cols = [self.keys[k] for k in keys]
        out = np.full((len(idx), len(keys)), np.nan)
        for r, i in enumerate(idx):
            row = self.rows[i]
            for c, col in enumerate(cols):
                if col < len(row):
                    out[r, c] = row[col]
        return out

    def values(self, i, keys):
        row = self.rows[i]
        out = {}
        for k in keys:
            col = self.keys.get(k)
            v = row[col] if col is not None and col < len(row) else math.nan
            out[k] = v if math.isfinite(v) else None
        return out


def lean_examples(maps, progress=None, start_from=None):
    """The examples of dota_projection.training_examples(maps), compact. Targets never enter features; the entire current
    series is excluded; confirmed heroes are stripped (pre-draft), exactly as there. start_from (replay only): skip games
    whose series started before it (their features are not needed); the fit never passes it."""
    from dota_projection import History, ROLE_NAMES, STATS, number, timestamp
    history = History(maps)
    ex = Examples()
    pre = lambda q: {k: v for k, v in q.items() if k not in ('hero_id', 'hero', 'lane', 'lane_confirmed')}
    for n, game in enumerate(sorted(maps, key=lambda g: timestamp(g['started_at']))):
        if progress and n % 500 == 0:
            progress(n, len(ex))
        if len(game['players']) != 10 or len({p.get('player_id') for p in game['players']}) != 10:
            continue
        if start_from is not None and timestamp(game['started_at']) < start_from:
            continue
        for p in game['players']:
            if p.get('role') not in ROLE_NAMES or not p.get('player_id') or not all(number(p.get(s)) and p[s] >= 0 for s in STATS):
                continue
            own = [q for q in game['players'] if q['team_id'] == p['team_id']]
            opp = [q for q in game['players'] if q['team_id'] != p['team_id']]
            if len(own) != 5 or len(opp) != 5:
                continue
            facts = history.features(pre(p), list(map(pre, own)), list(map(pre, opp)), game['started_at'], game['series_id'])
            if facts['sample_maps'] < 5:
                continue
            avail = max(timestamp(game['ended_at']), timestamp(game['observed_at']))
            ex.add((game['series_id'], game['map_id'], game['number'], p['player_id'], timestamp(game['started_at']), avail,
                    facts['values'].get('role')), facts['values'], [p[s] for s in STATS])
    return ex


def fit_matrix(ex, idx, alpha=20.0):
    """dota_projection_fit.fit() on examples ex[idx]: the same keys (every key with a number in the training rows), median
    fill, scale, missing indicators, ridge-penalised Poisson IRLS with the same backtracking. -> artifact (same fields;
    training_digest is the sha256 of the compact training matrix, kind recorded)."""
    import numpy as np
    from dota_projection import VERSION, STATS, digest
    if len(idx) < 50 or alpha <= 0:
        raise ValueError('at least 50 examples and positive regularization required')
    allkeys = sorted(ex.keys)
    full = ex.matrix(idx, allkeys)
    present = np.isfinite(full).any(axis=0)
    keys = [k for k, ok in zip(allkeys, present) if ok]
    raw = full[:, present]
    del full
    med = np.array([np.median(col[np.isfinite(col)]) if np.isfinite(col).any() else 0 for col in raw.T])
    filled = np.where(np.isfinite(raw), raw, med)
    scale = np.std(filled, axis=0); scale[scale < 1e-8] = 1
    x = np.column_stack([np.ones(len(raw)), (filled-med)/scale, ~np.isfinite(raw)])
    y = np.array([ex.targets[i] for i in idx], dtype=float)
    if not np.isfinite(y).all() or (y < 0).any():
        raise ValueError('invalid targets')
    penalty = np.eye(x.shape[1])*alpha; penalty[0, 0] = 0
    coefficients = np.zeros((x.shape[1], len(STATS)))
    coefficients[0] = np.log(np.maximum(y.mean(axis=0), 1e-6))
    for target in range(len(STATS)):
        beta = coefficients[:, target]
        for _ in range(60):
            eta = np.clip(x@beta, -15, 7)
            mu = np.exp(eta)
            gradient = x.T@(mu-y[:, target])+penalty@beta
            hessian = x.T@(mu[:, None]*x)+penalty
            delta = np.linalg.solve(hessian, gradient)
            objective = float(np.sum(mu-y[:, target]*eta)+.5*beta@penalty@beta)
            step = 1.
            while step > 1e-6:
                proposed = beta-step*delta
                pe = x@proposed
                if np.max(pe) < 20 and float(np.sum(np.exp(pe)-y[:, target]*pe)+.5*proposed@penalty@proposed) <= objective+1e-8:
                    break
                step *= .5
            beta = beta-step*delta
            if np.max(np.abs(step*delta)) < 1e-7:
                break
        coefficients[:, target] = beta
    h = hashlib.sha256()
    h.update(json.dumps(keys).encode()); h.update(np.ascontiguousarray(raw).tobytes()); h.update(y.tobytes())
    h.update(json.dumps([[str(ex.meta[i][0]), str(ex.meta[i][3]), ex.meta[i][2]] for i in idx]).encode())
    artifact = {'version': VERSION, 'keys': keys, 'median': med.tolist(), 'scale': scale.tolist(),
                'coefficients': coefficients.tolist(), 'alpha': alpha,
                'trained_through': max(ex.meta[i][5] for i in idx).isoformat(),
                'training_series': sorted({str(ex.meta[i][0]) for i in idx}),
                'training_digest': h.hexdigest(), 'training_digest_kind': 'sha256 of the compact training matrix',
                'release_allowed': False}
    artifact['id'] = digest(artifact)
    return artifact


def evaluate_lean(ex, alpha=20.0):
    """dota_projection_fit.evaluate() on compact examples: one chronological series-grouped split at 70%; train = series
    before the boundary AND available before it; holdout = series at or after it. -> (artifact, residual rows, report).
    Residual rows carry exactly what residual_groups() / bootstrap() read."""
    from dota_projection import STATS
    from dota_projection_fit import predict_map
    series = {}
    for m in ex.meta:
        series.setdefault(m[0], m[4])
    ordered = sorted(series, key=series.get)
    if len(ordered) < 20:
        raise ValueError('at least 20 eligible series required')
    boundary = series[ordered[int(len(ordered)*.7)]]
    train = [i for i, m in enumerate(ex.meta) if series[m[0]] < boundary and m[5] < boundary]
    test = [i for i, m in enumerate(ex.meta) if series[m[0]] >= boundary]
    artifact = fit_matrix(ex, train, alpha)
    residuals = []
    for i in test:
        m = ex.meta[i]
        vals = ex.values(i, artifact['keys'])
        pred = predict_map(artifact, {'values': vals})
        residuals.append({'series_id': m[0], 'map_id': m[1], 'number': m[2], 'player_id': m[3],
                          'started_at': m[4].isoformat(), 'available_at': m[5].isoformat(),
                          'facts': {'values': {'role': m[6]}}, 'target': list(ex.targets[i]), 'prediction': pred,
                          'residual': [a-b for a, b in zip(ex.targets[i], pred)]})
    mae = {s: sum(abs(r['target'][k]-r['prediction'][k]) for r in residuals)/len(residuals) if residuals else None
           for k, s in enumerate(STATS)}
    return artifact, residuals, {'train_series': len({ex.meta[i][0] for i in train}), 'test_series': len({ex.meta[i][0] for i in test}),
                                 'train_examples': len(train), 'test_examples': len(test), 'boundary': boundary.isoformat(),
                                 'metrics': {'holdout_mae': mae}}


def fit_bundle(maps, version=None, progress=None):
    """The c2 bundle: lean examples on match-end timing, evaluate_lean, the holdout residuals."""
    from dota_projection import digest
    version = version or model_version()
    ex = lean_examples(timing(maps), progress)
    artifact, residuals, report = evaluate_lean(ex)
    artifact['timing'] = 'reconstructed_match_end'
    artifact['cohort'] = COHORT
    artifact['id'] = digest({k: v for k, v in artifact.items() if k != 'id'})
    return {'artifact': artifact, 'residuals': residuals, 'model_version': version, 'cohort': COHORT, 'report': report,
            'examples': len(ex), 'residuals_digest': digest(residuals)}
