import copy
import json

import pytest
import workspace_draftkings as dk


@pytest.fixture
def board(monkeypatch):
    base = {'sport': 'nba', 'event': {'id': 'nba:espn:1', 'start_utc': dk.wb._iso(3000)},
            'player': {'id': 'nba:player:espn:7', 'key': '7', 'name': 'Example'},
            'market': {'stat': 'points', 'period': 'full_game'},
            'offer': {'platform': 'underdog', 'platform_label': 'Underdog', 'line': 20.5, 'offer_id': 'ud'},
            'scout': {'grade': 'A', 'side': 'over', 'p_side': .65, 'p_over': .65, 'p_under': .35,
                      'projection': 23, 'units': 1}, 'history': {'l5': {'n': 5, 'wins': 3}}}
    prop = {'player_id': '7', 'market': 'points', 'period': 'game', 'kind': 'line', 'line': 20.5,
            'revision_id': 42, 'seen_at': dk.wb._iso(900), 'reported_prices': [-117, 105]}
    doc = {'league': 'nba', 'events': [{'id': 'espn:1', 'start_utc': dk.wb._iso(3000), 'reference_props': [prop]}]}
    monkeypatch.setattr(dk.wb, 'records', lambda *a: ([base], {}))
    monkeypatch.setattr(dk.workspace_game_books, 'shared', lambda *a: (200, json.dumps(doc).encode()))
    return base, prop, doc


def test_exact_identity_keeps_reported_odds_not_executable(board):
    base, _, _ = board
    original = copy.deepcopy(base)
    status, d = dk.build(None, 'nba', 1000)
    assert status == 200 and len(d['records']) == 1
    r = d['records'][0]
    assert r['offer']['reported_prices'] == [-117, 105]
    assert not r['offer']['over']['offered'] and not r['offer']['under']['offered']
    assert not r['offer']['slip'] and not r['extra']['price_comparable']
    # owner 2026-11-13: the exact same line's saved grade is shown (side, chance, letter), never a stake
    assert r['scout']['grade'] == 'A' and r['scout']['side'] == 'over' and r['scout']['p_side'] == .65 and r['scout']['units'] is None
    assert 'stakes are set for that entry only' in r['scout']['stake_reason']
    assert r['scout']['projection'] == 23 and r['offer']['revision'] == '42'
    assert base == original


def test_exact_line_priced_far_from_even_is_held_like_other_books(board):
    board[1]['reported_prices'] = [-400, 300]                   # one side ~78% after the margin: cap-3, whichever side it is
    r = dk.build(None, 'nba', 1000)[1]['records'][0]
    assert r['scout']['grade'] is None and r['scout']['side'] is None and r['scout']['hold']['reason'] == dk.wb.CAP_TEXT
    assert r['scout']['projection'] == 23


def test_other_line_shows_projection_but_no_grade(board):
    board[1]['line'] = 25.5
    r = dk.build(None, 'nba', 1000)[1]['records'][0]
    assert r['scout']['grade'] is None and r['scout']['side'] is None and r['scout']['projection'] == 23


@pytest.mark.parametrize('field,value', [('player_id', '8'), ('market', 'assists'), ('period', '1q'),
                                       ('seen_at', '1970-01-01T00:20:00+00:00')])
def test_mismatch_and_future_quote_not_joined(board, field, value):
    board[1][field] = value
    assert dk.build(None, 'nba', 1000)[1]['records'] == []


def test_wrong_event_stale_and_started_hidden(board):
    event = board[2]['events'][0]
    event['id'] = 'espn:2'
    assert dk.build(None, 'nba', 1000)[1]['records'] == []
    event['id'] = 'espn:1'
    board[2]['stale'] = True
    assert dk.build(None, 'nba', 1000)[1]['feed']['state'] == 'stale'
    board[2]['stale'] = False
    event['start_utc'] = dk.wb._iso(999)
    assert dk.build(None, 'nba', 1000)[1]['records'] == []


def test_other_line_cannot_inherit_probability_or_history(board):
    board[1]['line'] = 25.5
    r = dk.build(None, 'nba', 1000)[1]['records'][0]
    assert r['scout']['p_over'] is None and r['history']['l5'] is None


def test_half_point_line_is_not_treated_as_decimal_price(board):
    board[1]["line"] = 0.5
    assert dk.build(None, "nba", 1000)[1]["records"][0]["offer"]["line"] == 0.5


@pytest.mark.parametrize('order', [1, -1])
def test_the_card_lists_a_total_and_its_or_more_market_once(board, monkeypatch, order):
    """afterreview-1225: ESPN sends "21 or more" as over 20.5, the number of the total: the card printed DraftKings 20.5 as its line and
    again under Other lines. The real records go through the card's own reader here."""
    import card_books as cb
    _, prop, doc = board
    rungs = [prop, dict(prop, kind='milestone', reported_prices=[-117]), dict(prop, kind='milestone', line=24.5, reported_prices=[240])]
    doc['events'][0]['reference_props'] = rungs[::order]
    st, tab = dk.build(None, 'nba', 1000)
    assert st == 200 and sorted((r['offer']['line'], r['market']['line_type']) for r in tab['records']) == [
        (20.5, 'alternate'), (20.5, 'book line'), (24.5, 'alternate')]                           # the tab keeps every market
    for d in (cb._EXTRA, cb._BOARD):
        d.clear()
    monkeypatch.setattr(cb.bp, 'enabled_ids', lambda: ['draftkings'])
    monkeypatch.setattr(cb.wb, 'board', lambda *a: (200, json.dumps(tab).encode()))
    for name in ('_live', '_listing_records', '_board_lines', '_snapshot_rows', '_live_rows', '_comparison_lines'):
        monkeypatch.setattr(cb, name, lambda *a, _n=name: {} if _n == '_live' else [])
    try:
        out = cb.collect(None, 'nba', [], None, 1000)
    finally:
        cb._EXTRA.clear()
    assert len(out) == 1
    assert [(x['line'], x['line_type'], x['main']) for x in sorted(next(iter(out.values())), key=lambda x: x['line'])] == [
        (20.5, 'book line', True), (24.5, 'alternate', False)]
