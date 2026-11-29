"""Outcome-blind gates (Phase 4-7, 2026-11-29). Reads snap_1128 last_prematch line views.
Reports unit counts, missing fields, probability convention, unresolved/pending tabulation.
No hit rates or scores are computed here."""
import gzip, json, collections, sys
SNAP='C:/Users/tikic/cs2_scout_ops/data/snap_1128'
LINEVIEW={'cs2':'line','lol':'offer','nba':'line','nfl':'line','soccer':'offer_line','tennis':'line'}
def rows(s):
    with gzip.open(f'{SNAP}/{s}/last_prematch.jsonl.gz','rt',encoding='utf-8') as f:
        for l in f:
            r=json.loads(l)
            if r.get('view')==LINEVIEW[s]: yield r
def iso(ts):
    import datetime
    d=datetime.datetime.fromisoformat(ts.replace('Z','+00:00'))
    y,w,_=d.isocalendar(); return f'{y}-W{w:02d}'
out={}
for s in LINEVIEW:
    c=collections.Counter(); wk=collections.Counter(); mv=collections.defaultdict(collections.Counter)
    psum=collections.Counter(); miss=collections.defaultdict(collections.Counter); open_tab=collections.Counter()
    flags=collections.Counter(); stat=collections.Counter()
    for r in rows(s):
        o=r.get('outcome'); c[o]+=1
        if r.get('start'): wk[iso(r['start'])]+=1
        m=r.get('model_version'); mv[m]['n']+=1
        for k in ['projection_mean','projection','dist','dist_params','inputs','inputs_ref','p_over']:
            if k in r and r.get(k) in (None,'',{}): miss[m][k]+=1
        po,pu,pp=r.get('p_over'),r.get('p_under'),r.get('p_push') or 0
        if po is not None and pu is not None:
            sm=po+pu
            psum['sum_over_under~1' if abs(sm-1)<1e-3 else ('sum+push~1' if abs(sm+pp-1)<1e-3 else 'other')]+=1
        side='over' if (po or 0)>=(pu or 0) else 'under'
        stat[r.get('stat')]+=1
        if o in ('pending','unresolved'): open_tab[(r.get('stat'),side,o)]+=1
        for f in ['revision_history_missing','settled_before_start','captured_after_start','post_start','suspect_inplay']:
            if r.get(f): flags[f]+=1
    out[s]={'units':sum(c.values()),'outcomes':dict(c),'weeks':dict(sorted(wk.items())),
            'stats':dict(stat.most_common()),'p_convention':dict(psum),'flags':dict(flags),
            'missing_by_model':{k:{'n':v['n'],**dict(miss[k])} for k,v in mv.items()},
            'open_by_stat_side':{'|'.join(map(str,k)):v for k,v in sorted(open_tab.items(),key=lambda x:-x[1])[:40]}}
json.dump(out,open('gates.json','w'),indent=1)
for s,v in out.items():
    print('==',s,v['units'],v['outcomes'],v['p_convention'],v['flags']); print('  weeks',v['weeks'])
    for m,mm in list(v['missing_by_model'].items())[:8]: print('  ',m,mm)
    print('  open',list(v['open_by_stat_side'].items())[:10])
