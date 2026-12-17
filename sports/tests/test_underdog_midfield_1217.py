"""Exact source correction only. Does not reinterpret stored role observations."""
from copy import deepcopy

import pytest

from sports import expansion_forecasts as fc, expansion_offers as eo
from sports import expansion_research as rs, price_projection
from sports.tests.test_expansion_offers import NOW, ud_soccer


MD = '0825f733-6fee-4d74-8dd7-c56200770b33'
FLAG = 'SOCCER_UD_MIDFIELD_1217'


def source():
    data = ud_soccer(choices=('higher', 'lower'))
    data['players'][0].update(first_name='Test', last_name='Midfielder', position_name='MD',
                              position_display_name='Midfielider', position_id=MD)
    data['appearances'][0]['position_id'] = MD
    return data


def test_midfield_rekeys_only_the_new_quote_and_uses_real_group(monkeypatch):
    body = source()
    saved = deepcopy(body)
    monkeypatch.setenv(FLAG, '0')
    old, = eo.underdog_soccer(body, NOW)
    monkeypatch.delenv(FLAG)
    row, = eo.underdog_soccer(body, NOW)
    assert body == saved
    assert old['role'] == row['source_role'] == 'Midfielider'
    assert row['role_basis'] == 'ud-fifa-md-1217' and row['role'] == 'Midfielder'
    assert set(old) ^ set(row) == {'source_role', 'role_basis'}
    assert {k for k in old if old[k] != row[k]} == {'revision', 'role'}
    assert rs.key(old) == rs.key(row) and fc.offer_key(old) != fc.offer_key(row)
    event = 'soccer:espn:ger.1:9:9'
    facts = {'identity': {'competition': 'ger.1', 'event_id': event, 'player_id': 'soccer:player:espn:7'},
             'event': {'event_id': event, 'start': row['start'], 'status': 'scheduled'},
             'scope': 'regulation', 'games': []}
    assert price_projection._identity(row, facts)
    assert price_projection._identity(old, facts) != price_projection._identity(row, facts)
    base, _ = fc.fit(old, facts, NOW)
    new, _ = fc.fit(row, facts, NOW)
    assert base['thin_model']['group'] == 'U'
    assert new['thin_model']['group'] == 'M' and new['projection'] != base['projection']
    assert new['sample'] == base['sample'] == 0
    # A specific lineup fact remains authoritative over the app.
    explicit, _ = fc.fit(row, dict(facts, role='Defender'), NOW)
    assert explicit['thin_model']['group'] == 'D'
    monkeypatch.setenv(FLAG, '0')
    assert eo.underdog_soccer(body, NOW) == [old]


@pytest.mark.parametrize('part,changes', [
    ('players', {'position_id': 'other'}), ('appearances', {'position_id': None}),
    ('players', {'team_id': 'other'}), ('players', {'position_name': 'FW'}),
    ('players', {'position_display_name': 'Midfielder'}),
    ('players', {'position_display_name': 'Defender'}),
])
def test_other_roles_or_unverified_appearances_keep_identical_revisions(monkeypatch, part, changes):
    body = source()
    body[part][0].update(changes)
    monkeypatch.setenv(FLAG, '0')
    saved, = eo.underdog_soccer(body, NOW)
    monkeypatch.setenv(FLAG, '1')
    assert eo.underdog_soccer(body, NOW) == [saved]
