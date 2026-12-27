"""Only repeated pre-draft reads within one immutable training cutoff may hit."""
from copy import deepcopy
from datetime import timedelta, timezone

import pytest

import dota_fit_bounded as bounded
import dota_fit_speed as speed
import dota_projection as engine
from tests.test_dota_fit_bounded_1227 import serial
from tests.test_dota_projection import game


class CountingHistory(speed.FitHistory):
    runs = 0

    def hero_comfort(self, rows, hero_id):
        self.runs += 1
        return super().hero_comfort(rows, hero_id)


def sample():
    games = [game(n) for n in range(14)]
    at = game(12)['started_at']
    roster = [{k: v for k, v in p.items() if k != 'hero_id'} for p in game(12)['players']]
    return games, at, roster[:5], roster[5:]


def test_source_pins_default_and_rollback(monkeypatch):
    assert speed.matches()
    assert bounded.matches(engine.training_examples)
    monkeypatch.delenv('SCOUT_DOTA_FIT_SPEED', raising=False)
    assert type(bounded.History([])) is speed.FitHistory
    monkeypatch.setenv('SCOUT_DOTA_FIT_SPEED', '0')
    assert type(bounded.History([])) is engine.History
    monkeypatch.setenv('SCOUT_DOTA_FIT_SPEED', '1')
    assert type(bounded.History([])) is speed.FitHistory
    for module in (engine, speed.teams, len):
        monkeypatch.setattr(speed, '_PINS', ((module, '0'*64),))
        assert type(bounded.History([])) is engine.History


def test_repeated_lineup_at_exact_instant_hits_without_sharing_mutable_facts():
    games, at, own, opp = sample()
    history = CountingHistory(games)
    expected = engine.History(games).features(own[0], own, opp, at, 11)
    result = history.features(own[0], own, opp, at, 11)
    assert serial(result) == serial(expected)
    result['values'].clear()
    result['lane_matchup']['allies'].clear()
    result['input_map_ids'].clear()
    for p in own + opp:
        p.update(kills=300, assists=10, deaths=3, gpm=555, xpm=900, damage=22222)
    offset = engine.timestamp(at).astimezone(timezone(timedelta(hours=-2))).isoformat()
    hit = history.features(own[0], own, opp, offset, 11)
    assert serial(hit) == serial(expected)
    assert history.runs == 1
    hit['values'].clear()
    assert serial(history.features(own[0], own, opp, at, 11)) == serial(expected)
    assert history.runs == 1


@pytest.mark.parametrize('change', [
    'player_id', 'team_id', 'nickname', 'role', 'own_order', 'enemy_order', 'enemy_name',
    'draft', 'lane', 'bool_role', 'time', 'series',
])
def test_distinct_or_unproved_inputs_recompute_exactly(change):
    games, at, own, opp = sample()
    history = CountingHistory(games)
    history.features(own[0], own, opp, at, 11)
    player = deepcopy(own[0])
    series = 11
    if change == 'player_id':
        player['player_id'] += 100
    elif change == 'team_id':
        player['team_id'] = 2
    elif change == 'nickname':
        player['nickname'] += '!'
    elif change == 'role':
        player['role'] = 3
    elif change == 'own_order':
        own.reverse()
    elif change == 'enemy_order':
        opp.reverse()
    elif change == 'enemy_name':
        opp[2]['nickname'] += '!'
    elif change == 'draft':
        player['hero_id'] = 1
    elif change == 'lane':
        opp[2].update(lane='mid', lane_confirmed=True)
    elif change == 'bool_role':
        player['role'] = True
    elif change == 'time':
        at = game(11)['started_at']
    elif change == 'series':
        series = 10
    args = player, own, opp, at, series
    assert serial(history.features(*args)) == serial(engine.History(games).features(*args))
    assert history.runs == 2


def test_before_is_index_identity_scoped_with_separate_limits_and_independent_lists():
    games, at, own, opp = sample()
    history = speed.FitHistory(games)
    rows = history.players[11]
    first = history.before(rows, at, 40, 11)
    assert first
    first.clear()
    assert history.before(rows, at, 40, 11)
    assert history.before(rows, at, 80, 11)
    assert history.before(history.teams[1], at, 500, 11)
    assert len(history._windows) == 2
    assert history.before(rows[-1:], at, 40, 11) == []
    assert len(history._windows) == 2
    assert 11 in {r['series_id'] for r in history.before(rows, at, 40, 10)}
    assert len(history._windows) == 1
    assert history.before(rows, game(0)['started_at'], 40, 10) == []
    history.features(own[0], own, opp, at, 10)
    assert history._facts
    history.add(game(2, 2))
    assert not history._windows and not history._facts
    assert 22 in [r['map_id'] for r in history.before(rows, at, 40, 10)]


def test_capacity_is_fixed_even_when_rosters_change_at_one_cutoff():
    games, at, own, opp = sample()
    history = speed.FitHistory(games)
    reference = engine.History(games)
    for i in range(20):
        player = dict(own[0], nickname=str(i))
        assert serial(history.features(player, own, opp, at, 11)) == serial(
            reference.features(player, own, opp, at, 11))
    assert len(history._facts) == 10
    for n in range(1, 4):
        extra = game(0, n + 1)
        for p in extra['players']:
            p['player_id'] += 100*n
        history.add(extra)
    for rows in history.players.values():
        history.before(rows, at, 40, 11)
    assert len(history._windows) == 32


@pytest.mark.parametrize('limits', [(1000, 2000, 5000), (5000, 2000, 1000)])
def test_role_prefixes_match_stable_sort_with_ties_and_late_or_excluded_games(limits):
    history = speed.FitHistory([])
    reference = engine.History([])
    at = engine.timestamp(game(20)['started_at'])
    rows = history.roles[1]
    for n in range(7201):
        rows.append(dict(role=1, map_id=n, series_id=n % 31,
                         played=at-timedelta(hours=n % 9),
                         available=at-timedelta(seconds=n % 29)))
    for cutoff, series in ((at, 11), (at, 9), (at-timedelta(seconds=2), 9)):
        for limit in limits:
            expected = reference.before(rows, cutoff, limit, series)
            assert len(expected) == limit
            actual = history.pooled('roles', 1, cutoff, limit, series)
            assert all(a is b for a, b in zip(actual, expected)) and len(actual) == len(expected)
            assert ('roles', 1, cutoff, 5000, series) in history._memo
        # The prefix, a copied list, and the league's window are independent.
        detached = rows[::-1]
        assert history.before(detached, cutoff, 1000, series) == reference.before(
            detached, cutoff, 1000, series)
        history.before(rows, cutoff, 1000, series).clear()
        assert len(history.pooled('roles', 1, cutoff, 5000, series)) == 5000


@pytest.mark.parametrize('limits', [(40, 80), (80, 40)])
def test_player_prefix_uses_one_indexed_window_for_both_limits(limits):
    history = speed.FitHistory([])
    at = engine.timestamp(game(20)['started_at'])
    rows = history.players[11]
    for n in range(137):
        rows.append(dict(player_id=11, map_id=n, series_id=n % 31,
                         played=at-timedelta(hours=n % 9),
                         available=at-timedelta(seconds=n % 29)))
    for limit in limits:
        expected = engine.History([]).before(rows, at, limit, 11)
        actual = history.before(rows, at, limit, 11)
        assert actual == expected and len(actual) == limit
        actual.clear()
        assert len(history._windows) == 1
        assert len(history._windows[(id(rows), 80)][1]) == 80
