"""A provider position defect is local to its player. Namesakes still block."""
from copy import deepcopy

import pytest

from sports.new_sports import entities, identity
from sports.tests.test_nfl_member_identity_1226 import cached, roster


@pytest.mark.parametrize("bad", ["CB", ["CB"], {"abbreviation": ["CB"]}, {"abbreviation": 1}])
@pytest.mark.parametrize("duplicate", [False, True])
def test_pro_position(tmp_path, bad, duplicate):
    doc = roster()
    good = doc['athletes'][0]['items'][0]
    neighbor = dict(deepcopy(good), id="1234", position=bad)
    if not duplicate:
        neighbor['displayName'] = 'Another Player'
    doc['athletes'][0]['items'].append(neighbor)
    assert cached(tmp_path, doc) == (() if duplicate else (("MIN", "byron murphy jr.", "corner", "4038999"),))


@pytest.mark.parametrize("bad", ["WR", ["WR"], {"abbreviation": ["WR"]}, {"abbreviation": 1}])
@pytest.mark.parametrize("duplicate", [False, True])
def test_college_position(tmp_path, bad, duplicate):
    now, start = "2026-12-26T08:00:00Z", "2026-12-26T19:00:00Z"
    good = {'id': '5102556', 'displayName': 'Cataurus Hicks', 'position': {'abbreviation': 'WR'}}
    broken = {'id': '999', 'displayName': 'Blue Hicks' if duplicate else 'Another Player', 'position': bad}
    doc = {'team': {'id': '221'}, 'athletes': [{'items':[good, broken]}]}
    players = entities.roster(doc, 'cfb', '221', now)
    assert len(players) == 2 and players[0]['role'] == 'WR' and players[1]['role'] is None
    events = [dict(id='cfb:espn:9002', sport='cfb', source='espn', status='scheduled', observed_at=now, start=start,
                   teams=[dict(id='221', aliases=['PITT']), dict(id='256', aliases=['JMU'])])]
    offer = dict(sport='cfb', platform='prizepicks', player_id='cfb:prizepicks:260541', event_id='cfb:prizepicks:9001',
                 player='Blue Hicks', team='PITT', opponent='JMU', teams=['PITT','JMU'], start=start, role='WR')
    memo = {}
    first = identity.resolve(offer, events, players, now=now, memo=memo)
    assert first['resolved'] == (not duplicate)
    if not duplicate:
        assert first['player_id'] == 'cfb:espn:5102556'
        neighbor = dict(offer, player_id='cfb:prizepicks:12', player='Another Player')
        assert not identity.resolve(neighbor, events, players, now=now, memo=memo)['resolved']
        assert first == identity.resolve(offer, events, players, now=now, memo=memo)
