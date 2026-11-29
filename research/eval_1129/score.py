"""Phase 4-7 scorer for PREREG_1129.md + AMEND1. Refuses to run if the registration hash differs."""
import gzip, json, math, hashlib, random, datetime as dt, collections, sys, os
HERE = os.path.dirname(os.path.abspath(__file__))
SNAP = 'C:/Users/tikic/cs2_scout_ops/data/snap_1128'
REG = {'PREREG_1129.md': '26a1f7e4b5bd007487fcbae3847849d84588ac48160aadf72f0487903d64b370'}
for fn, h in REG.items():
    got = hashlib.sha256(open(os.path.join(HERE, fn), 'rb').read()).hexdigest()
    if got != h: sys.exit(f'registration hash mismatch for {fn}')

LINEVIEW = {'cs2': 'line', 'lol': 'offer', 'nba': 'line', 'nfl': 'line', 'soccer': 'offer_line', 'tennis': 'line'}
HOLDOUT = '2026-W48'
B = 2000; SEED = 1129

def ts(s):
    return dt.datetime.fromisoformat(s.replace('Z', '+00:00')) if s else None
def isow(d):
    y, w, _ = d.isocalendar(); return f'{y}-W{w:02d}'
def monday(week):
    y, w = week.split('-W'); return dt.datetime.fromisocalendar(int(y), int(w), 1).replace(tzinfo=dt.timezone.utc)
def logit(p):
    p = min(max(p, 1e-4), 1 - 1e-4); return math.log(p / (1 - p))
def sig(x):
    x = max(-30.0, min(30.0, x)); return 1 / (1 + math.exp(-x))

def load(s):
    U = []
    with gzip.open(f'{SNAP}/{s}/last_prematch.jsonl.gz', 'rt', encoding='utf-8') as f:
        for l in f:
            r = json.loads(l)
            if r.get('view') != LINEVIEW[s]: continue
            if r.get('outcome') not in ('over', 'under', 'push'): continue
            if s == 'tennis' and r.get('settled_before_start'): continue
            if s == 'cs2' and r.get('suspect_inplay'): continue
            po, pu = r.get('p_over'), r.get('p_under')
            if po is None or pu is None or po + pu <= 0: continue
            pc = po / (po + pu)
            side = r.get('side_shown')
            if side not in ('over', 'under'):
                if pc == 0.5: continue
                side = 'over' if pc > 0.5 else 'under'
            st = ts(r['start'])
            so = r.get('sides_offered')
            only = so[0] if isinstance(so, list) and len(so) == 1 else None
            avail = ts(r.get('settled_at')) or (st + dt.timedelta(hours=24))
            U.append(dict(r=r, pc=pc, bside=side, start=st, week=isow(st), avail=avail, only=only,
                          stat=r.get('stat'), out=r['outcome'], ev=str(r.get('event_id')),
                          rhm=bool(r.get('revision_history_missing'))))
    return U

# ---------- layers ----------
def fit_l1(train):
    by = collections.defaultdict(list)
    for u in train:
        if u['out'] in ('over', 'under'): by[u['stat']].append((logit(u['pc']), 1 if u['out'] == 'over' else 0))
    par = {}
    for s, xs in by.items():
        a = 0.0
        for _ in range(30):
            g = h = 0.0
            for x, y in xs:
                p = sig(x + a); g += y - p; h += p * (1 - p)
            if h <= 0: break
            a += max(-1.0, min(1.0, g / h))
            if abs(g / h) < 1e-7: break
        n = len(xs); par[s] = a * n / (n + 200)
    return lambda u: sig(logit(u['pc']) + par.get(u['stat'], 0.0))

def fit_l2(train):
    by = collections.defaultdict(list)
    for u in train:
        if u['out'] in ('over', 'under'): by[u['stat']].append((logit(u['pc']), 1 if u['out'] == 'over' else 0))
    par = {}
    for s, xs in by.items():
        a, b = 0.0, 1.0
        for _ in range(50):
            ga = gb = haa = hab = hbb = 0.0
            for x, y in xs:
                p = sig(a + b * x); w = p * (1 - p); e = y - p
                ga += e; gb += e * x; haa += w; hab += w * x; hbb += w * x * x
            det = haa * hbb - hab * hab
            if det <= 1e-9: break
            da = (hbb * ga - hab * gb) / det; db = (haa * gb - hab * ga) / det
            a += max(-1.0, min(1.0, da)); b += max(-1.0, min(1.0, db))
            if abs(da) + abs(db) < 1e-7: break
        n = len(xs); k = n / (n + 400)
        par[s] = (a * k, 1 + (b - 1) * k)
    def f(u):
        a, b = par.get(u['stat'], (0.0, 1.0)); return sig(a + b * logit(u['pc']))
    return f

def nba_b2b_flags():
    sched = collections.defaultdict(set)
    with gzip.open(f'{SNAP}/nba/rows.jsonl.gz', 'rt', encoding='utf-8') as f:
        for l in f:
            r = json.loads(l)
            if r.get('team') and r.get('start'): sched[r['team']].add(r['start'])
    S = {t: sorted(ts(x) for x in v) for t, v in sched.items()}
    def is_b2b(team, st):
        for x in S.get(team, ()):
            d = (st - x).total_seconds() / 3600
            if 18 <= d <= 36: return True
        return False
    return is_b2b

def fit_n3(train, is_b2b):
    base = fit_l1(train)
    by = collections.defaultdict(list)
    for u in train:
        if u['out'] in ('over', 'under') and u['b2b']:
            by[u['stat']].append((logit(base(u)), 1 if u['out'] == 'over' else 0))
    par = {}
    for s, xs in by.items():
        c = 0.0
        for _ in range(30):
            g = h = 0.0
            for x, y in xs:
                p = sig(x + c); g += y - p; h += p * (1 - p)
            if h <= 0: break
            c += max(-1.0, min(1.0, g / h))
            if abs(g / h) < 1e-7: break
        n = len(xs); par[s] = c * n / (n + 200)
    return lambda u: sig(logit(base(u)) + (par.get(u['stat'], 0.0) if u['b2b'] else 0.0))

def cside(u, p):
    if u['only']: return u['bside']          # registered rule: one-sided line -> candidate side = baseline side
    if p == 0.5: return u['bside']
    return 'over' if p > 0.5 else 'under'

# ---------- scoring ----------
def compare(pairs):
    """pairs: list of (u, p_cand). Returns metrics + clustered bootstrap."""
    sc = [(u, p) for u, p in pairs if u['out'] in ('over', 'under')]
    n = len(sc)
    if n == 0: return {'n': 0}
    hb = sum(u['out'] == u['bside'] for u, _ in sc); hc = sum(u['out'] == cside(u, p) for u, p in sc)
    flips = sum(u['bside'] != cside(u, p) for u, p in sc)
    def brier(ps): return sum((p - (u['out'] == 'over')) ** 2 for u, p in ps) / len(ps)
    def ll(ps): return -sum(math.log(max(1e-6, p if u['out'] == 'over' else 1 - p)) for u, p in ps) / len(ps)
    base_ps = [(u, u['pc']) for u, _ in sc]
    side = {}
    for sd in ('over', 'under'):
        bs = [u for u, p in sc if u['bside'] == sd]; cs = [(u, p) for u, p in sc if cside(u, p) == sd]
        side[sd] = {'base_n': len(bs), 'base_hit': sum(u['out'] == sd for u in bs) / len(bs) if bs else None,
                    'cand_n': len(cs), 'cand_hit': sum(u['out'] == sd for u, _ in cs) / len(cs) if cs else None}
    tier = {}
    bt = [u for u, _ in sc if max(u['pc'], 1 - u['pc']) >= 0.60]
    ct = [(u, p) for u, p in sc if max(p, 1 - p) >= 0.60]
    tier = {'base_n': len(bt), 'base_hit': sum(u['out'] == u['bside'] for u in bt) / len(bt) if bt else None,
            'cand_n': len(ct), 'cand_hit': sum(u['out'] == cside(u, p) for u, p in ct) / len(ct) if ct else None}
    wk = collections.defaultdict(lambda: [0, 0, 0])
    for u, p in sc:
        w = wk[u['week']]; w[0] += 1; w[1] += u['out'] == u['bside']; w[2] += u['out'] == cside(u, p)
    # clustered bootstrap of delta
    cl = collections.defaultdict(lambda: [0, 0])
    for u, p in sc:
        c = cl[u['ev']]; c[0] += 1; c[1] += (u['out'] == cside(u, p)) - (u['out'] == u['bside'])
    keys = list(cl); rng = random.Random(SEED); ds = []
    for _ in range(B):
        tn = td = 0
        for _k in range(len(keys)):
            c = cl[keys[rng.randrange(len(keys))]]; tn += c[0]; td += c[1]
        ds.append(td / tn if tn else 0)
    ds.sort(); d = (hc - hb) / n
    p_one = sum(x <= 0 for x in ds) / B
    return {'n': n, 'clusters': len(keys), 'pushes': sum(1 for u, _ in pairs if u['out'] == 'push'),
            'base_hit': hb / n, 'cand_hit': hc / n, 'delta': d, 'ci95': [ds[int(.025 * B)], ds[int(.975 * B) - 1]],
            'p_one_sided': p_one, 'flips': flips,
            'brier': [brier(base_ps), brier(sc)], 'logloss': [ll(base_ps), ll(sc)],
            'sides': side, 'tier60': tier,
            'weeks': {k: {'n': v[0], 'base_hit': v[1] / v[0], 'cand_hit': v[2] / v[0]} for k, v in sorted(wk.items())}}

def walk(U, fitter, weeks_dev):
    pairs = []
    for w in weeks_dev:
        m = monday(w)
        train = [u for u in U if u['week'] < w and u['avail'] < m]
        if not train: continue
        f = fitter(train)
        pairs += [(u, f(u)) for u in U if u['week'] == w]
    return pairs

def holm(ps):
    order = sorted(range(len(ps)), key=lambda i: ps[i]); adj = [None] * len(ps); mx = 0
    for r, i in enumerate(order):
        mx = max(mx, min(1, (len(ps) - r) * ps[i])); adj[i] = mx
    return adj

def dev_gate(m, padj):
    if not m or m.get('n', 0) == 0: return False, 'no units'
    why = []
    if m['delta'] < 0.010: why.append('delta<1.0pt')
    if padj >= 0.05: why.append(f'holm p={padj:.3f}')
    for sd, v in m['sides'].items():
        if v['base_hit'] is not None and v['cand_hit'] is not None and v['cand_hit'] < v['base_hit'] - 0.02:
            why.append(f'{sd} side -{(v["base_hit"]-v["cand_hit"])*100:.1f}pt')
    for w, v in m['weeks'].items():
        if v['n'] >= 300 and v['cand_hit'] < v['base_hit'] - 0.03: why.append(f'{w} -3pt')
    return (not why), ('pass' if not why else '; '.join(why))

def arm_pairs(U):
    arms = collections.defaultdict(dict)
    with gzip.open(f'{SNAP}/cs2/rows.jsonl.gz', 'rt', encoding='utf-8') as f:
        for l in f:
            r = json.loads(l)
            k = r.get('shadow_kind') or ''
            if r.get('population') != 'shadow' or not k.startswith('arm:'): continue
            if r.get('p_over') is None or r.get('p_under') is None: continue
            if not r.get('start') or ts(r['made_at']) >= ts(r['start']): continue
            key = r['pick_id']; cur = arms[k].get(key)
            if cur is None or ts(r['made_at']) > ts(cur['made_at']): arms[k][key] = r
    out = {}
    for k, d in arms.items():
        prs = []
        for u in U:
            r = d.get(u['r'].get('pick_id'))
            if r is None or ts(r['made_at']) >= u['start']: continue
            if r.get('line') != u['r'].get('line'): continue
            po, pu = r['p_over'], r['p_under']
            if po + pu <= 0: continue
            prs.append((u, po / (po + pu)))
        out['A-' + k[4:]] = prs
    return out

def decomp(U, s):
    rows = collections.defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0.0])
    for u in U:
        r = u['r']; pm = r.get('projection_mean'); a = r.get('actual'); ln = r.get('line')
        if pm is None or a is None or ln is None: continue
        for key in ('ALL', f"stat={u['stat']}", f"period={r.get('period')}", f"week={u['week']}", f"side={u['bside']}"):
            x = rows[key]; x[0] += 1; x[1] += abs(pm - a); x[2] += abs(ln - a); x[3] += pm - a; x[4] += ln - a
    return {k: {'n': v[0], 'mae_proj': v[1] / v[0], 'mae_line': v[2] / v[0], 'bias_proj': v[3] / v[0], 'bias_line': v[4] / v[0]}
            for k, v in sorted(rows.items())}

def main():
    res = {}
    allU = {}
    for s in LINEVIEW:
        U = load(s); allU[s] = U
        weeks = sorted({u['week'] for u in U if u['out'] in ('over', 'under') and u['start'] < dt.datetime(2026, 11, 29, tzinfo=dt.timezone.utc)})
        R = {'weeks': weeks, 'units_scored': sum(u['out'] in ('over', 'under') for u in U)}
        if s in ('cs2', 'nba', 'nfl'):
            prim = [u for u in U if not u['rhm']] if s == 'nba' else U
            dev = [w for w in weeks[1:] if w < HOLDOUT]
            cands = {'L1': fit_l1, 'L2': fit_l2}
            ident = compare(walk(prim, lambda tr: (lambda u: u['pc']), dev))
            if s == 'nba':
                isb = nba_b2b_flags()
                for u in U: u['b2b'] = isb(u['r'].get('team'), u['start'])
                cands['N3'] = lambda tr: fit_n3(tr, isb)
            M = {name: compare(walk(prim, fn, dev)) for name, fn in cands.items()}
            if s == 'cs2':
                AP = arm_pairs(prim)
                for name, prs in AP.items():
                    M[name] = compare([(u, p) for u, p in prs if u['week'] in dev])
            names = list(M); padj = holm([M[n].get('p_one_sided', 1) if M[n].get('n') else 1 for n in names])
            for n, pa in zip(names, padj):
                ok, why = dev_gate(M[n], pa); M[n]['holm_p'] = pa; M[n]['dev_gate'] = why
                if ok:
                    if n.startswith('A-'):
                        hm = compare([(u, p) for u, p in AP[n] if u['week'] == HOLDOUT])
                    else:
                        hm = compare(walk(prim, cands[n], [HOLDOUT]))
                    hm['holdout_gate'] = 'pass' if hm.get('n') and hm['delta'] >= 0.005 and hm['p_one_sided'] < 0.10 else 'fail'
                    M[n]['holdout'] = hm
            R['dev'] = M; R['dev_weeks'] = dev; R['identity_dev'] = ident
            if s == 'nba':
                sec = [u for u in U if u['rhm']]
                R['revision_history_missing_rows'] = {n: compare(walk(sec, fn, dev)) for n, fn in {'L1': fit_l1, 'L2': fit_l2}.items()}
                R['b2b_units'] = sum(1 for u in prim if u['b2b'] and u['out'] in ('over', 'under'))
        elif s in ('soccer', 'tennis'):
            R['descriptive_W47_to_W48'] = {n: compare(walk(U, fn, [HOLDOUT])) for n, fn in {'L1': fit_l1, 'L2': fit_l2, 'identity': lambda tr: (lambda u: u['pc'])}.items()}
        elif s == 'lol':
            f1 = [u for u in U if u['r'].get('model_version') == 'lol-1f']
            dev = [w for w in sorted({u['week'] for u in f1})][1:]
            R['descriptive_lol1f'] = {n: compare(walk(f1, fn, dev)) for n, fn in {'L1': fit_l1, 'L2': fit_l2, 'identity': lambda tr: (lambda u: u['pc'])}.items()}
            R['lpf1_units'] = sum(1 for u in U if u['r'].get('model_version') == 'lpf-1')
        if s in ('cs2', 'lol'): R['decomposition'] = decomp(U, s)
        # baseline description by stat (scored units)
        bs = collections.defaultdict(lambda: [0, 0])
        for u in U:
            if u['out'] in ('over', 'under'):
                for k in ('ALL', 'stat=' + str(u['stat']), 'side=' + u['bside'], 'platform=' + str(u['r'].get('platform'))):
                    bs[k][0] += 1; bs[k][1] += u['out'] == u['bside']
        R['baseline_hit'] = {k: {'n': v[0], 'hit': v[1] / v[0]} for k, v in sorted(bs.items())}
        res[s] = R
        print(s, 'done', flush=True)
    res['autobuild'] = autobuild(allU, res)
    json.dump(res, open(os.path.join(HERE, 'results.json'), 'w'), indent=1, default=str)

def autobuild(allU, res):
    pool = collections.defaultdict(list)
    for s in ('cs2', 'nba', 'nfl'):
        for u in (allU[s] if s != 'nba' else [x for x in allU[s] if not x['rhm']]):
            if u['out'] in ('over', 'under'): pool[u['start'].date()].append((s, u))
    def pick(day, keyf, cap=None):
        legs = sorted(day, key=lambda x: -keyf(x)); used = set(); st = collections.Counter(); out = []
        for s, u in legs:
            pk = (s, u['r'].get('player_id') or u['r'].get('player_name'))
            if pk in used: continue
            if cap and st[(s, u['stat'])] >= cap: continue
            used.add(pk); st[(s, u['stat'])] += 1; out.append((s, u))
            if len(out) == 24: break
        return out
    conf = lambda x: max(x[1]['pc'], 1 - x[1]['pc']) if x[1]['bside'] == ('over' if x[1]['pc'] > .5 else 'under') else 0.5
    def score(strat, weeks):
        per = {}
        for d, day in pool.items():
            w = isow(dt.datetime(d.year, d.month, d.day))
            if w not in weeks: continue
            sel = strat(day)
            if sel: per[d] = [int(u['out'] == u['bside']) for _, u in sel]
        return per
    s0 = lambda day: pick(day, conf)
    s2 = lambda day: pick(day, conf, cap=max(1, int(0.4 * 24)))
    dev = ['2026-W43', '2026-W44', '2026-W45', '2026-W46', '2026-W47']
    out = {}
    a = score(s0, dev); b = score(s2, dev)
    days = sorted(set(a) & set(b)); rng = random.Random(SEED)
    def rate(m, ds): n = sum(len(m[d]) for d in ds); return sum(sum(m[d]) for d in ds) / n if n else None
    delta = rate(b, days) - rate(a, days); bs = []
    for _ in range(B):
        ds = [days[rng.randrange(len(days))] for _ in days]; bs.append(rate(b, ds) - rate(a, ds))
    bs.sort()
    out['S2_vs_S0_dev'] = {'days': len(days), 'legs_S0': sum(len(a[d]) for d in days), 'S0_hit': rate(a, days), 'S2_hit': rate(b, days),
                          'delta': delta, 'ci95': [bs[50], bs[1949]], 'p_one_sided': sum(x <= 0 for x in bs) / B}
    g = out['S2_vs_S0_dev']
    if g['delta'] >= 0.010 and g['p_one_sided'] < 0.05:
        a2 = score(s0, [HOLDOUT]); b2 = score(s2, [HOLDOUT]); d2 = sorted(set(a2) & set(b2))
        out['S2_vs_S0_holdout'] = {'days': len(d2), 'S0_hit': rate(a2, d2), 'S2_hit': rate(b2, d2), 'delta': rate(b2, d2) - rate(a2, d2)}
    else:
        out['S2_vs_S0_holdout'] = 'not run: dev gate failed'
    out['S1'] = 'not run unless a layer passes the development gate (see sport dev results)'
    out['note'] = 'reconstructed daily pools, not member-shown pools; legs scored as simulated even-money outcomes'
    return out

if __name__ == '__main__':
    main()
