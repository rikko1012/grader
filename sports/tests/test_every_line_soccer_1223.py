"""every-line-1223, soccer: PrizePicks listed 9,946 goblins and demons on Dec 23 and the board showed none. They are kept in a file of
their own (sports/new_sports/alternates.py); the standard board, its state and its bytes stay what they were."""
import copy
import json
from datetime import datetime, timezone

import pytest

from sports import expansion_board as board, expansion_offers as offers, pp_slate
from sports.new_sports import alternates
from sports.tests.test_pp_soccer_leagues_1119 import pp_tab

AT = datetime(2026, 12, 23, 17, tzinfo=timezone.utc)
FULL = (('Arsenal', 'Arsenal FC'), ('Tottenham', 'Tottenham Hotspur'))


def slate():
    t82 = pp_tab(82, 'SOCCER', [('a', 'p1', 'Shots', 2.5, 'standard'), ('b', 'p1', 'Shots', 4.5, 'demon'), ('c', 'p1', 'Shots', 1.5, 'goblin')])
    epl = pp_tab(14, 'EPL', [('d', 'p2', 'Shots', 1.5, 'standard'), ('e', 'p2', 'Shots', 3.5, 'demon'), ('f', 'p2', 'Throw Ins', 2.5, 'standard'),
                             ('g', 'p9', 'Shots', 5.5, 'standard'), ('b', 'p2', 'Shots', 9.5, 'demon')], teams=('Arsenal', 'Spurs'), full=FULL)
    next(x for x in epl['included'] if x['type'] == 'new_player' and x['id'] == 'p9')['attributes'].update(combo=True, name='Ann One + Bea Two')
    for t, i, n in ((t82, 82, 'SOCCER'), (epl, 14, 'EPL')):
        t['included'].append({'type': 'league', 'id': str(i), 'attributes': {'name': n}})
    return {82: t82, 14: epl}


@pytest.fixture
def shared(tmp_path, monkeypatch):
    tabs = slate()

    class Current:
        observed = AT.isoformat()
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def league(self, lid): return copy.deepcopy(tabs.get(lid) or {'data': [], 'included': []})
    monkeypatch.setattr(pp_slate, 'Current', Current)
    monkeypatch.setattr(pp_slate, 'enabled', lambda: True)
    monkeypatch.setattr(board, 'root', lambda s: tmp_path / s)
    return tmp_path


def test_every_goblin_and_demon_of_every_tab_is_kept_once_and_the_standard_rows_do_not_change(shared, monkeypatch):
    monkeypatch.setenv('SCOUT_PP_ALL_LINES_SOCCER', '0')
    before, plain = board._shared_pp('soccer')
    assert not (shared / 'soccer' / alternates.FILE).exists() and 'alternates' not in plain
    monkeypatch.delenv('SCOUT_PP_ALL_LINES_SOCCER')
    rows, source = board._shared_pp('soccer')
    assert rows == before and source.pop('alternates') == 5 and source == plain
    doc = json.loads((shared / 'soccer' / alternates.FILE).read_text())
    lines = {x[0]: (p['o'], x) for p in doc['props'] for x in p['l']}
    assert set(lines) == {'b', 'c', 'e', 'f', 'g'} and doc['lines'] == 5 and doc['built_at'] == AT.isoformat()
    assert lines['b'][1][1:4] == [4.5, 'demon', 1] and lines['c'][1][2] == 'goblin'       # tab 82 first; the same id is not taken twice
    assert lines['e'][0]['competition_code'] == 'eng.1' and lines['e'][0]['stat'] == 'shots'
    # a market we have no name for, and two players on one line: the app's words, never a guess, never in the forecast path
    assert (lines['f'][0]['stat'], lines['f'][0]['label'], lines['f'][1][2:4]) == (alternates.key('Throw Ins'), 'Throw Ins', ['standard', 3])
    assert (lines['g'][0]['player'], lines['g'][0]['stat']) == ('Ann One + Bea Two', alternates.key('Shots', True))
    assert not {'f', 'g'} & {r['offer_id'] for r in rows}


def test_the_reader_of_the_forecast_path_is_what_it_was():
    t = slate()[14]
    assert {r['offer_id'] for r in offers.prizepicks(t, 'soccer', AT.isoformat(), 14)} == {'d', 'e', 'b'}


def test_the_board_route_adds_them_with_a_stamp_only_when_asked(shared, monkeypatch):
    board._shared_pp('soccer')
    monkeypatch.setattr(board, 'board', lambda req: (200, {}))
    monkeypatch.setattr(board, 'research_body', lambda sport, data: b'{"offers":[]}')
    monkeypatch.setattr(alternates.time, 'time', lambda: AT.timestamp() + 10)
    alternates._PANEL.clear()

    class Req:
        query = {'sport': 'soccer', 'research': '1', 'alternates': '1'}
    body = lambda: board._research_response(Req, 'soccer')[1]
    got = json.loads(body())
    assert got['offers'] == [] and got['alternates']['lines'] == 5 and got['stamp'] == json.loads(body())['stamp']
    monkeypatch.setattr(board, 'research_body', lambda sport, data: b'{"offers":[1]}')
    assert json.loads(body())['stamp'] != got['stamp']
    monkeypatch.setenv('SCOUT_PP_ALL_LINES_SOCCER', '0')
    assert body() == b'{"offers":[1]}'
    monkeypatch.delenv('SCOUT_PP_ALL_LINES_SOCCER'); Req.query = {'sport': 'soccer', 'research': '1'}
    assert body() == b'{"offers":[1]}'


def test_a_failure_in_the_goblins_never_costs_the_standard_board(shared, monkeypatch):
    whole = board._shared_pp('soccer')[0]
    kept = (shared / 'soccer' / alternates.FILE).read_bytes()
    monkeypatch.setattr(board, '_every_alternate', lambda *a: (_ for _ in ()).throw(KeyError('x')))
    rows, source = board._shared_pp('soccer')
    assert rows == whole and source['ok'] and 'alternates' not in source
    assert (shared / 'soccer' / alternates.FILE).read_bytes() == kept          # no half list: the last one runs out by its own clock
