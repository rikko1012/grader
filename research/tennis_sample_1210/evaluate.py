"""tennis-sample-1210: frozen evaluation of two tennis small-sample candidates (pre-registered in
sports/research/TENNIS_SAMPLE_1210.md - read that first; this file implements it and nothing else).

python -m sports.research.tennis_sample_1210 <raw dir of the admin export pages> [out.json] [--dry]

--dry replaces every outcome by a seeded coin flip (debugging only: no real result is read or printed).
Read only: it reads the paged GET /api/sports/admin/expansion/results?sport=tennis export saved on disk.
"""
from __future__ import annotations

import glob
import gzip
import json
import math
import random
import sys
from collections import Counter, defaultdict

from gradecore import payouts, policy
from sports import expansion_thin_tennis as tt
from sports.expansion_forecasts import tennis_full_support

TRAIN_END = '2026-12-01T00:00:00Z'          # train: start < TRAIN_END
HOLD_END = '2026-12-10T00:00:00Z'           # holdout: TRAIN_END <= start < HOLD_END (Dec 10 only partly settled)
N_GRID = (5, 6, 7, 8, 9, 10, 12, 14, 16, 18, 20)                  # 5 = live (no rule)
K_GRID = (0, 1, 2, 5, 10, 20, 40, 80, 160, 320, 640, 1280)       # 0 = live (no rule); 1280 = edge (not bracketed)
REPS, SEED = 2000, 1210
MARGIN = -0.02                              # non-inferiority margin on hit-rate differences (2.0 points)
MIN_LETTERED = 100                          # (b) keeps at least this many non-Lean props on holdout ...
MIN_LETTERED_SHARE = 1 / 3                  # ... and at least a third of live's non-Lean count
UD_PES_MULT = 0.87                          # pessimistic Underdog side multiplier when the export cannot tell (see doc)
STAKE = dict(units_all_table={'A+': 3.0, 'A': 2.0, 'A-': 1.5, 'B+': 1.0, 'B': 0.5, 'B-': 0.5})['units_all_table']
FLOOR = 0.5                                 # ua-1: Lean (and anything else) 0.5U
OPEN = ('aces', 'double_faults', 'breakpoints_won')


def stake_of(letter):
    return STAKE.get(letter, FLOOR)


# ------------------------------------------------------------------------------------------------------------ population
def load(raw):
    rows = []
    for f in sorted(glob.glob(f'{raw}/results_after_*.json.gz')):
        rows += json.load(gzip.open(f))['rows']
    return rows


def population(rows):
    why, keep = Counter(), []
    for r in rows:
        if r.get('model_version') != 'expansion-count-predictive-v1.1':
            why['not_count_v1.1'] += 1; continue
        if r.get('thin') or r.get('lean_cap'):
            why['thin_or_capped'] += 1; continue
        if not isinstance(r.get('sample'), int) or r['sample'] < 5:
            why['sample_under_5'] += 1; continue
        if r.get('letter_basis') == 'chance_payout_unknown':
            why['member_hidden_variant'] += 1; continue
        if r.get('grade') is None or not isinstance(r.get('p_side'), (int, float)):
            why['no_grade'] += 1; continue
        if not r.get('made_at') or not r.get('start') or r['made_at'] >= r['start']:
            why['made_after_start'] += 1; continue
        if r.get('outcome') not in ('over', 'under', 'push'):
            why['not_settled'] += 1; continue
        keep.append(r)
    props = {}
    for r in keep:                          # one per prop: newest forecast (export has no player id - see doc)
        k = (r['event_id'], r['stat'], r['scope'], r['actual'])
        if k not in props or r['made_at'] >= props[k]['made_at']:
            props[k] = r
    return keep, sorted(props.values(), key=lambda r: (r['start'], r['id'])), why


def support_of(r):
    if r['scope'] == 'set1':
        return list(range(8)) if r['stat'] == 'games_won' else list(range(6, 14))
    return tennis_full_support(r['stat'], 3)


def counts(r):
    """(n, c_over, c_under, c_push, support) of the finite-score Dirichlet forecast (one uniform pseudo-match), rebuilt
    from p_over / p_push / sample; None when it does not rebuild to integers (or an open count stat)."""
    if r['stat'] in OPEN:
        return None
    S, n, L = support_of(r), r['sample'], r['line']
    nonpush = 1 - r['p_push']
    po = r['p_side'] * nonpush if r['side'] == 'over' else (1 - r['p_side']) * nonpush
    a_o = sum(1 for s in S if s > L) / len(S)
    a_p = sum(1 for s in S if s == L) / len(S)
    co, cp = po * (n + 1) - a_o, r['p_push'] * (n + 1) - a_p
    if abs(co - round(co)) > 1e-6 or abs(cp - round(cp)) > 1e-6:
        return None
    co, cp = round(co), round(cp)
    cu = n - co - cp
    if min(co, cp, cu) < 0:
        return None
    return n, co, cu, cp, S


def shrunk(r, k):
    """(side, p_side) under candidate (b): tp-shrink-1's pmf (count + k * pop) / (n + k), pop = SHRINK_POP, k = k."""
    c = counts(r)
    if c is None or k == 0:
        return r['side'], r['p_side']
    n, co, cu, cp, S = c
    g = tt.GENDER.get(r['competition'])
    pop = tt.SHRINK_POP.get(f"{g}|{r['scope']}|{r['stat']}")
    if pop is None or len(pop) != len(S):
        return r['side'], r['p_side']
    L = r['line']
    tot = sum(pop)
    po = (co + k * sum(p for s, p in zip(S, pop) if s > L) / tot) / (n + k)
    pu = (cu + k * sum(p for s, p in zip(S, pop) if s < L) / tot) / (n + k)
    side = 'over' if po >= pu else 'under'
    if r['p_side'] < 0.5:
        side = r['side']        # live graded the lower side: a one-sided line (the export has no sides) - side kept
    return side, (po if side == 'over' else pu) / (po + pu)


# ------------------------------------------------------------------------------------------------------------ letters
def be_bounds(r):
    """Per-row break-even of the LIVE side, (optimistic, pessimistic). Underdog per-side multipliers are not exported:
    a printed letter at p proves be < p; a printed Lean while letter_for(p) has a letter proves be >= p."""
    d = payouts.break_even(r['platform'])
    if r['platform'] != 'underdog':
        return d, d
    p, printed = r['p_side'], r['grade']
    pes = payouts.break_even('underdog', multiplier=UD_PES_MULT)
    if printed == policy.LEAN and policy.letter_for(p) != policy.LEAN:
        return max(d, p), max(pes, p)
    if printed != policy.LEAN:
        return min(d, p - 1e-9), min(pes, p - 1e-9)
    return d, pes


def letter(r, side, p, scen):
    """Member letter of (side, p) on row r: policy.grade's rule (letter_for(p) when p beats break-even, else Lean)."""
    d = payouts.break_even(r['platform'])
    if side == r['side']:
        be = be_bounds(r)[0 if scen == 'opt' else 1]
    else:
        be = d if (scen == 'opt' or r['platform'] != 'underdog') else payouts.break_even('underdog', multiplier=UD_PES_MULT)
    return policy.letter_for(p) if p / be > 1 else policy.LEAN


# ------------------------------------------------------------------------------------------------------------ scoring
def won(side, outcome):
    return None if outcome == 'push' else side == outcome


def clusters(items):
    by = defaultdict(list)
    for it in items:
        by[it['event_id']].append(it)
    return list(by.values())


def boot(groups, stat_fn, reps=REPS, seed=SEED):
    """Match-grouped percentile bootstrap: (point, lo95, hi95) of stat_fn(list of items)."""
    point = stat_fn([x for g in groups for x in g])
    rng = random.Random(seed)
    vals = []
    for _ in range(reps):
        pick = [x for _ in range(len(groups)) for x in groups[rng.randrange(len(groups))]]
        v = stat_fn(pick)
        if v is not None:
            vals.append(v)
    vals.sort()
    if not vals or point is None:
        return point, None, None
    return point, vals[int(0.025 * len(vals))], vals[min(len(vals) - 1, int(0.975 * len(vals)))]


def rate(items, key):
    w = [x[key] for x in items if x[key] is not None]
    return sum(w) / len(w) if w else None


def wl(items, key, sel=None):
    xs = [x for x in items if sel is None or x[sel]]
    w = sum(1 for x in xs if x[key] is True)
    l = sum(1 for x in xs if x[key] is False)
    return {'w': w, 'l': l, 'p': len(xs) - w - l, 'n': len(xs), 'hit': round(w / (w + l), 4) if w + l else None}


def diff(items, a, b, sel_a=None, sel_b=None):
    def f(xs):
        ra = rate([x for x in xs if sel_a is None or x[sel_a]], a)
        rb = rate([x for x in xs if sel_b is None or x[sel_b]], b)
        return None if ra is None or rb is None else ra - rb
    return f


def rnd(t):
    return [None if v is None else round(v, 4) for v in t]


def brier_ll(p, y):
    q = min(max(p, 1e-6), 1 - 1e-6)
    return (p - y) ** 2, -(y * math.log(q) + (1 - y) * math.log(1 - q))


# ------------------------------------------------------------------------------------------------------------ candidates
def rows_a(props, N):
    out = []
    for r in props:
        win = won(r['side'], r['outcome'])
        live_u = stake_of(r['grade'])
        a_u = live_u if r['sample'] >= N else 0.0
        out.append({'event_id': r['event_id'], 'win': win, 'kept': r['sample'] >= N, 'capped': r['sample'] < N,
                    'all': True, 'u_live': live_u * (0 if win is None else (1 if win else -1)),
                    'u_a': a_u * (0 if win is None else (1 if win else -1)), 'lettered': r['grade'] != policy.LEAN})
    return out


def rows_b(props, k):
    out = []
    for r in props:
        side, p = shrunk(r, k)
        wl_live, wl_b = won(r['side'], r['outcome']), won(side, r['outcome'])
        x = {'event_id': r['event_id'], 'stat': f"{r['scope']}|{r['stat']}", 'finite': counts(r) is not None,
             'live_win': wl_live, 'b_win': wl_b, 'live_side': r['side'], 'b_side': side,
             'live_let': r['grade'] != policy.LEAN, 'live_model_let': policy.letter_for(r['p_side']) != policy.LEAN,
             'b_model_let': policy.letter_for(p) != policy.LEAN, 'p_live': r['p_side'], 'p_b': p,
             'live_letter': r['grade']}
        for scen in ('opt', 'pes'):
            lt = letter(r, side, p, scen) if k else r['grade']
            x[f'b_let_{scen}'] = lt != policy.LEAN
            x[f'b_letter_{scen}'] = lt
            s = stake_of(lt)
            x[f'u_b_{scen}'] = s * (0 if wl_b is None else (1 if wl_b else -1))
        x['u_live'] = stake_of(r['grade']) * (0 if wl_live is None else (1 if wl_live else -1))
        if wl_live is not None:
            x['bl_live'] = brier_ll(r['p_side'], 1 if wl_live else 0)
            x['bl_b'] = brier_ll(p, 1 if wl_b else 0)
        out.append(x)
    return out


def logloss_of(props, k):
    tot, n = 0.0, 0
    for r in props:
        if r['outcome'] == 'push' or counts(r) is None:
            continue
        side, p = shrunk(r, k)
        tot += brier_ll(p, 1 if side == r['outcome'] else 0)[1]
        n += 1
    return tot / n if n else None


def units_sum(xs, key):
    return sum(x[key] for x in xs)


def eval_a(props, N):
    xs = rows_a(props, N)
    g = clusters(xs)
    return {'N': N, 'props': len(xs), 'matches': len(g),
            'live_staked': wl(xs, 'win'), 'a_staked': wl(xs, 'win', 'kept'), 'capped': wl(xs, 'win', 'capped'),
            'live_lettered': wl(xs, 'win', 'lettered'),
            'a_lettered_staked': wl([x for x in xs if x['lettered']], 'win', 'kept'),
            'diff_staked_vs_live': rnd(boot(g, diff(xs, 'win', 'win', 'kept', None))),
            'diff_kept_vs_capped': rnd(boot(g, diff(xs, 'win', 'win', 'kept', 'capped'))),
            'units_live': round(units_sum(xs, 'u_live'), 2), 'units_a': round(units_sum(xs, 'u_a'), 2),
            'units_diff_ci': rnd(boot(g, lambda ys: units_sum(ys, 'u_a') - units_sum(ys, 'u_live')))}


def eval_b(props, k):
    xs = rows_b(props, k)
    g = clusters(xs)
    sc = [x for x in xs if 'bl_live' in x]
    gs = clusters(sc)

    def mean_diff(i):
        return lambda ys: (sum(y['bl_b'][i] - y['bl_live'][i] for y in ys) / len(ys)) if ys else None
    out = {'k': k, 'props': len(xs), 'matches': len(g), 'finite_props': sum(x['finite'] for x in xs),
           'brier_live': round(sum(x['bl_live'][0] for x in sc) / len(sc), 5),
           'brier_b': round(sum(x['bl_b'][0] for x in sc) / len(sc), 5),
           'logloss_live': round(sum(x['bl_live'][1] for x in sc) / len(sc), 5),
           'logloss_b': round(sum(x['bl_b'][1] for x in sc) / len(sc), 5),
           'brier_diff_ci': rnd(boot(gs, mean_diff(0))), 'logloss_diff_ci': rnd(boot(gs, mean_diff(1))),
           'all_live': wl(xs, 'live_win'), 'all_b': wl(xs, 'b_win'),
           'all_diff_ci': rnd(boot(g, diff(xs, 'b_win', 'live_win'))),
           'sides_flipped': sum(x['b_side'] != x['live_side'] for x in xs),
           'over_share_live': round(sum(x['live_side'] == 'over' for x in xs) / len(xs), 4),
           'over_share_b': round(sum(x['b_side'] == 'over' for x in xs) / len(xs), 4),
           'live_lettered': wl(xs, 'live_win', 'live_let'), 'units_live': round(units_sum(xs, 'u_live'), 2),
           'mean_p_live': round(sum(x['p_live'] for x in xs) / len(xs), 4),
           'mean_p_b': round(sum(x['p_b'] for x in xs) / len(xs), 4)}
    for scen in ('opt', 'pes'):
        out[f'b_lettered_{scen}'] = wl(xs, 'b_win', f'b_let_{scen}')
        out[f'lettered_diff_ci_{scen}'] = rnd(boot(g, diff(xs, 'b_win', 'live_win', f'b_let_{scen}', 'live_let')))
        out[f'units_b_{scen}'] = round(units_sum(xs, f'u_b_{scen}'), 2)
        out[f'letters_{scen}'] = dict(Counter(x[f'b_letter_{scen}'] for x in xs))
    out['letters_live'] = dict(Counter(x['live_letter'] for x in xs))
    out['model_letter_live'] = wl(xs, 'live_win', 'live_model_let')
    out['model_letter_b'] = wl(xs, 'b_win', 'b_model_let')
    per = {}
    for st in sorted({x['stat'] for x in xs}):
        ys = [x for x in xs if x['stat'] == st]
        per[st] = {'props': len(ys), 'live': wl(ys, 'live_win'), 'b': wl(ys, 'b_win'),
                   'over_share_live': round(sum(y['live_side'] == 'over' for y in ys) / len(ys), 3),
                   'over_share_b': round(sum(y['b_side'] == 'over' for y in ys) / len(ys), 3)}
    out['per_stat'] = per
    return out


# ------------------------------------------------------------------------------------------------------------ verdicts
def verdict_a(N, hold):
    d, kc = hold['diff_staked_vs_live'], hold['diff_kept_vs_capped']
    checks = {'A1_rule_exists': N > 5,
              'A2_staked_hit_not_worse': N > 5 and d[0] is not None and d[0] >= 0 and d[1] is not None and d[1] >= MARGIN,
              'A3_kept_beats_capped': N > 5 and kc[1] is not None and kc[1] > 0,
              'A4_units_not_worse': N > 5 and hold['units_a'] >= hold['units_live']}
    return all(checks.values()), checks


def verdict_b(k, hold):
    live_n = hold['live_lettered']['n']
    checks = {'B1_rule_exists_bracketed': 0 < k < K_GRID[-1],
              'B2_brier_better': hold['brier_diff_ci'][2] is not None and hold['brier_diff_ci'][2] < 0,
              'B2_logloss_better': hold['logloss_diff_ci'][0] < 0,
              'B4_all_props_hit_not_worse': hold['all_diff_ci'][0] >= 0 and hold['all_diff_ci'][1] >= MARGIN}
    for scen in ('opt', 'pes'):
        d = hold[f'lettered_diff_ci_{scen}']
        n = hold[f'b_lettered_{scen}']['n']
        checks[f'B3_lettered_hit_not_worse_{scen}'] = d[0] is not None and d[0] >= 0 and d[1] is not None and d[1] >= MARGIN
        checks[f'B5_letters_kept_{scen}'] = n >= MIN_LETTERED and n >= MIN_LETTERED_SHARE * live_n
    return all(checks.values()), checks


def main(argv):
    raw = argv[1]
    out_path = argv[2] if len(argv) > 2 and not argv[2].startswith('--') else None
    dry = '--dry' in argv
    rows = load(raw)
    quotes, props, why = population(rows)
    if dry:
        rng = random.Random(7)
        for r in props:
            r['outcome'] = rng.choice(('over', 'under'))
    train = [r for r in props if r['start'] < TRAIN_END]
    hold = [r for r in props if TRAIN_END <= r['start'] < HOLD_END]
    rebuilt = sum(counts(r) is not None for r in props)
    # fit on train only
    a_fit = {N: units_sum(rows_a(train, N), 'u_a') for N in N_GRID}
    best_u = max(a_fit.values())
    N = min(n for n, u in a_fit.items() if u == best_u)
    b_fit = {k: logloss_of(train, k) for k in K_GRID}
    best_ll = min(b_fit.values())
    k = min(x for x, v in b_fit.items() if v == best_ll)
    res = {'dry': dry, 'export_rows': len(rows), 'quotes': len(quotes), 'props': len(props), 'excluded': dict(why),
           'rebuilt_finite': rebuilt, 'train_props': len(train), 'hold_props': len(hold),
           'train_matches': len({r['event_id'] for r in train}), 'hold_matches': len({r['event_id'] for r in hold}),
           'after_hold_end_excluded': sum(r['start'] >= HOLD_END for r in props),
           'a_fit_units_train': {str(n): round(u, 2) for n, u in a_fit.items()}, 'N': N,
           'b_fit_logloss_train': {str(x): round(v, 5) for x, v in b_fit.items()}, 'k': k,
           'a_train': eval_a(train, N), 'a_hold': eval_a(hold, N),
           'b_train': eval_b(train, k), 'b_hold': eval_b(hold, k)}
    res['a_pass'], res['a_checks'] = verdict_a(N, res['a_hold'])
    res['b_pass'], res['b_checks'] = verdict_b(k, res['b_hold'])
    text = json.dumps(res, indent=1, sort_keys=True)
    if out_path:
        open(out_path, 'w').write(text)
    print(text)


if __name__ == '__main__':
    main(sys.argv)
