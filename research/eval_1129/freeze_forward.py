"""Freeze forward-shadow layers (fit on ALL pre-cutoff scored units) for the forward window after 2026-11-29.
These are NOT promoted. They are scored later by forward_score.py on rows with start >= 2026-11-29T00:00Z."""
import json, hashlib, collections, math, sys
sys.path.insert(0, '.')
import score as S
ARMS = {'nfl': ['L2'], 'nba': ['L2'], 'soccer': ['L1', 'L2'], 'tennis': ['L1', 'L2']}
out = {'frozen_at_cutoff': '2026-11-29T00:00:00Z', 'register': 'PREREG_1129.md + RESULTS_1129.md forward section', 'layers': {}}
for s, arms in ARMS.items():
    U = S.load(s)
    if s == 'nba': U = [u for u in U if not u['rhm']]
    U = [u for u in U if u['out'] in ('over', 'under')]
    for a in arms:
        # refit to extract parameters (same code path as the scorer)
        by = collections.defaultdict(list)
        for u in U: by[u['stat']].append((S.logit(u['pc']), 1 if u['out'] == 'over' else 0))
        f = (S.fit_l1 if a == 'L1' else S.fit_l2)(U)
        par = {}
        for st, xs in by.items():
            x0 = 0.0
            p0 = f({'pc': 0.5, 'stat': st}); p1 = f({'pc': S.sig(1.0), 'stat': st})
            a0 = S.logit(p0); b = S.logit(p1) - a0
            par[st] = {'a': a0, 'b': b if a == 'L2' else 1.0, 'n': len(xs)}
        out['layers'][f'{s}:{a}'] = par
blob = json.dumps(out, indent=1, sort_keys=True)
open('forward_layers_1129.json', 'w').write(blob)
print(hashlib.sha256(blob.encode()).hexdigest())
print(blob[:2500])
