"""S2 ns-base-2 shadow forecast (sports/new_sports/forecast.py): as-of inputs, shrinkage, components, refusals, receipts."""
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


AT = '2026-08-31T12:00:00+00:00'
START = '2026-09-01T23:00:00+00:00'


def ident(pid='p1', sport='wnba', at=AT, start=START, source='espn'):
    """A resolve()-shaped proof bound to offer(sport=sport)."""
    return {'resolved': True, 'sport': sport, 'event_id': f'{sport}:{source}:next', 'player_id': f'{sport}:{source}:{pid}',
            'source_start': start, 'checked_at': at, 'source': source,
            'proof': {'provider_event_id': f'{sport}:prizepicks:g', 'provider_player_id': f'{sport}:prizepicks:p',
                      'event_observed_at': at, 'player_observed_at': at}}


def offer(stat='points', line=14.5, sport='wnba', scope='full_game', start=START, observed=AT):
    return {'sport': sport, 'platform': 'prizepicks', 'offer_id': 'x1', 'event_id': f'{sport}:prizepicks:g',
            'player_id': f'{sport}:prizepicks:p', 'stat': stat, 'scope': scope, 'line': line, 'start': start,
            'sides': {'over': {}, 'under': {}}, 'observed_at': observed, 'variant': 'standard', 'revision': 'r1'}


def test_distribution_and_line_probabilities_sum_to_one():
    mine = [bball('p1', i, pts=16) for i in range(20)]
    out = fc.forecast(offer(), ident(), mine, population(), forecast_at=AT)
    assert out['status'] == 'ok' and out['version'] == fc.VERSION and out['member_visible'] is False
    p = out['outcome_probs']
    assert math.isclose(sum(p.values()), 1.0, abs_tol=1e-12) and p['push'] == 0.0
    assert math.isclose(sum(out['pmf']), 1.0, abs_tol=1e-9)
    assert 10 < out['projection'] < 16.5
    whole = fc.forecast(offer(line=15), ident(), mine, population(), forecast_at=AT)['outcome_probs']
    assert whole['push'] > 0 and math.isclose(sum(whole.values()), 1.0, abs_tol=1e-12)
    assert all(i['known_at'] <= AT for i in out['inputs']) and out['inputs_known_through'] <= AT
    assert out['k'][0]['k'] == fc.K['min'] and out['prior'][0]['group'] == ['position', 'G']
    assert len(out['artifact_sha256']) == 64 and out['fitted_through'] == out['inputs_known_through'] <= AT
    assert out['evidence'] == 'prospective' and not hasattr(fc, 'FROZEN_AT')


def test_compact_prior_keeps_forecast_and_provenance(tmp_path):
    db = tmp_path / "wnba" / "history.db"
    store.append(db, population())
    full = fc.population_rows(db, 'wnba', AT)
    from sports.new_sports import shadow_population
    compact = shadow_population.stream_rows(db, 'wnba', AT)
    assert full == compact and len(full) == 96
    shadow_population.warm(tmp_path, 'wnba', AT)
    assert next(iter(fc._POP_CACHE.values()))[0] == full
    fc._POP_CACHE.clear()
    for pos in ('G', 'C'):
        mine = [bball('p1', i, position=pos) for i in range(20)]
        original = fc.forecast(offer(), ident(), mine, full, forecast_at=AT)
        assert original["status"] == "ok"
        assert fc.forecast(offer(), ident(), mine, compact, forecast_at=AT) == original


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
    cfb = ident('p', 'cfb')
    assert fc.forecast(offer('rec', 4.5, 'cfb'), cfb, [], [], forecast_at=AT)['status'] == 'missing_exposure'
    assert fc.forecast(offer('rec_yds', 54.5, 'cfb'), cfb, [], [], forecast_at=AT)['status'] == 'distribution_unsupported'
    nhl = ident('p', 'nhl', source='nhl')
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
    out = fc.forecast(offer('saves', 26.5, 'nhl'), ident('me', 'nhl', source='nhl'), mine, pop, forecast_at=AT)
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
    vid = ident('me', 'valorant', source='vlr')
    one = fc.forecast(offer('kills', 16.5, 'valorant', 'map1'), vid, mine, pop, forecast_at=AT)
    two = fc.forecast(offer('kills', 32.5, 'valorant', 'maps1_2'), vid, mine, pop, forecast_at=AT)
    assert one['status'] == two['status'] == 'ok'
    assert two['projection'] == pytest.approx(2 * one['projection'])
    assert two['conditional_on'] == 'every scoped map played'


def test_cod_requires_the_title(tmp_path):
    cid = ident('p', 'cod', source='breakingpoint')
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
    assert fc.forecast_from_history(tmp_path, offer(observed=early), ident(at=early), forecast_at=early)['status'] == \
        'insufficient_history'


def test_shared_cache_changes_nothing():
    pop = population()
    memo = {}
    for pts in (16, 30):
        mine = [bball('p1', i, pts=pts) for i in range(20)]
        fresh = fc.forecast(offer(), ident(), mine, pop, forecast_at=AT)
        shared = fc.forecast(offer(), ident(), mine, pop, forecast_at=AT, cache=memo)
        assert fresh == shared


# ---------------------------------------------------------------- Codex S1-S3 review blockers (each fails on 1cce5859)

def _ok_inputs():
    return [bball('p1', i, pts=16) for i in range(20)], population()


def test_blocker1_quote_observed_after_forecast_is_refused():
    mine, pop = _ok_inputs()
    assert fc.forecast(offer(), ident(), mine, pop, forecast_at=AT)['status'] == 'ok'
    late = fc.forecast(offer(observed='2026-09-01T00:00:00+00:00'), ident(), mine, pop, forecast_at=AT)
    assert late['status'] == 'quote_after_forecast' and late['outcome_probs'] is None
    assert fc.forecast(offer(observed=None), ident(), mine, pop, forecast_at=AT)['status'] == 'quote_age_unknown'


def test_blocker2_identity_proof_is_bound_to_the_exact_offer_and_forecast():
    mine, pop = _ok_inputs()
    bad = {
        'other sport / event': {**ident(), 'sport': 'mlb', 'event_id': 'mlb:espn:other'},
        'no sport': {k: v for k, v in ident().items() if k != 'sport'},
        'other provider event': {**ident(), 'proof': {**ident()['proof'], 'provider_event_id': 'wnba:prizepicks:zz'}},
        'other provider player': {**ident(), 'proof': {**ident()['proof'], 'provider_player_id': 'wnba:prizepicks:zz'}},
        'no proof': {k: v for k, v in ident().items() if k != 'proof'},
        'event of another source': {**ident(), 'event_id': 'wnba:other:next'},
        'checked after forecast': ident(at='2026-08-31T13:00:00+00:00'),
        'checked long before': ident(at='2026-08-30T12:00:00+00:00'),
        'no checked_at': {k: v for k, v in ident().items() if k != 'checked_at'},
        'observed after check': {**ident(), 'proof': {**ident()['proof'], 'player_observed_at': '2026-08-31T12:30:00+00:00'}},
    }
    for name, proof in bad.items():
        out = fc.forecast(offer(), proof, mine, pop, forecast_at=AT)
        assert out['status'] in ('identity_mismatch', 'identity_unresolved') and out['outcome_probs'] is None, name
    with pytest.raises(ValueError):
        fc.forecast(offer(), ident(), mine, pop, forecast_at=AT, mode='replay_whenever')


def test_blocker3_source_start_beyond_tolerance_is_refused():
    mine, pop = _ok_inputs()
    moved = fc.forecast(offer(), {**ident(), 'source_start': '2026-09-03T23:00:00+00:00'}, mine, pop, forecast_at=AT)
    assert moved['status'] == 'identity_mismatch'
    near = fc.forecast(offer(), {**ident(), 'source_start': '2026-09-01T23:10:00+00:00'}, mine, pop, forecast_at=AT)
    assert near['status'] == 'ok'                                  # within the 15-minute tolerance


def test_blocker4_population_must_be_the_same_sport_and_the_prior_the_same_scope():
    mine, pop = _ok_inputs()
    base = fc.forecast(offer(), ident(), mine, pop, forecast_at=AT)
    cbb = [{**r, 'sport': 'cbb', 'player_id': r['player_id'].replace('wnba:', 'cbb:'), 'stats': {**r['stats'], 'pts': 90}}
           for r in pop]
    assert fc.forecast(offer(), ident(), mine, cbb, forecast_at=AT)['status'] == 'population_sport_mismatch'
    assert fc.forecast(offer(), ident(), mine, pop + cbb[:1], forecast_at=AT)['status'] == 'population_sport_mismatch'
    # Rows of another scope (a half, say) never enter the full-game prior.
    halves = [{**r, 'scope': '1h', 'stats': {**r['stats'], 'pts': 90}} for r in pop]
    mixed = fc.forecast(offer(), ident(), mine, pop + halves, forecast_at=AT)
    assert mixed['status'] == 'ok' and mixed['projection'] == pytest.approx(base['projection'])
    assert mixed['prior'][0]['rows'] == base['prior'][0]['rows']


def test_blocker7_receipt_identity_is_complete_for_refusals_and_binds_the_quote(tmp_path):
    db = tmp_path / 'f.db'
    mine, pop = _ok_inputs()
    # Two refused forecasts (inputs_hash None) for different markets / players are two receipts, not one.
    a = fc.forecast(offer(), ident(), mine[:3], pop, forecast_at=AT)
    b = fc.forecast(offer('rebounds', 14.5), ident(), mine[:3], pop, forecast_at=AT)
    c = fc.forecast(offer(), ident('p2'), [], pop, forecast_at=AT)
    assert a['status'] == b['status'] == c['status'] == 'insufficient_history' and a['inputs_hash'] is None
    assert [fc.capture(db, x, captured_at=AT) for x in (a, b, c)] == ['inserted'] * 3
    # A quote change (a side's multiplier, the offered sides, the revision, the variant) is a new forecast identity.
    ok = fc.forecast(offer(), ident(), mine, pop, forecast_at=AT)
    assert fc.capture(db, ok, captured_at=AT) == 'inserted'
    for change in ({'sides': {'over': {'multiplier': 1.04}, 'under': {}}}, {'sides': {'over': {}}}, {'revision': 'r2'},
                   {'variant': 'demon'}, {'start': '2026-09-01T23:05:00+00:00'}):
        other = fc.forecast({**offer(), **change}, ident(), mine, pop, forecast_at=AT)
        assert other['status'] == 'ok' and other['inputs_hash'] != ok['inputs_hash'] and other['quote_hash'] != ok['quote_hash']
        assert fc.capture(db, other, captured_at=AT) == 'inserted'
    # The same quote re-read later (only the snapshot time differs) is the same quote.
    again = fc.forecast(offer(observed='2026-08-31T11:59:00+00:00'), ident(), mine, pop, forecast_at=AT)
    assert again['quote_hash'] == ok['quote_hash'] and fc.capture(db, again, captured_at=AT) == 'duplicate'
    stale = fc.forecast(offer(observed='2026-08-31T10:00:00+00:00'), ident(), mine, pop, forecast_at=AT)
    assert stale['quote']['fresh'] is False and stale['quote_hash'] != ok['quote_hash']


def test_blocker8_unbounded_stats_are_not_binomial():
    assert 'pitcher_outs' not in fc.BINOMIAL['mlb'] and 'pitcher_outs' in fc.UNSUPPORTED['mlb']
    assert 'deaths' not in fc.BINOMIAL['valorant']
    mlb = ident('sp', 'mlb', source='mlb')
    assert fc.forecast(offer('pitcher_outs', 15.5, 'mlb'), mlb, [], [], forecast_at=AT)['status'] == 'distribution_unsupported'
    pop = [vmap(f'q{j}', f'{j}-{i}', p, 15, i=i) for j in range(12) for i in range(4) for p in (1, 2)]
    mine = [{**vmap('me', f'm{i}', p, 18, rounds=13, i=i), 'stats': {'kills': 18, 'deaths': 14, 'assists': 4, 'rounds': 13}}
            for i in range(5) for p in (1, 2)]
    out = fc.forecast(offer('deaths', 13.5, 'valorant', 'map1'), ident('me', 'valorant', source='vlr'), mine, pop, forecast_at=AT)
    # 14 deaths in 13 rounds happens (resurrection): a count model gives it mass, a binomial on rounds could not.
    assert out['status'] == 'ok' and out['prior'][0]['distribution'] == 'count' and out['outcome_probs']['over'] > 0


def test_blocker9_no_implied_registration_every_constant_hashed_and_replay_labelled():
    assert not hasattr(fc, 'FROZEN_AT') and 'frozen_at' not in fc.ARTIFACT
    for key, value in (('population_limit', fc.POPULATION_LIMIT), ('dispersion_min_games', fc.DISPERSION_MIN_GAMES),
                       ('tail', fc.TAIL), ('replay_lag_h', fc.REPLAY_LAG_H), ('quote_fresh_s', fc.QUOTE_FRESH_S),
                       ('start_tolerance_s', fc.START_TOLERANCE_S)):
        assert fc.ARTIFACT[key] == value
    assert len(fc.ARTIFACT['source_sha256']) == 64
    assert fc.ARTIFACT['markets']['wnba']['pra'] == ['pts', 'reb', 'ast']
    mine, pop = _ok_inputs()
    refused = fc.forecast(offer(), ident(), mine[:2], pop, forecast_at=AT)
    assert refused['fitted_through'] is None                      # nothing is claimed for a refusal
    replay = fc.forecast(offer(), ident(), mine, pop, forecast_at=AT, mode='replay_event_start')
    assert replay['evidence'] == 'retrospective_timing_unverified'


# ---------------------------------------------------------------- Codex receipt issues I / J (each fails on 2d274f66)

def _at_age(seconds):
    return iso(datetime.fromisoformat(AT) - timedelta(seconds=seconds))


def test_leadI_stale_or_unknown_age_quote_is_refused_at_the_exact_boundary(tmp_path):
    mine, pop = _ok_inputs()
    t = fc.QUOTE_FRESH_S
    assert t == 1800
    for age, want in ((t - 1, 'ok'), (t, 'ok'), (t + 1, 'quote_stale')):
        out = fc.forecast(offer(observed=_at_age(age)), ident(), mine, pop, forecast_at=AT)
        assert out['status'] == want, age
        assert out['quote']['fresh'] is (want == 'ok')
    # Codex's repro: a quote observed a month before the forecast.
    old = fc.forecast(offer(observed='2026-08-01T00:00:00+00:00'), ident(), mine, pop, forecast_at=AT)
    assert old['status'] == 'quote_stale' and old['outcome_probs'] is None and old['inputs_hash'] is None
    for unknown in (None, 'not a time', '2026-08-31T11:50:00'):
        assert fc.forecast(offer(observed=unknown), ident(), mine, pop, forecast_at=AT)['status'] == 'quote_age_unknown'
    # The refusal is kept as a diagnostic receipt; an 'ok' with a stale quote can never be captured.
    db = tmp_path / fc.DB_NAME
    assert fc.capture(db, old, captured_at=AT) == 'inserted'
    fresh = fc.forecast(offer(), ident(), mine, pop, forecast_at=AT)
    with pytest.raises(ValueError):
        fc.capture(db, {**fresh, 'quote': {**fresh['quote'], 'fresh': False}}, captured_at=AT)
    assert fc.ARTIFACT['quote_fresh_s'] == t


def test_leadJ_source_revisions_are_bound_into_inputs_and_population_fingerprint():
    mine, pop = _ok_inputs()
    r1 = [{**r, '_revision': 'r1'} for r in mine]
    r2 = [{**r, '_revision': 'r2'} for r in mine]
    pop1 = [{**r, '_revision': 'r1'} for r in pop]
    a = fc.forecast(offer(), ident(), r1, pop1, forecast_at=AT)
    b = fc.forecast(offer(), ident(), r2, pop1, forecast_at=AT)
    assert a['status'] == b['status'] == 'ok' and a['projection'] == b['projection']
    assert {i['revision'] for i in a['inputs']} == {'r1'} and {i['revision'] for i in b['inputs']} == {'r2'}
    assert a['inputs_hash'] != b['inputs_hash']                       # Codex's repro: r1 -> r2 changes the hash
    # One population row corrected (new revision): the fingerprint and the hash change; same value -> same projection.
    pop2 = [dict(r) for r in pop1]
    pop2[7]['_revision'] = 'r2'
    c = fc.forecast(offer(), ident(), r1, pop2, forecast_at=AT)
    fa, fcp = a['prior'][0]['population_fingerprint'], c['prior'][0]['population_fingerprint']
    assert fa['count'] == fcp['count'] == len(pop) and fa['sha256'] != fcp['sha256']
    assert c['inputs_hash'] != a['inputs_hash'] and c['projection'] == a['projection']
    assert fa['unrevisioned'] == 0 and len(fa['refs']) == fc.POP_REF_CAP


def test_leadJ_population_rows_carry_the_stored_revision(tmp_path):
    db = tmp_path / 'history.db'
    store.append(db, population())
    rows = fc.population_rows(db, 'wnba', AT)
    assert rows and all(isinstance(r.get('_revision'), str) and r['_revision'] for r in rows)


def test_leadJ_population_fingerprint_stays_bounded_for_a_large_population():
    import json, tracemalloc
    big = [{**r, '_revision': f'rev{n}'} for n, r in enumerate(population(n_players=300, games=100))]   # 30,000 rows
    tracemalloc.start()
    pr = fc.prior(big, 'wnba', 'points', 'min', fc.prior_group('wnba', 'points', big[0]))
    peak = tracemalloc.get_traced_memory()[1] / 1e6
    tracemalloc.stop()
    fp = pr['population_fingerprint']
    assert fp['count'] == 30000 and len(fp['refs']) == fc.POP_REF_CAP
    assert len(json.dumps(pr)) < 8000                                 # the receipt carries a bounded reference
    assert peak < 64, peak                                            # MB above the population itself
