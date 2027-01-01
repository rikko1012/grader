import json
import time
from urllib.parse import urlencode
import workspace_ev as we
import workspace_markets as wm
from tests.test_workspace_api import env, get, post, idem
from tests.test_slip_generate_api import keys_on_board
from tests.workspace_fixture import leg_of
from tests.test_price_slips import market


def ev_doc(env):
    board=keys_on_board(env)
    rows=[]
    for r in board.values():
        if r['offer']['platform']!='prizepicks':continue
        side=r['scout'].get('side')
        rows.append(dict(key='|'.join((r['sport'],'prizepicks',r['offer']['offer_id'])),side=side,
                         line=r['offer']['line'],basis='market',ev=.12,p_market=.65,sources=[dict(kind='sportsbook',age_s=30)]))
    return {'as_of':time.time(),'app':'prizepicks','entry':'power','n':2,'rows':rows}


def test_ev_slips_generate_and_recheck_existing_entry_rules(env,monkeypatch):
    monkeypatch.setenv('SCOUT_PICKEM_EV','1')
    monkeypatch.setattr(we,'shared',lambda *a:(200,json.dumps(ev_doc(env)).encode()))
    st,d=get(env,'ev-slips?app=prizepicks&entry=power&n=2&slips=1&sports=cs2')
    assert st==200 and d['version']=='ev-slips-1' and len(d['slips'])==1,d
    generated = d["slips"][0]
    assert generated["price_basis"] == "base_reference" and generated["entry_ev"] is None
    assert "ev" not in generated and "all_hit" not in generated
    board=keys_on_board(env)
    legs=[leg_of(board[(l['book'],l['row_id'])],l['side']) for l in d['slips'][0]['legs']]
    st,c=post(env,'recheck',{'idem':idem(),'legs':legs,'entry_types':{'prizepicks':'power'}})
    assert st==200 and c['entries']['prizepicks']['ok']


def test_feature_gates(env,monkeypatch):
    monkeypatch.delenv('SCOUT_PICKEM_EV',raising=False)
    monkeypatch.delenv('SCOUT_MARKET_TOOLS',raising=False)
    assert get(env,'ev-slips')[0]==404
    assert get(env,'market-slips')[0]==404


def test_market_route_checks_member_access_and_current_quotes(env,monkeypatch):
    monkeypatch.setenv('SCOUT_MARKET_TOOLS','1')
    d,r=market();r['sport']='cs2';d['sports']={'cs2':d['sports']['nba']}
    from workspace_books import _iso
    for l in r['legs']:l['seen_at']=_iso(time.time())
    monkeypatch.setattr(wm,'shared',lambda *a:(200,json.dumps(d).encode()))
    query=urlencode(dict(mode='arb',leg=r['leg_id'],books='fanduel,betrivers',stake='100',
                         quote=json.dumps([[l['book'],l['side'],l['odds']] for l in r['legs']])))
    st,out=get(env,'market-slips?'+query)
    assert st==200 and len(out['slips'])==2,out
    r['legs'][0]['odds']=2.0
    st,out=get(env,'market-slips?'+query)
    assert st==409 and 'price changed' in out['error']


def test_changed_price_names_leg_and_new_odds_over_http(env,monkeypatch):
    """2026-11-30 (C16): a refused draft says why and which price moved, so the dialog can list 'FanDuel Over moved 2.10 -> 2.05'.
    A generated draft is queued for the existing record (workspace_ev_log, params 'draft')."""
    monkeypatch.setenv('SCOUT_MARKET_TOOLS','1')
    got=[]
    monkeypatch.setattr('workspace_ev_log.record',lambda tool,rows,summary=None,params='',now=None:got.append((tool,rows,params)) or 1)
    d,r=market();r['sport']='cs2';d['sports']={'cs2':d['sports']['nba']}
    from workspace_books import _iso
    for l in r['legs']:l['seen_at']=_iso(time.time())
    monkeypatch.setattr(wm,'shared',lambda *a:(200,json.dumps(d).encode()))
    q=lambda quote:'market-slips?'+urlencode(dict(mode='arb',leg=r['leg_id'],books='fanduel,betrivers',stake='250',quote=json.dumps(quote)))
    st,out=get(env,q([[l['book'],l['side'],l['odds']] for l in r['legs']]))
    assert st==200 and [s['stake'] for s in out['slips']]==[125.0,125.0] and out['minimum_return']==262.5
    assert all(isinstance(s['age_s'],(int,float)) for s in out['slips'])
    assert got and got[0][0]=='arb' and got[0][2]=='draft' and got[0][1][0]['draft'] is True
    st,out=get(env,q([['fanduel','over',2.2],['betrivers','under',2.1]]))
    assert st==409 and out['reason']=='price_changed' and 'price changed' in out['error']
    assert out['legs']==[{'book':'fanduel','book_label':'fanduel','side':'over','now':2.1,'was':2.2,'age_s':out['legs'][0]['age_s']}]
    assert len(got)==1                                                       # a refused draft is not on the record


def _ev_cutoffs(env, monkeypatch, *, starting_age):
    from datetime import datetime, timezone
    from offer_sizing import quote_window
    from workspace_books import _ts

    # Keep two independent clocks. The oldest source is on the opposite
    # end of the fixture from the oldest app quote.
    now = int(time.time())
    until = {}
    for i, offer in enumerate(row for row in env.rows if row['book'] == 'prizepicks'):
        seen = now - 1200 + 10 * i
        offer['updated_at'] = datetime.fromtimestamp(seen, timezone.utc).isoformat()
        until[str(offer['id'])] = seen + quote_window('cs2')
    monkeypatch.setenv('SCOUT_PICKEM_EV','1')
    doc=ev_doc(env)
    for i,r in enumerate(doc['rows']):
        r['sources'] = [dict(kind='sportsbook', age_s=starting_age + 5 * i)]
    monkeypatch.setattr(we,'shared',lambda *a:(200,json.dumps(doc).encode()))
    st,d=get(env,'ev-slips?app=prizepicks&entry=power&n=2&slips=1&sports=cs2')
    assert st==200 and d['slips'],d
    slip = d['slips'][0]
    rows={(r['key'],r['side']):r for r in doc['rows']}
    ages = [rows[('|'.join((leg['sport'], leg['book'], str(leg['row_id']))), leg['side'])]['sources'][0]['age_s']
            for leg in slip['legs']]
    quotes = [until[str(leg['row_id'])] for leg in slip['legs']]
    assert len(set(ages)) == len(set(quotes)) == 2
    book = int(doc['as_of'] + we.price_limits()['sportsbook'] - max(ages))
    return _ts(slip['expires_at']), book, min(quotes)


def test_ev_slips_carry_expires_at_from_oldest_source(env, monkeypatch):
    actual, book, quote = _ev_cutoffs(env, monkeypatch, starting_age=we.price_limits()['sportsbook'] - 120)
    assert actual == book < quote


def test_ev_slips_stop_at_earlier_app_quote(env, monkeypatch):
    actual, book, quote = _ev_cutoffs(env, monkeypatch, starting_age=30)
    assert actual == quote < book
