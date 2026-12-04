"""expansion-elig-1204 elig-1s: the member stake of soccer / tennis lines the forecast held (elig-1 / hc-1) or whose model used
no player game is 0U with a definite reason, never the ua-1 Lean floor; EXPANSION_ELIG_ZERO_STAKE=0 restores ua-1 exactly.
Root tests (the web process never imports sports/); the hold-version mirror is pinned in sports/tests/test_expansion_elig_1204.py."""
import copy

import pytest

import units_all
import workspace_expansion as wx
from tests.test_expansion_main_board import forecast_fixture, source


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    for k in ('EXPANSION_ELIG_ZERO_STAKE', 'SCOUT_UNITS_ALL', 'SCOUT_SIDE_FACTS', 'SCOUT_ONESIDED_STAKE_RULE',
              'SOCCER_FM_LINK_1203', 'SOCCER_XCOMP_HISTORY'):
        monkeypatch.delenv(k, raising=False)


def setup(sport='soccer', **f):
    doc = source(sport)
    offer = doc['offers'][0]
    research = doc['research'][wx._key(offer)]
    forecast = dict(forecast_fixture(offer, research), units=0.0, **f)
    return offer, research, forecast


def shown(offer, research, forecast):
    s = wx._record(offer, copy.deepcopy(research), copy.deepcopy(forecast))['scout']
    return s['grade'], s['units'], s['stake_reason']


ZERO_SOCCER = dict(grade='Lean', sample=0, lean_cap={'version': 'thin-3-lean-cap', 'model_letter': 'A'},
                   thin_model={'version': 'thin-1', 'games': 0, 'tier': 'passed'}, stake_tier='passed')


def test_soccer_zero_game_lean_is_0u_not_the_lean_floor(monkeypatch):
    offer, research, f = setup(**ZERO_SOCCER)            # ksa.1-type row: card shows 20 games, the model used none
    assert shown(offer, research, f) == ('Lean', 0.0, 'Stake 0U · no player games in the model')
    monkeypatch.setenv('EXPANSION_ELIG_ZERO_STAKE', '0')
    assert shown(offer, research, f) == ('Lean', 0.5, 'Stake 0.5U · new model')        # ua-1 as on main


def test_held_tennis_rows_show_lean_0u():
    for cap, reason in (('elig-1', wx.ELIG_ZERO_REASON), ('hc-1', wx.ELIG_COVERAGE_REASON)):
        games = 0 if cap == 'elig-1' else 2
        offer, research, f = setup('tennis', grade='Lean', sample=games, lean_cap={'version': cap, 'model_letter': 'A+'},
                                   thin_model={'version': 'thin-t2', 'games': games, 'tier': 'failed'}, stake_tier='failed')
        assert shown(offer, research, f) == ('Lean', 0.0, reason)


def test_carried_pre_elig_publication_with_a_letter_on_no_player_games_shows_lean_0u(monkeypatch):
    # Burel's 00:35Z forecast (A+, 0 matched games) carried by a budget-cut or off-board publish before elig-1 re-forecast it
    offer, research, f = setup('tennis', grade='A+', sample=0,
                               thin_model={'version': 'thin-t2', 'games': 0, 'tier': 'failed'}, stake_tier='failed')
    assert shown(offer, research, f) == ('Lean', 0.0, wx.ELIG_ZERO_REASON)
    monkeypatch.setenv('EXPANSION_ELIG_ZERO_STAKE', '0')
    assert shown(offer, research, f) == ('A+', 3.0, 'Stake 3U · new model')             # the live 00:35Z row


def test_thin_reason_reads_the_model_sample_not_the_card_log(monkeypatch):
    offer, research, f = setup(grade='A-', sample=3, thin_model={'version': 'thin-1', 'games': 3, 'tier': 'passed'},
                               stake_tier='passed')
    assert len(research['games']) >= 5                    # the card log holds 20 games, the model read 3
    assert shown(offer, research, f) == ('A-', 1.5, 'Stake 1.5U · under 5 past games')
    monkeypatch.setenv('EXPANSION_ELIG_ZERO_STAKE', '0')
    assert shown(offer, research, f) == ('A-', 1.5, 'Stake 1.5U · new model')


def test_ordinary_rows_and_no_pick_rows_are_untouched(monkeypatch):
    offer, research, f = setup(grade='A', sample=20)
    on = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    monkeypatch.setenv('EXPANSION_ELIG_ZERO_STAKE', '0')
    assert wx._record(offer, copy.deepcopy(research), copy.deepcopy(f)) == on
    monkeypatch.delenv('EXPANSION_ELIG_ZERO_STAKE')
    offer, research, f = setup(**ZERO_SOCCER)
    offer = dict(offer, sides={'over': {}})               # one-sided, the model's side is not offered: no stake drawn
    f = dict(f, side='under', p_side=.3)
    g, u, r = shown(offer, research, f)
    assert u is None and r is None and g == 'Lean'


def test_flag_joins_the_body_cache_key_only_when_off(monkeypatch):
    base = units_all.key()
    assert not any(isinstance(x, tuple) and x and x[0] == 'e1s' for x in base)
    monkeypatch.setenv('EXPANSION_ELIG_ZERO_STAKE', '0')
    assert units_all.key() == base + (('e1s', False),)


def test_member_wording_has_no_status_or_hedge_words():
    for text in (wx.ELIG_ZERO_REASON, wx.ELIG_COVERAGE_REASON):
        low = text.lower()
        assert text.startswith('Stake 0U · ') and not any(w in low for w in ('pending', 'not yet', 'unsure', 'maybe',
                                                                              'no bet', 'updating', 'waiting'))
