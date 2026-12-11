from copy import deepcopy

import pytest

from sports.expansion_challenger import parse_games, parse_stats
from sports.tests.test_expansion_challenger import fixture, NOW

NEW = {'service_points', 'return_points', 'return_points_won'}


def captured(body):
    match = parse_games(body, NOW)['atp_challenger'].matches[0]
    return parse_stats(body, match, NOW).records


def test_saved_provider_fixture_preserves_both_players_opportunities():
    records = captured(fixture())
    a = {r.stat:r.value for r in records if r.participant_id.endswith(':74804')}
    b = {r.stat:r.value for r in records if r.participant_id.endswith(':73601')}
    assert a['service_points'] == b['return_points'] == 52
    assert b['service_points'] == a['return_points'] == 58
    assert a['service_points_won'] + b['return_points_won'] == 52
    assert b['service_points_won'] + a['return_points_won'] == 58
    assert all(r.known_at == NOW and r.observed_at == NOW for r in records)
    assert 'service_games' not in a   # provider's 4/11 is NOT 11 games served


@pytest.mark.parametrize('bad', ['share', 'missing', 'duplicate', 'wrong_total', 'wrong_period'])
def test_inconsistent_point_denominators_are_not_published(bad):
    body = fixture()
    row = next(r for r in body['statistics'] if r['name']=='Service Points')
    if bad == 'share': row['value'] = '25/62 (40%)'
    if bad == 'missing': body['statistics'].remove(row)
    if bad == 'duplicate': body['statistics'].append(deepcopy(row))
    if bad == 'wrong_total': row['value'] = '25/53 (47%)'
    if bad == 'wrong_period': row['filterId'] = 27
    records = captured(body)
    assert not any(r.stat in NEW for r in records)
    assert any(r.stat=='aces' for r in records)
