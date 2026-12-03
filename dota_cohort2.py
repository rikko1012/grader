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
memory cap, own fit-state file and lock), its own bundle cache (cache/c2/), its own append-only journal forecasts_c2.db
(same schema as forecasts.db). Cohort-1 journals, bundles, readers (dota_estimates, the member board) and the cohort-1
model_version are never touched. One shared file is written: the c2 fit child reads the cohort-1 maps cache
(cache/maps.json.gz) and, when that copy is older than MAPS_EVERY, refreshes it exactly as a cohort-1 pass does (read-only DB
session, atomic replace; one child at a time). Every c2 forecast identity carries cohort 'c2' and the c2 model_version.
Never a letter, stake or slip.

Fit liveness: the c2 fit child holds c2_fit.lock for its whole run and writes fit_state 'running' only while holding it. A
'running' state whose lock is free (the child died: worker or container restart, OOM kill) or that is older than
FIT_TIMEOUT + FIT_STALE_MARGIN_S is a counted failure (fit_due), so a restart never stops the c2 refits. A fit that finds the
learning cycle running is 'deferred' until retry_at (no new child every worker turn). Per UTC day the fit's spawns,
deferrals, successes, failures, refusals and interruptions are counted in c2_fit_daily.json (status()).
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
FIT_STALE_MARGIN_S = 15 * 60   # s: a 'running' fit state older than FIT_TIMEOUT + this is dead even if its lock looks held
FIT_DEFER_S = 10 * 60          # s: retry after a fit found the learning cycle running (deferred, not a failure)
FIT_RESERVE_MB = w.FIT_RESERVE_MB   # 600: the worker's established fit admission (no c2-specific raise; RESULT.md memory)
MAX_RSS_MB = w.MAX_RSS_MB      # 600: the c2 fit child stops above this resident size (the worker's cap)
DAILY_KEEP = 14                # days of c2 fit counters kept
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
        # History.pooled() memoises role / lane windows per (as_of, excluded series) and clears only on add(). Every entry
        # of an earlier game is keyed to that game's start and series, so it is never read again: dropping it here gives
        # the same features (a pure cache) and keeps the training pass from holding one window per game (the c2 fit's
        # peak: 422 MB -> see RESULT.md memory).
        history._memo.clear()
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
    del filled
    y = np.array([ex.targets[i] for i in idx], dtype=float)
    if not np.isfinite(y).all() or (y < 0).any():
        raise ValueError('invalid targets')
    h = hashlib.sha256()
    h.update(json.dumps(keys).encode()); h.update(np.ascontiguousarray(raw).tobytes()); h.update(y.tobytes())
    del raw                                            # the digest is taken: the fit reads x only (same numbers, lower peak)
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
    return bundle_from_examples(lean_examples(timing(maps), progress), version)


def bundle_from_examples(ex, version=None):
    """fit_bundle after the examples are built (run_fit drops the maps first: lower peak, same numbers)."""
    from dota_projection import digest
    version = version or model_version()
    artifact, residuals, report = evaluate_lean(ex)
    artifact['timing'] = 'reconstructed_match_end'
    artifact['cohort'] = COHORT
    artifact['id'] = digest({k: v for k, v in artifact.items() if k != 'id'})
    return {'artifact': artifact, 'residuals': residuals, 'model_version': version, 'cohort': COHORT, 'report': report,
            'examples': len(ex), 'residuals_digest': digest(residuals)}


# ------------------------------------------------------------------------------------------------- journal and bundles
FORECASTS_DB = 'forecasts_c2.db'


def forecasts_db():
    """Cohort c2's own append-only journal (same schema as forecasts.db; cohort-1 readers never open it)."""
    return cap.connect(FORECASTS_DB, w.FORECAST_SCHEMA)


def cache_dir():
    d = cap.journal_dir() / 'cache' / COHORT       # a subfolder: cohort-1 save_bundle's cache/bundle_*.json glob never sees it
    d.mkdir(parents=True, exist_ok=True)
    return d


def _state_path():
    return cap.journal_dir() / 'c2_fit_state.json'


def fit_state():
    return w._read_json(_state_path()) or {}


def load_bundle():
    pointer = w._read_json(cache_dir() / 'bundle_current.json')
    if not pointer:
        return None
    bundle = w._read_json(cache_dir() / pointer['file'])
    if not bundle or bundle.get('artifact', {}).get('id') != pointer['artifact_id']:
        return None
    bundle['fit_at'] = pointer['fit_at']
    return bundle


def save_bundle(bundle, fit_at, con, timing):
    d = cache_dir()
    aid = bundle['artifact']['id']
    name = f'bundle_{aid[:24]}.json'
    w._write_json(d / name, {k: v for k, v in bundle.items() if k != 'fit_at'})
    prev = w._read_json(d / 'bundle_current.json')
    w._write_json(d / 'bundle_current.json', {'artifact_id': aid, 'file': name, 'fit_at': fit_at,
                                              'model_version': bundle['model_version']})
    keep = {name, prev['file'] if prev else None}
    for p in d.glob('bundle_*.json'):
        if p.name not in keep and p.name != 'bundle_current.json':
            try:
                p.unlink()
            except OSError:
                pass
    body = {'artifact': bundle['artifact'], 'model_version': bundle['model_version'], 'cohort': COHORT, 'report': bundle['report'],
            'examples': bundle['examples'], 'residuals_digest': bundle['residuals_digest'],
            'residual_rows': len(bundle['residuals']), 'fit': timing, 'fit_settings': SETTINGS}
    with con:
        con.execute('INSERT OR IGNORE INTO models VALUES(?,?,?,?)', (aid, bundle['model_version'], fit_at,
                                                                     json.dumps(body, sort_keys=True, default=str)))


def _fit_lock_path():
    return cap.journal_dir() / 'c2_fit.lock'


def fit_lock_free():
    """True when no process holds c2_fit.lock (the c2 fit child holds it for its whole run)."""
    fh = w.try_lock(_fit_lock_path())
    if fh is None:
        return False
    w.unlock(fh)
    return True


def running_is_stale(fs, now=None):
    """A 'running' fit state is dead when its lock is free (the child is gone: worker / container restart, OOM kill, crash;
    a child writes its final state before it releases the lock) or when it is older than FIT_TIMEOUT + FIT_STALE_MARGIN_S
    (bounded even if the lock check misleads). Never a pid check: container pids restart low and are reused."""
    now = time.time() if now is None else now
    try:
        started = float(fs.get('started_at'))
    except (TypeError, ValueError):
        started = 0.0
    return now - started > FIT_TIMEOUT + FIT_STALE_MARGIN_S or fit_lock_free()


def fit_due(now=None):
    """-> (due, why). Due when there is no bundle for this model version, it is older than FIT_EVERY, no failure backoff and
    no deferral. A stale 'running' state (running_is_stale) becomes a counted failure here, then backs off like one."""
    now = time.time() if now is None else now
    version = model_version()
    # the small pointer only: the worker loop calls this every turn and never parses the bundle (residual pool) itself
    p = w._read_json(cap.journal_dir() / 'cache' / COHORT / 'bundle_current.json')
    if p and p.get('model_version') == version and p.get('fit_at') and now - w._ts(p['fit_at']).timestamp() < FIT_EVERY:
        return False, 'fresh'
    fs = fit_state()
    if fs.get('state') == 'running':
        if not running_is_stale(fs, now):
            return False, 'running'
        mark_interrupted('stale_running', now)
        fs = fit_state()
    if fs.get('state') == 'deferred':
        if now < float(fs.get('retry_at') or 0):
            return False, 'deferred'
    if fs.get('state') == 'failed':
        wait = FIT_RETRY_S if fs.get('reason') == 'memory_admission' else min(FIT_EVERY, FIT_RETRY_S * 2 ** max(0, int(fs.get('failures') or 1) - 1))
        if now - float(fs.get('failed_at') or 0) < wait:
            return False, 'backoff'
    return True, 'due'


def _daily_path():
    return cap.journal_dir() / 'c2_fit_daily.json'


def count(event, now=None):
    """One c2 fit event for its UTC day (spawned | deferred | ok | failed | refused | interrupted | timeout). Written by the
    worker (spawned, interrupted, timeout) or the fit child (the rest), never both at once (one child at a time)."""
    try:
        now = time.time() if now is None else now
        day = datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%d')
        doc = w._read_json(_daily_path()) or {}
        doc.setdefault(day, {})
        doc[day][event] = int(doc[day].get(event) or 0) + 1
        for d in sorted(doc)[:-DAILY_KEEP]:
            doc.pop(d, None)
        w._write_json(_daily_path(), doc)
    except Exception:
        pass


def daily():
    return w._read_json(_daily_path()) or {}


def quiet_window(now=None):
    """True when no listed offer (either platform) starts within NEAR_START_S: the c2 fit then never delays a cohort-1 pass
    close to a start."""
    now = time.time() if now is None else now
    con = cap.lines_db()
    try:
        for platform in ('prizepicks', 'underdog'):
            _, rows = cap.listed_now(con, platform, w.LISTED_MAX_AGE, now)
            for s in rows:
                t = w._ts(s['start_utc']).timestamp()
                if now < t <= now + NEAR_START_S:
                    return False
    finally:
        con.close()
    return True


def mark_interrupted(reason, now=None):
    """A c2 fit child that died (killed, timed out, crashed, worker or container restart) leaves 'running': turn it into a
    counted failure (backoff as any failure)."""
    fs = fit_state()
    if fs.get('state') != 'running':
        return False
    w._write_json(_state_path(), {'state': 'failed', 'failures': int(fs.get('failures') or 0) + 1,
                                  'failed_at': time.time() if now is None else now, 'reason': reason})
    count('timeout' if reason == 'timeout_kill' else 'interrupted', now)
    return True


def run_fit(read_maps_fn=None):
    """The c2 fit child (`python -m dota_cohort2 fit`): its own lock, admission, the learning-cycle lock, the cached 6-month
    maps (the cohort-1 cache; a DB read only when that copy is stale, read-only session), the lean fit, the bundle. The maps
    are dropped once the examples exist (lower peak; same numbers). -> status."""
    import gc
    t0 = time.time()
    st = {'started_at': now_iso(), 'cohort': COHORT, 'model_version': model_version()}
    own = w.try_lock(_fit_lock_path())
    if own is None:
        st['deferred'] = 'c2_fit_running'          # another c2 fit child holds the lock: its state is its own
        return _finish(st, t0)
    try:
        fs = fit_state()
        failures = int(fs.get('failures') or 0) if fs.get('state') in ('failed', 'deferred', 'running') else 0
        if fs.get('state') == 'running':
            failures += 1                          # we hold the lock, so that 'running' is a dead child: counted
        adm = w.admission(FIT_RESERVE_MB)
        st['admission'] = adm
        if not adm['allowed']:
            w._write_json(_state_path(), {'state': 'failed', 'failures': failures, 'failed_at': time.time(), 'reason': 'memory_admission'})
            st['refused'] = 'memory_admission'
            count('refused')
            return _finish(st, t0)
        hl = w.try_lock(w.heavy_lock_path())
        if hl is None:
            w._write_json(_state_path(), {'state': 'deferred', 'failures': failures, 'deferred_at': time.time(),
                                          'retry_at': time.time() + FIT_DEFER_S, 'reason': 'heavy_child_running'})
            st['deferred'] = 'heavy_child_running'
            count('deferred')
            return _finish(st, t0)
        try:
            w._write_json(_state_path(), {'state': 'running', 'started_at': time.time(), 'failures': failures, 'pid': os.getpid()})
            try:
                maps, read_at, cached = w.load_maps_cached(force=False, read=read_maps_fn)
                st['maps'] = {'count': len(maps), 'read_at': read_at, 'from_cache': cached}
                st['rss_after_maps_mb'] = w.rss_mb()[0]
                ex = lean_examples(timing(maps))
                st['rss_after_examples_mb'] = w.rss_mb()[0]
                del maps
                gc.collect()
                st['rss_after_drop_maps_mb'] = w.rss_mb()[0]
                bundle = bundle_from_examples(ex, st['model_version'])
                del ex
                fit_at = now_iso()
                rss, peak = w.rss_mb()
                timing_ = {'wall_s': round(time.time() - t0, 1), 'rss_mb': rss, 'peak_rss_mb': peak, 'maps': st['maps']['count']}
                fcon = forecasts_db()
                try:
                    save_bundle(bundle, fit_at, fcon, timing_)
                finally:
                    fcon.close()
                st['fit'] = {**timing_, 'artifact_id': bundle['artifact']['id'], 'examples': bundle['examples'],
                             'residual_rows': len(bundle['residuals']), 'report': bundle['report']}
                w._write_json(_state_path(), {'state': 'ok', 'ok_at': time.time(), 'failures': 0, 'artifact_id': bundle['artifact']['id']})
                count('ok')
            except Exception as e:
                st['error'] = cap.safe_error(e)
                w._write_json(_state_path(), {'state': 'failed', 'failures': failures + 1, 'failed_at': time.time(),
                                              'reason': type(e).__name__})
                count('failed')
        finally:
            w.unlock(hl)
        return _finish(st, t0)
    finally:
        w.unlock(own)                              # released after the final state is written (fit_lock_free reads it so)


def _finish(st, t0):
    st['wall_s'] = round(time.time() - t0, 1)
    st['rss_mb'], st['peak_rss_mb'] = w.rss_mb()
    st['finished_at'] = now_iso()
    st = json.loads(json.dumps(st, default=str))
    w._write_json(cap.journal_dir() / 'c2_fit_status.json', st)
    return st


def spawn_fit():
    """The c2 fit child: `nice -n 5` on top of the worker's 15, BELOW_NORMAL on Windows, stderr to c2_fit.log."""
    import shutil
    import subprocess
    import sys
    cmd = [sys.executable, '-m', 'dota_cohort2', 'fit']
    if os.name == 'posix' and shutil.which('nice'):
        cmd = ['nice', '-n', '5'] + cmd
    log = cap.journal_dir() / 'c2_fit.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.exists() and log.stat().st_size > 2_000_000:
        log.replace(log.with_suffix('.log.1'))
    fh = open(log, 'ab')
    try:
        return subprocess.Popen(cmd, cwd=str(w.BASE), stdout=subprocess.DEVNULL, stderr=fh, env=w._child_env(),
                                creationflags=getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0) if os.name == 'nt' else 0)
    finally:
        fh.close()


# --------------------------------------------------------------------------------------------------------- forecasts

def compact(forecast, state, resolution, fixture, prov, bundle, slim=False):
    """The cohort-1 body (dota_forecast_worker.compact, unchanged) with cohort 'c2' added to the identity; identity_key and id
    are recomputed, so a c2 forecast never shares an identity with a cohort-1 one."""
    from dota_projection import digest
    doc = w.compact(forecast, state, resolution, fixture, prov, bundle, slim)
    doc.pop('id', None)
    doc['identity'] = {**doc['identity'], 'cohort': COHORT}
    doc['identity_key'] = digest(doc['identity'])
    doc['kind'] = 'dota_prematch_forecast_c2_v1'
    doc['cohort'] = COHORT
    doc['provenance'] = {**doc['provenance'], 'timing': 'training and serving: every map at its series ended_at (reconstructed)'}
    if state.get('platform') == 'underdog':
        # amendment A1 settlement: Underdog's graded_by for this line as captured (None = not captured -> unknown_rule)
        doc['graded_by'] = state.get('graded_by')
    doc['id'] = digest(doc)
    return doc


def forecast_listed(st, listed, resolved, history, maps_by_id, maps_read_at, fixtures_read_at, now_fn=None, now=None):
    """Called by the cohort-1 pass (only when enabled()) after its own forecasts: the same listed offers, identities, History
    and fixtures (no extra database read, no alias write), projected with the c2 bundle into forecasts_c2.db. Never raises:
    a failure is counted in st['c2']."""
    from datetime import datetime, timezone
    from dota_projection_candidate import project
    out = {'written': 0, 'excluded': Counter(), 'skipped': Counter(), 'errors': Counter(), 'model_version': model_version()}
    st['c2'] = out
    try:
        bundle = load_bundle()
        if bundle is None or bundle.get('model_version') != out['model_version']:
            out['refused'] = 'no_bundle_for_this_model_version'
            return out
        out['artifact_id'] = bundle['artifact']['id']
        fcon = forecasts_db()
        try:
            slim = cap.db_bytes(FORECASTS_DB) > FORECAST_SOFT_BUDGET
            for s in listed:
                if s.get('variant', 'standard') != 'standard':
                    out['excluded']['adjusted_line_not_forecast'] += 1
                    continue
                if not w.stat_supported(s['stat']):
                    out['excluded']['unsupported_stat'] += 1
                    continue
                r = resolved.get(s['state_id']) or {'status': 'unmatched'}
                if r['status'] != 'matched':
                    out['excluded'][f"identity_{r['status']}"] += 1
                    w.withdraw(fcon, s, f"identity_{r['status']}")
                    continue
                fixture = r['fixture']
                made = datetime.now(timezone.utc) if now_fn is None else datetime.fromtimestamp(now_fn(), timezone.utc)
                made_at = made.isoformat()
                if not (made < w._ts(s['start_utc']) and made < w._ts(fixture['started_at'])
                        and (fixture.get('series_started_at') is None or made < w._ts(fixture['series_started_at']))):
                    out['excluded']['started'] += 1
                    continue
                try:
                    forecast = project(w.to_record(s, r), w.to_fixture(fixture), history, bundle, made_at)
                    prov = w.provenance(forecast, s, r, fixture, maps_by_id, maps_read_at, fixtures_read_at, bundle, made_at)
                    if not prov['all_inputs_before_made_at']:
                        out['excluded']['input_after_made_at'] += 1
                        w.withdraw(fcon, s, 'input_after_made_at')
                        continue
                    doc = compact(forecast, s, r, fixture, prov, bundle, slim)
                    if datetime.now(timezone.utc) >= w._ts(s['start_utc']) and now_fn is None:
                        out['excluded']['started'] += 1
                        continue
                    res = w.write_forecast(fcon, doc, now)
                    if res == 'written':
                        out['written'] += 1
                    else:
                        out['skipped'][res] += 1
                except ValueError as e:
                    out['excluded']['engine:' + str(e)[:60]] += 1
                    w.withdraw(fcon, s, 'engine')
                except Exception as e:
                    out['errors']['offer:' + type(e).__name__] += 1
        finally:
            fcon.close()
    except Exception as e:
        out['errors'][type(e).__name__] += 1
        out['failed'] = cap.safe_error(e)
    return out


def status():
    """Owner status block (only when enabled): fit state, last fit, journal counts."""
    try:
        con = forecasts_db()
        try:
            f = {'total': con.execute('SELECT count(*) FROM forecasts').fetchone()[0],
                 'by_platform': dict(con.execute('SELECT platform,count(*) FROM forecasts GROUP BY platform').fetchall()),
                 'last_made_at': con.execute('SELECT max(made_at) FROM forecasts').fetchone()[0],
                 'models': con.execute('SELECT count(*) FROM models').fetchone()[0]}
        finally:
            con.close()
    except Exception as e:
        f = {'error': cap.safe_error(e)}
    return {'cohort': COHORT, 'model_version': model_version(), 'fit_state': fit_state() or None,
            'fit_daily': daily(),
            'last_fit': w._read_json(cap.journal_dir() / 'c2_fit_status.json'), 'forecasts': f,
            'bytes': cap.db_bytes(FORECASTS_DB)}


WALL_EXIT = 72                         # the c2 fit child's exit code when its own wall clock stops it


def start_wall_clock(limit_s=None, exit=os._exit):
    """The child's own wall-clock stop at FIT_TIMEOUT: a child orphaned by a killed worker has no supervisor to stop it, so
    it stops itself (its lock is released with the process; the 'running' state is then stale and counted). -> the timer."""
    import threading
    t = threading.Timer(FIT_TIMEOUT if limit_s is None else limit_s, lambda: exit(WALL_EXIT))
    t.daemon = True
    t.start()
    return t


def entry(argv, oom_path='/proc/self/oom_score_adj'):
    """`python -m dota_cohort2 fit`: first in line for the OOM killer, a resident-size watcher at MAX_RSS_MB, its own wall
    clock at FIT_TIMEOUT, one c2 fit."""
    if argv != ['fit']:
        raise SystemExit('usage: python -m dota_cohort2 fit')
    w.prefer_oom_kill(oom_path)
    w.MAX_RSS_MB = MAX_RSS_MB            # this child process only: the watcher's cap
    w._CHILD['on'] = True
    w.start_watch()
    start_wall_clock()
    return run_fit()


if __name__ == '__main__':
    import sys
    print(json.dumps(entry(sys.argv[1:]), indent=1, default=str))
