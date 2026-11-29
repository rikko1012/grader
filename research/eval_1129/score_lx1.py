"""lx-1 scorer (PREREG_LX1.md). Reuses score.py loading/compare. Refuses to run if the registration hash differs."""
import hashlib, json, os, sys, collections, datetime as dt
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import score as S
REG = open(os.path.join(HERE, 'PREREG_1129.sha256')).read()
h = hashlib.sha256(open(os.path.join(HERE, 'PREREG_LX1.md'), 'rb').read()).hexdigest()
if h not in REG: sys.exit('PREREG_LX1.md hash not registered')

def pkey(r):
    return r.get('player_id') or r.get('player_slug') or r.get('player_name')

def usual_lines(U):
    """Annotate each unit with usual line (median of <=10 prior events, start <= this start - 6h, >=3 events)."""
    by = collections.defaultdict(list)
    for u in U:
        r = u['r']; k = (pkey(r), u['stat'], r.get('period'), r.get('platform'), r.get('line_type') or 'standard')
        if k[0] is None or r.get('line') is None: u['usual'] = None; continue
        by[k].append(u)
    for k, us in by.items():
        us.sort(key=lambda u: u['start'])
        for u in us:
            cut = u['start'] - dt.timedelta(hours=6)
            ev = {}
            for v in us:
                if v['start'] <= cut:
                    e = v['ev']
                    if e not in ev or v['start'] > ev[e][0]: ev[e] = (v['start'], v['r']['line'])
            prior = sorted(ev.values())[-10:]
            if len(prior) < 3: u['usual'] = None; continue
            ls = sorted(x[1] for x in prior); n = len(ls)
            u['usual'] = ls[n // 2] if n % 2 else (ls[n // 2 - 1] + ls[n // 2]) / 2
    for u in U:
        if u.get('usual') is None: u['dev'] = None; continue
        d = u['r']['line'] - u['usual']; rr = d / max(u['usual'], 1)
        u['dev'] = 'raised' if (rr >= 0.10 and d >= 1.0) else 'lowered' if (rr <= -0.10 and d <= -1.0) else 'none'
        u['rdev'] = rr

def cand(u, which):
    side = u['bside']
    if u['only']: return side
    if which in ('X1', 'X3') and u['dev'] == 'raised' and side == 'under': return 'over'
    if which in ('X2', 'X3') and u['dev'] == 'lowered' and side == 'over': return 'under'
    return side

def as_p(u, side):  # compare() derives the candidate side from p; encode the chosen side as a decisive p
    return 0.99 if side == 'over' else 0.01

def gate(m, padj):
    why = []
    if m['delta'] < 0.003: why.append('delta<0.3pt')
    if padj >= 0.05: why.append(f'holm p={padj:.3f}')
    fl = m.get('flip_hit')
    if fl is not None and fl < 0.5: why.append(f'flipped hit {fl*100:.1f}%<50%')
    for sd, v in m['sides'].items():
        if v['base_hit'] is not None and v['cand_hit'] is not None and v['cand_hit'] < v['base_hit'] - 0.02: why.append(f'{sd} side -2pt')
    for w, v in m['weeks'].items():
        if v['n'] >= 300 and v['cand_hit'] < v['base_hit'] - 0.01: why.append(f'{w} -1pt')
    return 'pass' if not why else '; '.join(why)

def run_sport(s, U, dev_weeks):
    usual_lines(U)
    sc = [u for u in U if u['out'] in ('over', 'under')]
    out = {'units': len(sc), 'with_usual': sum(u['dev'] is not None for u in sc),
           'raised': sum(u['dev'] == 'raised' for u in sc), 'lowered': sum(u['dev'] == 'lowered' for u in sc)}
    # descriptive buckets (all weeks before holdout)
    bk = collections.defaultdict(lambda: [0, 0])
    for u in sc:
        if u['dev'] is None or u['week'] >= S.HOLDOUT: continue
        rr = u['rdev']; b = '<-.10' if rr < -.10 else '-.10..-.03' if rr < -.03 else '+-.03' if rr <= .03 else '.03..10' if rr <= .10 else '>+.10'
        x = bk[(b, u['bside'])]; x[0] += 1; x[1] += u['out'] == u['bside']
    out['buckets_dev'] = {f'{b}|{sd}': {'n': v[0], 'hit': v[1] / v[0]} for (b, sd), v in sorted(bk.items())}
    M = {}
    for X in ('X1', 'X2', 'X3'):
        devU = [u for u in U if u['week'] in dev_weeks]
        pairs = [(u, as_p(u, cand(u, X))) for u in devU]
        # compare() with 'only' -> bside; our cand already applied 'only'. Use a copy so cside picks our side.
        m = S.compare(pairs)
        fl = [(u) for u in devU if u['out'] in ('over', 'under') and cand(u, X) != u['bside']]
        m['flipped_n'] = len(fl); m['flip_hit'] = (sum(u['out'] == cand(u, X) for u in fl) / len(fl)) if fl else None
        M[X] = m
    padj = S.holm([M[x]['p_one_sided'] for x in M])
    for x, pa in zip(M, padj):
        M[x]['holm_p'] = pa; M[x]['dev_gate'] = gate(M[x], pa)
        if M[x]['dev_gate'] == 'pass':
            hU = [u for u in U if u['week'] == S.HOLDOUT]
            hm = S.compare([(u, as_p(u, cand(u, x))) for u in hU])
            hm['holdout_gate'] = 'pass' if hm.get('n') and hm['delta'] >= 0.0015 and hm['p_one_sided'] < 0.10 else 'fail'
            M[x]['holdout'] = hm
    out['dev'] = M
    return out

def main():
    res = {}
    for s in ('cs2', 'nba', 'nfl'):
        U = S.load(s)
        if s == 'nba': U = [u for u in U if not u['rhm']]
        weeks = sorted({u['week'] for u in U if u['out'] in ('over', 'under')})
        dev = [w for w in weeks[1:] if w < S.HOLDOUT]
        # 'only' must not let compare() override the chosen side: cside() returns bside when only is set, and cand() already
        # returns bside for one-sided lines, so both agree.
        res[s] = run_sport(s, U, dev); res[s]['dev_weeks'] = dev
        print(s, 'done', flush=True)
    for s in ('soccer', 'tennis'):
        U = S.load(s); usual_lines(U)
        sc = [u for u in U if u['out'] in ('over', 'under') and u['dev'] is not None]
        c = collections.Counter((u['dev'], u['bside'], u['out'] == u['bside']) for u in sc)
        res[s] = {'descriptive': {'|'.join(map(str, k)): v for k, v in sorted(c.items())}, 'with_usual': len(sc)}
    json.dump(res, open(os.path.join(HERE, 'results_lx1.json'), 'w'), indent=1, default=str)

if __name__ == '__main__':
    main()
