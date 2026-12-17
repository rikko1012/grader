"""audit-ev-1210 (live audit 2026-12-10): ONE EV eligibility breakdown for the rows, the ready slips and manual EV generation, the
AWPer-headshot words only for CS2, and "1 leg" / "2 legs". Counts and words only: no leg, chance, EV figure or grade changes."""
import json
from datetime import datetime, timezone

# Feed times use whole seconds (workspace_books._iso). Fractional fixture
# timestamps can land one float tick ahead of the clock on Windows.

import ev_eligibility as ee
import slip_quality as sq
import workspace_api as wa
from tests.test_slip_quality import rec, build
from workspace_price_slips import positive_pool
from tests.test_workspace_api import env  # noqa: F401  (fixture)


def _row(l, ev=.08, age=30):
    return dict(key='|'.join((l['sport'], l['book'], l['row_id'])), side=l['side'], line=l['line'], basis='market', ev=ev, p_market=.6,
                sport=l['sport'], event=l['event'], sources=[dict(kind='sportsbook', age_s=age)])


def _nba_board(games=4, extra_in_game=1):
    """Five NBA legs that beat the entry on 4 games (two in game e0), like the audited board."""
    recs = [rec(f'p{i}', f'e{i}', .6, sport='nba', book='prizepicks', start='2099-01-01T00:00:00Z', kind='research', grade='A') for i in range(games)]
    recs += [rec(f'q{i}', 'e0', .6, sport='nba', book='prizepicks', start='2099-01-01T00:00:00Z', stat='points', kind='research', grade='A')
             for i in range(extra_in_game)]
    legs, _ = sq.pool(recs, research_ok=True)
    return legs


def test_max_slips_and_distinct_slips():
    assert ee.max_slips_no_repeat([2, 1, 1, 1], 4) == 1
    assert ee.max_slips_no_repeat([2, 2, 2, 2], 4) == 2
    assert ee.max_slips_no_repeat([5, 1, 1], 2) == 2          # min(c, k) caps the big game: k=2 -> 2+1+1 = 4 >= 4; k=3 -> 3+1+1 < 6
    assert ee.max_slips_no_repeat([1, 1, 1], 4) == 0
    assert ee.distinct_slips([2, 1, 1, 1], 4) == 2
    assert ee.distinct_slips([3, 3, 3], 2) == 12              # 27 combinations, capped
    assert ee.distinct_slips([1, 1], 3) == 0


def test_breakdown_stages_and_the_one_sentence():
    legs = _nba_board()
    rows = [_row(l) for l in legs] + [dict(_row(legs[0]), key='nba|prizepicks|x', ev=-.02, event='e9')]   # priced, does not beat it
    doc = {'as_of': datetime.now(timezone.utc).isoformat(timespec="seconds"), 'rows': rows}
    sup = positive_pool(legs, doc)
    sc = ee.breakdown(rows, sup, 6, ['nba'], sizes=[2, 3, 4, 5, 6])['all']
    assert sc['priced'] == {'legs': 6, 'games': 5} and sc['positive'] == {'legs': 5, 'games': 4}
    assert sc['supported'] == {'legs': 5, 'games': 4} and sc['max_picks'] == 4 and sc['largest_n'] == 4
    assert ee.available(sc) == '5 legs · 4 games available'
    t = ee.shortage(sc, 6, 1, True, 'PrizePicks')
    assert t == ('5 legs · 4 games available. A 6-pick entry needs 6 different games; 4 games have a qualifying leg. '
                 'The largest entry that can be filled is 4-pick.')
    assert 'AWPer' not in t
    sc4 = ee.breakdown(rows, sup, 4, ['nba'], sizes=[2, 3, 4, 5, 6])['all']
    assert sc4['slips_no_repeat'] == 1 and sc4['slips_repeat'] == 2
    assert ee.shortage(sc4, 4, 4, True, 'PrizePicks') == '5 legs · 4 games available. 1 of 4 slips can be filled at 4 picks without repeat props.'
    assert ee.shortage(sc4, 4, 1, True, 'PrizePicks') is None


def test_singular_words():
    one = {'priced': {'legs': 1, 'games': 1}, 'positive': {'legs': 1, 'games': 1}, 'supported': {'legs': 1, 'games': 1},
           'max_picks': 1, 'slips_no_repeat': 0, 'slips_repeat': 0, 'largest_n': None}
    assert ee.available(one) == '1 leg · 1 game available'
    assert ee.shortage(one, 2, 1, True, 'PrizePicks') == '1 leg · 1 game available. A 2-pick entry needs 2 different games; 1 game has a qualifying leg.'
    none = dict(one, supported={'legs': 0, 'games': 0})
    assert ee.shortage(none, 2, 1, True, 'PrizePicks').startswith('1 leg beats this entry, but none can go in a PrizePicks slip')
    assert build([rec('a', 'e1', .6)])['shortage'] == 'Only 1 eligible leg on PrizePicks right now.'


def test_awper_words_only_for_a_cs2_request():
    legs, _ = sq.pool([rec('a', 'e1', .6, sport='nba', kind='research')], research_ok=True)
    o = {'platform': 'prizepicks', 'entry_type': 'power', 'count': 1, 'size': 2, 'filtered': {'awp_hs': 2}}
    assert 'AWPer' not in sq.build(legs, dict(o, sports=('nba',)))['shortage']
    assert 'without AWPer headshot lines' in sq.build(legs, dict(o, sports=('cs2', 'nba')))['shortage']


def test_ev_generate_shortage_comes_from_the_breakdown(monkeypatch):
    legs = _nba_board()
    rows = [_row(l) for l in legs]
    doc = {'as_of': datetime.now(timezone.utc).isoformat(timespec="seconds"), 'rows': rows}
    monkeypatch.setattr(wa, '_slip_table', lambda s: None)
    monkeypatch.setattr(wa, '_slip_pool', lambda *a: (legs, {}))
    monkeypatch.setattr(wa, '_wire_slip', lambda s, *a: {'legs': [{'sport': l['sport'], 'book': l['book'], 'row_id': l['row_id'], 'side': l['side']} for l in s['legs']]})
    monkeypatch.setattr(wa, '_log_generated', lambda *a, **k: None)
    o = dict(platform='prizepicks', entry_type='power', count=1, size=6, sports=('nba',), mix='any', same_match=False, no_repeat=True,
             lines='standard', research=True, exclude=(), side='any', awp_hs='out')
    st, body = wa._generate(None, o, doc)
    out = json.loads(body)
    assert st == 200 and not out['slips']
    assert out['shortage'].startswith('5 legs · 4 games available. A 6-pick entry needs 6 different games')
    assert 'AWPer' not in out['shortage'] and 'eligible legs' not in out['shortage']
    assert out['pool']['ev']['supported'] == {'legs': 5, 'games': 4}
    st, body = wa._generate(None, dict(o, size=4), doc)             # the same pool fills a 4-pick slip: nothing about the legs changed
    out4 = json.loads(body)
    assert len(out4['slips']) == 1 and len(out4['slips'][0]['legs']) == 4


def test_ev_supported_reads_the_same_pool_as_generate(monkeypatch):
    legs = _nba_board()
    rows = [_row(l) for l in legs]
    doc = {'as_of': datetime.now(timezone.utc).isoformat(timespec="seconds"), 'rows': rows}
    monkeypatch.setattr(wa, '_sport_snap', lambda srv, s: {'body': object()} if s == 'nba' else None)
    monkeypatch.setattr(wa, '_slip_table', lambda s: None)
    monkeypatch.setattr(wa, '_slip_pool', lambda *a: (legs, {}))
    got = wa.ev_supported(None, 'prizepicks', ['nba', 'nfl'], doc)
    assert sorted(l['key'] for l in got) == sorted(l['key'] for l in positive_pool(legs, doc))
    el = wa.ev_eligibility('prizepicks', rows, got, 6, ['nba', 'nfl'])
    assert el['all']['supported'] == {'legs': 5, 'games': 4} and el['nfl']['supported'] == {'legs': 0, 'games': 0}


def test_ev_route_reads_the_sports_the_board_prices(env, monkeypatch):
    """A sport the EV board prices no leg in is dropped from an EV batch (no leg there can beat the entry)."""
    import workspace_ev as we
    from tests.test_price_slips_api import ev_doc
    from tests.test_workspace_api import get
    monkeypatch.setenv('SCOUT_PICKEM_EV', '1')
    doc = ev_doc(env)
    for r in doc['rows']:
        r['sport'] = 'cs2'
    monkeypatch.setattr(we, 'shared', lambda *a: (200, json.dumps(doc).encode()))
    st, d = get(env, 'ev-slips?app=prizepicks&entry=power&n=2&slips=1&sports=cs2,lol')
    assert st == 200 and d['options']['sports'] == ['cs2'] and d['slips'], d
    assert d['pool']['ev']['supported']['legs'] >= 2
