"""S2 ns-base-1 shadow forecast (sports/new_sports/forecast.py): as-of inputs, shrinkage, components, refusals, receipts."""
import math
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from sports.new_sports import forecast as fc, store

T0 = datetime(2026, 6, 1, 23, 0, tzinfo=timezone.utc)


def iso(d):
    return d.isoformat()


def bball(pid, i, pts=10, mins=25, reb=4, ast=3, position='G', known_lag_h=4, sport='wnba', **extra):
    start = T0 + timedelta(days=2 * i)
    stats = {'min': mins, 'pts': pts, 'reb': reb, 'ast': ast, 'stl': 1, 'blk': 0, 'tov': 1, 'fg3m': 1}
    stats.update(extra)
    return {'sport': sport, 'source': 'espn', 'event_id': f'{sport}:espn:e{i}:{pid}', 'player_id': f'{sport}:espn:{pid}',
            'name': pid, 'team': 'AAA', 'opponent': 'BBB', 'start': iso(start),
            'observed_at': iso(start + timedelta(hours=known_lag_h)), 'known_at': iso(start + timedelta(hours=known_lag_h)),
            'scope': 'full_game', 'stats': {k: v for k, v in stats.items() if v is not None},
            'context': {'position': position, 'completed': True}}


def population(n_players=12, games=8, pts=10):
    return [bball(f'q{j}', i, pts=pts + (j % 3)) for j in range(n_players) for i in range(games)]


def ident(pid='p1', sport='wnba'):
    return {'resolved': True, 'sport': sport, 'event_id': f'{sport}:espn:next', 'player_id': f'{sport}:espn:{pid}',
            'source_start': '2026-09-01T23:00:00+00:00'}


def offer(stat='points', line=14.5, sport='wnba', scope='full_game', start='2026-09-01T23:00:00+00:00'):
    return {'sport': sport, 'platform': 'prizepicks', 'offer_id': 'x1', 'event_id': f'{sport}:prizepicks:g',
            'player_id': f'{sport}:prizepicks:p', 'stat': stat, 'scope': scope, 'line': line, 'start': start,
            'sides': {'over': {}, 'under': {}}, 'observed_at': '2026-08-31T12:00:00+00:00'}


AT = '2026-08-31T12:00:00+00:00'


def test_distribution_and_line_probabilities_sum_to_one():
    mine = [bball('p1', i, pts=16) for i in range(20)]
    out = fc.forecast(offer(), ident(), mine, population(), forecast_at=AT)
    assert out['status'] == 'ok' and out['version'] == 'ns-base-1' and out['member_visible'] is False
    p = out['outcome_probs']
    assert math.isclose(sum(p.values()), 1.0, abs_tol=1e-12) and p['push'] == 0.0
    assert math.isclose(sum(out['pmf']), 1.0, abs_tol=1e-9)
    assert 10 < out['projection'] < 16.5
    whole = fc.forecast(offer(line=15), ident(), mine, population(), forecast_at=AT)['outcome_probs']
    assert whole['push'] > 0 and math.isclose(sum(whole.values()), 1.0, abs_tol=1e-12)
    assert all(i['known_at'] <= AT for i in out['inputs']) and out['inputs_known_through'] <= AT
    assert out['k'][0]['k'] == fc.K['min'] and out['prior'][0]['group'] == ['position', 'G']
    assert len(out['artifact_sha256']) == 64 and out['fitted_through'] == fc.FROZEN_AT


def test_no_future_input_leaks():
    mine = [bball('p1', i, pts=16) for i in range(20)]
    pop = population()
    base = fc.forecast(offer(), ident(), mine, pop, forecast_at=AT)
    # Rows of games after the forecast time, and rows of past games that only became known after it (late backfill),
    # for the player and for other players, change nothing.
    future_game = bball('p1', 60, pts=60)                         # starts 2026-09-30
    late_known = {**bball('p1', 3, pts=60), 'event_id': 'wnba:espn:late',
                  'known_at': '2026-09-05T00:00:00+00:00', 'observed_at': '2026-09-05T00:00:00+00:00'}
    other_future = [bball('z9', i, pts=90) for i in range(55, 70)]
    other_late = [{**bball(f'y{j}', i, pts=90), 'known_at': '2026-09-05T00:00:00+00:00'} for j in range(12) for i in range(5)]
    leaked = fc.forecast(offer(), ident(), mine + [future_game, late_known], pop + other_future + other_late, forecast_at=AT)
    assert leaked['inputs_hash'] == base['inputs_hash'] and leaked['outcome_probs'] == base['outcome_probs']


def test_population_reader_applies_as_of_restrictions(tmp_path):
    db = tmp_path / 'wnba' / 'history.db'
    store.append(db, population(games=6))
    late = [{**bball(f'y{j}', i, pts=90), 'observed_at': '2026-09-05T00:00:00+00:00',
             'known_at': '2026-09-05T00:00:00+00:00'} for j in range(3) for i in range(3)]
    store.append(db, late)
    got = fc.population_rows(db, 'wnba', AT)
    assert got and all(r['known_at'] <= AT for r in got) and not any(r['player_id'].startswith('wnba:espn:y') for r in got)
    replay = fc.population_rows(db, 'wnba', AT, mode='replay_event_start')
    assert any(r['player_id'].startswith('wnba:espn:y') for r in replay)


def test_shrinkage_on_thin_history_and_refusal_below_minimum():
    pop = population()                                             # league rate ~ 11 points / 25 min
    thin = [bball('p1', i, pts=30) for i in range(5)]
    thick = [bball('p1', i, pts=30) for i in range(20)]
    a = fc.forecast(offer(), ident(), thin, pop, forecast_at=AT)
    b = fc.forecast(offer(), ident(), thick, pop, forecast_at=AT)
    raw = 30 / 25
    assert a['prior'][0]['raw_rate'] == pytest.approx(raw) == b['prior'][0]['raw_rate']
    assert a['prior'][0]['shrunk_rate'] < b['prior'][0]['shrunk_rate'] < raw
    assert a['k'][0]['weight_on_prior'] > b['k'][0]['weight_on_prior']
    assert a['k'][0]['weight_on_prior'] == pytest.approx(60 / (125 + 60))
    four = fc.forecast(offer(), ident(), thin[:4], pop, forecast_at=AT)
    assert four['status'] == 'insufficient_history' and four['outcome_probs'] is None and four['projection'] is None
    assert fc.forecast(offer(), ident(), thick, pop[:20], forecast_at=AT)['status'] == 'insufficient_population'


def test_component_stat_is_its_own_series_and_missing_component_is_not_zero():
    mine = [bball('p1', i, pts=10, reb=5, ast=5) for i in range(8)]
    out = fc.forecast(offer('pra', 25.5), ident(), mine, population(), forecast_at=AT)
    assert out['status'] == 'ok' and all(i['value'] == 20 for i in out['inputs'])
    # Three games without assists recorded: they are skipped, never read as 0 assists.
    holes = mine[:5] + [bball('p1', i, ast=None) for i in range(5, 8)]
    out2 = fc.forecast(offer('pra', 25.5), ident(), holes, population(), forecast_at=AT)
    assert out2['status'] == 'ok' and len(out2['inputs']) == 5 and all(i['value'] == 20 for i in out2['inputs'])
    assert fc.forecast(offer('pra', 25.5), ident(), holes[3:], population(), forecast_at=AT)['status'] == 'insufficient_history'


def test_refusal_on_missing_exposure_and_unsupported_stats():
    mine = [bball('p1', i, mins=None) for i in range(10)]
    out = fc.forecast(offer(), ident(), mine, population(), forecast_at=AT)
    assert out['status'] == 'missing_exposure' and out['outcome_probs'] is None
    cfb = {'resolved': True, 'sport': 'cfb', 'event_id': 'cfb:espn:x', 'player_id': 'cfb:espn:p'}
    assert fc.forecast(offer('rec', 4.5, 'cfb'), cfb, [], [], forecast_at=AT)['status'] == 'missing_exposure'
    assert fc.forecast(offer('rec_yds', 54.5, 'cfb'), cfb, [], [], forecast_at=AT)['status'] == 'distribution_unsupported'
    nhl = {'resolved': True, 'sport': 'nhl', 'event_id': 'nhl:nhl:x', 'player_id': 'nhl:nhl:p'}
    assert fc.forecast(offer('plus_minus', 0.5, 'nhl'), nhl, [], [], forecast_at=AT)['status'] == 'distribution_unsupported'
    assert fc.forecast(offer(), None, [], [], forecast_at=AT)['status'] == 'identity_unresolved'
    assert fc.forecast(offer(), ident(), [], [], forecast_at='2026-09-02T00:00:00+00:00')['status'] == 'not_prospective'


def goalie(pid, i, sa=30, sv=27):
    start = T0 + timedelta(days=2 * i)
    return {'sport': 'nhl', 'source': 'nhl', 'event_id': f'nhl:nhl:e{i}:{pid}', 'player_id': f'nhl:nhl:{pid}', 'name': pid,
            'team': 1, 'opponent': 2, 'start': iso(start), 'observed_at': iso(start + timedelta(hours=4)),
            'known_at': iso(start + timedelta(hours=4)), 'scope': 'full_game',
            'stats': {'minutes': 60, 'shots_against': sa, 'saves': sv, 'goals_allowed': sa - sv},
            'context': {'position': 'G', 'role': 'goalie', 'completed': True}}


def test_goalie_saves_are_binomial_on_shots_against():
    pop = [goalie(f'g{j}', i, 30, 27) for j in range(12) for i in range(6)]
    mine = [goalie('me', i, 30, 28) for i in range(10)]
    out = fc.forecast(offer('saves', 26.5, 'nhl'), {'resolved': True, 'sport': 'nhl', 'event_id': 'nhl:nhl:x',
                                                    'player_id': 'nhl:nhl:me'}, mine, pop, forecast_at=AT)
    assert out['status'] == 'ok' and out['prior'][0]['distribution'] == 'binomial'
    assert len(out['pmf']) <= 31 and 0.9 < out['prior'][0]['shrunk_rate'] < 28 / 30


def vmap(pid, ev, pos, kills, rounds=22, i=0):
    start = T0 + timedelta(days=i)
    return {'sport': 'valorant', 'source': 'vlr', 'event_id': f'valorant:vlr:{ev}', 'player_id': f'valorant:vlr:{pid}',
            'name': pid, 'team': 'A', 'opponent': 'B', 'start': iso(start), 'observed_at': iso(start + timedelta(hours=5)),
            'known_at': iso(start + timedelta(hours=5)), 'scope': f'map{pos}',
            'stats': {'kills': kills, 'deaths': 15, 'assists': 4, 'rounds': rounds}, 'context': {'map_position': pos}}


def test_valorant_maps_scope_convolves_per_map_models():
    pop = [vmap(f'q{j}', f'{j}-{i}', p, 15, i=i) for j in range(12) for i in range(4) for p in (1, 2)]
    mine = [vmap('me', f'm{i}', p, 18, i=i) for i in range(5) for p in (1, 2)]
    vid = {'resolved': True, 'sport': 'valorant', 'event_id': 'valorant:vlr:next', 'player_id': 'valorant:vlr:me'}
    one = fc.forecast(offer('kills', 16.5, 'valorant', 'map1'), vid, mine, pop, forecast_at=AT)
    two = fc.forecast(offer('kills', 32.5, 'valorant', 'maps1_2'), vid, mine, pop, forecast_at=AT)
    assert one['status'] == two['status'] == 'ok'
    assert two['projection'] == pytest.approx(2 * one['projection'])
    assert two['conditional_on'] == 'every scoped map played'


def test_cod_requires_the_title(tmp_path):
    cid = {'resolved': True, 'sport': 'cod', 'event_id': 'cod:breakingpoint:x', 'player_id': 'cod:breakingpoint:p'}
    out = fc.forecast(offer('kills', 20.5, 'cod', 'map1'), cid, [], [], forecast_at=AT)
    assert out['status'] == 'missing_game_title'


def test_capture_is_prospective_append_only_and_refuses_replay(tmp_path):
    mine = [bball('p1', i, pts=16) for i in range(20)]
    out = fc.forecast(offer(), ident(), mine, population(), forecast_at=AT)
    db = tmp_path / 'forecasts.db'
    assert fc.capture(db, out, captured_at=AT) == 'inserted'
    assert fc.capture(db, out, captured_at='2026-08-31T12:05:00+00:00') == 'duplicate'
    with pytest.raises(ValueError):
        fc.capture(db, out, captured_at='2026-09-02T00:00:00+00:00')          # written after the start
    replay = fc.forecast(offer(), ident(), mine, population(), forecast_at=AT, mode='replay_event_start')
    with pytest.raises(ValueError):
        fc.capture(db, replay, captured_at=AT)
    with sqlite3.connect(db) as con:
        with pytest.raises(sqlite3.DatabaseError):
            con.execute("UPDATE forecasts SET status='x'")
        with pytest.raises(sqlite3.DatabaseError):
            con.execute('DELETE FROM forecasts')
        assert con.execute('SELECT count(*) FROM forecasts').fetchone()[0] == 1


def test_forecast_from_history_uses_as_of_reads(tmp_path):
    db = tmp_path / 'wnba' / 'history.db'
    store.append(db, population(games=6) + [bball('p1', i, pts=16) for i in range(10)])
    out = fc.forecast_from_history(tmp_path, offer(), ident(), forecast_at=AT)
    assert out['status'] == 'ok' and len(out['inputs']) == 10
    # Everything was collected 4 h after each game: as of before the 5th game became known, only 4 games -> refuse.
    early = iso(T0 + timedelta(days=8, hours=3))
    assert fc.forecast_from_history(tmp_path, offer(), ident(), forecast_at=early)['status'] == 'insufficient_history'


def test_shared_cache_changes_nothing():
    pop = population()
    memo = {}
    for pts in (16, 30):
        mine = [bball('p1', i, pts=pts) for i in range(20)]
        fresh = fc.forecast(offer(), ident(), mine, pop, forecast_at=AT)
        shared = fc.forecast(offer(), ident(), mine, pop, forecast_at=AT, cache=memo)
        assert fresh == shared
