"""Forward review of the frozen 1129 layers (forward_layers_1129.json) on units with start >= 2026-11-29T00:00Z.
Usage: python forward_score.py <sport> <path/to/later/last_prematch.jsonl.gz>
Builds nothing and writes only forward_<sport>_<date>.json. Review thresholds are in RESULTS_1129.md (forward section)."""
import json, sys, datetime as dt, hashlib, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import score as S
FROZEN = 'a90ea4421e3e2c0e9b90cb80f7eb9324df0be94ff47eac3765a7e361f792ae40'
blob = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'forward_layers_1129.json')).read()
if hashlib.sha256(blob.encode()).hexdigest() != FROZEN: sys.exit('frozen layer file changed')
L = json.loads(blob)['layers']
sport, path = sys.argv[1], sys.argv[2]
S.SNAP = None
import gzip
def load(p):
    old = S.SNAP; U = []
    with gzip.open(p, 'rt', encoding='utf-8') as f:
        pass
    S.SNAP = os.path.dirname(os.path.dirname(p))
    U = S.load(sport); S.SNAP = old; return U
U = [u for u in load(path) if u['start'] >= dt.datetime(2026, 11, 29, tzinfo=dt.timezone.utc)]
if sport == 'nba': U = [u for u in U if not u['rhm']]
res = {'units': len(U), 'events': len({u['ev'] for u in U}), 'weeks': sorted({u['week'] for u in U})}
for k, par in L.items():
    sp, arm = k.split(':')
    if sp != sport: continue
    f = lambda u, par=par: S.sig(par.get(u['stat'], {'a': 0, 'b': 1})['a'] + par.get(u['stat'], {'a': 0, 'b': 1})['b'] * S.logit(u['pc']))
    res[arm] = S.compare([(u, f(u)) for u in U])
out = f"forward_{sport}_{dt.date.today().isoformat()}.json"
json.dump(res, open(out, 'w'), indent=1, default=str); print(out, {k: (v.get('n'), v.get('delta'), v.get('ci95')) for k, v in res.items() if isinstance(v, dict)})
