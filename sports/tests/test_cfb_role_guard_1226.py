"""A bad input from one CFB player must not erase a valid starter sample."""
from copy import deepcopy
import json
import pytest
from sports.new_sports import cfb_role as role, store
from sports.tests.test_pregame_inputs_1226 import NOW, cfb_doc, game


def fixture(tmp_path):
    doc = cfb_doc('cfb:espn:111')
    row = doc['rows'][0]
    other = deepcopy(row)
    other['forecast']['id'] = 'f2'
    other['identity'].update(player_id='cfb:espn:23', event_id='cfb:espn:112')
    other['offer'].update(offer_id='o2', player_id='cfb:prizepicks:23')
    doc['rows'] += [deepcopy(row), other]
    doc['rows'][1]['forecast']['id'] = 'another'
    rows = [game('cfb', n, 29) for n in range(6)]
    neighbors = [dict(game('cfb', n, 32), player_id='cfb:espn:23', team='B',
                      event_id=f'cfb:espn:{845000+n}') for n in range(6)]
    return doc, rows + neighbors, tmp_path / 'cfb' / 'history.db'


ON = {'SPORTS_CFB_ROLE': '1'}


def test_numeric_text_matches_an_exact_box_and_zero_text_does_not_add_a_start():
    ids = ('ev', 'player', '2026-10-06', 'team')
    assert role.table([(*ids, '31.0'), (*ids, '0')]) == role.table([(*ids, 31)])
    assert role.table([(*ids, '7')]) == role.table([(*ids, 7)])
    for value in ('-', '7%', 3.5, True, -1, None):
        with pytest.raises(ValueError):
            role.table([(*ids, value)])


def test_only_full_games_enter_the_role_table(tmp_path):
    doc, rows, db = fixture(tmp_path)
    extra = dict(rows[0], event_id='cfb:espn:952982', scope='first_half')
    extra['stats'] = dict(extra['stats'], pass_att=99)
    store.append(db, rows + [extra])
    assert role.attach(tmp_path, doc, NOW, ON) == 3
    table = json.loads((tmp_path / 'cfb' / role.TABLE_FILE).read_text())
    assert extra['event_id'] not in table['events']
    assert all(r['forecast']['sample'] == 6 for r in doc['rows'])


def test_valid_numeric_string_from_store_uses_identical_role_history(tmp_path):
    doc, rows, db = fixture(tmp_path)
    before = deepcopy(doc)
    store.append(db, rows)
    assert role.attach(tmp_path, doc, NOW, ON) == 3
    for g in rows[:6]:
        g['stats']['pass_att'] = str(g['stats']['pass_att'])
    store.append(tmp_path / 'numeric' / 'cfb' / 'history.db', rows)
    assert role.attach(tmp_path / 'numeric', before, NOW, ON) == 3
    assert doc['rows'] == before['rows']


def test_malformed_passer_value_keeps_only_that_players_base(tmp_path):
    doc, rows, db = fixture(tmp_path)
    before = deepcopy(doc['rows'])
    rows[1]['stats']['pass_att'] = '7%'
    store.append(db, rows)
    assert role.attach(tmp_path, doc, NOW, ON) == 1
    assert doc['rows'][:2] == before[:2]
    assert doc['counts']['cfb_role_inputs_ValueError'] == 1
    assert doc['counts']['cfb_role_kept_base'] == 2
    assert doc['rows'][2]['forecast']['shown_model'] == role.VERSION
    assert doc['rows'][2]['policy']['stake_units'] == 0
    assert not doc['rows'][2]['policy']['slip_ok']


@pytest.mark.parametrize("stage", ["inputs", "model"])
def test_invalid_input_does_not_apply_last_cached_estimate(tmp_path, monkeypatch, stage):
    doc, rows, db = fixture(tmp_path)
    store.append(db, rows)
    old = deepcopy(doc)
    assert role.attach(tmp_path, old, NOW, ON) == 3
    if stage == 'inputs':
        original = role._Passers.table
        def malformed(self, starts):
            if 'cfb:espn:822000' in starts:
                raise TypeError("invalid record")
            return original(self, starts)
        monkeypatch.setattr(role._Passers, 'table', malformed)
    else:
        original = role.project
        def malformed(stat, games, tab):
            if games[0]['player_id'] == 'cfb:espn:22':
                raise TypeError("invalid record")
            return original(stat, games, tab)
        monkeypatch.setattr(role, 'project', malformed)
    before = deepcopy(doc['rows'])
    assert role.attach(tmp_path, doc, NOW, ON) == 1
    assert doc['rows'][:2] == before[:2]
    assert doc['counts'][f'cfb_role_{stage}_TypeError'] == (1 if stage == 'inputs' else 2)
    assert doc['counts']['cfb_role_kept_base'] == 2
    assert not doc['counts'].get('cfb_role_last')
    assert doc['rows'][2]['forecast']['shown_model'] == role.VERSION
    fresh = dict(sport='cfb', rows=deepcopy(before))
    assert role.attach(tmp_path, fresh, NOW, ON, seconds=0) == 1
    assert fresh['rows'][:2] == before[:2]
