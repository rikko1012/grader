"""F1 (PREREG_LX1_F1.md): fade the move, scored on W48 only (dev weeks reported as in-sample)."""
import hashlib, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import score as S, score_lx1 as L
if hashlib.sha256(open(os.path.join(HERE, 'PREREG_LX1_F1.md'), 'rb').read()).hexdigest() not in open(os.path.join(HERE, 'PREREG_1129.sha256')).read():
    sys.exit('F1 registration hash missing')
def f1(u):
    if u['only'] or u.get('dev') in (None, 'none'): return u['bside']
    return 'under' if u['dev'] == 'raised' else 'over'
res = {}
for s in ('cs2', 'nba', 'nfl'):
    U = S.load(s)
    if s == 'nba': U = [u for u in U if not u['rhm']]
    L.usual_lines(U)
    out = {}
    for name, wk in (('holdout_W48', lambda w: w == S.HOLDOUT), ('dev_in_sample', lambda w: w < S.HOLDOUT)):
        sel = [u for u in U if wk(u['week'])]
        m = S.compare([(u, L.as_p(u, f1(u))) for u in sel])
        fl = [u for u in sel if u['out'] in ('over', 'under') and f1(u) != u['bside']]
        m['flipped_n'] = len(fl); m['flip_hit'] = sum(u['out'] == f1(u) for u in fl) / len(fl) if fl else None
        for k in ('brier', 'logloss'): m.pop(k, None)
        out[name] = m
    res[s] = out
ps = [res[s]['holdout_W48'].get('p_one_sided', 1) for s in res]
for s, pa in zip(res, S.holm(ps)):
    m = res[s]['holdout_W48']; m['holm_p'] = pa; why = []
    if m['delta'] < 0.003: why.append('delta<0.3pt')
    if pa >= 0.05: why.append(f'holm p={pa:.3f}')
    if m['flip_hit'] is not None and m['flip_hit'] < 0.52: why.append('flipped hit<52%')
    for sd, v in m['sides'].items():
        if v['base_hit'] is not None and v['cand_hit'] is not None and v['cand_hit'] < v['base_hit'] - 0.02: why.append(f'{sd} -2pt')
    m['gate'] = 'pass' if not why else '; '.join(why)
json.dump(res, open(os.path.join(HERE, 'results_lx1_f1.json'), 'w'), indent=1, default=str)
f = lambda x: 'None' if x is None else f'{x*100:.2f}'
for s, o in res.items():
    for k, m in o.items():
        print(s, k, f"n={m['n']} base={f(m['base_hit'])} cand={f(m['cand_hit'])} d={f(m['delta'])} ci={[round(v*100,2) for v in m['ci95']]} p={m['p_one_sided']:.3f} flipped={m['flipped_n']} flip_hit={f(m['flip_hit'])}", m.get('gate', ''), 'holm', round(m.get('holm_p', -1), 3))
