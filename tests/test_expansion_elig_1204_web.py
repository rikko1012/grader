"""expansion-elig-1204 member layer for soccer / tennis lines the forecast held (elig-1 / hc-1) or whose model used no player game:
  elig-1s  EXPANSION_ELIG_ZERO_STAKE  0U, never the ua-1 Lean floor (=0: the Lean floor, owner's "Leans 0.5U")
  elig-1d  EXPANSION_ELIG_DISPLAY     a carried pre-elig letter on a no-player-games line is shown as Lean on board AND card; the
                                      stake reason states the model's own sample. Independent of elig-1s.
Round 2 (PREREG_ADDENDUM_3):
  ecw-1    EXPANSION_CHANCE_WITHHOLD  a held line shows no chance (lane A2's cw-1204 record contract) and names its hold
  elig-1p  EXPANSION_ELIG_PASSED_STAKE a 1-4-game passed-tier letter keeps letter + chance at the tested 0U (addendum 4: a Lean too)
Round 2 review fixes (PREREG_ADDENDUM_4):
  elig-1c  EXPANSION_ELIG_COMPONENT_STAKE a component model whose tier did not pass shows its stored 0U (letter + chance kept)
  ecw-1 withholds AFTER os-3 (same kind / actionable as off; offer_fact / detail / stake texts scrubbed); tt-cap-1 follows
  EXPANSION_ELIG_FAILED_THIN; a withheld Lean reads 'Lean <Side> · <hold>' (genie / upgrade.js verdictText).
All four =0: main's display exactly. Root tests (the web process never imports sports/); the hold-version mirror is pinned in
sports/tests/test_expansion_elig_1204.py."""
import copy
import json

import pytest

import units_all
import workspace_expansion as wx
from tests.test_expansion_main_board import adapter, expansion, forecast_fixture, forecast_key, source  # noqa: F401 (fixture)
from tests.test_upgrade_browser import env  # noqa: F401 (fixture the expansion fixture needs)


WEB_FLAGS = ('EXPANSION_ELIG_ZERO_STAKE', 'EXPANSION_ELIG_DISPLAY', 'EXPANSION_ELIG_PASSED_STAKE', 'EXPANSION_CHANCE_WITHHOLD',
             'EXPANSION_ELIG_FAILED_THIN', 'EXPANSION_RATIO_GUARD', 'EXPANSION_ELIG_COMPONENT_STAKE',
             'EXPANSION_ELIG_UNPASSED_THIN')      # FAILED_THIN / RATIO_GUARD / UNPASSED_THIN: the worker's rule variables, read here too
# combined-1204 policy pass (cs2_scout_ops/logs/combined_1204/POLICY_EVIDENCE.md): no tested basis -> shipped default OFF. The rule
# tests below run with them ON (autouse) so each rule's own behaviour stays tested; the shipped defaults are pinned by
# test_web_defaults_hold_only_rules_with_a_tested_basis.
DEFAULT_OFF_FLAGS = ('EXPANSION_RATIO_GUARD', 'EXPANSION_ELIG_UNPASSED_THIN')


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    for k in (*WEB_FLAGS, 'SCOUT_UNITS_ALL', 'SCOUT_SIDE_FACTS',
              'SCOUT_ONESIDED_STAKE_RULE', 'SOCCER_FM_LINK_1203', 'SOCCER_XCOMP_HISTORY'):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_UNITS_ALL","1")  # Exercise the legacy floor against the stronger holds.
    for k in DEFAULT_OFF_FLAGS:
        monkeypatch.setenv(k, '1')


def both_off(monkeypatch):
    for k in WEB_FLAGS:                                   # every web flag of this lane off: main's display
        monkeypatch.setenv(k, '0')


def all_on(monkeypatch):
    for k in WEB_FLAGS:
        monkeypatch.setenv(k, '1')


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


def test_model_sample_wording_only_on_held_or_no_player_games_rows(monkeypatch):
    """elig-1d's wording (PREREG_ADDENDUM_2 section 6, review nit): a STAKED thin row with 1-4 model games keeps main's
    wording; a held hc-1 row whose card log is longer states the model's own sample."""
    offer, research, f = setup(grade='A-', sample=3, thin_model={'version': 'thin-1', 'games': 3, 'tier': 'passed'},
                               stake_tier='passed')
    assert len(research['games']) >= 5                    # the card log holds 20 games, the model read 3
    monkeypatch.setenv('EXPANSION_ELIG_PASSED_STAKE', '0')         # round 2's elig-1p off: step 4's wording check
    on = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    assert (on['scout']['grade'], on['scout']['units'], on['scout']['stake_reason']) == ('A-', 1.5, 'Stake 1.5U · new model')
    assert 'elig' not in on['scout']
    both_off(monkeypatch)
    assert wx._record(offer, copy.deepcopy(research), copy.deepcopy(f)) == on
    all_on(monkeypatch)
    offer, research, f = setup(grade='Lean', sample=3, lean_cap={'version': 'hc-1', 'model_letter': 'A-'},
                               thin_model={'version': 'thin-1', 'games': 3, 'tier': 'passed'}, stake_tier='passed')
    assert shown(offer, research, f) == ('Lean', 0.0, 'Stake 0U · under 5 player games in the model')
    research = dict(research, games=research['games'][:3])  # card log under 5: the same held fact
    assert shown(offer, research, f) == ('Lean', 0.0, 'Stake 0U · under 5 player games in the model')


def test_as_shown_marker_on_the_record_and_new_receipts(monkeypatch):
    """Review finding: receipts made under elig-1s / elig-1d must be separable, and a guarded carried A+ must not read as a
    plain Lean forecast. The record carries scout.elig (layer + stored letter); payload() copies it on Grader's side."""
    offer, research, f = setup('tennis', **BUREL)
    rec = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    assert rec['scout']['elig'] == {'version': 'ecw-1+elig-1d+elig-1s', 'model_letter': 'A+'}   # round 2: + ecw-1
    x = {'rec': rec}
    p = wx.payload(x, {'side': rec['scout']['side']}, {})
    assert p['grade'] == 'Lean' and p['forecast_grade'] == 'Lean' and p['elig'] == rec['scout']['elig']
    other = 'over' if rec['scout']['side'] == 'under' else 'under'
    assert 'elig' not in wx.payload(x, {'side': other}, {})
    monkeypatch.setenv('EXPANSION_ELIG_ZERO_STAKE', '0')
    assert wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))['scout']['elig']['version'] == 'ecw-1+elig-1d'
    monkeypatch.setenv('EXPANSION_CHANCE_WITHHOLD', '0')
    assert wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))['scout']['elig']['version'] == 'elig-1d'
    monkeypatch.delenv('EXPANSION_ELIG_ZERO_STAKE')
    offer, research, f = setup(**ZERO_SOCCER)
    assert wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))['scout']['elig'] == {
        'version': 'elig-1s', 'model_letter': 'Lean'}
    monkeypatch.delenv('EXPANSION_CHANCE_WITHHOLD')
    assert wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))['scout']['elig'] == {
        'version': 'ecw-1+elig-1s', 'model_letter': 'Lean'}
    both_off(monkeypatch)
    rec = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    assert 'elig' not in rec['scout'] and 'elig' not in wx.payload({'rec': rec}, {'side': rec['scout']['side']}, {})


def test_ordinary_rows_and_no_pick_rows_are_untouched(monkeypatch):
    offer, research, f = setup(grade='A', sample=20)
    on = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    both_off(monkeypatch)
    assert wx._record(offer, copy.deepcopy(research), copy.deepcopy(f)) == on
    all_on(monkeypatch)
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


def test_flags_join_the_body_cache_key_only_when_away_from_their_default(monkeypatch):
    for k in WEB_FLAGS:                                   # the shipped defaults
        monkeypatch.delenv(k, raising=False)
    base = units_all.key()
    assert not any(isinstance(x, tuple) and x and x[0] in ('e1s', 'e1d', 'e1p', 'ecw', 'e1f', 'xrg', 'e1u', 'e1c') for x in base)
    monkeypatch.setenv('EXPANSION_ELIG_ZERO_STAKE', '0')
    assert units_all.key() == base + (('e1s', False),)
    monkeypatch.setenv('EXPANSION_ELIG_DISPLAY', '0')
    assert units_all.key() == base + (('e1s', False), ('e1d', False))
    monkeypatch.setenv('EXPANSION_ELIG_PASSED_STAKE', '0')
    monkeypatch.setenv('EXPANSION_CHANCE_WITHHOLD', '0')
    assert units_all.key() == base + (('e1s', False), ('e1d', False), ('e1p', False), ('ecw', False))
    monkeypatch.setenv('EXPANSION_ELIG_FAILED_THIN', '0')
    assert units_all.key() == base + (('e1s', False), ('e1d', False), ('e1p', False), ('ecw', False), ('e1f', False))
    monkeypatch.setenv('EXPANSION_RATIO_GUARD', '1')                    # default OFF since the combined-1204 policy pass
    monkeypatch.setenv('EXPANSION_ELIG_UNPASSED_THIN', '1')
    assert units_all.key() == base + (('e1s', False), ('e1d', False), ('e1p', False), ('ecw', False), ('e1f', False),
                                      ('xrg', True), ('e1u', True))
    monkeypatch.setenv('EXPANSION_ELIG_COMPONENT_STAKE', '0')          # elig-1c (PREREG_ADDENDUM_4 section 2)
    assert units_all.key() == base + (('e1s', False), ('e1d', False), ('e1p', False), ('ecw', False), ('e1f', False),
                                      ('xrg', True), ('e1u', True), ('e1c', False))
    for k in WEB_FLAGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv('EXPANSION_ELIG_COMPONENT_STAKE', '0')
    assert units_all.key() == base + (('e1c', False),)
    monkeypatch.setenv('EXPANSION_RATIO_GUARD', '0')                    # explicitly at its default: the key reads as before
    assert units_all.key() == base + (('e1c', False),)


def test_member_wording_has_no_status_or_hedge_words():
    kinds = ('zero', 'coverage', 'failed', 'passed', 'ratio')
    texts = [wx.ELIG_ZERO_REASON, wx.ELIG_COVERAGE_REASON] + [wx.elig_reason(k, s, u) for k in kinds
                                                              for s in ('soccer', 'tennis') for u in (0.0, 0.5)]
    for text in texts:
        low = text.lower()
        assert text.startswith('Stake ') and ' · ' in text and ('in the model' in low or 'far from the line' in low)
    holds = [wx.hold_of(k, {'side': side, 'projection': 3.75, 'line': 1.5}, s) for k in ('zero', 'coverage', 'failed', 'ratio')
             for s in ('soccer', 'tennis') for side in ('over', 'under')]
    texts += [h['short'] for h in holds] + [h['reason'] for h in holds]
    for text in texts:
        low = text.lower()
        assert not any(w in low for w in ('pending', 'not yet', 'unsure', 'maybe', 'no bet', 'updating', 'waiting', 'test',
                                          'unconfirmed', 'might', 'may '))
    assert wx.hold_of('ratio', {'side': 'over', 'projection': 3.7499, 'line': 1.5}, 'tennis') == {
        'short': 'Projection far above line',
        'reason': "Grader's projection 3.7 is more than twice the line 1.5, so Grader shows no chance on this line"}
    assert not any(h['reason'].endswith('.') for h in holds)      # lane A2's Genie appends the period
    assert wx.hold_of('zero', {}, 'tennis')['short'] == 'Model used 0 past matches'


# ---------------------------------------------------------------- goldens replay: both web flags OFF = main a3c58daf exactly

MAIN = 'a3c58dafe89ec1cccaa66465395fbaf926131232'


def _main_wx():
    import importlib.util
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    out = subprocess.run(['git', 'show', MAIN + ':workspace_expansion.py'], cwd=root, capture_output=True)
    if out.returncode != 0:
        pytest.skip('main commit not in this checkout')
    spec = importlib.util.spec_from_loader('_workspace_expansion_main_a3c58daf', loader=None)
    mod = importlib.util.module_from_spec(spec)
    exec(compile(out.stdout.decode('utf-8'), 'workspace_expansion@a3c58daf', 'exec'), mod.__dict__)
    return mod


def shapes():
    """Every forecast shape the member layer can meet on a soccer / tennis board."""
    thin = lambda n, **k: dict(sample=n, thin_model={'version': 'thin-1', 'games': n, 'tier': 'passed'}, stake_tier='passed', **k)
    out = {}
    for sport in ('soccer', 'tennis'):
        out[f'{sport}_ordinary'] = (sport, dict(grade='A', sample=20))
        out[f'{sport}_thin3_zero_lean'] = (sport, ZERO_SOCCER)
        out[f'{sport}_carried_zero_letter'] = (sport, BUREL)
        out[f'{sport}_elig1_held'] = (sport, dict(thin(0), grade='Lean', lean_cap={'version': 'elig-1', 'model_letter': 'A'}))
        out[f'{sport}_hc1_held'] = (sport, dict(thin(2), grade='Lean', lean_cap={'version': 'hc-1', 'model_letter': 'A-'}))
        out[f'{sport}_thin_letter_3'] = (sport, dict(thin(3), grade='A-'))
        out[f'{sport}_thin_lean_3'] = (sport, dict(thin(3), grade='Lean'))
        out[f'{sport}_no_pick'] = (sport, dict(ZERO_SOCCER, side='under', p_side=.3, _one_sided=True))
        # round 2 (PREREG_ADDENDUM_3)
        failed = lambda n, **k: dict(sample=n, thin_model={'version': 'thin-t2', 'games': n, 'tier': 'failed'},
                                     stake_tier='failed', **k)
        out[f'{sport}_carried_failed_letter_2'] = (sport, failed(2, grade='A+'))
        out[f'{sport}_failed_lean_2'] = (sport, failed(2, grade='Lean'))
        out[f'{sport}_elig1f_held'] = (sport, failed(2, grade='Lean', lean_cap={'version': 'elig-1f', 'model_letter': 'A+',
                                                                               'games': 2, 'tier': 'failed'}))
        out[f'{sport}_xrg1_held'] = (sport, dict(grade='Lean', sample=6, side='over', p_side=.869, projection=3.75, line=1.5,
                                                 lean_cap={'version': 'xrg-1', 'model_letter': 'A+', 'projection': 3.75,
                                                           'line': 1.5}))
        out[f'{sport}_ratio_policy_lean'] = (sport, dict(grade='Lean', sample=15, side='over', p_side=.9, projection=3.75,
                                                         line=1.5))
        out[f'{sport}_ratio_carried_letter'] = (sport, dict(grade='A+', sample=6, side='over', p_side=.869, projection=3.75,
                                                            line=1.5))
        out[f'{sport}_near_ratio_letter'] = (sport, dict(grade='A+', sample=6, side='over', p_side=.849, projection=3.75,
                                                         line=1.5))
        # review fixes (PREREG_ADDENDUM_4)
        comp = lambda model, tier, **k: dict(sample=9, component_model=model, **({'stake_tier': tier} if tier else {}), **k)
        out[f'{sport}_component_failed_letter'] = (sport, comp('fantasy_goalie', 'failed', grade='A+'))
        out[f'{sport}_component_close_letter'] = (sport, comp('fantasy_outfield', 'close', grade='B+'))
        out[f'{sport}_component_untested_lean'] = (sport, comp('first_half_goals', 'untested', grade='Lean'))
        out[f'{sport}_component_passed_letter'] = (sport, comp('first_half_goals', 'passed', grade='A'))
        out[f'{sport}_component_no_tier_letter'] = (sport, comp('fantasy_goalie', None, grade='A'))
        # outside elig-1c's scope: a failed tier without a component model, and a thin component model (5+ games: no hold)
        out[f'{sport}_tier_no_component_letter'] = (sport, dict(sample=9, stake_tier='failed', grade='A'))
        out[f'{sport}_component_thin_6_letter'] = (sport, comp('fantasy_goalie', 'failed', grade='A', thin_model={
            'version': 'thin-2', 'games': 6, 'tier': 'failed'}))
        out[f'{sport}_ttcap_held'] = (sport, failed(2, grade='Lean', lean_cap={'version': 'tt-cap-1', 'model_letter': 'A'}))
        # one-sided held lines (Over only offered); push 0.1 so the printed chances are renormalised
        os_ = lambda po, pu, **k: dict(p_over=po, p_under=pu, p_push=round(1 - po - pu, 10), p_side=po / (po + pu),
                                       side='over', _offer_only='over', **k)
        out[f'{sport}_os_other_zero'] = (sport, dict(ZERO_SOCCER, **os_(.3, .6)))
        out[f'{sport}_os_other_failed'] = (sport, failed(2, grade='A+', **os_(.3, .6)))
        out[f'{sport}_os_own_ratio'] = (sport, dict(grade='A+', sample=6, projection=3.75, line=1.5, **os_(.81, .09)))
    return out


def _inputs():
    """(offer, research, forecast) per shape, built once (the fixtures stamp the clock) and replayed through each module."""
    got = {}
    for name, (sport, f) in shapes().items():
        offer, research, forecast = setup(sport, **{k: v for k, v in f.items() if k not in ('_one_sided', '_offer_only')})
        if f.get('_one_sided'):
            offer = dict(offer, sides={'over': {}})
        if f.get('_offer_only'):
            offer = dict(offer, sides={f['_offer_only']: {}})
        got[name] = (offer, research, forecast)
    return got


def _records(mod, inputs):
    return {name: mod._record(o, copy.deepcopy(r), copy.deepcopy(f)) for name, (o, r, f) in inputs.items()}


# Every flag ON: these scout fields change. A withheld chance also blocks manual slips.
_WITHHELD = {'p_side', 'p_over', 'p_under', 'p_push', 'chance_withheld', 'hold'}      # ecw-1
EXPECTED_WEB_DIFF = {}
for _sport in ('soccer', 'tennis'):
    EXPECTED_WEB_DIFF.update({
        f'{_sport}_thin3_zero_lean': {'units', 'stake_reason', 'elig'} | _WITHHELD,
        f'{_sport}_carried_zero_letter': {'grade', 'units', 'stake_reason', 'elig'} | _WITHHELD,
        f'{_sport}_elig1_held': {'units', 'stake_reason', 'elig'} | _WITHHELD,
        f'{_sport}_hc1_held': {'units', 'stake_reason', 'elig'} | _WITHHELD,
        f'{_sport}_thin_letter_3': {'units', 'stake_reason', 'elig'},                  # elig-1p: letter + chance kept, 0U
        f'{_sport}_thin_lean_3': {'units', 'stake_reason', 'elig'},                    # elig-1p (addendum 4): a Lean too
        f'{_sport}_component_failed_letter': {'units', 'stake_reason', 'elig'},        # elig-1c: letter + chance kept, 0U
        f'{_sport}_component_close_letter': {'units', 'stake_reason', 'elig'},
        f'{_sport}_component_untested_lean': {'units', 'stake_reason', 'elig'},
        f'{_sport}_ttcap_held': {'units', 'stake_reason', 'elig'} | _WITHHELD,
        # held one-sided lines: os-3's kind / actionable unchanged (not actionable: no stake either way); the chances scrubbed
        f'{_sport}_os_other_zero': {'elig', 'offer_fact', 'validation'} | _WITHHELD,
        f'{_sport}_os_other_failed': {'grade', 'elig', 'offer_fact', 'validation'} | _WITHHELD,
        f'{_sport}_os_own_ratio': {'grade', 'units', 'stake_reason', 'elig'} | _WITHHELD,
        f'{_sport}_carried_failed_letter_2': {'grade', 'units', 'stake_reason', 'elig'} | _WITHHELD,
        f'{_sport}_failed_lean_2': {'units', 'stake_reason', 'elig'} | _WITHHELD,
        f'{_sport}_elig1f_held': {'units', 'stake_reason', 'elig'} | _WITHHELD,
        f'{_sport}_xrg1_held': {'units', 'stake_reason', 'elig'} | _WITHHELD,
        f'{_sport}_ratio_policy_lean': {'units', 'stake_reason', 'elig'} | _WITHHELD,
        f'{_sport}_ratio_carried_letter': {'grade', 'units', 'stake_reason', 'elig'} | _WITHHELD,
        # a 0-game line whose side is not offered (no stake drawn): no chance either, so os-3's fact carries no model_p
        f'{_sport}_no_pick': {'elig', 'offer_fact'} | _WITHHELD,
    })
WEB_ON_MAIN_EQUAL = {f'{s}_{n}' for s in ('soccer', 'tennis')
                     for n in ('ordinary', 'near_ratio_letter', 'component_passed_letter', 'component_no_tier_letter',
                               'tier_no_component_letter', 'component_thin_6_letter')}
NOT_ACTIONABLE = ('no_pick', 'os_other')


def test_web_flags_off_replay_equals_main_and_on_diff_is_pinned(monkeypatch):
    monkeypatch.setenv('SCOUT_ONESIDED_STAKE_RULE', '0')    # this lane's flags only; E24's payout rule is pinned in test_offer_sides_1201
    main = _main_wx()
    inputs = _inputs()
    both_off(monkeypatch)
    off = _records(wx, inputs)
    assert off == _records(main, inputs)
    all_on(monkeypatch)
    on = _records(wx, inputs)
    moved = {}
    for name in on:
        if on[name] != off[name]:
            assert {k for k in on[name] if k != 'scout'} == {k for k in off[name] if k != 'scout'}
            outside_scout = {k: v for k, v in off[name].items() if k != 'scout'}
            if 'chance_withheld' in EXPECTED_WEB_DIFF[name]:
                outside_scout['slip_ok'] = False
            assert {k: v for k, v in on[name].items() if k != 'scout'} == outside_scout, name
            a, b = on[name]['scout'], off[name]['scout']
            moved[name] = {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
    assert moved == EXPECTED_WEB_DIFF
    assert set(on) - set(moved) == WEB_ON_MAIN_EQUAL
    for name in EXPECTED_WEB_DIFF:
        sc = on[name]['scout']
        assert sc['units'] == (None if any(n in name for n in NOT_ACTIONABLE) else 0.0)
        if 'thin_letter_3' in name or 'thin_lean_3' in name:   # elig-1p: the passed tier keeps its letter and chance
            assert sc['grade'] == off[name]['scout']['grade'] and sc['p_side'] == off[name]['scout']['p_side']
            assert sc['elig']['version'] == 'elig-1p'
        elif 'component_' in name:                        # elig-1c: letter and chance kept, main's own stake text at 0U
            assert sc['grade'] == off[name]['scout']['grade'] and sc['p_side'] == off[name]['scout']['p_side']
            assert sc['elig'] == {'version': 'elig-1c', 'model_letter': off[name]['scout']['grade']}
            assert sc['stake_reason'] == 'Stake 0U · new model' and sc.get('hold') is None
        else:                                             # held: Lean, no chance anywhere, a hold that names why
            assert sc['grade'] == 'Lean' and sc['chance_withheld'] is True
            assert all(sc[k] is None for k in ('p_side', 'p_over', 'p_under', 'p_push')) and sc['hold']['short']
            assert sc['projection'] == off[name]['scout']['projection'] and sc['side'] == off[name]['scout']['side']
            assert 'ecw-1' in sc['elig']['version']


# ---------------------------------------------------------------- round 2 member layer (PREREG_ADDENDUM_3 sections 2, 4)

RODRIGUEZ = dict(grade='A', sample=3, thin_model={'version': 'thin-1', 'games': 3, 'tier': 'passed'}, stake_tier='passed')


def test_passed_tier_thin_letter_keeps_letter_and_chance_at_the_tested_0u(monkeypatch):
    offer, research, f = setup(**RODRIGUEZ)               # Miguel Rodriguez esp.1 SoT U0.5 A 2U on 3 games (ua-1 table)
    rec = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))['scout']
    assert (rec['grade'], rec['units'], rec['stake_reason']) == ('A', 0.0, 'Stake 0U · under 5 player games in the model')
    assert rec['p_side'] == f['p_side'] and not rec.get('chance_withheld') and not rec.get('hold')
    assert rec['elig'] == {'version': 'elig-1p', 'model_letter': 'A'}
    monkeypatch.setenv('EXPANSION_ELIG_PASSED_STAKE', '0')               # ua-1's table stake back
    assert shown(offer, research, f)[:2] == ('A', 2.0)


def test_held_tennis_hodzic_shape_shows_no_chance_but_keeps_line_projection_and_history(monkeypatch):
    offer, research, f = setup('tennis', grade='Lean', sample=6, side='over', p_side=.869, projection=3.75, line=1.5,
                               lean_cap={'version': 'xrg-1', 'model_letter': 'A+', 'projection': 3.75, 'line': 1.5})
    rec = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    sc = rec['scout']
    assert sc['chance_withheld'] is True and sc['p_side'] is None and sc['p_over'] is None and sc['p_under'] is None
    assert sc['hold']['short'] == 'Projection far above line' and sc['grade'] == 'Lean' and sc['side'] == 'over'
    assert sc['projection'] == 3.75 and rec['offer']['line'] == offer['line'] and rec['history']['l20']
    assert (sc['units'], sc['stake_reason']) == (0.0, 'Stake 0U · projection far from the line')
    monkeypatch.setenv('EXPANSION_CHANCE_WITHHOLD', '0')                  # ecw-1 alone back: the chance shows again
    sc = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))['scout']
    assert sc['p_side'] == f['p_side'] and 'chance_withheld' not in sc and sc['hold'] is None and sc['units'] == 0.0


def test_withheld_line_is_never_tracked_and_receipts_carry_no_chance(monkeypatch):
    import time
    from datetime import datetime, timezone
    offer, research, f = setup('tennis', **BUREL)
    rec = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    assert rec['scout']['chance_withheld'] is True
    assert rec['research_only'] and rec['slip_ok'] is False
    key = (offer['platform'], rec['offer']['offer_id'])
    snap = {'index': {key: {'rec': rec, 'forecast': f, 'offer': offer, 'research': research}}, 'pending': set(),
            'feeds': {offer['platform']: {'state': 'ok'}}, 'at': time.time()}
    monkeypatch.setattr(wx, 'snapshot', lambda srv, sport: snap)
    leg = {'book': offer['platform'], 'row_id': rec['offer']['offer_id'], 'side': rec['scout']['side'], 'line': offer['line'],
           'rev': offer['revision'], 'read_rev': rec['scout']['read_rev'], 'shown_p': f['p_side']}
    out = wx.check_leg(None, leg, 'tennis', datetime.now(timezone.utc))
    assert out['ok'] is False and 'chance_withheld' in [p['code'] for p in out['problems']]
    assert wx.payload({'rec': rec}, leg, {})['displayed_p'] is None


@pytest.mark.parametrize('sport', ['soccer', 'tennis'])
def test_no_signal_recommendation_still_allows_manual_tracking(monkeypatch, sport):
    import time
    from datetime import datetime, timezone
    offer, research, f = setup(sport, grade='Lean', sample=9, px_no_signal=True)
    rec = wx._record(offer, research, f)
    assert rec['scout']['units'] == 0.0 and rec['slip_ok'] is True
    assert not rec['scout'].get('chance_withheld')
    key = (offer['platform'], rec['offer']['offer_id'])
    snap = {'index': {key: {'rec': rec, 'forecast': f, 'offer': offer, 'research': research}}, 'pending': set(),
            'feeds': {offer['platform']: {'state': 'ok'}}, 'at': time.time()}
    monkeypatch.setattr(wx, 'snapshot', lambda srv, sport: snap)
    for side in ('over', 'under'):
        leg = {'book': key[0], 'row_id': key[1], 'side': side, 'line': offer['line'], 'rev': offer['revision'],
               'read_rev': rec['scout']['read_rev'], 'shown_p': rec['scout']['p_' + side]}
        result = wx.check_leg(None, leg, sport, datetime.now(timezone.utc))
        assert result['ok'], result['problems']


def test_card_drops_the_chance_of_a_withheld_line_and_board_equals_card(expansion, monkeypatch):  # noqa: F811
    import server
    doc = expansion['tennis']
    offer = doc['offers'][0]
    research = doc['research'][adapter._key(offer)]
    doc.setdefault('forecasts', {})[forecast_key(offer)] = dict(forecast_fixture(offer, research), units=0.0, **BUREL)
    adapter.reset()
    snap = adapter.snapshot(server, 'tennis')
    rec = next(r for r in json.loads(snap['body'])['records'] if r['player']['name'] == offer['player'] and
               r['market']['period'] == 'full_game')
    assert rec['scout']['chance_withheld'] is True and rec['scout']['p_side'] is None
    st, card = adapter.line_doc(server, 'tennis', 'prizepicks', rec['offer']['offer_id'])
    assert st == 200 and 'p_side' not in card['forecast'] and card['record']['scout'] == rec['scout']
    assert rec['slip_ok'] is card['record']['slip_ok'] is False
    assert card['forecast']['projection'] == rec['scout']['projection']   # the projection and stats stay
    monkeypatch.setenv('EXPANSION_CHANCE_WITHHOLD', '0')
    adapter.reset()
    snap = adapter.snapshot(server, 'tennis')
    rec = next(r for r in json.loads(snap['body'])['records'] if r['player']['name'] == offer['player'] and
               r['market']['period'] == 'full_game')
    st, card = adapter.line_doc(server, 'tennis', 'prizepicks', rec['offer']['offer_id'])
    assert rec['scout']['p_side'] is not None and card['forecast']['p_side'] == rec['scout']['p_side']
    assert rec['slip_ok'] is card['record']['slip_ok'] is True


def test_auto_build_excludes_withheld_and_held_rows():
    import slip_quality
    offer, research, f = setup('tennis', **BUREL)
    rec = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    from datetime import datetime, timezone
    why = slip_quality.exclusion(rec, datetime(2026, 1, 1, tzinfo=timezone.utc), None, True)
    assert why is not None and why != 'invalid'           # never a leg ('chance' / 'grade' / earlier gates)


_CHANCE_KEYS = {'p_side', 'p_over', 'p_under', 'p_push', 'model_p', 'displayed_p', 'shown_p', 'p_shown', 'chance', 'model_chance',
                'chance_basis', 'shown', 'ev', 'edge'}


def _chance_leaks(obj, path=''):
    """Every chance-bearing key holding a value, anywhere in a member payload."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in _CHANCE_KEYS and v is not None:
                out.append(f'{path}.{k}={v!r}')
            out += _chance_leaks(v, f'{path}.{k}')
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out += _chance_leaks(v, f'{path}[{i}]')
    return out


def _chance_texts(f):
    """The stored chances in the forms a member page could print them (decimal and percent)."""
    push = f.get('p_push') or 0.0
    vals = {f['p_side'], f['p_over'] / (1 - push), f['p_under'] / (1 - push)}
    out = set()
    for v in vals:
        out |= {f'{v:.4f}', f'{v:.3f}', f'{100 * v:.1f}%', f'{100 * v:.0f}%', f'{100 * v:.1f} %'}
    return out


@pytest.mark.parametrize('shape', ['xrg1_hodzic', 'zero_burel', 'elig1f_failed_2'])
def test_withheld_line_leaks_no_chance_on_board_card_or_receipt(expansion, monkeypatch, shape):  # noqa: F811
    """Owner 2026-12-04: no unsupported percentage on a held row anywhere a member reads it. The board body, the card (record,
    forecast block, books list) and the receipt payload carry no chance-bearing value and no stored chance as text."""
    import server
    extra = {'xrg1_hodzic': dict(grade='Lean', sample=6, lean_cap={'version': 'xrg-1', 'model_letter': 'A+', 'projection': 3.75,
                                                                  'line': 1.5}),
             'zero_burel': BUREL,
             'elig1f_failed_2': dict(grade='A+', sample=2, thin_model={'version': 'thin-t2', 'games': 2, 'tier': 'failed'},
                                     stake_tier='failed')}[shape]
    doc = expansion['tennis']
    offer = doc['offers'][0]
    research = doc['research'][adapter._key(offer)]
    f = dict(forecast_fixture(offer, research), units=0.0, **extra)
    doc.setdefault('forecasts', {})[forecast_key(offer)] = f
    adapter.reset()
    body = json.loads(adapter.snapshot(server, 'tennis')['body'])
    rec = next(r for r in body['records'] if r['player']['name'] == offer['player'] and r['market']['period'] == 'full_game')
    assert rec['scout']['chance_withheld'] is True and rec['scout']['hold']['short']
    st, card = adapter.line_doc(server, 'tennis', 'prizepicks', rec['offer']['offer_id'])
    assert st == 200
    receipt = wx.payload({'rec': rec}, {'side': rec['scout']['side'], 'line': offer['line'], 'shown_p': None}, {})
    own_books = [b for b in card['books'] if b.get('row_id') == rec['offer']['offer_id']]
    for name, part in (('board', rec), ('card.record', card['record']), ('card.forecast', card['forecast']),
                       ('card.books', own_books), ('receipt', receipt)):
        assert not _chance_leaks(part), (name, _chance_leaks(part))
    text = json.dumps([rec, card, receipt], ensure_ascii=False)
    assert not [t for t in _chance_texts(f) if t in text], [t for t in _chance_texts(f) if t in text]
    assert rec['scout']['projection'] is not None and rec['offer']['line'] == offer['line']   # line and stats stay


# combined-1204 policy pass: the shipped defaults (no env) move exactly the ON diff minus the ratio shapes (xrg-1 default OFF)
RATIO_SHAPES = ('xrg1_held', 'ratio_policy_lean', 'ratio_carried_letter', 'os_own_ratio')


def test_web_defaults_hold_only_rules_with_a_tested_basis(monkeypatch):
    main = _main_wx()
    inputs = _inputs()
    for k in WEB_FLAGS:
        monkeypatch.delenv(k, raising=False)
    assert not units_all.ratio_guard_on() and not units_all.elig_unpassed_thin_on() and units_all.elig_failed_thin_on()
    dflt, ref = _records(wx, inputs), _records(main, inputs)
    moved = {n for n in dflt if dflt[n] != ref[n]}
    assert moved == {n for n in EXPECTED_WEB_DIFF if not any(n.endswith('_' + r) for r in RATIO_SHAPES)}
    for sport in ('soccer', 'tennis'):
        for r in RATIO_SHAPES:
            assert dflt[f'{sport}_{r}'] == ref[f'{sport}_{r}'], r       # a ratio line reads exactly as on main by default
    # elig-1f's unpassed arm: a close / untested / missing tier on 1-4 games is not held by default, a failed tier is
    for tier, held in (('failed', 'failed'), ('close', None), ('untested', None), (None, None), ('passed', None)):
        thin = {'games': 2, **({'tier': tier} if tier else {})}
        assert wx.elig_hold({'grade': 'A', 'thin_model': thin}) == held, tier
    monkeypatch.setenv('EXPANSION_ELIG_UNPASSED_THIN', '1')
    assert wx.elig_hold({'grade': 'A', 'thin_model': {'games': 2, 'tier': 'close'}}) == 'failed'


# each rule's own rollback on the member page (the worker side is pinned in sports/tests/test_expansion_elig_1204.py):
# flag -> (the shapes the member page shows as main again, the shapes that stay held / changed exactly as with every flag on)
ROLLBACK_SHAPES = {
    'EXPANSION_ELIG_FAILED_THIN': ({'carried_failed_letter_2', 'failed_lean_2', 'elig1f_held', 'ttcap_held', 'os_other_failed'},
                                   {'carried_zero_letter', 'hc1_held', 'xrg1_held', 'ratio_carried_letter', 'thin_letter_3',
                                    'component_failed_letter', 'os_other_zero', 'os_own_ratio'}),
    'EXPANSION_RATIO_GUARD': ({'xrg1_held', 'ratio_policy_lean', 'ratio_carried_letter', 'os_own_ratio'},
                              {'carried_zero_letter', 'hc1_held', 'carried_failed_letter_2', 'elig1f_held', 'thin_letter_3',
                               'ttcap_held', 'component_close_letter', 'os_other_failed'}),
    'EXPANSION_ELIG_PASSED_STAKE': ({'thin_letter_3', 'thin_lean_3'},
                                    {'carried_zero_letter', 'carried_failed_letter_2', 'xrg1_held', 'ratio_policy_lean',
                                     'component_failed_letter'}),
    'EXPANSION_ELIG_COMPONENT_STAKE': ({'component_failed_letter', 'component_close_letter', 'component_untested_lean'},
                                       {'thin_letter_3', 'thin_lean_3', 'carried_failed_letter_2', 'xrg1_held', 'ttcap_held',
                                        'os_other_zero'}),
}


@pytest.mark.parametrize('flag', sorted(ROLLBACK_SHAPES))
def test_each_round2_rule_rolls_back_alone_on_the_member_page(monkeypatch, flag):
    """One rule's variable =0 (the others at their defaults): that rule's rows read exactly as on main; every other held row
    stays exactly as with every flag on. A worker forecast made with the flag off carries no lean_cap: the shapes cover it
    (carried_failed_letter_2 / ratio_carried_letter are such forecasts)."""
    main = _main_wx()
    inputs = _inputs()
    all_on(monkeypatch)
    on = _records(wx, inputs)
    monkeypatch.setenv(flag, '0')
    one_off = _records(wx, inputs)
    ref = _records(main, inputs)
    back, kept = ROLLBACK_SHAPES[flag]
    for sport in ('soccer', 'tennis'):
        for s in back:
            assert one_off[f'{sport}_{s}'] == ref[f'{sport}_{s}'], (flag, sport, s)
        for s in kept:
            assert one_off[f'{sport}_{s}'] == on[f'{sport}_{s}'], (flag, sport, s)


# ---------------------------------------------------------------- round 2 review fixes (PREREG_ADDENDUM_4 sections 1, 5)

import re  # noqa: E402

_PCT = re.compile(r'\d+(?:\.\d+)?\s?%')


@pytest.mark.parametrize('shape', ['os_other_zero', 'os_other_failed', 'os_own_ratio'])
@pytest.mark.parametrize('sport', ['soccer', 'tennis'])
def test_withheld_one_sided_line_keeps_its_os3_kind_and_prints_no_percent(monkeypatch, sport, shape):
    """Review finding (both reviews): ecw-1 ran before os-3, so a held one-sided line whose model favours the side the app does
    not list flipped from model_side_not_offered (not actionable) to one_sided (actionable) - an alert or pick on a line with no
    pick. Now os-3 classifies first: kind / actionable equal with the flag on and off, and nothing in scout prints a percent."""
    import workspace_alerts
    offer, research, f = _inputs()[f'{sport}_{shape}']
    rec_on = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    monkeypatch.setenv('EXPANSION_CHANCE_WITHHOLD', '0')
    rec_off = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    on, off = rec_on['scout'], rec_off['scout']
    assert on['chance_withheld'] is True and off.get('chance_withheld') is None
    assert (on['offer_fact']['kind'], on['offer_fact']['actionable']) == (off['offer_fact']['kind'], off['offer_fact']['actionable'])
    assert workspace_alerts.actionable(rec_on) is workspace_alerts.actionable(rec_off)
    if shape.startswith('os_other'):
        assert on['offer_fact']['kind'] == 'model_side_not_offered' and workspace_alerts.actionable(rec_on) is False
        assert on['units'] is None and on['stake_reason'] is None
        assert on['offer_fact']['label'] == 'Model: Under · only Over offered' and 'model_p' not in on['offer_fact']
        assert on['validation']['detail'].startswith('Model: Under · only Over offered. ')
        assert _PCT.search(off['offer_fact']['label'])            # the flag-off label carried the renormalised chance
    else:
        assert on['offer_fact']['kind'] == 'one_sided' and workspace_alerts.actionable(rec_on) is True
    assert not _PCT.search(json.dumps(on, ensure_ascii=False)), _PCT.findall(json.dumps(on, ensure_ascii=False))
    assert not _chance_leaks(on)


def test_withheld_one_sided_stake_rule_text_names_no_chance(monkeypatch):
    """SCOUT_ONESIDED_STAKE_RULE=1 (default ON since 2026-12-20): payout_cover's text names the chance ("No stake: 52.0% is under the ...").
    On a withheld line the text says Grader shows no chance instead; the break-even is the book's, not Grader's."""
    monkeypatch.setenv('SCOUT_ONESIDED_STAKE_RULE', '1')
    offer, research, f = setup('tennis', sample=2, grade='Lean', thin_model={'version': 'thin-t2', 'games': 2, 'tier': 'failed'},
                               stake_tier='failed', p_over=.52, p_under=.48, p_push=0, p_side=.52, side='over')
    offer = dict(offer, platform='underdog', sides={'over': {}})
    monkeypatch.setenv('EXPANSION_CHANCE_WITHHOLD', '0')
    unknown = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))['scout']
    assert "did not confirm the multiplier" in unknown['stake_reason']
    assert not unknown["units"] and "52.0%" not in unknown["stake_reason"]
    offer = dict(offer, sides={'over': {'multiplier': 1.0}})
    off = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))['scout']
    assert '52.0%' in off['stake_reason'] and off['offer_fact']['stake'] == off['stake_reason']
    monkeypatch.delenv('EXPANSION_CHANCE_WITHHOLD')
    on = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))['scout']
    assert on['stake_reason'] == on['offer_fact']['stake'] == wx.WITHHELD_STAKE and on['units'] is None
    assert not _PCT.search(json.dumps(on, ensure_ascii=False))


def test_withheld_lean_reads_lean_and_its_hold_never_research_estimate_or_no_grade():
    """Review finding: scout.hold on a graded Lean made the Genie say 'Research estimate Over' and upgrade.js 'No grade: ...'.
    A withheld record that keeps a grade reads 'Lean <Side> · <hold short>' in both (the same words)."""
    import workspace_genie
    offer, research, f = setup('tennis', **BUREL)
    rec = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))
    side = rec['scout']['side']
    v = workspace_genie._verdict(rec, side)
    assert v == f"Lean {side.title()} · Model used 0 past matches"
    assert not any(w in v for w in ('Research estimate', 'validation gate', 'No grade'))
    assert workspace_genie._read(rec, side) == f"Grader's read is {v}."
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / 'web' / 'upgrade.js').read_text(encoding='utf-8')
    body = js[js.index('function verdictText(rec, side)'):]
    body = body[:body.index('\n  }\n') + 4]
    i_w, i_h = body.index('s.chance_withheld && s.grade'), body.index('if (s.hold)')
    assert i_w < i_h and '${s.grade} ${cap(sd)}' in body[i_w:i_h] and '` · ${s.hold.short}`' in body[i_w:i_h]
    plain = wx._record(*setup('tennis', grade='A', sample=20))
    assert workspace_genie._verdict(plain, plain['scout']['side']) == f"A {plain['scout']['side'].title()}"


# ---------------------------------------------------------------- combined-1204 review (2026-12-04)

@pytest.mark.parametrize('tier', ('close', 'untested'))
def test_close_and_untested_thin_letters_show_their_registered_0u_at_defaults(monkeypatch, tier):
    """With elig-1f's unpassed arm OFF (default), a 1-4-game thin row whose tier is 'close' / 'untested' is not held; it used to
    keep ua-1's table stake (A 2U) while a PASSED tier showed 0U - a less-validated row staked above a validated one. Both
    tiers carry a registered 0U stake rule (expansion_forecasts.THIN_REASONS, stored on the forecast): elig-1p shows it, the
    letter and chance stay. A missing tier is untouched; EXPANSION_ELIG_PASSED_STAKE=0 restores ua-1."""
    for k in DEFAULT_OFF_FLAGS:
        monkeypatch.delenv(k, raising=False)
    offer, research, f = setup(**dict(RODRIGUEZ, thin_model={'version': 'thin-2', 'games': 3, 'tier': tier}, stake_tier=tier))
    rec = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))['scout']
    assert (rec['grade'], rec['units'], rec['stake_reason']) == ('A', 0.0, 'Stake 0U · under 5 player games in the model')
    assert rec['p_side'] == f['p_side'] and not rec.get('chance_withheld') and not rec.get('hold')
    assert rec['elig'] == {'version': 'elig-1p', 'model_letter': 'A'}
    missing = dict(RODRIGUEZ, thin_model={'version': 'thin-2', 'games': 3})
    missing.pop('stake_tier')
    o2, r2, f2 = setup(**missing)
    assert shown(o2, r2, f2)[:2] == ('A', 2.0)                            # missing tier: ua-1 as on main
    monkeypatch.setenv('EXPANSION_ELIG_PASSED_STAKE', '0')
    assert shown(offer, research, f)[:2] == ('A', 2.0)
    monkeypatch.setenv('EXPANSION_ELIG_PASSED_STAKE', '1')
    monkeypatch.setenv('EXPANSION_ELIG_UNPASSED_THIN', '1')               # the arm on: held (Lean 0U, no chance)
    rec = wx._record(offer, copy.deepcopy(research), copy.deepcopy(f))['scout']
    assert rec['grade'] == 'Lean' and rec['units'] == 0.0 and rec.get('chance_withheld')


def test_doubles_passed_tier_is_not_held_on_the_member_page_by_default(monkeypatch):
    """= the worker's doubles_passed: 0 player games by design is not a data defect; EXPANSION_ELIG_DOUBLES_ZERO=1 holds it."""
    d = {'grade': 'B', 'sample': 0, 'doubles_model': {'version': 'doubles-1', 'tier': 'passed'},
         'thin_model': {'version': 'doubles-1', 'games': 0, 'tier': 'passed'}, 'stake_tier': 'passed'}
    assert wx.elig_hold(d) is None
    assert wx.elig_hold(dict(d, stake_tier='untested', doubles_model={'tier': 'untested'})) == 'zero'
    monkeypatch.setenv('EXPANSION_ELIG_DOUBLES_ZERO', '1')
    assert wx.elig_hold(d) == 'zero'
    monkeypatch.setenv('EXPANSION_ELIG_DOUBLES_ZERO', '')
    assert wx.elig_hold(d) is None


def test_web_default_off_switches_are_opt_in(monkeypatch):
    """A blank value leaves xrg-1 / the unpassed arm / the doubles hold OFF on the web too, and units_all.key() unchanged."""
    names = {'EXPANSION_RATIO_GUARD': units_all.ratio_guard_on, 'EXPANSION_ELIG_UNPASSED_THIN': units_all.elig_unpassed_thin_on,
             'EXPANSION_ELIG_DOUBLES_ZERO': units_all.elig_doubles_zero_on}
    for n in names:
        monkeypatch.delenv(n, raising=False)
    base = units_all.key()
    for n, fn in names.items():
        for v in ('', '  ', '0', 'off'):
            monkeypatch.setenv(n, v)
            assert fn() is False and units_all.key() == base, (n, v)
        monkeypatch.setenv(n, 'yes')
        assert fn() is True and units_all.key() != base, n
        monkeypatch.delenv(n)


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
