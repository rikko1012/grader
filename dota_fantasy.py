"""dota_fantasy.py - Underdog Dota "Fantasy Points in Games 1+2" forecasts from the JOINT distribution of kills, assists, deaths
and last hits (research / shadow only: never a letter, a stake, a Lean or a slip; release_allowed is always False).

Scoring: dota_history.UD_FANTASY (formula_version ud-dota-fp-1, owner + official Underdog help-centre page, identical weights):
per map FP = 3*kills + 2*assists - 1*deaths + 0.02*last_hits. Totals are kept on an exact integer grid of 2 cents (one unit =
one last hit = 0.02 FP; one kill = 150 units), so a total equal to the line is an exact tie (p_push), which Underdog voids
(help centre articles/8974260: "In the event of a tied projection, that projection will be voided"). PrizePicks Dota fantasy scoring is
not confirmed: no PrizePicks fantasy line is forecast.

Model (dota-fantasy-1):
- Marginal means. Kills / assists / deaths per map: the engine's own fitted artifact (dota_projection_fit.predict_map, unchanged).
  Last hits per map: a Poisson quasi-likelihood ridge GLM (the engine's own fitting rule, one target) on the player's last-hit
  history over the engine's own window (History.before: 40 maps, 183 days, available before the forecast, own series excluded)
  and role; fitted only on series before the engine's holdout boundary.
- Dependence. Each pooled out-of-sample (series, player) group contributes its OWN four residuals on BOTH maps together (an
  empirical copula): K/A/D as the engine's Poisson PIT intervals mapped through Poisson(base) cells, last hits as the PIT
  mid-point under a negative binomial (dispersion fitted on the training rows) mapped through NB(base). Shared game length,
  team kills and opponent kills move the four stats of one map together; the pairing keeps that co-movement, and keeps
  map-to-map dependence. The fantasy total of a group is 3K + 2A - D + 0.02LH summed over its maps; groups are mixed with the
  engine's equal-series weights, then tilted to the mean of the four marginal means (the engine's unbiased-mean rule).
- independent_pmf() is the comparison baseline only: the same groups, marginals and tilt, with the four stats combined as if
  independent (product of their per-stat two-map marginals). Its summary is frozen beside each forecast
  ('independence_baseline', with the history baseline 'history_baseline') so DOTA-FAN-1's comparators stay computable after a
  refit; it is never a forecast and never shown.
Probabilities are conditional on both scoped maps being played (p_void is reported apart, as for the other Dota stats).

Nothing in this module is imported by a member request. The capture worker (dota_forecast_worker) calls it only when
SCOUT_DOTA_FANTASY_FORECAST=1, writing to its own append-only journal fantasy.db (never forecasts.db).
"""
import hashlib
import json
import math
import os
from pathlib import Path

import numpy as np

import dota_history

FLAG = 'SCOUT_DOTA_FANTASY_FORECAST'
VERSION = 'dota-fantasy-1'
FORMULA = dota_history.UD_FANTASY
UNIT_CENTS = 2                       # one grid unit = 2 cents = one last hit
POINT_UNITS = 50                     # one fantasy point = 50 units
MAPS = (1, 2)
MIN_LH_MAPS = 5                      # last-hit history needed (the engine's own minimum sample)
RECENT = 10
LH_ALPHA = 20.0
MIN_RESIDUAL_SERIES = 10             # = dota_projection_fit.MIN_RESIDUAL_SERIES
LH_KEYS = ('lh_mean', 'lh_recent', 'lh_per_min', 'duration_mean', 'lh_maps', 'role_1', 'role_2', 'role_3', 'role_4', 'role_5')
SETTINGS = {'lh_glm': 'poisson quasi-likelihood ridge, alpha 20, z-scored features + missing indicators',
            'lh_window': 'History.before (40 maps, 183 days, available before as_of, own series excluded)',
            'lh_residual': 'negative binomial PIT mid-point, dispersion by moments on the training rows',
            'kad_residual': 'engine Poisson PIT interval cells (dota_projection_fit.map_interval)',
            'pool': 'out-of-sample (series, player) groups complete on maps 1 and 2, role pool when >= 10 series',
            'weights': 'equal per series (engine bootstrap)', 'tilt': 'exponential tilt to the sum of marginal means',
            'grid': '2 cents', 'maps': [1, 2]}
BASE = Path(__file__).resolve().parent
# gradecore/dota_protocol/FANTASY_EVAL_PROTOCOL.md (DOTA-FAN-1 revision 2), registered 2026-12-03 before any fantasy forecast
# existed; supersedes revision 1 (sha256 c359510950714d87e1c2f4584145dfa914e24e144bbf4ab562929269cd6d3899).
PROTOCOL = 'DOTA-FAN-1'
PROTOCOL_REVISION = 2
PROTOCOL_SHA256 = '03d96960ac9c8defb6141967ec3ed82197bf448512f00fa85c815fba820b7f88'


def enabled():
    """SCOUT_DOTA_FANTASY_FORECAST=1 (default off). Off: the worker never reads last hits and never opens fantasy.db."""
    return os.environ.get(FLAG) == '1'


def model_version(engine_version):
    """dota-fantasy-1 + sha256 of this module, the engine's model version (its code + fit settings), the scoring formula and
    the settings: any change starts a new fantasy cohort."""
    h = hashlib.sha256()
    h.update((BASE / 'dota_fantasy.py').read_bytes().replace(b'\r\n', b'\n'))
    h.update(str(engine_version).encode())
    h.update(json.dumps(FORMULA.provenance(), sort_keys=True).encode())
    h.update(json.dumps(SETTINGS, sort_keys=True).encode())
    return f'{VERSION}+{h.hexdigest()[:12]}'


def supported(state):
    """-> None when this worker forecasts the offer state, else the exclusion reason."""
    stat = str(state.get('stat') or '')
    if 'fantasy' not in stat.casefold():
        return 'not_fantasy'
    if state.get('platform') != 'underdog':
        return 'fantasy_scoring_unconfirmed'          # PrizePicks Dota fantasy scoring is not confirmed
    if state.get('variant', 'standard') != 'standard':
        return 'adjusted_line_not_forecast'
    if dota_history.scope_numbers(str(state.get('scope') or '')) != list(MAPS):
        return 'scope_not_maps_1_2'
    return None


# ------------------------------------------------------------------------------------------------------------ scoring

def map_cents(kills, assists, deaths, last_hits):
    """One map's fantasy points in integer cents (dota_history.ud_fantasy_cents), None when any stat is missing."""
    return dota_history.ud_fantasy_cents(kills, deaths, assists, last_hits)


def line_cents(line):
    return int(round(float(line) * 100))


RESCHEDULE_VOID_S = 36 * 3600         # Underdog: a new start more than 36 hours after the original scheduled start voids


def _ts(v):
    from datetime import datetime, timezone
    t = datetime.fromisoformat(str(v).replace('Z', '+00:00').replace(' ', 'T'))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def observed_result(forecast, games, lh_index, series):
    """Outcome of a frozen fantasy forecast from stored DLTV results under Underdog's own void rules (a research outcome, not a
    platform settlement record). DOTA-FAN-1 section 2.

    games: map dicts of the forecast's DLTV series (engine shape). lh_index: {(map_id, player_id): last_hits}. series: the DLTV
    series record {'status', 'started_at', 'score1', 'score2', 'map_starts': {number: games.started_at}, optional 'forfeit'}
    (None: no record yet -> pending). -> None while pending, else a dict with 'result' (over / under / void / None) and
    'status', checked in this order:
      void_started_before_made_at  the actual start (map 1's games.started_at, else series.started_at) is at or before made_at
                                   (Underdog: "Any picks used after the start of a game/event will be graded as a Void");
      void_rescheduled_36h         the actual start is more than 36 h after the offer's start_utc frozen in the forecast;
      void_forfeit                 only where the record marks a forfeit (DLTV has no such marker today);
      unknown_possible_forfeit     the series score counts a scoped map that has no scoreboard (a forfeit or a missing scrape:
                                   DLTV cannot tell) - never scored;
      void_map_not_played          the series ended before map 2;
      dnp_or_standin               a full scoreboard on a scoped map without the player ("must play in all games/maps");
      unknown                      a stat is missing;
      void_tie                     the total equals the line to the cent (Underdog: "a tied projection will be voided");
      observed_stat_only           over / under."""
    if not series or series.get('status') != 'finished':
        return None
    sid = str(forecast['dltv']['series_id'])
    pid = str(forecast['dltv']['player_id'])
    series_games = [g for g in games if str(g['series_id']) == sid]
    starts = series.get('map_starts') or {}
    actual = starts.get(1) or starts.get('1') or series.get('started_at')
    if actual is None:
        return {'result': None, 'status': 'unknown', 'reason': 'series_start_unavailable'}
    if _ts(actual) <= _ts(forecast['made_at']):
        return {'result': 'void', 'status': 'void_started_before_made_at', 'actual_start': actual}
    if (_ts(actual) - _ts(forecast['start_utc'])).total_seconds() > RESCHEDULE_VOID_S:
        return {'result': 'void', 'status': 'void_rescheduled_36h', 'actual_start': actual}
    if series.get('forfeit') is True:
        return {'result': 'void', 'status': 'void_forfeit'}
    scoped = {g['number']: g for g in series_games if g['number'] in MAPS}
    score = [series.get('score1'), series.get('score2')]
    played = sum(score) if all(_num(x) for x in score) else None
    if played is not None and any(m <= played and m not in scoped for m in MAPS):
        return {'result': None, 'status': 'unknown_possible_forfeit', 'maps_scored': played, 'maps_recorded': sorted(scoped)}
    if set(scoped) != set(MAPS):
        if played is not None and played < max(MAPS):
            return {'result': 'void', 'status': 'void_map_not_played', 'maps_played': played}
        return {'result': None, 'status': 'unknown', 'reason': 'scoped_map_missing'}
    total = 0
    for m in MAPS:
        g = scoped[m]
        me = [p for p in g['players'] if str(p.get('player_id')) == pid]
        if not me:
            return {'result': 'void', 'status': 'dnp_or_standin'} if len(g['players']) >= 10 else                 {'result': None, 'status': 'unknown', 'reason': 'partial_scoreboard'}
        p = me[0]
        c = map_cents(p.get('kills'), p.get('assists'), p.get('deaths'), lh_index.get((g['map_id'], p['player_id'])))
        if c is None:
            return {'result': None, 'status': 'unknown', 'reason': 'stat_missing'}
        total += c
    line = line_cents(forecast['identity']['line'])
    out = {'actual': dota_history.fantasy_value(total), 'actual_cents': total, 'formula_version': FORMULA.formula_version}
    if total == line:
        return {**out, 'result': 'void', 'status': 'void_tie'}
    return {**out, 'result': 'over' if total > line else 'under', 'status': 'observed_stat_only'}


# ------------------------------------------------------------------------------------------------------------ last hits

def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def lh_features(rows, role, lh_of):
    """Last-hit features from the player's History.before rows (most recent first). lh_of(row) -> last hits or None."""
    vals, per_min, dur = [], [], []
    for r in rows:
        lh = lh_of(r)
        d = r.get('duration')
        if _num(d) and d > 0:
            dur.append(d)
        if not _num(lh) or lh < 0:
            continue
        vals.append(lh)
        if _num(d) and d > 0:
            per_min.append(lh * 60.0 / d)
    out = {'lh_mean': sum(vals) / len(vals) if vals else None,
           'lh_recent': sum(vals[:RECENT]) / len(vals[:RECENT]) if vals else None,
           'lh_per_min': sum(per_min) / len(per_min) if per_min else None,
           'duration_mean': sum(dur) / len(dur) if dur else None, 'lh_maps': len(vals)}
    for k in range(1, 6):
        out[f'role_{k}'] = 1.0 if role == k else 0.0
    return out


def fit_glm(features, y, alpha=LH_ALPHA):
    """One-target Poisson quasi-likelihood ridge (the engine's fit() rule): z-scored features, median fill, missing indicators,
    unpenalised intercept, damped Newton steps. -> model dict."""
    if len(features) < 50:
        raise ValueError('at least 50 last-hit examples required')
    keys = list(LH_KEYS)
    raw = np.array([[f.get(k) if _num(f.get(k)) else np.nan for k in keys] for f in features], float)
    med = np.array([np.median(c[np.isfinite(c)]) if np.isfinite(c).any() else 0.0 for c in raw.T])
    filled = np.where(np.isfinite(raw), raw, med)
    scale = np.std(filled, axis=0)
    scale[scale < 1e-8] = 1.0
    x = np.column_stack([np.ones(len(raw)), (filled - med) / scale, ~np.isfinite(raw)])
    y = np.asarray(y, float)
    if not np.isfinite(y).all() or (y < 0).any():
        raise ValueError('invalid last-hit targets')
    pen = np.eye(x.shape[1]) * alpha
    pen[0, 0] = 0
    beta = np.zeros(x.shape[1])
    beta[0] = math.log(max(float(y.mean()), 1e-6))
    for _ in range(60):
        eta = np.clip(x @ beta, -15, 9)
        mu = np.exp(eta)
        grad = x.T @ (mu - y) + pen @ beta
        hess = x.T @ (mu[:, None] * x) + pen
        delta = np.linalg.solve(hess, grad)
        obj = float(np.sum(mu - y * eta) + .5 * beta @ pen @ beta)
        step = 1.0
        while step > 1e-6:
            prop = beta - step * delta
            pe = x @ prop
            if np.max(pe) < 12 and float(np.sum(np.exp(pe) - y * pe) + .5 * prop @ pen @ prop) <= obj + 1e-8:
                break
            step *= .5
        beta = beta - step * delta
        if np.max(np.abs(step * delta)) < 1e-7:
            break
    mu = np.exp(np.clip(x @ beta, -15, 9))
    return {'keys': keys, 'median': med.tolist(), 'scale': scale.tolist(), 'coefficients': beta.tolist(), 'alpha': alpha,
            'nb_size': nb_size(mu, y), 'rows': len(y)}


def predict_lh(model, feats):
    keys = model['keys']
    missing = np.array([not _num(feats.get(k)) for k in keys])
    raw = np.array([feats[k] if not missing[i] else model['median'][i] for i, k in enumerate(keys)], float)
    x = np.r_[1.0, (raw - np.array(model['median'])) / np.array(model['scale']), missing]
    log = float(x @ np.array(model['coefficients']))
    if not math.isfinite(log) or log > math.log(5000):
        raise ValueError('out-of-domain last-hit projection')
    return math.exp(log)


def nb_size(mu, y):
    """Negative-binomial size r by moments: Var = mu + mu^2 / r (bounded to [0.5, 1e5])."""
    mu = np.asarray(mu, float)
    y = np.asarray(y, float)
    excess = float(np.sum((y - mu) ** 2 - mu))
    if excess <= 0:
        return 1e5
    return float(min(max(float(np.sum(mu ** 2)) / excess, 0.5), 1e5))


def nb_cdf(mu, r, kmax):
    """[F(0), ..., F(kmax)] of NB(mean mu, size r), log space."""
    mu = max(float(mu), 1e-9)
    k = np.arange(kmax + 1, dtype=float)
    p = r / (r + mu)
    lg = np.array([math.lgamma(v + r) - math.lgamma(v + 1) for v in k]) - math.lgamma(r)
    logpmf = lg + r * math.log(p) + k * math.log1p(-p)
    cdf = np.cumsum(np.exp(logpmf - logpmf.max()) * math.exp(logpmf.max()))
    return np.minimum(cdf, 1.0)


def _nb_kmax(mu, r):
    sd = math.sqrt(mu + mu * mu / r)
    return int(mu + 12 * sd + 25)


def lh_pit(y, pred, r):
    """Mid-point of the randomised PIT interval [F(y-1), F(y)] of last hits y under NB(pred, r)."""
    y = max(int(round(y)), 0)
    cdf = nb_cdf(pred, r, max(y, 1))
    lo = cdf[y - 1] if y > 0 else 0.0
    return float((lo + cdf[y]) / 2)


def lh_quantiles(base, r, u):
    """Last-hit counts at PIT values u under NB(base, r) (the smallest k with F(k) >= u)."""
    cdf = nb_cdf(base, r, _nb_kmax(base, r))
    cdf[-1] = 1.0
    return np.searchsorted(cdf, np.asarray(u, float) - 1e-12, side='left')


# ------------------------------------------------------------------------------------------------------------ residual groups

def residual_rows(examples, lh_target, lh_pred, r):
    """Compact out-of-sample rows: one per (series, map, player) with its K/A/D targets + predictions and its last-hit PIT."""
    from dota_projection_fit import pit_interval
    out = []
    for e, y, p in zip(examples, lh_target, lh_pred):
        if y is None or p is None:
            continue
        kad = [pit_interval(e['target'][i], max(e['prediction'][i], 1e-6)) for i in range(3)]
        out.append({'series_id': str(e['series_id']), 'number': e['number'], 'player_id': str(e['player_id']),
                    'role': e['role'], 'available_at': e['available_at'], 'kad_pit': [list(x) for x in kad],
                    'lh_u': lh_pit(y, p, r)})
    return out


def pool(rows, as_of, role=None, exclude_series=None):
    """Complete (series, player) groups on maps 1 and 2 from rows available before as_of (never the forecast's own series);
    the player's role pool when it has at least MIN_RESIDUAL_SERIES series (dota_projection_fit.residual_groups rule).
    -> (arrays, pool name)."""
    from dota_projection import timestamp
    at = timestamp(as_of)
    groups = {}
    for x in rows:
        if timestamp(x['available_at']) >= at or (exclude_series is not None and x['series_id'] == str(exclude_series)):
            continue
        groups.setdefault((x['series_id'], x['player_id']), {})[x['number']] = x
    complete = [g for g in groups.values() if all(m in g for m in MAPS)]
    name = 'all_roles'
    if role is not None:
        same = [g for g in complete if g[MAPS[0]]['role'] == role]
        if len({g[MAPS[0]]['series_id'] for g in same}) >= MIN_RESIDUAL_SERIES:
            complete, name = same, 'role'
    return arrays(complete), name


def arrays(groups):
    """Groups -> {'lo','hi': (G, M, 3), 'u': (G, M), 'w': (G,), 'series': (G,)} with the engine's equal-series weights."""
    sids = [g[MAPS[0]]['series_id'] for g in groups]
    counts = {}
    for s in sids:
        counts[s] = counts.get(s, 0) + 1
    n = len(counts)
    lo = np.array([[[g[m]['kad_pit'][i][0] for i in range(3)] for m in MAPS] for g in groups], float).reshape(len(groups), len(MAPS), 3)
    hi = np.array([[[g[m]['kad_pit'][i][1] for i in range(3)] for m in MAPS] for g in groups], float).reshape(len(groups), len(MAPS), 3)
    u = np.array([[g[m]['lh_u'] for m in MAPS] for g in groups], float).reshape(len(groups), len(MAPS))
    w = np.array([1.0 / (n * counts[s]) for s in sids], float)
    return {'lo': lo, 'hi': hi, 'u': u, 'w': w, 'series': np.array(sids, dtype=object), 'series_n': n}


def cells(lo, hi, cdf):
    """dota_projection_fit.map_interval for many intervals at once -> (G, K) count PMFs (same cell rule)."""
    c = np.asarray(cdf, float).copy()
    c[-1] = 1.0
    prev = np.r_[0.0, c[:-1]]
    lo = np.asarray(lo, float)[:, None]
    hi = np.asarray(hi, float)[:, None]
    width = hi - lo
    with np.errstate(divide='ignore', invalid='ignore'):
        share = np.clip(np.minimum(hi, c[None, :]) - np.maximum(lo, prev[None, :]), 0, None) / width
    point = (width[:, 0] <= 1e-12)
    if point.any():
        first = np.argmax(c[None, :] >= lo[point], axis=1)
        share[point] = 0.0
        share[np.where(point)[0], first] = 1.0
    return share


# ------------------------------------------------------------------------------------------------------------ distributions

def _stat_cells(base3, arr):
    from dota_projection_fit import poisson_cdf, _support
    G, M = arr['u'].shape
    out = []
    for i in range(3):
        cdf = poisson_cdf(base3[i], _support(base3[i]))
        c = cells(arr['lo'][:, :, i].ravel(), arr['hi'][:, :, i].ravel(), cdf)
        out.append(c.reshape(G, M, -1))
    return out


def _place(pmf_rows, mult):
    """(R, K) count PMFs -> (R, |mult|*(K-1)+1) point PMFs of mult*k (mult < 0: reversed, offset -|mult|*(K-1))."""
    R, K = pmf_rows.shape
    a = abs(mult)
    out = np.zeros((R, a * (K - 1) + 1))
    out[:, ::a] = pmf_rows
    if mult < 0:
        out = out[:, ::-1]
    return out, (-(a * (K - 1)) if mult < 0 else 0)


def _fft_product(factors):
    """Convolve a list of (R, L_j) arrays row by row -> (R, sum(L_j)-n+1)."""
    total = sum(f.shape[1] for f in factors) - len(factors) + 1
    n = 1 << (total - 1).bit_length()
    acc = None
    for f in factors:
        spec = np.fft.rfft(f, n, axis=1)
        acc = spec if acc is None else acc * spec
    out = np.fft.irfft(acc, n, axis=1)[:, :total]
    out[out < 0] = 0.0
    return out


WEIGHTS = (('kills', 0), ('assists', 1), ('deaths', 2))


def _points_mult():
    w = {k: FORMULA[k] for k, _ in WEIGHTS}
    if any(float(v) != int(v) for v in w.values()):
        raise ValueError('K/A/D weights must be whole points')
    return [int(w[k]) for k, _ in WEIGHTS]


def _lh_units():
    u = FORMULA['last_hits'] * 100 / UNIT_CENTS
    if abs(u - round(u)) > 1e-9:
        raise ValueError('last-hit weight is not on the 2-cent grid')
    return int(round(u))


def joint_pmf(base3, lh_base, r, arr):
    """The fantasy-total PMF on the unit grid -> (offset_units, pmf). Each group keeps its own K/A/D/LH residuals on both maps."""
    mult = _points_mult()
    stat = _stat_cells(base3, arr)
    G, M = arr['u'].shape
    factors, off_pts = [], 0
    for i in range(3):
        for m in range(M):
            f, o = _place(stat[i][:, m, :], mult[i])
            factors.append(f)
            off_pts += o
    pts = _fft_product(factors)                                   # (G, L) PMF of 3K+2A-D over both maps
    lh = lh_quantiles(lh_base, r, arr['u'].ravel()).reshape(G, M).sum(axis=1) * _lh_units()
    lo_units = off_pts * POINT_UNITS + int(lh.min())
    idx = (np.arange(pts.shape[1])[None, :] + off_pts) * POINT_UNITS + lh[:, None] - lo_units
    pmf = np.bincount(idx.ravel(), weights=(arr['w'][:, None] * pts).ravel())
    return lo_units, pmf / pmf.sum()


def independent_pmf(base3, lh_base, r, arr):
    """Baseline only: the same per-stat two-map marginals (same pool, same weights) combined as if K, A, D and LH were
    independent of one another. -> (offset_units, pmf)."""
    mult = _points_mult()
    stat = _stat_cells(base3, arr)
    G, M = arr['u'].shape
    total_pts, off_pts = None, 0
    for i in range(3):
        per_group = _fft_product([stat[i][:, m, :] for m in range(M)])          # this stat's two-map total per group
        marginal = (arr['w'][:, None] * per_group).sum(axis=0, keepdims=True)
        placed, o = _place(marginal, mult[i])
        off_pts += o
        total_pts = placed if total_pts is None else _fft_product([total_pts, placed])
    pts = total_pts[0]
    lh = lh_quantiles(lh_base, r, arr['u'].ravel()).reshape(G, M).sum(axis=1) * _lh_units()
    lh_lo = int(lh.min())
    lh_pmf = np.bincount(lh - lh_lo, weights=arr['w'])
    pts_units = np.zeros((len(pts) - 1) * POINT_UNITS + 1)
    pts_units[::POINT_UNITS] = pts
    pmf = _fft_product([pts_units[None, :], lh_pmf[None, :]])[0]
    return off_pts * POINT_UNITS + lh_lo, pmf / pmf.sum()


def tilt(offset, pmf, target_units):
    """Exponential tilt p_k exp(t k) to the target mean (shape kept; dota_projection_fit.tilt_to_mean on the unit grid)."""
    k = np.arange(len(pmf), dtype=float) + offset
    nz = pmf > 0
    if not nz.any():
        return pmf
    kmin, kmax = k[nz].min(), k[nz].max()
    if target_units <= kmin or target_units >= kmax:
        return pmf
    span = kmax - kmin
    logp = np.where(nz, np.log(np.where(nz, pmf, 1.0)), -np.inf)
    z = (k - kmin) / span

    def mean(t):
        e = logp + t * z
        e = e - e[nz].max()
        w = np.exp(e)
        return float((k * w).sum() / w.sum()), w
    lo, hi = -60.0, 60.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if mean(mid)[0] < target_units:
            lo = mid
        else:
            hi = mid
    w = mean((lo + hi) / 2)[1]
    return w / w.sum()


def summary(offset, pmf, line):
    """p_over / p_under / p_push at the line (exact cents), mean, median and the 80% range, in fantasy points."""
    units = np.arange(len(pmf)) + offset
    cents = units * UNIT_CENTS
    lc = line_cents(line)
    cdf = np.cumsum(pmf)

    def q(p):
        return float(units[min(int(np.searchsorted(cdf, p - 1e-12)), len(units) - 1)] * UNIT_CENTS / 100)
    return {'p_over': float(pmf[cents > lc].sum()), 'p_under': float(pmf[cents < lc].sum()),
            'p_push': float(pmf[cents == lc].sum()), 'projection': float((units * pmf).sum() * UNIT_CENTS / 100),
            'median': q(.5), 'range80': [q(.1), q(.9)]}


def target_units(base3, lh_base):
    mult = _points_mult()
    pts = sum(mult[i] * base3[i] for i in range(3)) * len(MAPS)
    return pts * POINT_UNITS + lh_base * len(MAPS) * _lh_units()


def distribution(base3, lh_base, r, arr, line, model='joint'):
    if arr['series_n'] < MIN_RESIDUAL_SERIES:
        raise ValueError('too few complete out-of-sample series for uncertainty')
    off, pmf = (joint_pmf if model == 'joint' else independent_pmf)(base3, lh_base, r, arr)
    pmf = tilt(off, pmf, target_units(base3, lh_base))
    return {**summary(off, pmf, line), 'base_projection': target_units(base3, lh_base) * UNIT_CENTS / 100}, (off, pmf)


# ------------------------------------------------------------------------------------------------------------ fit (worker)

def lh_index_from_rows(rows):
    """[(map_id, player_id, last_hits)] -> {(map_id, player_id): last_hits} (player ids as stored in the engine's maps)."""
    return {(int(m), int(p)): (int(v) if v is not None else None) for m, p, v in rows if m is not None and p is not None}


def _row_lh(lh_index):
    return lambda row: lh_index.get((row.get('map_id'), row.get('player_id')))


def fit(history, maps, lh_index, kad_bundle):
    """The fantasy bundle for one engine artifact: the last-hit GLM fitted on (player, map) rows of series before the engine's
    holdout boundary, and the engine's own holdout examples (its residuals) joined with their out-of-sample last-hit PIT."""
    from dota_projection import timestamp, ROLE_NAMES
    boundary = timestamp(kad_bundle['report']['boundary'])
    row_lh = _row_lh(lh_index)
    feats, ys = [], []
    for g in sorted(maps, key=lambda g: timestamp(g['started_at'])):
        if timestamp(g['started_at']) >= boundary or max(timestamp(g['ended_at']), timestamp(g['observed_at'])) >= boundary:
            continue
        for p in g['players']:
            y = lh_index.get((g['map_id'], p.get('player_id')))
            if p.get('role') not in ROLE_NAMES or not p.get('player_id') or not _num(y):
                continue
            rows = history.before(history.players[p['player_id']], g['started_at'], exclude_series=g['series_id'])
            f = lh_features(rows, p['role'], row_lh)
            if f['lh_maps'] < MIN_LH_MAPS:
                continue
            feats.append(f)
            ys.append(y)
    model = fit_glm(feats, ys)
    examples, targets, preds = [], [], []
    for e in kad_bundle['residuals']:
        role = (e.get('facts') or {}).get('values', {}).get('role')
        y = lh_index.get((e['map_id'], e['player_id']))
        rows = history.before(history.players[e['player_id']], e['started_at'], exclude_series=e['series_id'])
        f = lh_features(rows, role, row_lh)
        try:
            p = predict_lh(model, f) if f['lh_maps'] >= MIN_LH_MAPS else None
        except ValueError:
            p = None
        examples.append({**{k: e[k] for k in ('series_id', 'number', 'player_id', 'available_at', 'target', 'prediction')},
                         'role': role})
        targets.append(y if _num(y) else None)
        preds.append(p)
    rows = residual_rows(examples, targets, preds, model['nb_size'])
    from dota_projection import digest
    body = {'version': VERSION, 'formula': FORMULA.provenance(), 'lh_model': model, 'residual_rows': rows,
            'kad_artifact_id': kad_bundle['artifact']['id'], 'boundary': boundary.isoformat(),
            'lh_trained_through': boundary.isoformat(), 'settings': SETTINGS}
    body['id'] = digest(body)
    return body


HISTORY_MAPS = 10
HISTORY_SD_FLOOR = 5.0


def history_baseline(rows, lh_of, line):
    """DOTA-FAN-1's diagnostic history comparator, frozen at made_at: the player's fantasy points on the last HISTORY_MAPS maps
    of rows (History.before: available before made_at, 183 days, own series excluded, most recent first) with all four stats;
    Normal(mean = 2 x per-map mean, sd = max(sqrt(2) x sample sd, 5)). Continuous: no tie mass."""
    from statistics import NormalDist
    pts, ids = [], []
    for row in rows:
        c = map_cents(row.get('kills'), row.get('assists'), row.get('deaths'), lh_of(row))
        if c is None:
            continue
        pts.append(c / 100)
        ids.append(row.get('map_id'))
        if len(pts) == HISTORY_MAPS:
            break
    n = len(pts)
    if n < 2:
        return {'n': n, 'map_ids': ids, 'normal_mean': None, 'normal_sd': None, 'p_over': None, 'p_under': None}
    mean = sum(pts) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in pts) / (n - 1))
    nm, ns = 2 * mean, max(math.sqrt(2) * sd, HISTORY_SD_FLOOR)
    p_under = NormalDist(nm, ns).cdf(float(line))
    return {'n': n, 'map_ids': ids, 'per_map_mean': mean, 'per_map_sd': sd, 'normal_mean': nm, 'normal_sd': ns,
            'p_over': 1 - p_under, 'p_under': p_under}


def project(record, fixture, history, kad_bundle, fbundle, as_of, lh_index):
    """One fantasy forecast (the engine project()'s roster and timing checks, then the joint distribution). Raises ValueError
    like the engine when the fixture, roster, history or residual pool is not good enough."""
    from dota_projection import timestamp, digest
    from dota_projection_fit import predict_map
    from dota_projection_candidate import offered_sides
    at = timestamp(as_of)
    start = timestamp(record['event']['start_utc'])
    if at >= start or abs((timestamp(fixture['started_at']) - start).total_seconds()) > 900:
        raise ValueError('started or unmatched fixture')
    pid = record['player'].get('source_id')
    players = fixture['players']
    found = [p for p in players if str(p['player_id']) == str(pid)]
    if len(found) != 1 or len(players) != 10 or len({p['player_id'] for p in players}) != 10:
        raise ValueError('complete unique roster required')
    p = found[0]
    own = [q for q in players if q['team_id'] == p['team_id']]
    opp = [q for q in players if q['team_id'] != p['team_id']]
    if len(own) != 5 or len(opp) != 5 or len({q['team_id'] for q in opp}) != 1:
        raise ValueError('invalid opposing team')
    if any(q.get('role') not in range(1, 6) for q in players):
        raise ValueError('roster roles unavailable')
    if timestamp(fixture['observed_at']) > at:
        raise ValueError('future roster')
    if dota_history.scope_numbers(record['market']['period']) != list(MAPS):
        raise ValueError('unsupported fantasy scope')
    sides = offered_sides(record)
    if not sides:
        raise ValueError('no side offered')
    pre = lambda q: {k: v for k, v in q.items() if k not in ('hero_id', 'hero', 'lane', 'lane_confirmed')}
    facts = history.features(pre(p), list(map(pre, own)), list(map(pre, opp)), as_of, fixture['series_id'])
    if facts['sample_maps'] < 5:
        raise ValueError('insufficient player history')
    art = kad_bundle['artifact']
    if at <= timestamp(art['trained_through']) or at <= timestamp(fbundle['lh_trained_through']):
        raise ValueError('model trained after forecast')
    if fbundle['kad_artifact_id'] != art['id']:
        raise ValueError('fantasy bundle belongs to another engine artifact')
    base3 = predict_map(art, facts)
    rows = history.before(history.players[p['player_id']], as_of, exclude_series=fixture['series_id'])
    lf = lh_features(rows, p['role'], _row_lh(lh_index))
    if lf['lh_maps'] < MIN_LH_MAPS:
        raise ValueError('insufficient last-hit history')
    lh_base = predict_lh(fbundle['lh_model'], lf)
    arr, pool_name = pool(fbundle['residual_rows'], as_of, p['role'], fixture['series_id'])
    r = fbundle['lh_model']['nb_size']
    dist, _ = distribution(base3, lh_base, r, arr, record['offer']['line'])
    ind, _ = distribution(base3, lh_base, r, arr, record['offer']['line'], model='independent')
    played = history.map_played_probability({q['team_id'] for q in players}, fixture.get('best_of'), list(MAPS), as_of,
                                            fixture['series_id'])
    out = {**dist, 'p_void': None if played['p_played'] is None else 1 - played['p_played'], 'void_basis': played,
           'probabilities': 'conditional_on_all_scoped_maps_played', 'made_at': at.isoformat(),
           'source_series_id': fixture['series_id'], 'source_player_id': p['player_id'],
           'components': {'per_map_means': {'kills': base3[0], 'assists': base3[1], 'deaths': base3[2], 'last_hits': lh_base},
                          'lh_features': lf, 'lh_nb_size': r},
           'independence_baseline': {'model': 'independent', **{k: ind[k] for k in
                                     ('p_over', 'p_under', 'p_push', 'projection', 'median', 'range80')}},
           'history_baseline': history_baseline(rows, _row_lh(lh_index), record['offer']['line']),
           'residual_series': arr['series_n'], 'residual_pool': pool_name,
           'residual_kind': 'joint_paired_kadlh_two_maps (empirical copula)', 'sides': list(sides),
           'facts': facts, 'release_allowed': False}
    out['id'] = digest({k: v for k, v in out.items() if k != 'facts'})
    return out
