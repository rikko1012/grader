"""expansion-elig-1204 member layer for soccer / tennis lines the forecast held (elig-1 / hc-1) or whose model used no player game:
  elig-1s  EXPANSION_ELIG_ZERO_STAKE  0U, never the ua-1 Lean floor (=0: the Lean floor, owner's "Leans 0.5U")
  elig-1d  EXPANSION_ELIG_DISPLAY     a carried pre-elig letter on a no-player-games line is shown as Lean on board AND card; the
                                      stake reason states the model's own sample. Independent of elig-1s.
Both =0: main's display exactly. Root tests (the web process never imports sports/); the hold-version mirror is pinned in
sports/tests/test_expansion_elig_1204.py."""
import copy
import json

import pytest

import units_all
import workspace_expansion as wx
from tests.test_expansion_main_board import adapter, expansion, forecast_fixture, forecast_key, source  # noqa: F401 (fixture)
from tests.test_upgrade_browser import env  # noqa: F401 (fixture the expansion fixture needs)


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    for k in ('EXPANSION_ELIG_ZERO_STAKE', 'EXPANSION_ELIG_DISPLAY', 'SCOUT_UNITS_ALL', 'SCOUT_SIDE_FACTS',
              'SCOUT_ONESIDED_STAKE_RULE', 'SOCCER_FM_LINK_1203', 'SOCCER_XCOMP_HISTORY'):
        monkeypatch.delenv(k, raising=False)


def both_off(monkeypatch):
    monkeypatch.setenv('EXPANSION_ELIG_ZERO_STAKE', '0')
    monkeypatch.setenv('EXPANSION_ELIG_DISPLAY', '0')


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
BUREL = dict(grade='A+', sample=0, thin_model={'version': 'thin-t2', 'games': 0, 'tier': 'failed'}, stake_tier='failed')


def test_soccer_zero_game_lean_is_0u_not_the_lean_floor(monkeypatch):
    offer, research, f = setup(**ZERO_SOCCER)            # ksa.1-type row: card shows 20 games, the model used none
    assert len(research['games']) >= 5
    assert shown(offer, research, f) == ('Lean', 0.0, 'Stake 0U · no player games in the model')
    monkeypatch.setenv('EXPANSION_ELIG_ZERO_STAKE', '0')    # owner's "Leans 0.5U": the floor, with the true fact
    assert shown(offer, research, f) == ('Lean', 0.5, 'Stake 0.5U · no player games in the model')
    both_off(monkeypatch)
    assert shown(offer, research, f) == ('Lean', 0.5, 'Stake 0.5U · new model')        # main (the 13 ksa.1 rows)


def test_held_tennis_rows_show_lean_0u():
    for cap, reason in (('elig-1', 'Stake 0U · no player matches in the model'),
                        ('hc-1', 'Stake 0U · under 5 player matches in the model')):
        games = 0 if cap == 'elig-1' else 2
        offer, research, f = setup('tennis', grade='Lean', sample=games, lean_cap={'version': cap, 'model_letter': 'A+'},
                                   thin_model={'version': 'thin-t2', 'games': games, 'tier': 'failed'}, stake_tier='failed')
        assert shown(offer, research, f) == ('Lean', 0.0, reason)


def test_carried_pre_elig_letter_on_no_player_games_is_lean_whatever_the_stake_choice(monkeypatch):
    # Burel's 00:35Z forecast (A+, 0 matched games) carried by a budget-cut or off-board publish before elig-1 re-forecast it
    offer, research, f = setup('tennis', **BUREL)
    assert shown(offer, research, f) == ('Lean', 0.0, 'Stake 0U · no player matches in the model')
    monkeypatch.setenv('EXPANSION_ELIG_ZERO_STAKE', '0')    # 0.5U restored: the letter guard stays
    assert shown(offer, research, f) == ('Lean', 0.5, 'Stake 0.5U · no player matches in the model')
    both_off(monkeypatch)
    assert shown(offer, research, f) == ('A+', 3.0, 'Stake 3U · new model')             # the live 00:35Z row (main)


def test_thin_reason_reads_the_model_sample_when_the_card_log_is_longer(monkeypatch):
    offer, research, f = setup(grade='A-', sample=3, thin_model={'version': 'thin-1', 'games': 3, 'tier': 'passed'},
                               stake_tier='passed')
    assert len(research['games']) >= 5                    # the card log holds 20 games, the model read 3
    assert shown(offer, research, f) == ('A-', 1.5, 'Stake 1.5U · under 5 player games in the model')
    monkeypatch.setenv('EXPANSION_ELIG_DISPLAY', '0')
    assert shown(offer, research, f) == ('A-', 1.5, 'Stake 1.5U · new model')
    offer, research, f = setup(grade='A-', sample=3, thin_model={'version': 'thin-1', 'games': 3, 'tier': 'passed'})
    research = dict(research, games=research['games'][:3])  # card log under 5: main's wording either way
    monkeypatch.delenv('EXPANSION_ELIG_DISPLAY')
    assert shown(offer, research, f)[2] == 'Stake 1.5U · under 5 past games'


def test_ordinary_rows_and_no_pick_rows_are_untouched(monkeypatch):
    offer, research, f = setup(grade='A', sample=20)
    on = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    both_off(monkeypatch)
    assert wx._record(offer, copy.deepcopy(research), copy.deepcopy(f)) == on
    monkeypatch.delenv('EXPANSION_ELIG_ZERO_STAKE')
    monkeypatch.delenv('EXPANSION_ELIG_DISPLAY')
    offer, research, f = setup(**ZERO_SOCCER)
    offer = dict(offer, sides={'over': {}})               # one-sided, the model's side is not offered: no stake drawn
    f = dict(f, side='under', p_side=.3)
    g, u, r = shown(offer, research, f)
    assert u is None and r is None and g == 'Lean'


@pytest.mark.parametrize('flags', [{}, {'EXPANSION_ELIG_ZERO_STAKE': '0'}])
def test_board_and_card_show_the_same_letter_stake_and_reason(expansion, monkeypatch, flags):  # noqa: F811
    import server
    for k, v in flags.items():
        monkeypatch.setenv(k, v)
    doc = expansion['tennis']
    offer = doc['offers'][0]
    research = doc['research'][adapter._key(offer)]
    doc.setdefault('forecasts', {})[forecast_key(offer)] = dict(forecast_fixture(offer, research), units=0.0, **BUREL)
    adapter.reset()
    snap = adapter.snapshot(server, 'tennis')
    rec = next(r for r in json.loads(snap['body'])['records'] if r['player']['name'] == offer['player'] and
               r['market']['period'] == 'full_game')
    st, card = adapter.line_doc(server, 'tennis', 'prizepicks', rec['offer']['offer_id'])
    assert st == 200 and rec['scout']['grade'] == 'Lean' and card['forecast']['grade'] == 'Lean'
    assert card['record']['scout'] == rec['scout']
    assert rec['scout']['units'] == (0.0 if not flags else 0.5)


def test_flags_join_the_body_cache_key_only_when_off(monkeypatch):
    base = units_all.key()
    assert not any(isinstance(x, tuple) and x and x[0] in ('e1s', 'e1d') for x in base)
    monkeypatch.setenv('EXPANSION_ELIG_ZERO_STAKE', '0')
    assert units_all.key() == base + (('e1s', False),)
    monkeypatch.setenv('EXPANSION_ELIG_DISPLAY', '0')
    assert units_all.key() == base + (('e1s', False), ('e1d', False))


def test_member_wording_has_no_status_or_hedge_words():
    texts = [wx.ELIG_ZERO_REASON, wx.ELIG_COVERAGE_REASON] + [wx.elig_reason(k, s, u) for k in ('zero', 'coverage')
                                                              for s in ('soccer', 'tennis') for u in (0.0, 0.5)]
    for text in texts:
        low = text.lower()
        assert text.startswith('Stake ') and ' · ' in text and 'in the model' in low
        assert not any(w in low for w in ('pending', 'not yet', 'unsure', 'maybe', 'no bet', 'updating', 'waiting', 'test'))
