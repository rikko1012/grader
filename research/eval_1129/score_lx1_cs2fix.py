"""lx-1 CS2 rerun after the look (disclosed): per-event prior line = LATEST pre-start revision (registered rule; first run took file
order), prior set = line units in ANY outcome state (registered; first run used scored units only). NBA/NFL withdrawn: line variant
unknown -> alternates pooled. W48 was already read by F1, so nothing here is holdout evidence."""
import gzip, json, os, sys, collections, datetime as dt
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import score as S, score_lx1 as L
def priors():
    P = collections.defaultdict(dict)
    for l in gzip.open(f'{S.SNAP}/cs2/last_prematch.jsonl.gz', 'rt', encoding='utf-8'):
        r = json.loads(l)
        if r.get('view') != 'line' or r.get('suspect_inplay') or r.get('line') is None: continue
        k = (L.pkey(r), r.get('stat'), r.get('period'), r.get('platform'), r.get('line_type') or 'standard')
        st = S.ts(r['start']); ma = S.ts(r['made_at']); ev = str(r.get('event_id'))
        cur = P[k].get(ev)
        if cur is None or ma > cur[1]: P[k][ev] = (st, ma, r['line'])
    return P
P = priors()
U = [u for u in S.load('cs2')]
for u in U:
    r = u['r']; k = (L.pkey(r), u['stat'], r.get('period'), r.get('platform'), r.get('line_type') or 'standard')
    cut = u['start'] - dt.timedelta(hours=6)
    prior = sorted(v for e, v in P.get(k, {}).items() if v[0] <= cut and e != u['ev'])[-10:]
    if len(prior) < 3: u['usual'] = None; u['dev'] = None; continue
    ls = sorted(x[2] for x in prior); n = len(ls)
    u['usual'] = ls[n // 2] if n % 2 else (ls[n // 2 - 1] + ls[n // 2]) / 2
    d = r['line'] - u['usual']; rr = d / max(u['usual'], 1); u['rdev'] = rr
    u['dev'] = 'raised' if (rr >= .10 and d >= 1.0) else 'lowered' if (rr <= -.10 and d <= -1.0) else 'none'
dev = [w for w in sorted({u['week'] for u in U})[1:] if w < S.HOLDOUT]
out = {'note': __doc__, 'with_usual': sum(u['dev'] is not None for u in U if u['out'] in ('over','under')),
       'raised': sum(u['dev'] == 'raised' for u in U if u['out'] in ('over','under')), 'lowered': sum(u['dev'] == 'lowered' for u in U if u['out'] in ('over','under'))}
f1 = lambda u: u['bside'] if (u['only'] or u.get('dev') in (None, 'none')) else ('under' if u['dev'] == 'raised' else 'over')
for X in ('X1', 'X2', 'X3', 'F1'):
    for name, sel in (('dev', [u for u in U if u['week'] in dev]), ('W48_already_read', [u for u in U if u['week'] == S.HOLDOUT])):
        c = (lambda u, X=X: f1(u)) if X == 'F1' else (lambda u, X=X: L.cand(u, X))
        m = S.compare([(u, L.as_p(u, c(u))) for u in sel])
        fl = [u for u in sel if u['out'] in ('over','under') and c(u) != u['bside']]
        out[f'{X}_{name}'] = {'n': m['n'], 'delta': m['delta'], 'ci95': m['ci95'], 'p': m['p_one_sided'], 'flipped': len(fl),
                              'flip_hit': sum(u['out'] == c(u) for u in fl) / len(fl) if fl else None}
bk = collections.defaultdict(lambda: [0, 0])
for u in U:
    if u['out'] in ('over','under') and u['dev'] and u['week'] < S.HOLDOUT:
        x = bk[(u['dev'], u['bside'])]; x[0] += 1; x[1] += u['out'] == u['bside']
out['baseline_by_dev_side'] = {f'{a}|{b}': {'n': v[0], 'hit': v[1] / v[0]} for (a, b), v in sorted(bk.items())}
json.dump(out, open(os.path.join(HERE, 'results_lx1_cs2fix.json'), 'w'), indent=1, default=str)
print(json.dumps({k: v for k, v in out.items() if k != 'note'}, indent=1, default=str))
