"""DraftKings inventory comes from the same exact references as the display tab."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

import workspace_books as wb
import workspace_draftkings as dk

NOW = 1798500000


def _base(sport='nba', platform='underdog', line=20.5):
    return {'sport': sport,
            'event': {'id': sport + ':espn:123', 'start_utc': wb._iso(NOW + 600)},
            'player': {'id': sport + ':player:espn:7', 'key': '7', 'name': 'Example'},
            'market': {'stat': 'points', 'period': 'full_game'},
            'offer': {'platform': platform, 'platform_label': platform, 'line': line,
                      'offer_id': platform + str(line), 'expires_at': wb._iso(NOW - 1)},
            'scout': {'grade': 'A', 'p_side': .63, 'side': 'over', 'projection': 21, 'units': 1}}


def _prop(**changes):
    return dict({'player_id': '7', 'market': 'points', 'period': 'game', 'kind': 'line',
                 'line': 20.5, 'seen_at': wb._iso(NOW - 30), 'reported_prices': [-110, 105]}, **changes)


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setattr(wb, '_LINES', {})
    records = [_base()]
    doc = {'league': 'nba', 'observed_at': wb._iso(NOW - 10), 'events': [
        {'id': 'espn:123', 'start_utc': wb._iso(NOW + 600), 'reference_props': [_prop()]}]}
    monkeypatch.setattr(wb, 'records', lambda *a: (records, {}))
    monkeypatch.setattr(dk.workspace_game_books, 'shared', lambda *a: (200, json.dumps(doc).encode()))
    return records, doc, doc['events'][0]


def compare(monkeypatch, expected, now=NOW, sport='nba'):
    status, tab = dk.build(None, sport, now)
    assert status == 200
    locks = [wb._lock_epoch(r) for r in tab['records']]
    feed = tab['feed']
    actual = sum(t is None or t > now for t in locks) if feed['state'] in wb.HEALTHY else None
    assert actual == expected
    with monkeypatch.context() as m:
        def forbidden(*args, **kwargs):
            pytest.fail('Counting must not build, grade, cache or serialize a display tab')
        m.setattr(wb, 'derive', forbidden)
        m.setattr(wb, 'board', forbidden)
        m.setattr(dk, '_cap_reported', forbidden)
        assert wb.open_lines(None, sport, 'draftkings', now) == actual
        assert wb.feed_note(sport, 'draftkings') == (feed['state'], feed['at'])
    return tab


@pytest.mark.parametrize('sport', ['nba', 'nfl'])
def test_distinct_references_without_display_rows(monkeypatch, source, sport):
    records, doc, e = source
    doc['league'] = sport
    records[:] = [_base(sport)]
    e['reference_props'] += [_prop(), _prop(kind='milestone'), _prop(line=21.5),
                             _prop(period='1h'), _prop(market='assists'), _prop(player_id='9'),
                             _prop(line=22.5, reported_prices=[]), _prop(seen_at=wb._iso(NOW - 60), reported_prices=[])]
    doc['events'].append(deepcopy(e))  # duplicate event cannot double the total
    before = deepcopy(source)
    tab = compare(monkeypatch, 3, sport=sport)
    assert source == before
    assert not any(r['offer']['slip'] or r['scout'].get('units') for r in tab['records'])
    assert all(r['scout'].get('grade') is None for r in tab['records'] if r['offer']['line'] == 21.5)


@pytest.mark.parametrize('field, value, expected', [
    ('lock_utc', wb._iso(NOW), 0), ('lock_utc', 'invalid', 0), ('started', True, 0),
    ('locked', True, 0), ('status', 'live', 0), ('lock_utc', wb._iso(NOW + 1), 1),
    ('start_utc', wb._iso(NOW + 660), 1), ('start_utc', wb._iso(NOW + 661), 0)])
def test_actual_base_clock_and_one_minute_tolerance(monkeypatch, source, field, value, expected):
    source[0][0]['event'][field] = value
    compare(monkeypatch, expected)


def test_uses_preferred_exact_or_first_base_for_the_lock(monkeypatch, source):
    rows, _, e = source
    rows.insert(0, _base(platform='prizepicks'))
    rows[1]['event']['lock_utc'] = wb._iso(NOW)
    # At 20.5 the preferred exact Underdog base has locked. At 21.5 the
    # first base, PrizePicks, still has time. Neither inherits DFS expiration.
    e['reference_props'].append(_prop(line=21.5))
    compare(monkeypatch, 1)
    rows[1]['market']['line_type'] = 'alternate'
    compare(monkeypatch, 2)


@pytest.mark.parametrize('age, seen, expected', [
    (1800, 5400, 1), (1800, 5401, None), (1801, 30, None),
    (-60, 0, 1), (-61, 0, None), (0, -1, None)])
def test_feed_and_individual_reference_boundaries(monkeypatch, source, age, seen, expected):
    _, doc, e = source
    doc['observed_at'] = wb._iso(NOW - age)
    e['reference_props'] = [_prop(seen_at=wb._iso(NOW - seen))]
    compare(monkeypatch, expected)


def test_latest_price_or_removal_wins_and_never_restamps_last_read(monkeypatch, source):
    _, doc, e = source
    compare(monkeypatch, 1)
    e['reference_props'].insert(0, _prop(reported_prices=[], seen_at=wb._iso(NOW - 5)))
    compare(monkeypatch, 0)
    e['reference_props'] = [_prop(), _prop(reported_prices=[150])]
    compare(monkeypatch, 0)
    e['reference_props'] = [_prop(reported_prices=[], price_over=-115)]
    compare(monkeypatch, 1)
    e['seen_at'] = wb._iso(NOW - 29)
    compare(monkeypatch, None)
    assert wb.feed_note('nba', 'draftkings') == ('stale', wb._iso(NOW - 30))
    doc['events'] = []
    compare(monkeypatch, 0)
    assert wb.feed_note('nba', 'draftkings') == ('empty', None)


def test_cached_tab_cannot_outlive_a_quote_or_revive_a_withdrawal(monkeypatch, source):
    _, _, e = source
    e['reference_props'] = [_prop(seen_at=wb._iso(NOW - 5400))]
    tab = dk.build(None, 'nba', NOW)[1]
    wb._note_lines('nba', 'draftkings', b'cached', tab)
    compare(monkeypatch, None, NOW + 1)
    e['reference_props'] = []
    compare(monkeypatch, 0, NOW + 2)


def test_failure_is_unknown_and_does_not_erase_latest_read(monkeypatch, source):
    _, doc, _ = source
    compare(monkeypatch, 1)
    prior = wb.feed_note('nba', 'draftkings')
    doc['source'] = 'different'
    assert wb.open_lines(None, 'nba', 'draftkings', NOW) is None
    assert wb.feed_note('nba', 'draftkings') == prior
    monkeypatch.setattr(dk.workspace_game_books, 'shared', lambda *a: (503, b''))
    assert wb.open_lines(None, 'nba', 'draftkings', NOW) is None
    monkeypatch.setattr(wb, 'records', lambda *a: (None, None))
    assert wb.open_lines(None, 'nba', 'draftkings', NOW) is None
    assert wb.open_lines(None, 'cs2', 'draftkings', NOW) is None


@pytest.mark.parametrize('disappears_during_read', [False, True])
def test_respects_the_same_withdrawal_guards_as_a_board(monkeypatch, source, disappears_during_read):
    checks = iter([False, True] if disappears_during_read else [True])
    monkeypatch.setattr(wb, 'withdrawn', lambda pid: next(checks))
    assert wb.open_lines(None, 'nba', 'draftkings', NOW) is None
    assert wb.feed_note('nba', 'draftkings') == (None, None)


def test_reads_the_existing_shared_inputs_once_and_rechecks_a_warm_quote(monkeypatch):
    monkeypatch.setattr(wb, '_LINES', {})
    raw = b'parsed-board'
    monkeypatch.setattr(wb, '_PARSED', {'nba': (raw, [_base()])})
    monkeypatch.setattr(wb, 'snap', lambda *a: {'body': raw})
    monkeypatch.setattr(wb, 'time', SimpleNamespace(time=lambda: NOW))
    body = json.dumps({'league': 'nba', 'events': [{
        'id': 'espn:123', 'start_utc': wb._iso(NOW + 600),
        'reference_props': [_prop(seen_at=wb._iso(NOW - 5400))]}]}).encode()
    calls = []

    def shared(key, compute, ttl):
        assert key == ('ws_game_books', 'nba') and ttl == 30
        calls.append(key)
        return 200, body

    srv = SimpleNamespace(shared=shared)
    assert wb.open_lines(srv, 'nba', 'draftkings') == 1
    assert len(calls) == 1
    assert wb.open_lines(srv, 'nba', 'draftkings', NOW + 1) is None
    assert len(calls) == 2
    assert wb.feed_note('nba', 'draftkings') == ('stale', wb._iso(NOW - 5400))
    assert wb._LINES[('nba', 'draftkings')][0] is None
