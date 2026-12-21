"""History's optional moneylines must spend the shared budget only on possible joins."""
import json
from datetime import datetime, timezone

from sports import expansion_exchanges as prices, net


START = '2099-02-01T18:00:00Z'


def scheduled(comp, start=START):
    return {'competition': comp, 'event_id': 'match', 'status': 'scheduled', 'start': start}


def test_times_use_instant_and_leave_unknown_times_to_original_join():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [scheduled('started', '2026-01-01T02:00:00+02:00'), scheduled('future', '2025-12-31T23:59:00-02:00'),
            scheduled('uncertain', 'TBD'), scheduled('naive', '2026-01-01T00:00:00')]
    assert prices._upcoming_competitions(rows, now) == {'future', 'uncertain', 'naive'}


def test_no_remaining_fixtures_keep_prior_prices_and_check_times(tmp_path):
    catalogs = {'atp': {}, 'wta': {'old': scheduled('wta', '2018-01-01T00:00:00Z')},
                'atp_challenger': {'done': dict(scheduled('atp_challenger'), status='final')},
                'wta125': {'unscheduled': scheduled('wta125', None)}}
    previous = {'event': {'kalshi': {'start': START, 'checked_at': '2025-02-01T00:00:00Z'}}}
    state = {'kalshi:KXWTAMATCH': '2025-02-01T00:00:00Z'}
    (tmp_path / 'market-prices.json').write_text(json.dumps(previous))
    path = tmp_path / 'exchanges-state.json'
    path.write_text(json.dumps(state))
    calls = []

    def get(url, params):
        calls.append(params)
        return {'events': []} if 'series_ticker' in params else []

    out = prices.collect('tennis', get, tmp_path, catalogs)
    assert calls == []
    assert out['skipped_no_fixture'] == 6 and not out.get('verified_series')
    assert prices.load(tmp_path) == previous and json.loads(path.read_text()) == state
    assert not prices.fresh(previous['event']['kalshi'])


def test_shared_tennis_series_includes_challenger_and_prices_exact_pair(tmp_path):
    m = dict(scheduled('wta125'), participants=[{'name': 'First', 'id': '1'}, {'name': 'Second', 'id': '2'}])
    calls = []

    def get(url, params):
        calls.append(params.get('series_ticker') or params['series_id'])
        if 'series_ticker' in params:
            return {'events': []}
        return [{'markets': [{'sportsMarketType': 'moneyline', 'id': 'price', 'outcomes': '["First","Second"]',
                              'gameStartTime': '2099-02-01 18:00:00+00', 'bestBid': .52, 'bestAsk': .54}]}]

    out = prices.collect('tennis', get, tmp_path, {'wta125': {'match': m}})
    assert calls == [10366, 'KXWTACHALLENGERMATCH']
    assert out['skipped_no_fixture'] == 4 and out['verified_series'] == ['KXWTACHALLENGERMATCH']
    assert out['logged'] == 2 and out['events'] == 1
    assert prices.load(tmp_path)['match']['polymarket']['outcomes'][0]['mid'] == .53

    # A second candidate in the same shared series makes the match ambiguous.
    duplicate = dict(m, competition='wta', event_id='other')
    out = prices.collect('tennis', get, tmp_path, {'wta125': {'match': m}, 'wta': {'other': duplicate}})
    assert out['events'] == out['logged'] == 0 and not out['errors']


def test_soccer_real_429_visible_and_only_remaining_due_series_deferred(tmp_path):
    matches = {comp: {'match': scheduled(comp)} for comp in ('eng.1', 'esp.1')}
    calls = []

    def get(url, params):
        calls.append(params.get('series_ticker') or params['tag_id'])
        if 'series_ticker' in params:
            raise net.HttpError(429, url)
        return []

    out = prices.collect('soccer', get, tmp_path, matches, recent={'usa.1': True, 'esp.1': True})
    assert calls == [780, 'KXLALIGAGAME', 82]
    assert out['errors'] == ['HttpError'] and out['failures'][0]['status'] == 429
    assert out['deferred_series'] == 1 and out['skipped_no_fixture'] == 38
