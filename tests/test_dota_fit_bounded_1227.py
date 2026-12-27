"""Fit-only memory limits must keep the original Dota model, including its serialized seals."""
from datetime import timedelta, timezone
import copy
import json

import pytest

import dota_fit_bounded as bounded
import dota_forecast_worker as worker
import dota_projection as engine
from dota_projection_candidate import project
from dota_projection_job import timed_maps
from tests.test_dota_forecast_worker import NOW, fixture, maps, state


def serial(data):
    return json.dumps(data, separators=(',', ':'), allow_nan=False).encode()


def mixed():
    games = maps()[:80]
    for i, g in enumerate(games):
        g['timing_verified'] = i % 3 != 1
        if i % 4 == 0:
            g['lanes_available'] = g['observed_at']
            g['lanes'] = {str(p['player_id']): dict(lane_role=([1, 2, 3, 3, 1][p['role']-1]),
                              lh_10=p['role']*10, gold_10=400+p['role'], xp_10=340, kills_10=0, deaths_10=1)
                          for p in g['players']}
        if i % 5 == 0:
            g['players'].reverse()
    # Equal instants with different offsets and series. Stable ties can interleave a series.
    for g in games[22:24]:
        g['started_at'] = engine.timestamp(games[20]['started_at']).astimezone(timezone(timedelta(hours=2))).isoformat()
    games[21], games[22] = games[22], games[21]
    games[26]['players'][1]['role'] = None
    games[29]['players'][2]['kills'] = None
    games[34]['players'].pop()
    games[36]['players'][0]['player_id'] = games[36]['players'][1]['player_id']
    games[40]['observed_at'] = (NOW + timedelta(days=1)).isoformat()
    games.insert(14, copy.deepcopy(games[12]))
    games.reverse()
    return games


def test_guard_accepts_only_the_current_engine_loop():
    assert bounded.matches(engine.training_examples)
    assert not bounded.matches(len)
    assert not bounded.matches(mixed)


def test_fit_local_windows_keep_exactly_the_current_cutoff_and_series():
    games, _ = timed_maps(mixed())
    history = engine.History(games)
    rows, seen, prior = [], [], None
    repeated = interleaved = False
    for game in bounded._ordered(games, history, rows):
        seen.append(game)
        scope = engine.timestamp(game['started_at']), game['series_id']
        if prior == scope:
            repeated = True
            assert history._memo
        else:
            assert not history._memo
            if prior and prior[0] == scope[0]:
                interleaved = True
        history.pooled('roles', 1, scope[0], 1000, scope[1])
        assert len(history._memo) == 1
        prior = scope
    assert repeated and interleaved
    assert seen == sorted(games, key=lambda g: engine.timestamp(g['started_at']))


def test_exact_nested_blocks_are_reused_before_the_next_game():
    games = maps()[:4]
    rows = []
    iterator = bounded._ordered(games, engine.History(games), rows)
    next(iterator)
    row = {'series_id': 17, 'player_id': 1, 'facts': {'values': {'a': 1.0}}, 'target': [1]}
    rows.append(row)
    next(iterator)
    other = copy.deepcopy(row)
    other['target'] = [2]
    rows.append(other)
    next(iterator)
    assert rows[0]['facts']['values'] is other['facts']['values']
    assert rows[0]['facts'] is not other['facts']
    assert [x['target'] for x in rows] == [[1], [2]]


def test_unordered_tied_mixed_availability_examples_are_byte_identical():
    games, _ = timed_maps(mixed())
    prior = serial(games)
    reference = engine.training_examples(games)
    actual = bounded.bounded_examples(games)
    assert len(reference) > 600
    assert serial(actual) == serial(reference)
    assert serial(games) == prior


@pytest.mark.parametrize('source', [maps, mixed])
def test_both_fit_paths_seal_identical_bundles_and_forecasts(source, monkeypatch):
    games = source()
    original = serial(games)
    monkeypatch.delenv('SCOUT_DOTA_FIT_REUSE', raising=False)
    monkeypatch.setenv('SCOUT_DOTA_FIT_SPEED', '1')
    monkeypatch.setenv('SCOUT_DOTA_FIT_BOUNDED', '0')
    version = worker.model_version()
    before, after = {}, {}
    reference = worker.fit_bundle(games, version, timing=before)
    monkeypatch.delenv('SCOUT_DOTA_FIT_BOUNDED')
    actual = worker.fit_bundle(games, version, timing=after)
    assert before['bounded_examples'] is False and after['bounded_examples'] is True
    assert before['fit_speed'] is False and after['fit_speed'] is True
    assert before['examples_s'] >= 0 and after['examples_s'] >= 0
    assert worker.model_version() == version
    assert serial(games) == original
    assert actual['artifact']['id'] == reference['artifact']['id']
    assert actual['artifact']['training_digest'] == reference['artifact']['training_digest']
    assert actual['residuals_digest'] == reference['residuals_digest']
    assert serial(reference) == serial(actual)
    record = worker.to_record(state(), {'dltv_player_id': 11})

    def forecast(bundle):
        history = engine.History(timed_maps(games)[0])
        return project(record, worker.to_fixture(fixture()), history, bundle, NOW.isoformat())

    assert serial(forecast(reference)) == serial(forecast(actual))
