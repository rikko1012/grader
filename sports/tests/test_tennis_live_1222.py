"""tennis-live-1222: the tennis switches act where forecasts are made (the sports service), with an off switch each."""
import pytest

import scout_flags
from sports import expansion_forecasts as fc, expansion_thin_tennis as thin, service, tennis_sides as ts
from sports.model import ac2
from sports.tests.test_expansion_forecasts import NOW, fixture

TENNIS_LIVE_1222 = ('SCOUT_TENNIS_SIDES', 'TENNIS_THIN_LEAN_CAP')


def test_the_sports_service_starts_with_c3_and_the_thin_cap(monkeypatch):
    env = {}
    service.apply_default_flags(env)
    assert env['SCOUT_TENNIS_SIDES'] == 'c3' and env['TENNIS_THIN_LEAN_CAP'] == '1'
    assert 'TENNIS_POP_SHRINK' not in env                                          # worse than c3 on the same rows
    row = {s['name']: s['on'] for s in scout_flags.effective('sports', env)['switches']}
    assert row['SCOUT_TENNIS_SIDES'] is True                                       # the admin read: "c3" counts as on
    for k in TENNIS_LIVE_1222:
        monkeypatch.setenv(k, env[k])
    assert ts.mode() == 'c3' and fc.tennis_thin_cap_on() and not thin.shrink_on()


@pytest.mark.parametrize('sides,cap', [('shadow', '0'), ('c6', '1'), ('0', '0')])
def test_a_render_value_wins(sides, cap):
    env = {'SCOUT_TENNIS_SIDES': sides, 'TENNIS_THIN_LEAN_CAP': cap}
    service.apply_default_flags(env)
    assert (env['SCOUT_TENNIS_SIDES'], env['TENNIS_THIN_LEAN_CAP']) == (sides, cap)


def test_a_bare_import_is_unchanged(monkeypatch):
    for k in TENNIS_LIVE_1222:
        monkeypatch.delenv(k, raising=False)
    assert ts.mode() == 'shadow' and not fc.tennis_thin_cap_on()


def test_thin_letters_become_leans_even_with_grade_all_open(monkeypatch):
    """ga-1 reopens elig-1f letters; the cap must still hold, on the live chance and on c3's."""
    for k in ('GRADE_ALL_OPEN', 'EXPANSION_OPEN'):
        monkeypatch.delenv(k, raising=False)
    offer, facts = fixture('tennis')
    facts['games'] = facts['games'][:3]
    for g in facts['games']:
        g['value'] = 7
    offer['line'] = 4.5
    monkeypatch.setenv('TENNIS_THIN_LEAN_CAP', '0')
    before, _ = fc.make_forecast(offer, facts, NOW)
    assert before['thin_model']['tier'] == 'failed' and before['grade'] not in (None, 'Lean')
    monkeypatch.setenv('TENNIS_THIN_LEAN_CAP', '1')
    after, _ = fc.make_forecast(offer, facts, NOW)
    assert after['grade'] == 'Lean' and after['side'] == before['side'] and after['p_over'] == before['p_over']
    assert ts.regrade(fc, offer, facts, before, .8)['grade'] == 'Lean'


def test_ac2_is_never_reached_while_cal_mi_or_cal_tier_answers(monkeypatch):
    """Why NBA_ASSISTS_CAL2 changes nothing: board_view.calibrated asks cal-mi, then cal-tier, then ac-2."""
    from sports import board_view
    monkeypatch.setenv('CAL_TIER_1220', '1')
    monkeypatch.delenv('SPORTS_CHANCE_CAL', raising=False)
    got = []
    for v in ('0', '1'):
        monkeypatch.setenv('NBA_ASSISTS_CAL2', v)
        ac2.reset_cache()
        got.append(board_view.calibrated('nba', 'assists', .38, .62, 0., 'sm-1', None))
    ac2.reset_cache()
    assert got[0] == got[1] and not got[1]['v'].startswith('ac-2')
