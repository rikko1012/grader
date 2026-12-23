"""every-line-1223 (owner 2026-12-23: "we need to have every single player prop available with a model grade and stake"): every
line PrizePicks lists for the newer leagues is kept: goblins and demons beside the standard file, new markets and period leagues in it."""
import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from sports import api_newsports, pp_slate as pp
from sports.new_sports import alternates, capture_health, member, offers, quotes, research
from sports.tests.test_combined_slate_1213 import NOW, chunks

FIX = Path(__file__).parent / 'fixtures/new_sports_1210'
AT = '2026-12-10T00:00:00+00:00'


def body(sport='cbb'):
    return json.loads((FIX / f'pp_{sport}.json').read_text())


def add(b, n, base=0, **attrs):
    """A copy of row `base` as a new line."""
    p = copy.deepcopy(b['data'][base])
    p['id'] = str(9000000 + n)
    p['attributes'].update(attrs)
    b['data'].append(p)
    return p


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(quotes, "record_quote_history", lambda *a, **k: {"state": "ok"})


def base_line(b, sport):
    return offers.prizepicks(b, sport, AT)['offers'][0]


def row_of(b, offer):
    return next(i for i, p in enumerate(b['data']) if p['id'] == offer['offer_id'])


def test_goblins_and_demons_are_kept_beside_the_standard_lines_with_the_side_the_app_offers():
    b = body(); o = base_line(b, 'cbb'); i = row_of(b, o)
    add(b, 1, i, odds_type='goblin', line_score=o['line'] - 5, allowed_wager_types='over')
    add(b, 2, i, odds_type='demon', line_score=o['line'] + 5, allowed_wager_types='over')
    before, r = offers.prizepicks(body(), 'cbb', AT), offers.prizepicks(b, 'cbb', AT)
    assert r['offers'] == before['offers'] and 'alternate_line' not in r['excluded']
    new = [a for a in r['alternates'] if a['offer_id'].startswith('9000')]
    assert {(a['variant'], a['line']) for a in new} == {('goblin', o['line'] - 5), ('demon', o['line'] + 5)}
    assert all(set(a['sides']) == {'over'} and a['player_id'] == o['player_id'] and a['stat'] == o['stat'] for a in new)


def test_a_market_without_a_name_of_ours_keeps_the_apps_words_and_is_counted():
    b = body(); i = row_of(b, base_line(b, 'cbb'))
    add(b, 1, i, stat_type='Dunks'); add(b, 2, i, stat_type='Free Throws Made'); add(b, 3, i, stat_type='1H Points')
    r = offers.prizepicks(b, 'cbb', AT)
    got = {o['offer_id'][-1]: o for o in r['offers'] if o['offer_id'].startswith('9000')}
    assert got['1']['stat'] == alternates.key('Dunks') and got['1']['label'] == 'Dunks' and got['1']['scope'] == 'full_game'
    assert got['2']['stat'] == 'free_throws_made' and (got['3']['stat'], got['3']['scope']) == ('points', 'first_half')
    assert r['unnamed'] == {'Dunks|Full': 1} and 'unsupported_market_period' not in r['excluded']
    assert [offers.view_only(got[k]) for k in '123'] == [True, True, True] and not offers.view_only(r['offers'][0])


def test_the_switch_puts_back_the_lines_of_the_day_before(monkeypatch):
    b = body(); i = row_of(b, base_line(b, 'cbb'))
    add(b, 1, i, stat_type='Dunks'); add(b, 2, i, odds_type='demon')
    monkeypatch.setenv('SCOUT_PP_ALL_LINES', '0')
    r = offers.prizepicks(b, 'cbb', AT)
    assert set(r) == {'offers', 'excluded', 'received'}
    assert not [o for o in r['offers'] if o['offer_id'].startswith('9000')]
    assert r['excluded']['unsupported_market_period'] >= 1 and r['excluded']['alternate_line'] >= 1
    assert pp.children({'listed': {'184': ['CFB1H', 59]}}) == {}


def test_every_word_and_period_reads_as_itself():
    m = offers.market
    assert m('cfb', 'Receiving TDs', 'Full') == ('rec_td', 'full_game', True)
    assert m('cfb', 'Rush+Rec TDs', 'Full') == ('rush_rec_td', 'full_game', True)
    assert m('cfb', 'Rush Yards', '1H', 'first_half')[:2] == ('rush_yds', 'first_half')
    assert m('cfb', 'Rush Yards', '1Q', 'first_half') == (None, None, False)          # a period league never relabels another period
    assert m('cfb', 'Rush Yards', '9X') == (None, None, False)
    assert m('valorant', 'MAPS 1-2 Kills', 'MAP 3') == (None, None, False)            # the two must agree
    assert m('valorant', 'MAPS 1-2 Plants', 'MAPS 1-2') == (alternates.key('Plants'), 'maps1_2', False)
    # the key is the one an NBA line of the same words has, so nothing is a guess at another stat
    from sports.listed import stat_key
    assert alternates.key('Dunks') == stat_key('nba', 'Dunks', 'Dunks', True)


def test_two_players_on_one_line_keep_their_names():
    b = body(); i = row_of(b, base_line(b, 'cbb'))
    p = add(b, 1, i, stat_type='Points (Combo)')
    who = copy.deepcopy(next(x for x in b['included'] if x['type'] == 'new_player' and x['id'] == p['relationships']['new_player']['data']['id']))
    who['id'] = '777'; who['attributes'].update(combo=True, name='Ann One + Bea Two', display_name='Ann One + Bea Two')
    b['included'].append(who); p['relationships']['new_player']['data']['id'] = '777'
    o = next(o for o in offers.prizepicks(b, 'cbb', AT)['offers'] if o['offer_id'].startswith('9000'))
    assert o['player'] == 'Ann One + Bea Two' and o['stat'] == alternates.key('Points (Combo)', True)


def _slate(tmp_path, b):
    b = {**b, 'meta': dict(current_page=1, total_pages=1)}
    return quotes.combined(tmp_path, clock=lambda: NOW, reader=lambda p: pp.save_stream(p, chunks(b), NOW))


def alternate_board(tmp_path):
    b = body(); at = datetime.fromtimestamp(NOW, timezone.utc).isoformat()
    i = row_of(b, offers.prizepicks(b, 'cbb', at)['offers'][0])
    for n in range(1, 4):
        add(b, n, i, odds_type='demon', line_score=20.5 + n, allowed_wager_types='over')
    return b


def test_the_collector_writes_them_to_a_file_of_their_own_and_stores_no_history_of_them(tmp_path, monkeypatch):
    stored = []
    monkeypatch.setattr(quotes, "record_quote_history", lambda d, rows, *a, **k: stored.extend(rows) or {"state": "ok"})
    b = alternate_board(tmp_path); add(b, 8, 0, stat_type='Dunks', odds_type='standard')
    _slate(tmp_path, b)
    base = json.loads((tmp_path / 'cbb/offers.json').read_text())
    doc = json.loads((tmp_path / 'cbb/alternates.json').read_text())
    assert not {'alternates', 'unnamed'} & set(base) and base['inventory_rows'] == len(base['offers'])
    assert {o['variant'] for o in base['offers']} == {'standard'} and any(o['label'] == 'Dunks' for o in base['offers'])
    assert not [o for o in stored if o['label'] == 'Dunks' or o['variant'] != 'standard'] and stored
    assert doc['lines'] == sum(len(p['l']) for p in doc['props']) >= 3 and doc['built_at'] == base['built_at']
    lines = [x for p in doc['props'] for x in p['l'] if x[0].startswith('9000')]
    assert [(x[1], x[2], x[3]) for x in lines] == [(21.5, 'demon', 1), (22.5, 'demon', 1), (23.5, 'demon', 1)]
    health = next(r for r in capture_health.status(tmp_path, env={'SCOUT_NEW_SPORTS_PRIZEPICKS': '1'}, now=NOW + 1)
                  if r['sport'] == 'cbb' and r['platform'] == 'prizepicks')
    assert health['alternates'] == doc['lines'] and health['unnamed'] == {'Dunks|Full': 1}


def test_a_period_league_is_followed_by_name_and_never_takes_the_full_games_off(tmp_path):
    b = body('cfb')
    one = json.loads(json.dumps(body('cfb')).replace('"id": "15"', '"id": "184"').replace('"league_id": 15', '"league_id": 184'))
    for k, x in enumerate(one['data']):
        x['id'] = f'55{k}'
    for x in one['included']:
        if x['type'] == 'league': x['attributes']['name'] = 'CFB1H'
        if x['type'] == 'duration': x['attributes']['name'] = '1H'; x['id'] = 'h' + x['id']
        if x['type'] == 'new_player': x['id'] = 'h' + x['id']
    for x in one['data']:
        for name in ('duration', 'new_player'):
            x['relationships'][name]['data']['id'] = 'h' + x['relationships'][name]['data']['id']
    have = {(x['type'], x['id']) for x in b['included']}
    b['data'] += one['data']; b['included'] += [x for x in one['included'] if (x['type'], x['id']) not in have]
    b['meta'] = dict(current_page=1, total_pages=1)
    f = tmp_path / pp.FILE
    head = pp.save_stream(f, chunks(b), NOW)
    assert pp.children(head) == {184: ('cfb', 'first_half')} and '184' not in head['counts']
    quotes.combined(tmp_path, clock=lambda: NOW + 1, reader=lambda p: pp.save_stream(p, chunks(b), NOW + 1))
    got = json.loads((tmp_path / 'cfb/offers.json').read_text())
    assert {o['scope'] for o in got['offers']} == {'full_game', 'first_half'} and got['received'] == len(b['data'])
    half = [o for o in got['offers'] if o['scope'] == 'first_half']
    assert half and all(o['player_id'].startswith('cfb:prizepicks:') for o in half)
    broken = quotes._with_periods
    with pytest.MonkeyPatch.context() as m:
        m.setattr(quotes, 'prizepicks', lambda *a, **k: (_ for _ in ()).throw(ValueError('x')))
        parsed, seen = {'offers': [1]}, {}
        with pp.Current(f, NOW + 2) as snap:
            broken('cfb', snap, parsed, seen)
        assert parsed == {'offers': [1]} and seen == {'184': 'ValueError'}


def test_the_board_route_adds_them_only_when_asked_and_only_while_the_list_is_fresh(tmp_path, monkeypatch):
    b = alternate_board(tmp_path); _slate(tmp_path, b)
    monkeypatch.setattr(member, '_default_root', lambda: tmp_path)
    monkeypatch.setattr(member, 'board', lambda root, sport: (200, b'{"rows":[]}'))
    class R:
        query = {'sport': 'cbb', 'alternates': '1'}
    monkeypatch.setattr(alternates.time, 'time', lambda: NOW + 10)
    got = json.loads(api_newsports.board(R)[1])
    assert got['rows'] == [] and got['alternates']['lines'] >= 3 and got['alternates']['props'][0]['o']['player']
    assert alternates.panel(tmp_path, 'cbb', NOW + 11) is alternates.panel(tmp_path, 'cbb', NOW + 12)     # one copy, shared
    assert alternates.panel(tmp_path, 'cbb', NOW + 301) is None and alternates.panel(tmp_path, 'nhl', NOW) is None
    monkeypatch.setenv('SCOUT_PP_ALL_LINES', '0')
    assert api_newsports.board(R)[1] == b'{"rows":[]}'
    monkeypatch.delenv('SCOUT_PP_ALL_LINES'); R.query = {'sport': 'cbb'}
    assert api_newsports.board(R)[1] == b'{"rows":[]}'


def test_past_games_are_looked_up_once_per_prop_and_not_where_the_board_has_them(tmp_path, monkeypatch):
    b = alternate_board(tmp_path); _slate(tmp_path, b)
    props = json.loads((tmp_path / 'cbb/alternates.json').read_text())['props']
    p = next(p for p in props if any(x[0].startswith('9000') for x in p['l']))
    ask = alternates.missing(tmp_path, 'cbb', {'rows': []}, NOW + 5)
    assert alternates.prop_id(p['o']) in {alternates.prop_id(a['offer']) for a in ask}
    row = {'offer': p['o'], 'link': {'player_id': 'cbb:espn:1', 'event_id': 'cbb:espn:2'}, 'research_log': {'games': [[1]], 'player_id': 'cbb:espn:1'}}
    ask2 = alternates.missing(tmp_path, 'cbb', {'rows': [row]}, NOW + 5)
    assert alternates.prop_id(p['o']) not in {alternates.prop_id(a['offer']) for a in ask2}
    (tmp_path / 'cbb/history.db').write_bytes(b'')
    from sports.new_sports import member_research
    def attach(d, sport, rows, *a, **k):
        for r in rows[:1]:
            r['research_log'] = {'games': [['e', 't', 'X', 12]], 'player_id': 'cbb:espn:1', 'event_id': 'cbb:espn:2', 'stat': 'points', 'scope': 'full_game'}
    monkeypatch.setattr(member_research, 'attach', attach)
    assert alternates.logs(tmp_path, 'cbb', ask, NOW + 5, 5) == 1
    assert alternates.missing(tmp_path, 'cbb', {'rows': []}, NOW + 6) == []           # found or not: not asked again now
    got = json.loads(alternates.panel(tmp_path, 'cbb', NOW + 7))
    assert sum('log' in x for x in got['props']) == 1
    assert alternates.missing(tmp_path, 'cbb', {'rows': []}, NOW + 200 + alternates.LOG_RETRY_S) == []    # and never from an old list


def test_new_formulas_add_up_and_leave_the_forecast_artifact_alone():
    box = dict(pts=20, reb=10, ast=4, stl=1, blk=2, tov=3, fgm=8, fga=15, fg3m=2, fg3a=6)
    row = lambda n: dict(sport='cbb', player_id='p', event_id=f'e{n}', scope='full_game', start=f'2026-11-0{n}T00:00:00+00:00', opponent='X',
                         known_at='2026-11-09T00:00:00+00:00', context={}, stats=box)
    value = lambda stat: research.card([row(1)], 'cbb', 'p', stat, 5, before='2026-12-01T00:00:00+00:00')['games'][0]['value']
    assert value('fantasy') == 20 + 12 + 6 + 3 + 6 - 3 and value('twos_made') == 6 and value('twos_attempted') == 9 and value('pra') == 34
    from sports.new_sports import forecast
    assert not set(research.EXTRA['cbb']) & set(research.MARKETS['cbb']) and not set(research.EXTRA['cbb']) & set(forecast.MARKETS['cbb'])


def test_a_market_no_model_covers_takes_no_forecast_slot():
    src = Path(alternates.__file__).with_name('shadow.py').read_text(encoding='utf-8')
    assert 'if view_only(offer) or' in src and 'from .offers import view_only' in src
