import json
R=json.load(open('results.json'))
def f(x): return 'None' if x is None else f'{x*100:.2f}'
for s in ['cs2','nba','nfl']:
    print('==',s,'scored',R[s]['units_scored'],'dev weeks',R[s]['dev_weeks'])
    for n,m in R[s]['dev'].items():
        if not m.get('n'): print(' ',n,'no units'); continue
        print(f"  {n}: n={m['n']} cl={m['clusters']} base={f(m['base_hit'])} cand={f(m['cand_hit'])} d={f(m['delta'])} ci={[round(x*100,2) for x in m['ci95']]} p={m['p_one_sided']:.3f} holm={m['holm_p']:.3f} flips={m['flips']} brier={[round(x,4) for x in m['brier']]} ll={[round(x,4) for x in m['logloss']]} tier60 b={m['tier60']['base_n']}/{f(m['tier60']['base_hit'])} c={m['tier60']['cand_n']}/{f(m['tier60']['cand_hit'])}\n     sides={ {k:(v['base_n'],f(v['base_hit']),v['cand_n'],f(v['cand_hit'])) for k,v in m['sides'].items()} }\n     gate={m['dev_gate']}")
        if 'holdout' in m: print('    HOLDOUT', {k:m['holdout'].get(k) for k in ['n','base_hit','cand_hit','delta','ci95','p_one_sided','holdout_gate','flips']})
    i=R[s]['identity_dev']; print(f"  IDENTITY: n={i['n']} base={f(i['base_hit'])} cand={f(i['cand_hit'])} d={f(i['delta'])} flips={i['flips']}")
    if s=='nba':
        print('  b2b units',R[s]['b2b_units'])
        for n,m in R[s]['revision_history_missing_rows'].items(): print('  rhm',n,m['n'],f(m['base_hit']),f(m['cand_hit']),f(m['delta']),[round(x*100,2) for x in m['ci95']])
for s in ['soccer','tennis']:
    for n,m in R[s]['descriptive_W47_to_W48'].items(): print(s,n,m['n'],f(m['base_hit']),f(m['cand_hit']),f(m['delta']),[round(x*100,2) for x in m['ci95']],'brier',[round(x,4) for x in m['brier']],'flips',m['flips'])
for n,m in R['lol']['descriptive_lol1f'].items(): print('lol',n,m.get('n'),f(m.get('base_hit')),f(m.get('cand_hit')),f(m.get('delta')),'brier',[round(x,4) for x in m.get('brier',[])])
print('lpf1 units',R['lol']['lpf1_units'])
print(json.dumps(R['autobuild'],indent=1))
for s in ['cs2','lol']:
    d=R[s]['decomposition']; print('decomp',s,{k:{kk:round(vv,3) for kk,vv in v.items()} for k,v in d.items() if not k.startswith('week')})
for s in R:
    if 'baseline_hit' in R[s]: print('base',s,{k:(v['n'],f(v['hit'])) for k,v in R[s]['baseline_hit'].items()})
