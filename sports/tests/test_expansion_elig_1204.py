"""expansion-elig-1204 (lane B): elig-1 / hc-1 containment holds on soccer / tennis forecasts.

Fixtures reproduce the live rows of 2026-12-03 00:35Z (cs2_scout_ops/logs/expansion_elig_1204/): Clara Burel fantasy U21.5
85.1% A+, Hodzic / Rencheli break points O2.5 71.9% A, Dodin / Cherubini break points U4.5 64.1% A-, all with 0 matched games.
Frozen definitions: cs2_scout_ops/logs/expansion_elig_1204/PREREG.md.
"""
import ast
import copy
import importlib.util
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from gradecore import policy

from sports import expansion_doubles as doubles, expansion_elig as elig, expansion_forecasts as model
from sports import expansion_research as research, expansion_soccer_detail as detail, expansion_stats as stats
from sports.tests.test_expansion_doubles_1120 import _fixtures as doubles_fixtures, _offer as doubles_offer
from sports.tests.test_expansion_forecasts import fixture, NOW
from sports.tests.test_expansion_soccer_detail import fixture as detail_fixture
from sports.tests.test_expansion_stats_1120 import GOLDEN, facts_with

ROOT = Path(__file__).resolve().parents[2]
MAIN = 'a3c58dafe89ec1cccaa66465395fbaf926131232'   # origin/main this lane branched from
KING = 'soccer:player:espn:409541'
HOLD_FLAGS = ('EXPANSION_ELIG_1', 'EXPANSION_COVERAGE_HOLD', 'EXPANSION_ELIG_FAILED_THIN', 'EXPANSION_RATIO_GUARD',
              'EXPANSION_ELIG_UNPASSED_THIN', 'EXPANSION_ELIG_DOUBLES_ZERO')
# combined-1204 policy pass (cs2_scout_ops/logs/combined_1204/POLICY_EVIDENCE.md): the rules with no tested basis ship default OFF
# combined-1204 review: elig-1's hold on a doubles PASSED tier (0 player games by design) is default OFF too
DEFAULT_OFF_FLAGS = ('EXPANSION_RATIO_GUARD', 'EXPANSION_ELIG_UNPASSED_THIN', 'EXPANSION_ELIG_DOUBLES_ZERO')
DEFAULT_OFF_CASES = ('hodzic_shape', 'soccer_shots_ratio_under', 'soccer_passes_3_close', 'doubles_sets_played')
FLAGS = (*HOLD_FLAGS, 'SOCCER_FM_LINK_1203', 'TENNIS_THIN_LEAN_CAP', 'SOCCER_SA_INPUTS',
         'SOCCER_XCOMP_HISTORY', 'SOCCER_PRIOR_SHRINK', 'TENNIS_HISTORY_DEPTH', 'TENNIS_UD_CHANCE_LETTER', 'SOCCER_GA_PRIOR',
         'TENNIS_POP_SHRINK', 'SOCCER_FM_ZERO_FILL', 'TENNIS_SAMPLE', 'TENNIS_SAMPLE_FROM')


def _wx():
    """The esports web's workspace_expansion, loaded by path in the test only (sports never imports an esports module:
    test_sports_isolation; same pattern as test_line_moves' closing_lines parity check). Mirror checks only."""
    spec = importlib.util.spec_from_file_location('_wx_parity_elig_1204', ROOT / 'workspace_expansion.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)


def off(monkeypatch):
    for k in HOLD_FLAGS:
        monkeypatch.setenv(k, '0')


def on(monkeypatch):
    """Every hold rule ON, including the default-OFF proposals (xrg-1, elig-1f's unpassed arm), so each rule's own behaviour stays
    tested; the shipped defaults are pinned separately (test_defaults_hold_only_rules_with_a_tested_basis)."""
    for k in HOLD_FLAGS:
        monkeypatch.setenv(k, '1')


def _stamp(i):
    return (datetime(2026, 11, 16, tzinfo=timezone.utc) - timedelta(days=i)).isoformat()


def tennis(stat, line, values=(), comp='wta', src='thescore', scope='full_game', stats_facts=None):
    offer, facts = fixture('tennis')
    offer.update(stat=stat, scope=scope, line=line)
    facts['identity']['competition'] = comp
    facts.update(scope=scope, context={'best_of': 3})
    facts['games'] = [{'event_id': f't:old:{i}', 'date': _stamp(i), 'known_at': _stamp(i), 'value': v, 'source': src,
                       'best_of': 3} for i, v in enumerate(values)]
    if stat == 'fantasy_tennis':
        for g in facts['games']:
            g['sources'] = stats.pack_sources([[src, 'points_won']])
    if stats_facts is not None:
        facts['stats'] = stats_facts
    return offer, facts


def soccer(stat, line, values=(), source='espn', comp='eng.1', stats_facts=None, player='soccer:player:1', role='Forward'):
    offer, facts = fixture()
    offer.update(stat=stat, line=line, role=role)
    facts['identity'].update(competition=comp, player_id=player)
    facts['games'] = [{'event_id': f'soccer:old:{i}', 'date': _stamp(i), 'known_at': _stamp(i), 'value': v,
                       'source': source} for i, v in enumerate(values)]
    if stats_facts is not None:
        facts['stats'] = stats_facts
    return offer, facts


BASE_WTA = [{'stat': 'games_played', 'average': 21.0, 'games': 10, 'scope': 'full_game'}]   # 14 ESPN matches (capped 10)
BASE_ENG = [{'stat': 'shots', 'average': 1.2, 'games': 10, 'scope': 'regulation'}]


# ---------------------------------------------------------------- elig-1: no player game -> Lean, 0U

LIVE_ZERO = [   # (stat, line, live letter at 00:35Z, side, chance) - the exact shown rows
    ('fantasy_tennis', 21.5, 'A+', 'under', 0.851),       # Clara Burel (PrizePicks)
    ('breakpoints_won', 2.5, 'A', 'over', 0.719),         # Mina Hodzic, Abigail Rencheli (PP + UD)
    ('breakpoints_won', 4.5, 'A-', 'under', 0.641),       # Oceane Dodin, Diletta Cherubini
]


@pytest.mark.parametrize('stat,line,letter,side,chance', LIVE_ZERO)
def test_live_zero_history_tennis_letters_become_lean_0u_side_and_chance_unchanged(monkeypatch, stat, line, letter, side,
                                                                                   chance):
    offer, facts = tennis(stat, line)
    off(monkeypatch)
    before, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert (before['grade'], before['side'], round(before['p_side'], 3)) == (letter, side, chance)   # the live row
    assert before['thin_model']['games'] == 0 and before['sample'] == 0 and 'lean_cap' not in before
    monkeypatch.delenv('EXPANSION_ELIG_1')
    after, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert after['grade'] == policy.LEAN and after['units'] == 0.0
    assert after['lean_cap'] == {'version': 'elig-1', 'model_letter': letter}
    assert after['grade_reason'] == [*before['grade_reason'], elig.ZERO_REASON]
    changed = {k for k in after.keys() | before.keys() if after.get(k) != before.get(k)}
    assert changed == {'grade', 'lean_cap', 'grade_reason', 'id'}         # never the side, chance or projection


def test_tennis_thin_t1_zero_games_held_and_doubles_passed_tier_keeps_its_letter(monkeypatch):
    """combined-1204 review: a doubles row has 0 player games by design (no pair input) and its PASSED tier passed its
    walk-forward, so elig-1 does not hold it by default; EXPANSION_ELIG_DOUBLES_ZERO=1 holds it again (round-2 behaviour)."""
    offer, facts = tennis('games_won', 3.5, comp='atp_challenger', scope='set1')
    f, _ = model.make_forecast(offer, facts, NOW)
    assert f['thin_model']['version'] == 'thin-t1' and f['grade'] == policy.LEAN
    assert f['lean_cap'] == {'version': 'elig-1', 'model_letter': 'A+'}
    fx = doubles_fixtures()
    o = doubles_offer(stat='sets_played', line=2.5)
    o['platform'] = 'underdog'
    d, _ = model.make_forecast(o, doubles.facts(o, fx, NOW), NOW)
    assert d['stake_tier'] == 'passed' and d['grade'] == 'B' and 'lean_cap' not in d
    assert elig.carry_ok(d, None, set(), 5)                                   # a carried passed doubles letter stays
    for v in ('', ' ', '0'):                                                  # opt-in only: blank / 0 stay OFF
        monkeypatch.setenv('EXPANSION_ELIG_DOUBLES_ZERO', v)
        assert model.make_forecast(o, doubles.facts(o, fx, NOW), NOW)[0]['grade'] == 'B'
    monkeypatch.setenv('EXPANSION_ELIG_DOUBLES_ZERO', '1')
    h, _ = model.make_forecast(o, doubles.facts(o, fx, NOW), NOW)
    assert h['grade'] == policy.LEAN and h['units'] == 0.0
    assert h['lean_cap'] == {'version': 'elig-1', 'model_letter': 'B'}
    assert not elig.carry_ok(d, None, set(), 5)


def test_default_off_switches_are_opt_in(monkeypatch):
    """xrg-1 / elig-1f's unpassed arm / the doubles zero hold (worker side): an empty or blank value leaves the rule OFF (it
    used to turn it ON: 'value not in (0, false, off, no)'). The web mirror: tests/test_expansion_elig_1204_web.py."""
    names = {'EXPANSION_RATIO_GUARD': elig.ratio_on, 'EXPANSION_ELIG_UNPASSED_THIN': elig.unpassed_on,
             'EXPANSION_ELIG_DOUBLES_ZERO': elig.doubles_zero_on}
    for n, fn in names.items():
        monkeypatch.delenv(n, raising=False)
        assert fn() is False
        for v in ('', '  ', '0', 'off', 'no', 'false'):
            monkeypatch.setenv(n, v)
            assert fn() is False, (n, v)
        for v in ('1', 'true', 'ON', ' yes '):
            monkeypatch.setenv(n, v)
            assert fn() is True, (n, v)
        monkeypatch.delenv(n)


def test_failed_doubles_and_soccer_zero_rows_keep_their_bytes_and_ids(monkeypatch):
    """thin-3 / doubles-1 already took these to Lean: elig-1 never touches them (no new marker, same ids)."""
    cases = [soccer('shots', 0.5), soccer('passes_attempted', 20.5, source='fotmob'),
             facts_with([], [['espn', 'goals'], ['fotmob', 'minutes']])]
    cases[2][0].update(stat='fantasy_outfield', line=3.5)
    fx = doubles_fixtures()
    for line in (18.5, 24.5):
        o = doubles_offer(line=line)
        cases.append((o, doubles.facts(o, fx, NOW)))
    for offer, facts in cases:
        on, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
        off(monkeypatch)
        was, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
        monkeypatch.delenv('EXPANSION_ELIG_1')
        monkeypatch.delenv('EXPANSION_COVERAGE_HOLD')
        assert on == was and on['id'] == was['id']
        assert (on.get('lean_cap') or {}).get('version') != 'elig-1'
    assert any((model.make_forecast(o, copy.deepcopy(f), NOW)[0].get('lean_cap') or {}).get('version') ==
               model.LEAN_CAP_VERSION for o, f in cases)          # the fixture really holds a thin-3 / doubles-1 cap


def test_count_model_rows_are_untouched_golden():
    offer, facts = fixture()
    f, _ = model.make_forecast(offer, facts, NOW)
    assert model.encode({k: v for k, v in f.items() if k != 'inputs'}) == model.encode(GOLDEN)


# ---------------------------------------------------------------- hc-1 B2: coverage gap on a thin row

def test_partial_source_coverage_thin_row_cannot_carry_a_letter_or_stake(monkeypatch):
    """Mandate: a partial / incomplete history snapshot (theScore read 2 of the player's 10+ stored matches) never yields a
    letter or a stake. Shuai Zhang fantasy 22.0 U A+ 3U on 2 matches (23:54Z) is this shape."""
    offer, facts = tennis('breakpoints_won', 2.5, values=[5, 6], stats_facts=BASE_WTA)
    off(monkeypatch)
    before, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert before['thin_model']['games'] == 2 and before['grade'] not in (None, policy.LEAN)
    monkeypatch.delenv('EXPANSION_COVERAGE_HOLD')
    f, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert f['grade'] == policy.LEAN and f['units'] == 0.0
    assert f['lean_cap'] == {'version': 'hc-1', 'model_letter': before['grade'], 'games': 2, 'base_games': 10}
    assert (f['side'], f['p_side'], f['projection']) == (before['side'], before['p_side'], before['projection'])


@pytest.mark.parametrize('kept', [0, 1, 2, 3, 4])
def test_every_partial_snapshot_below_min_games_is_lean_whatever_the_flags_of_elig1(monkeypatch, kept):
    for elig1 in ('1', '0'):
        monkeypatch.setenv('EXPANSION_ELIG_1', elig1)
        for line in (1.5, 2.5, 3.5, 4.5, 5.5):
            offer, facts = tennis('breakpoints_won', line, values=[6] * kept, stats_facts=BASE_WTA)
            f, _ = model.make_forecast(offer, facts, NOW)
            assert f['grade'] in (policy.LEAN, None) and f['units'] == 0.0


def test_coverage_hold_keeps_a_genuinely_new_players_letter_and_fails_closed_on_incomplete_facts(monkeypatch):
    # hc-1 alone (round 2's elig-1f off): a genuinely new player whose complete facts show 3 stored matches is not a coverage
    # gap and keeps the model letter; with elig-1f on (default) the failed-tier thin letter is elig-1f's, never hc-1's
    offer, facts = tennis('breakpoints_won', 2.5, values=[5, 6], stats_facts=[{'stat': 'games_played', 'games': 3}])
    facts['stats_complete'] = True
    assert model.make_forecast(offer, copy.deepcopy(facts), NOW)[0]['lean_cap']['version'] == 'elig-1f'
    monkeypatch.setenv('EXPANSION_ELIG_FAILED_THIN', '0')
    f, _ = model.make_forecast(offer, facts, NOW)
    assert f['grade'] not in (None, policy.LEAN) and 'lean_cap' not in f
    # B3 (PREREG_ADDENDUM_2 section 2): a deadline-cut read (stats_complete False, facts None / [] / partial) or an errored
    # entry never yields a letter on a thin row
    for stats_facts in (None, [], [{'stat': 'aces', 'games': 2}]):
        for marker in ({'stats_complete': False}, {'error': 'history_unavailable'}):
            offer, facts = tennis('breakpoints_won', 2.5, values=[5, 6], stats_facts=stats_facts)
            facts.update(marker)
            f, _ = model.make_forecast(offer, facts, NOW)
            assert f['grade'] == policy.LEAN and f['units'] == 0.0
            assert f['lean_cap'] == {'version': 'hc-1', 'model_letter': f['lean_cap']['model_letter'], 'games': 2,
                                     'base_games': None, 'facts': 'incomplete'}
            assert f['grade_reason'][-1] == elig.INCOMPLETE_REASON
    # legacy entries (written before this release: no stats_complete key) are judged by B2 alone (elig-1f still off here)
    for stats_facts in (None, []):
        offer, facts = tennis('breakpoints_won', 2.5, values=[5, 6], stats_facts=stats_facts)
        f, _ = model.make_forecast(offer, facts, NOW)
        assert f['grade'] not in (None, policy.LEAN) and 'lean_cap' not in f
    # a count row (5+ games) is never touched by B3
    offer, facts = fixture()
    facts['stats_complete'] = False
    assert model.make_forecast(offer, facts, NOW)[0]['grade'] == GOLDEN['grade']
    offer, facts = soccer('shots', 0.5, values=[2, 1, 3], comp='ksa.1',
                          stats_facts=[{'stat': 'shots', 'games': 10}, {'stat': 'minutes', 'games': 10}])
    assert elig.base_appearances(facts, model.forecast_inputs()) == 0


def test_a_format_thin_row_with_5_plus_stored_input_rows_is_not_a_coverage_gap(monkeypatch):
    """B2 narrowed (PREREG_ADDENDUM_2 section 1, review finding): 14 stored break-point matches, 2 of them on clay, at a clay
    fixture - thin only because of the surface filter, so hc-1 never holds it (main's letter)."""
    offer, facts = tennis('breakpoints_won', 2.5, values=[5, 6] + [4] * 12, stats_facts=BASE_WTA)
    facts['context'] = {'best_of': 3, 'surface': 'clay'}
    for i, g in enumerate(facts['games']):
        g['surface'] = 'clay' if i < 2 else 'hard'
    assert elig.stored_input_rows(facts, 'breakpoints_won', model.forecast_inputs()) == 14
    off(monkeypatch)
    before, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert before['thin_model']['games'] == 2 and before['grade'] not in (None, policy.LEAN)
    monkeypatch.delenv('EXPANSION_ELIG_1')
    monkeypatch.delenv('EXPANSION_COVERAGE_HOLD')
    f, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert f == before
    # the same player with only his 2 clay rows stored IS a coverage gap (base 10)
    offer, facts = tennis('breakpoints_won', 2.5, values=[5, 6], stats_facts=BASE_WTA)
    facts['context'] = {'best_of': 3, 'surface': 'clay'}
    for g in facts['games']:
        g['surface'] = 'clay'
    assert model.make_forecast(offer, facts, NOW)[0]['lean_cap']['version'] == 'hc-1'


def test_soccer_fotmob_ramp_one_to_four_games_is_held(monkeypatch):
    """King-type ramp on any player: FotMob read 3 of his matches while ESPN holds 10+ -> Lean, 0U."""
    offer, facts = soccer('passes_attempted', 30.5, values=[60, 62, 58], source='fotmob', stats_facts=BASE_ENG)
    off(monkeypatch)
    before, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert before['thin_model']['version'] == 'thin-2' and before['grade'] not in (None, policy.LEAN)
    monkeypatch.delenv('EXPANSION_COVERAGE_HOLD')
    f, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert f['grade'] == policy.LEAN and f['lean_cap']['version'] == 'hc-1' and f['units'] == 0.0


# ---------------------------------------------------------------- hc-1 B1: a gated link switches on in one step

class FakeHistory:
    """research's history module surface gated_link_games reads: ESPN shots / fouls rows and FotMob minutes rows."""

    def __init__(self, espn_n, fotmob_n):
        self.espn = [{'event_id': f'e{i}', 'date': _stamp(i), 'source': 'espn'} for i in range(espn_n)]
        self.fotmob = [{'event_id': f'e{i}', 'date': _stamp(i), 'source': 'fotmob'} for i in range(fotmob_n)]

    def _file_signature(self, path):
        return 'sig'

    def _history(self, path, sig, player, stat, scope, before, limit=20):
        rows = self.fotmob if stat == 'minutes' else self.espn
        return rows[:limit]


def king_games(n):
    return [{'event_id': f'e{i}', 'date': _stamp(i), 'known_at': _stamp(i), 'value': 45, 'source': 'fotmob'}
            for i in range(n)]


SINCE = '2026-11-17T00:00:00Z'          # the first detail run with the link on (after every FakeHistory appearance)


def cursor(read):
    """(since, detail read times): the detail collector re-read the newest `read` appearances under the link."""
    return SINCE, {f'e{i}': '2026-11-17T06:00:00Z' for i in range(read)}


@pytest.mark.parametrize('read', [1, 3, 5, 8, 19])
def test_king_stepwise_ingestion_never_shows_a_letter_or_stake_until_complete(monkeypatch, read):
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '1')
    games, mark = research.gated_link_games(FakeHistory(42, read), 'p', KING, NOW, king_games(read), cursor(read))
    assert mark == {'version': 'hc-1', 'complete': False, 'espn': 20, 'fotmob': read, 'lag': 0} and games == []
    offer, facts = soccer('passes_attempted', 30.5, source='fotmob', player=KING, stats_facts=BASE_ENG)
    facts['games'] = games
    f, _ = model.make_forecast(offer, facts, NOW)
    assert f['grade'] == policy.LEAN and f['units'] == 0.0 and f['sample'] == 0      # his 0-game Lean, as link off


def test_king_complete_reread_feeds_every_row(monkeypatch):
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '1')
    games, mark = research.gated_link_games(FakeHistory(42, 42), 'p', KING, NOW, king_games(20), cursor(42))
    assert mark['complete'] and len(games) == 20
    offer, facts = soccer('passes_attempted', 30.5, source='fotmob', player=KING)
    facts['games'] = games
    assert model.make_forecast(offer, facts, NOW)[0]['sample'] == 20


def test_gated_check_failure_is_fail_closed_and_other_players_never_checked(monkeypatch):
    class Broken(FakeHistory):
        def _history(self, *a, **k):
            raise OSError('locked')
    games, mark = research.gated_link_games(Broken(0, 0), 'p', KING, NOW, king_games(8), cursor(8))
    assert games == [] and mark['complete'] is False and mark['error'] == 'check_failed'
    assert not detail.gated_link_complete({}, set(), SINCE, {})['complete']    # no ESPN appearance: nothing can be complete
    espn = {f'e{i}': _stamp(i) for i in range(20)}
    assert not detail.gated_link_complete(espn, set(espn), None, {})['complete']   # no read cursor (link never recorded on)
    games, mark = research.gated_link_games(FakeHistory(42, 42), 'p', KING, NOW, king_games(8), (None, {}))
    assert games == [] and not mark['complete']
    monkeypatch.delenv('SOCCER_FM_LINK_1203', raising=False)
    assert not research.gated_check_applies('soccer', KING)              # link off: nothing to check (main's path)
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '1')
    assert research.gated_check_applies('soccer', KING)
    assert not research.gated_check_applies('soccer', 'soccer:player:espn:1') and not research.gated_check_applies('tennis', KING)
    monkeypatch.setenv('EXPANSION_COVERAGE_HOLD', '0')                  # hc-1 rollback also turns B1 off
    assert not research.gated_check_applies('soccer', KING)


# ---------------------------------------------------------------- identity: the Khaleej namesake

def _ksa_detail(fotmob_id):
    match, body = detail_fixture()
    match.update(competition='ksa.1', event_id='soccer:espn:ksa.1:1:1')
    match['players'][0].update(id='soccer:player:espn:141188', name='Joshua King')          # Khaleej, ESPN "Attacker"
    body['general'].update(leagueId=536, parentLeagueId=536)
    body['content']['playerStats']['1'].update(id=fotmob_id, name='Joshua King')
    return match, body


def test_khaleej_joshua_king_never_binds_to_fulham_josh_king(monkeypatch):
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '1')
    for fotmob_id in (555001, 1422593):        # his own FotMob id, or even the gated link's id on a Khaleej row
        match, body = _ksa_detail(fotmob_id)
        records = detail.parse_detail(body, 'ksa.1', [match], NOW).records
        assert records and {r.participant_id for r in records} == {'soccer:player:espn:141188'}
    match, body = detail_fixture()             # an eng.1 match whose ESPN roster has no 409541: the link cannot bind
    match.update(competition='eng.1', event_id='soccer:espn:eng.1:9:9')
    match['players'][0].update(id='soccer:player:espn:141188', name='Josh Kingsley')
    body['general'].update(leagueId=47, parentLeagueId=47)
    body['content']['playerStats']['1'].update(id=1422593, name='Joshua King')
    assert not detail.parse_detail(body, 'eng.1', [match], NOW).records


# ---------------------------------------------------------------- errored research entries (pinned as they are)

def test_errored_entries_no_event_refused_event_with_error_forecasts_on_complete_games():
    offer, facts = tennis('breakpoints_won', 2.5)
    facts.update(event={}, error='history_unavailable')
    assert model.make_forecast(offer, facts, NOW) == (None, 'canonical_event_not_scheduled')
    offer, facts = fixture()
    facts['error'] = 'history_unavailable'                  # the failure after event: the games read are complete
    f, _ = model.make_forecast(offer, facts, NOW)
    assert f['sample'] == 10 and f['grade'] == GOLDEN['grade']


# ---------------------------------------------------------------- flags OFF: byte-identical to main's frozen file

def _main_model():
    out = subprocess.run(['git', 'show', MAIN + ':sports/expansion_forecasts.py'], cwd=ROOT, capture_output=True)
    if out.returncode != 0:
        pytest.skip('main commit not in this checkout')
    spec = importlib.util.spec_from_loader('sports._expansion_forecasts_main_a3c58daf', loader=None)
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = 'sports'
    exec(compile(out.stdout.decode('utf-8'), 'expansion_forecasts@a3c58daf', 'exec'), mod.__dict__)
    return mod


def replay_cases():
    fx = doubles_fixtures()
    cases = {'golden': fixture(), 'tennis_count': fixture('tennis')}
    for stat, line, *_ in LIVE_ZERO:
        cases[f'zero_{stat}_{line}'] = tennis(stat, line)
    cases['zero_t1'] = tennis('games_won', 3.5, comp='atp_challenger', scope='set1')
    cases['thin_bp_2'] = tennis('breakpoints_won', 2.5, values=[5, 6], stats_facts=BASE_WTA)
    cases['thin_bp_2_new'] = tennis('breakpoints_won', 2.5, values=[5, 6], stats_facts=[{'stat': 'games_played', 'games': 3}])
    cases['soccer_zero'] = soccer('shots', 0.5)
    cases['soccer_fm_3'] = soccer('passes_attempted', 30.5, values=[60, 62, 58], source='fotmob', stats_facts=BASE_ENG)
    o, f = tennis('breakpoints_won', 2.5, values=[5, 6] + [4] * 12, stats_facts=BASE_WTA)
    f['context'] = {'best_of': 3, 'surface': 'clay'}
    for i, g in enumerate(f['games']):
        g['surface'] = 'clay' if i < 2 else 'hard'
    cases['thin_bp_surface'] = (o, f)
    o, f = tennis('breakpoints_won', 2.5, values=[5, 6], stats_facts=[{'stat': 'aces', 'games': 2}])
    f['stats_complete'] = False
    cases['thin_bp_cut'] = (o, f)
    for stat, line in (('sets_played', 2.5), ('games_played', 18.5)):
        o = doubles_offer(stat=stat, line=line)
        o['platform'] = 'underdog'
        cases[f'doubles_{stat}'] = (o, doubles.facts(o, fx, NOW))
    cases.update(ROUND2_CASES())
    return cases


def ROUND2_CASES():   # noqa: N802 - round 2 (PREREG_ADDENDUM_3): elig-1f tiers, a passed tier, xrg-1 both sides
    return {'soccer_saves_2': soccer('saves', 1.5, values=[4, 5], role='Goalkeeper'),          # thin-1 failed
            'soccer_sot_3_passed': soccer('shots_on_target', 0.5, values=[0, 0, 0], role='Defender'),   # thin-1 passed
            'soccer_passes_3_close': soccer('passes_attempted', 30.5, values=[60, 62, 58], source='fotmob'),   # thin-2 close
            'tennis_aces_2': tennis('aces', 1.5, values=[8, 9], comp='atp'),                   # thin-t2 failed
            'hodzic_shape': tennis('breakpoints_won', 1.5, values=[4, 3, 5, 4, 3, 4]),        # count, 6 matches, Over
            'soccer_shots_ratio_under': soccer('shots', 3.5, values=[1, 0, 2, 1, 1, 0, 2, 1])}   # count, Under


EXPECTED_ON_DIFF = {   # case -> lean_cap version the flags-ON forecast carries (every other case: identical to main)
    'zero_fantasy_tennis_21.5': 'elig-1', 'zero_breakpoints_won_2.5': 'elig-1', 'zero_breakpoints_won_4.5': 'elig-1',
    'zero_t1': 'elig-1', 'thin_bp_2': 'hc-1', 'soccer_fm_3': 'hc-1', 'doubles_sets_played': 'elig-1', 'thin_bp_cut': 'hc-1',
    # round 2: thin_bp_2_new (2 matches, 3 stored - not a coverage gap) is now an elig-1f failed-tier row
    'thin_bp_2_new': 'elig-1f', 'soccer_saves_2': 'elig-1f', 'soccer_passes_3_close': 'elig-1f', 'tennis_aces_2': 'elig-1f',
    'hodzic_shape': 'xrg-1', 'soccer_shots_ratio_under': 'xrg-1',
    # 14 stored matches, 2 on clay: never hc-1 (addendum 2 s.1), but its forecast is the failed thin-t2 prior on 2 matches
    'thin_bp_surface': 'elig-1f'}


def test_flags_off_replay_is_byte_identical_to_main_and_on_diff_is_pinned(monkeypatch):
    main = _main_model()
    cases = replay_cases()
    off(monkeypatch)
    for name, (offer, facts) in cases.items():
        assert model.make_forecast(offer, copy.deepcopy(facts), NOW) == main.make_forecast(offer, copy.deepcopy(facts), NOW), name
    on(monkeypatch)
    moved = {}
    for name, (offer, facts) in cases.items():
        new, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
        old, _ = main.make_forecast(offer, copy.deepcopy(facts), NOW)
        if new != old:
            moved[name] = new['lean_cap']['version']
            assert new['grade'] == policy.LEAN and new['lean_cap']['model_letter'] == old['grade']
            # xrg-1 on a count row also sets the stored units None -> 0.0 (the thin rows already hold 0.0)
            allowed = {'grade', 'lean_cap', 'grade_reason', 'id'} | ({'units'} if moved[name] == 'xrg-1' else set())
            assert {k for k in new.keys() | old.keys() if new.get(k) != old.get(k)} <= allowed, name
    assert moved == EXPECTED_ON_DIFF


# ---------------------------------------------------------------- web mirror

def test_web_stake_layer_mirrors_the_hold_versions():
    src = (ROOT / 'workspace_expansion.py').read_text(encoding='utf-8')
    found = {}
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id == 'ELIG_HOLD_VERSIONS':
                found = ast.literal_eval(node.value)
    assert found == elig.HOLD_VERSIONS


# ---------------------------------------------------------------- B1 end to end through research.publish

@pytest.mark.parametrize('read', [3, 6])
def test_research_keeps_a_gated_players_fotmob_rows_only_after_a_complete_reread(tmp_path, monkeypatch, read):
    import json
    from contextlib import closing
    from sports import store
    from sports.contracts import StatObservation
    from sports.expansion import isolated_database
    from sports.expansion_history import _history
    from sports.tests.test_soccer_history_1203 import PID, RNOW, _soccer_research_root
    root, offer = _soccer_research_root(tmp_path, monkeypatch, 'ita.1')
    with closing(store.connect(isolated_database(tmp_path, 'ita.1'))) as c:
        rows = []
        for i in range(read):                                  # FotMob re-read reached `read` of his 6 ESPN appearances
            day = 20 + i
            known = f'2026-11-{day:02}T23:00:00Z'
            eid = f'soccer:espn:ita.1:{700 + i}:{700 + i}'
            for stat, v in (('minutes', 90), ('passes_attempted', 60)):
                rows.append(StatObservation(eid, 'soccer', PID, 'player', 'regulation', 'no', stat, 'count', v, 'played',
                                            'fotmob', f'fm{i}', True, known, known))
        assert not store.put_many(c, rows).get('quarantined', 0)
    offer = dict(offer, stat='passes_attempted', line=40.5)
    monkeypatch.setattr(boards_module(), 'board', lambda req: (200, {'offers': [offer]}))
    monkeypatch.setattr(research, '_gated_players', lambda: frozenset({PID}))
    monkeypatch.setenv('SOCCER_FM_LINK_1203', '1')
    # the detail collector's read cursor: the link went on after all 6 appearances; `read` of them were re-read under it
    (root / 'gated-link-since.json').write_text(json.dumps({'version': 'hc-1', 'on': True, 'since': '2026-11-30T00:00:00Z'}))
    (root / 'detail-history-state.json').write_text(json.dumps(
        {f'soccer:espn:ita.1:{700 + i}:{700 + i}': '2026-11-30T06:00:00Z' for i in range(read)}))
    _history.cache_clear()
    research.publish('soccer')
    entry = research.saved('soccer')['players'][research.key(offer)]
    assert entry['gated_link'] == {'version': 'hc-1', 'complete': read == 6, 'espn': 6, 'fotmob': read, 'lag': 0}
    assert len(entry['games']) == (6 if read == 6 else 0)
    fm_stats = {s['stat'] for s in entry['stats']} & {'minutes', 'passes_attempted'}
    assert fm_stats == (set() if read < 6 else {'minutes', 'passes_attempted'})   # the card never shows the part-way re-read
    assert '|hc1' in json.loads((root / 'research-carry.json').read_text())[research.key(offer)]
    f, _ = model.make_forecast(offer, entry, RNOW)
    if read < 6:
        assert f['sample'] == 0 and f['grade'] in (policy.LEAN, None)
    else:
        assert f['sample'] == 6


def boards_module():
    from sports import expansion_board
    return expansion_board


def _rounded(x):
    """Floats to 10 significant digits: the pinned fingerprints must not depend on the platform's libm (math.lgamma differs
    in the last bit between Windows and Linux, which changed exact sha256 ids in CI on 2026-12-04)."""
    if isinstance(x, float):
        return float(f'{x:.10g}')
    if isinstance(x, dict):
        return {k: _rounded(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_rounded(v) for v in x]
    return x


def _fp(fc):
    """Forecast fingerprint: model.digest of the forecast without id / made_at, floats rounded (see _rounded). Exact
    byte-identity with main's frozen file is checked by test_defaults_hold_only_rules_with_a_tested_basis where git has it."""
    return model.digest(_rounded({k: v for k, v in fc.items() if k not in ('id', 'made_at')}))


# flags-OFF forecast fingerprints (_fp) of replay_cases() (exact ids were computed against main a3c58daf's frozen file; pinned
# as rounded fingerprints so a checkout without that commit - shallow Linux CI - still checks the OFF path, libm-independent)
OFF_IDS = {
    'golden': 'e0c8f802a522c0328d0ef9b1f505f53cd6dbe68baddc7a98799341281426f64b',
    'tennis_count': 'e927697a6002b4799ec625d9bfcb9099b7e12428cfd9ca9a3ff8ec67786d4605',
    'zero_fantasy_tennis_21.5': '6454bce7826bc19b9f0a54d0e9be9f048f85d139fd5c84536c9485cbf398a306',
    'zero_breakpoints_won_2.5': '5956701d818d6d31a203a1f9f8903fa9b77ee9d3a26a7b89a09146fb59ef8e3b',
    'zero_breakpoints_won_4.5': '954cb2ecf3a9c7e8e45d84e2caf69fc70950c88e305cc34a948eead3fbd595ad',
    'zero_t1': '52eb87934548973de82fec65e1785dd995bba34efd895da34fd66c7103756b15',
    'thin_bp_2': 'a22b7c2737bf0cb649b844ef4675f010790ff467369073270c9058573eb940f8',
    'thin_bp_2_new': 'a22b7c2737bf0cb649b844ef4675f010790ff467369073270c9058573eb940f8',
    'soccer_zero': '3e631bd9eafa686c82a41d311cdf127a81b249ff0964454c7d387643d080e762',
    'soccer_fm_3': '76fcbc740a94fe0c84ccf77000385c3b0548b515c821c56b8877350447c32a1d',
    'doubles_sets_played': '1882989cae32e52151245958995423b32f2a545642b7ef98f24b96fe1f546db9',
    'doubles_games_played': 'af99f7617c40d0fb8a0b9ad981feaa3528cac79446f4980c9e5919fb51f8f01f',
    'thin_bp_surface': 'c683fa231f1ab9212f8223c59c09a13d5a4cc8ad6a62535c42d53a9744e56bd5',
    'thin_bp_cut': 'a22b7c2737bf0cb649b844ef4675f010790ff467369073270c9058573eb940f8',     # = thin_bp_2 (facts keys never enter ids)
    # round 2 cases (flags off = main a3c58daf, checked with git show when this pin was written)
    'soccer_saves_2': '1a4f0226f5218aaf19627aade46f5623d25a849fe12879c18bca01a32363bf4a',
    'soccer_sot_3_passed': '27c5e2406e26b336b0ac44812c7e45a2b0aa03be0b65c583ea9bb5f75caff45f',
    'soccer_passes_3_close': '76fcbc740a94fe0c84ccf77000385c3b0548b515c821c56b8877350447c32a1d',   # = soccer_fm_3 (facts keys)
    'tennis_aces_2': '0efc67ff8229269680c91dd881177d4ce3ffcce93edd9c6536fa0a65d5481330',
    'hodzic_shape': 'ff5a732e7902e4a447585e7539e1a9fdc572f73360cc89ad6e4e05b6ee52ed9f',
    'soccer_shots_ratio_under': '0eb5bd33b7d8313415019f9ef0a9f5d76478d53e5a8aa92a36bad16377b15e93',
}


def test_flags_off_ids_pinned_without_git(monkeypatch):
    off(monkeypatch)
    got = {name: _fp(model.make_forecast(o, copy.deepcopy(f), NOW)[0]) for name, (o, f) in replay_cases().items()}
    assert got == OFF_IDS
    on(monkeypatch)
    now_on = {name: _fp(model.make_forecast(o, copy.deepcopy(f), NOW)[0]) for name, (o, f) in replay_cases().items()}
    assert {k for k in now_on if now_on[k] != OFF_IDS[k]} == set(EXPECTED_ON_DIFF)


# combined-1204 policy pass: rules with no tested basis ship default OFF (xrg-1; elig-1f's close / untested / missing arm)
EXPECTED_DEFAULT_DIFF = {k: v for k, v in EXPECTED_ON_DIFF.items() if k not in DEFAULT_OFF_CASES}


def test_defaults_hold_only_rules_with_a_tested_basis(monkeypatch):
    """No env at all (the shipped state): elig-1 / hc-1 / elig-1f (failed tiers) hold; xrg-1 and the unpassed arm do not."""
    assert (elig.zero_on(), elig.coverage_on(), elig.failed_on(), elig.ratio_on(), elig.unpassed_on(),
            elig.doubles_zero_on()) == (True, True, True, False, False, False)
    main = _main_model()
    moved = {}
    for name, (offer, facts) in replay_cases().items():
        new, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
        old, _ = main.make_forecast(offer, copy.deepcopy(facts), NOW)
        if new != old:
            moved[name] = new['lean_cap']['version']
    assert moved == EXPECTED_DEFAULT_DIFF
    got = {name: _fp(model.make_forecast(o, copy.deepcopy(f), NOW)[0]) for name, (o, f) in replay_cases().items()}
    for name in DEFAULT_OFF_CASES:
        assert got[name] == OFF_IDS[name], name                     # byte-identical to main by default


def test_gated_link_does_not_flap_when_a_new_espn_appearance_is_not_read_yet():
    """B1 read cursor (PREREG_ADDENDUM_2 section 4, review finding): after a complete re-read, a new ESPN appearance the
    detail collector has not read yet is lag (excluded), so the link stays complete - no Lean-and-back flap. Once read
    under the link it must have its FotMob row; a read appearance without one is a gap (stable, fail-closed)."""
    espn = {f'e{i}': _stamp(i + 1) for i in range(20)}
    read_at = {e: '2026-11-17T06:00:00Z' for e in espn}
    fotmob = set(espn)
    assert detail.gated_link_complete(espn, fotmob, SINCE, read_at, NOW)['complete']
    espn['new'] = '2026-11-17T15:00:00Z'                                  # played after `since`, not read by FotMob yet
    mark = detail.gated_link_complete(espn, fotmob, SINCE, read_at, NOW)
    assert mark == {'version': 'hc-1', 'complete': True, 'espn': 19, 'fotmob': 19, 'lag': 1}
    read_at['new'] = '2026-11-17T20:00:00Z'                               # read under the link, no FotMob row for him
    assert not detail.gated_link_complete(espn, fotmob, SINCE, read_at, NOW)['complete']
    fotmob.add('new')
    assert detail.gated_link_complete(espn, fotmob, SINCE, read_at, NOW)['complete']


def test_gated_link_reread_oldest_first_or_newest_first_is_never_complete_part_way():
    """The re-read order does not matter: an appearance played before `since` and not re-read since is a gap."""
    espn = {f'e{i}': _stamp(i + 1) for i in range(20)}
    for part in (list(espn)[:3], list(espn)[-3:]):
        read_at = {e: '2026-11-17T06:00:00Z' for e in part}
        mark = detail.gated_link_complete(espn, set(part), SINCE, read_at, NOW)
        assert mark['complete'] is False and mark['espn'] == 20 and mark['fotmob'] == 3
    old = {e: '2026-11-10T06:00:00Z' for e in espn}                      # read before the link went on: not under it
    assert not detail.gated_link_complete(espn, set(espn), SINCE, old, NOW)['complete']


def test_gated_since_marker_restarts_when_the_link_is_switched_off_and_on(tmp_path):
    import json
    detail.write_gated_since(tmp_path, True, '2026-11-17T00:00:00Z')
    detail.write_gated_since(tmp_path, True, '2026-11-18T00:00:00Z')    # still on: `since` is kept
    assert json.loads((tmp_path / detail.GATED_SINCE).read_text())['since'] == '2026-11-17T00:00:00Z'
    detail.write_gated_since(tmp_path, False, '2026-11-19T00:00:00Z')
    assert detail.load_gated_cursor(tmp_path) == (None, {})
    (tmp_path / 'detail-history-state.json').write_text('{"e1": "2026-11-20T01:00:00Z"}')
    detail.write_gated_since(tmp_path, True, '2026-11-20T00:00:00Z')
    assert detail.load_gated_cursor(tmp_path) == ('2026-11-20T00:00:00Z', {'e1': '2026-11-20T01:00:00Z'})


def test_research_stat_facts_feed_the_coverage_hold_end_to_end(tmp_path, monkeypatch):
    """B2 through research.publish on an ordinary (not gated) player: FotMob read 3 of his 6 ESPN matches. The saved entry's
    stat facts carry his ESPN shots count in the shape base_appearances reads, and the forecast is held."""
    from contextlib import closing
    from sports import store
    from sports.contracts import StatObservation
    from sports.expansion import isolated_database
    from sports.expansion_history import _history
    from sports.tests.test_soccer_history_1203 import PID, RNOW, _soccer_research_root
    _soccer_research_root(tmp_path, monkeypatch, 'ita.1')
    with closing(store.connect(isolated_database(tmp_path, 'ita.1'))) as c:
        rows = []
        for i in range(3):
            known = f'2026-11-{20 + i:02}T23:00:00Z'
            eid = f'soccer:espn:ita.1:{700 + i}:{700 + i}'
            for stat, v in (('minutes', 90), ('passes_attempted', 60)):
                rows.append(StatObservation(eid, 'soccer', PID, 'player', 'regulation', 'no', stat, 'count', v, 'played',
                                            'fotmob', f'fm{i}', True, known, known))
        assert not store.put_many(c, rows).get('quarantined', 0)
    from sports import expansion_board
    board = expansion_board.board(None)[1]
    offer = dict(board['offers'][0], stat='passes_attempted', line=20.5)
    monkeypatch.setattr(expansion_board, 'board', lambda req: (200, {'offers': [offer]}))
    _history.cache_clear()
    research.publish('soccer')
    entry = research.saved('soccer')['players'][research.key(offer)]
    assert 'gated_link' not in entry and len(entry['games']) == 3
    assert {'stat': 'shots', 'games': 6} in [{k: s[k] for k in ('stat', 'games')} for s in entry['stats']]
    assert elig.base_appearances(entry, model.forecast_inputs()) == 6
    off(monkeypatch)
    before, _ = model.make_forecast(offer, copy.deepcopy(entry), RNOW)
    monkeypatch.delenv('EXPANSION_COVERAGE_HOLD')
    f, _ = model.make_forecast(offer, copy.deepcopy(entry), RNOW)
    assert before['thin_model']['games'] == 3 and before['grade'] not in (None, policy.LEAN)
    assert f['grade'] == policy.LEAN and f['lean_cap'] == {'version': 'hc-1', 'model_letter': before['grade'], 'games': 3,
                                                           'base_games': 6}


# ---------------------------------------------------------------- hc-1 B3 end to end: a deadline cut inside the stat facts

def test_research_deadline_cut_inside_the_stat_facts_never_yields_a_letter(tmp_path, monkeypatch):
    """Review finding (both reviewers): research cut its stat-facts loop at the run deadline and saved the truncated list
    as if complete, so the same thin row flapped Lean -> A+ with research timing. Now a cut entry is saved with
    stats_complete False (no previous entry) and the forecast holds the thin row at Lean 0U."""
    from contextlib import closing
    from sports import expansion_board, expansion_history, store
    from sports.contracts import StatObservation
    from sports.expansion import isolated_database
    from sports.tests.test_soccer_history_1203 import PID, RNOW, _soccer_research_root
    _soccer_research_root(tmp_path, monkeypatch, 'ita.1')
    with closing(store.connect(isolated_database(tmp_path, 'ita.1'))) as c:
        rows = []
        for i in range(3):
            known = f'2026-11-{20 + i:02}T23:00:00Z'
            eid = f'soccer:espn:ita.1:{700 + i}:{700 + i}'
            for stat, v in (('minutes', 90), ('passes_attempted', 60)):
                rows.append(StatObservation(eid, 'soccer', PID, 'player', 'regulation', 'no', stat, 'count', v, 'played',
                                            'fotmob', f'fm{i}', True, known, known))
        assert not store.put_many(c, rows).get('quarantined', 0)
    board = expansion_board.board(None)[1]
    offer = dict(board['offers'][0], stat='passes_attempted', line=20.5)
    monkeypatch.setattr(expansion_board, 'board', lambda req: (200, {'offers': [offer]}))
    expansion_history._history.cache_clear()
    real, clock = expansion_history._history, {'cut': False, 't': 0.0}

    def history_then_cut(path, sig, player, stat, scope, before, *rest):
        import sys
        if sys._getframe(1).f_code.co_name == '_publish' and not rest:   # research's stat-facts loop: cut after one stat
            clock['cut'] = True
        return real(path, sig, player, stat, scope, before, *rest)

    def monotonic():
        clock['t'] += 0.001
        return clock['t'] + (1e9 if clock['cut'] else 0.0)
    monkeypatch.setattr(expansion_history, '_history', history_then_cut)
    import types
    monkeypatch.setattr(research, 'time', types.SimpleNamespace(monotonic=monotonic))
    research.publish('soccer')
    entry = research.saved('soccer')['players'][research.key(offer)]
    assert entry['stats_complete'] is False and len(entry['stats']) == 1      # 'minutes' read, 'passes_attempted' / 'shots' cut
    assert elig.base_appearances(entry, model.forecast_inputs()) < model.MIN_GAMES   # B2 alone would have given the letter
    off(monkeypatch)
    before, _ = model.make_forecast(offer, copy.deepcopy(entry), RNOW)
    monkeypatch.delenv('EXPANSION_COVERAGE_HOLD')
    monkeypatch.delenv('EXPANSION_ELIG_1')
    f, _ = model.make_forecast(offer, copy.deepcopy(entry), RNOW)
    assert before['thin_model']['games'] == 3 and before['grade'] not in (None, policy.LEAN)
    assert f['grade'] == policy.LEAN and f['units'] == 0.0 and f['lean_cap']['facts'] == 'incomplete'


# ---------------------------------------------------------------- ir-1: collector-declared ingestion ramps

def test_ingest_ramp_declare_settle_and_strip():
    from sports import expansion_ingest as ingest
    ramps = {}
    assert not ingest.declare(ramps, 'aus.1', 'fotmob', 40, 3, NOW)        # the source read some of it before: no ramp
    assert not ingest.declare(ramps, 'aus.1', 'fotmob', 0, 0, NOW)         # nothing to read
    assert ingest.declare(ramps, 'aus.1', 'fotmob', 40, 0, NOW)
    assert not ingest.declare(ramps, 'aus.1', 'fotmob', 40, 0, NOW)        # never re-declared
    assert ingest.incomplete(ramps, 'aus.1') == {'fotmob'} and ingest.incomplete(ramps, 'eng.1') == frozenset()
    ingest.settle(ramps, 'aus.1', 'fotmob', 41, 40, NOW)
    assert ingest.incomplete(ramps, 'aus.1') == {'fotmob'}
    ingest.settle(ramps, 'aus.1', 'fotmob', 41, 41, NOW)
    assert ingest.incomplete(ramps, 'aus.1') == frozenset() and ramps['aus.1|fotmob']['complete'] is True
    ingest.settle(ramps, 'aus.1', 'fotmob', 50, 41, NOW)                    # latched
    assert ramps['aus.1|fotmob']['complete'] is True
    games = [{'source': 'espn'}, {'source': 'fotmob'}, {'sources': stats.pack_sources([['fotmob', 'minutes']])},
             {'sources': stats.pack_sources([['espn', 'goals']])}]
    assert ingest.strip(games, {'fotmob'}) == [games[0], games[3]]
    assert ingest.strip(games, frozenset()) is games


def test_fotmob_detail_collector_declares_the_ramp_before_the_first_row_is_persisted(tmp_path):
    """The marker is on disk before persist sees the first detail of a league the collector never read, and it latches
    complete once every final of that league is processed. A league read before is never declared."""
    import json
    from sports import expansion_ingest as ingest
    m, b = detail_fixture()
    listing = {'leagues': [{'ccode': 'BRA', 'name': 'Série A', 'primaryId': 268, 'matches': [
        {'id': 44, 'home': b['header']['teams'][0], 'away': b['header']['teams'][1], 'status': b['header']['status']}]}]}
    seen = []

    def get(url, params, page=None):         # R7 fm-pages-1204 (merged from main): public pages, /match/<id> + league fixtures
        return b if '/match/' in url else listing

    def persist(feed, comp):
        seen.append(ingest.load(tmp_path).get(f'{comp}|fotmob'))
        return True
    b['general']['matchId'] = 44
    detail.collect_details({'bra.1': {'x': m}}, get, persist, tmp_path)
    assert seen and seen[0]['version'] == 'ir-1' and seen[0]['complete'] is False     # declared before the first persist
    assert json.loads((tmp_path / ingest.FILE).read_text())['bra.1|fotmob']['complete'] is True   # 1 of 1 read: latched
    other = tmp_path / 'other'
    other.mkdir()
    (other / 'detail-history-state.json').write_text(json.dumps({m['event_id']: '2026-11-16T00:00:00Z'}))
    m2 = dict(m, event_id='soccer:espn:bra.1:2:2')
    detail.collect_details({'bra.1': {'x': m, 'y': m2}}, lambda u, p, page=None: {'leagues': []}, lambda *a: True, other)
    assert not (other / ingest.FILE).exists()                                         # read before: no ramp


def test_newer_competition_espn_summary_ramp_counts():
    from sports import expansion_history
    catalogs = {'aus.1': {'a': {'competition': 'aus.1', 'status': 'final'},
                          'b': {'competition': 'aus.1', 'status': 'final', 'summary_attempt_at': NOW},
                          'c': {'competition': 'aus.1', 'status': 'scheduled'}},
                'eng.1': {'d': {'competition': 'eng.1', 'status': 'final'}},
                'jpn.1': {'e': {'competition': 'jpn.1', 'status': 'final'}}}
    assert expansion_history.newer_summary_finals(catalogs, {'aus.1': NOW}) == {'aus.1': (2, 1)}


def test_research_leaves_an_open_ramps_rows_out_of_games_and_card_facts(tmp_path, monkeypatch):
    """ir-1 end to end: FotMob is still reading ita.1's backlog (declared, incomplete) -> the player's FotMob rows are left
    out of research games AND stat facts (the forecast is his 0-game Lean); complete or rollback -> as before."""
    import json
    from contextlib import closing
    from sports import expansion_board, store
    from sports.contracts import StatObservation
    from sports.expansion import isolated_database
    from sports.expansion_history import _history
    from sports.tests.test_soccer_history_1203 import PID, RNOW, _soccer_research_root
    root, _ = _soccer_research_root(tmp_path, monkeypatch, 'ita.1')
    with closing(store.connect(isolated_database(tmp_path, 'ita.1'))) as c:
        rows = []
        for i in range(6):
            known = f'2026-11-{20 + i:02}T23:00:00Z'
            eid = f'soccer:espn:ita.1:{700 + i}:{700 + i}'
            for stat, v in (('minutes', 90), ('passes_attempted', 60)):
                rows.append(StatObservation(eid, 'soccer', PID, 'player', 'regulation', 'no', stat, 'count', v, 'played',
                                            'fotmob', f'fm{i}', True, known, known))
        assert not store.put_many(c, rows).get('quarantined', 0)
    board = expansion_board.board(None)[1]
    offer = dict(board['offers'][0], stat='passes_attempted', line=40.5)
    monkeypatch.setattr(expansion_board, 'board', lambda req: (200, {'offers': [offer]}))
    out = {}
    for state in ('open', 'complete', 'rollback'):
        (root / 'ingest-ramps.json').write_text(json.dumps(
            {'ita.1|fotmob': {'version': 'ir-1', 'began': RNOW, 'complete': state == 'complete'}}))
        if state == 'rollback':
            monkeypatch.setenv('EXPANSION_INGEST_RAMP', '0')
        (root / 'research.json').unlink(missing_ok=True)
        _history.cache_clear()
        research.publish('soccer')
        out[state] = research.saved('soccer')['players'][research.key(offer)]
    assert out['open']['ingest_ramp'] == ['fotmob'] and out['open']['games'] == []
    assert not {s['stat'] for s in out['open']['stats']} & {'minutes', 'passes_attempted'}
    f, _ = model.make_forecast(offer, out['open'], RNOW)
    assert f['sample'] == 0 and f['grade'] in (policy.LEAN, None)
    for state in ('complete', 'rollback'):
        assert 'ingest_ramp' not in out[state] and len(out[state]['games']) == 6
        assert {'minutes', 'passes_attempted'} <= {s['stat'] for s in out[state]['stats']}
        assert model.make_forecast(offer, out[state], RNOW)[0]['sample'] == 6


# ---------------------------------------------------------------- carry never republishes a held letter

def test_budget_and_off_board_carry_never_republish_a_letter_the_holds_take(tmp_path, monkeypatch):
    """Review finding: a budget-cut run (and an off-board carry) republished the previous publication verbatim, so a
    pre-elig 0-game A+ (Burel) came back. Now carry_ok declines it; the stored forecast is never rewritten. Flags off:
    main's carry."""
    import json
    from sports import expansion_board as board
    from sports.tests.test_publish_carry_f1_1123 import _clock
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    offer, facts = fixture()
    a = dict(offer, offer_id='A', start='2026-11-18T18:00:00Z')
    k = dict(offer, offer_id='K', start='2026-11-18T19:00:00Z')
    gone = dict(offer, offer_id='G', start='2026-11-18T20:00:00Z')
    monkeypatch.setattr(board, 'board', lambda req: (200, {'offers': [a, k, gone]}))
    monkeypatch.setattr(research, 'saved', lambda sport: {'players': {research.key(o): facts for o in (a, k, gone)}})
    model.publish('soccer', '2026-11-17T23:00:00Z')
    path = tmp_path / 'soccer' / 'forecasts.json'
    doc = json.loads(path.read_text(encoding='utf-8'))
    pre = {}
    for o in (k, gone):                                   # make K and G pre-elig 0-game letters (Burel's shape)
        key = model.offer_key(o)
        pre[key] = dict(doc['forecasts'][key], grade='A+', sample=0, thin_model={'version': 'thin-t2', 'games': 0})
        doc['forecasts'][key] = pre[key]
    path.write_text(json.dumps(doc), encoding='utf-8')
    monkeypatch.setattr(board, 'board', lambda req: (200, {'offers': [a, k]}))      # G off the board, K not reached
    for flags, carried in (('1', False), ('0', True)):
        monkeypatch.setenv('EXPANSION_ELIG_1', flags)
        monkeypatch.setenv('EXPANSION_COVERAGE_HOLD', flags)
        doc['forecasts'].update(pre)
        path.write_text(json.dumps(doc), encoding='utf-8')
        _clock(monkeypatch, [0, 0, 100])                  # only A is processed
        out = model.publish('soccer', '2026-11-17T23:01:00Z', budget_s=5)
        pub = json.loads(path.read_text(encoding='utf-8'))['forecasts']
        assert (model.offer_key(k) in pub) is carried and (model.offer_key(gone) in pub) is carried
        if carried:
            assert pub[model.offer_key(k)] == pre[model.offer_key(k)]               # main: carried verbatim
        else:
            assert out['pending']['carry_declined'] == 1 and out['pending']['carry_off_board_declined'] == 1
    assert elig.carry_ok(dict(pre[model.offer_key(k)], grade='Lean'), None, model.forecast_inputs(), model.MIN_GAMES)


def test_elig_module_is_frozen_with_the_model():
    src = (ROOT / 'tests' / 'test_offer_sides_1201.py').read_text(encoding='utf-8')
    assert '"sports/expansion_elig.py"' in src


def test_a_lost_or_corrupt_collector_state_never_declares_a_ramp_on_a_store_the_source_already_read(tmp_path):
    """Review (advisor): a missing / unreadable detail-history-state.json reads as 'nothing processed'. Without the store
    check every league would be declared and FotMob rows stripped board-wide for days (a transient changing grades). The
    store's own rows decide: a store holding FotMob stat rows is never a new ramp; an unreadable store is not either."""
    from contextlib import closing
    from sports import expansion_ingest as ingest, store
    from sports.contracts import StatObservation
    from sports.expansion import isolated_database
    data = tmp_path / 'data'
    directory = data / 'soccer'
    directory.mkdir(parents=True)
    m, b = detail_fixture()
    with closing(store.connect(isolated_database(data, 'bra.1'))) as c:
        store.put_many(c, [StatObservation('soccer:espn:bra.1:0:0', 'soccer', 'soccer:player:1', 'player', 'regulation',
                                           'no', 'minutes', 'count', 90, 'played', 'fotmob', 'fm0', True, NOW, NOW)])
    for state in (None, '{not json'):
        if state is not None:
            (directory / 'detail-history-state.json').write_text(state)
        detail.collect_details({'bra.1': {'x': m}}, lambda u, p, page=None: {'leagues': []}, lambda *a: True, directory)
        assert 'bra.1|fotmob' not in ingest.load(directory)
    assert ingest.stored_rows(data, 'bra.1', 'fotmob') and not ingest.stored_rows(data, 'bra.1', 'thescore')
    assert not ingest.stored_rows(data, 'esp.1', 'fotmob')                       # no store yet: a brand-new league
    (data / 'soccer' / 'eng.1').mkdir(parents=True)
    (data / 'soccer' / 'eng.1' / 'canonical.db').write_bytes(b'not a database')
    assert ingest.stored_rows(data, 'eng.1', 'fotmob')                           # unreadable: never declares
    assert ingest.collector_pass(directory, {'eng.1': (10, 0), 'esp.1': (10, 0)}, 'fotmob', NOW) == {'esp.1'}


def test_espn_summary_ramp_is_declared_before_any_soccer_summary_or_roster_persist():
    """Source-position pin of the ESPN hook (the whole history collector is not runnable offline): in the soccer block the
    ir-1 declaration runs before the first roster / summary collection, and settle runs after the newer-competition pass."""
    src = (ROOT / 'sports' / 'expansion_history.py').read_text(encoding='utf-8')
    block = src[src.index("        if sport == 'soccer':\n            slate = {}") if "\r\n" not in src else
                src.index("        if sport == 'soccer':\r\n            slate = {}"):]
    declare = block.index("expansion_ingest.collector_pass(directory, newer_summary_finals(catalogs, offered(directory)), 'espn'")
    assert declare < block.index("collect_soccer_teams(") < block.index("summaries(6, 0)")
    assert block.index("summaries(0, 2, DEFICIT_SLOTS)") < block.index("expansion_ingest.settle_pass(directory, newer_summary_finals(")


def test_a_cut_entry_is_retried_every_run():
    entry = {'identity': {'competition': 'eng.1'}, 'checked_at': '2026-11-17T22:59:00Z', 'stats_complete': False}
    now = datetime(2026, 11, 17, 23, tzinfo=timezone.utc).timestamp()
    assert not research._fresh(entry, now) and research._fresh(dict(entry, stats_complete=True), now)


# ---------------------------------------------------------------- round 2 (PREREG_ADDENDUM_3): elig-1f, xrg-1, mirrors, ir-1

FAILED_CASES = {   # name -> (offer, facts, tier): a thin row with 1-4 player games whose walk-forward tier never passed
    'soccer thin-1 saves (failed)': (*soccer('saves', 1.5, values=[4, 5], role='Goalkeeper'), 'failed'),
    'soccer thin-2 tackles (failed)': (*soccer('tackles', 0.5, values=[3, 4], source='fotmob'), 'failed'),
    'soccer thin-2 passes (close)': (*soccer('passes_attempted', 30.5, values=[60, 62, 58], source='fotmob'), 'close'),
    'tennis thin-t2 aces (failed)': (*tennis('aces', 4.5, values=[8, 9], comp='atp'), 'failed'),
    'tennis thin-t2 break points (failed)': (*tennis('breakpoints_won', 2.5, values=[5, 6],
                                                    stats_facts=[{'stat': 'games_played', 'games': 3}]), 'failed'),
}


@pytest.mark.parametrize('name', sorted(FAILED_CASES))
def test_elig1f_thin_rows_with_1_to_4_games_whose_tier_never_passed_carry_no_letter(monkeypatch, name):
    offer, facts, tier = FAILED_CASES[name]
    off(monkeypatch)
    before, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert before['grade'] not in (None, policy.LEAN) and 1 <= before['thin_model']['games'] <= 4     # a live-shape letter
    assert before['thin_model']['tier'] == tier
    on(monkeypatch)
    after, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert (after['grade'], after['units']) == (policy.LEAN, 0.0)
    assert after['lean_cap'] == {'version': 'elig-1f', 'model_letter': before['grade'],
                                 'games': before['thin_model']['games'], 'tier': tier}
    assert after['grade_reason'] == [*before['grade_reason'], elig.FAILED_REASON]
    for k in ('side', 'p_side', 'p_over', 'p_under', 'p_push', 'projection', 'sample'):
        assert after[k] == before[k]                       # containment: never the side, chance or projection
    monkeypatch.setenv('EXPANSION_ELIG_FAILED_THIN', '0')
    assert model.make_forecast(offer, copy.deepcopy(facts), NOW)[0] == before   # its own rollback alone


def test_elig1f_component_untested_and_failed_tiers_and_tennis_thin_t1(monkeypatch):
    """The component paths and thin-t1 read the same thin_model.tier (untested first_half_goals is 'never passed': held only with
    the unpassed arm on, EXPANSION_ELIG_UNPASSED_THIN=1; the default is pinned below)."""
    on(monkeypatch)
    assert stats.THIN_COMPONENT['first_half_goals']['tier'] == 'untested'
    assert stats.THIN_COMPONENT['fantasy_outfield']['tier'] == 'failed'
    fitted = {'thin_model': {'version': 'thin-2', 'games': 2, 'tier': 'untested'}, 'component_model': 'first_half_goals'}
    assert elig.failed_thin(fitted, model.MIN_GAMES)
    assert elig.failed_thin({'thin_model': {'version': 'thin-t1', 'games': 3, 'tier': 'failed'}}, model.MIN_GAMES)
    assert elig.failed_thin({'thin_model': {'version': 'thin-1', 'games': 4}}, model.MIN_GAMES)     # no tier = never passed
    for not_held in ({'thin_model': {'games': 3, 'tier': 'passed'}}, {'thin_model': {'games': 0, 'tier': 'failed'}},
                     {'thin_model': {'games': 5, 'tier': 'failed'}}, {'sample': 3},
                     {'thin_model': {'games': 2, 'tier': 'failed'}, 'doubles_model': {}}):
        assert not elig.failed_thin(not_held, model.MIN_GAMES)


def test_elig1f_default_holds_only_a_failed_tier(monkeypatch):
    """combined-1204 policy pass: by default only a tier that FAILED its registered walk-forward test is held; close / untested /
    missing tiers have no failed test behind them and stay as main (EXPANSION_ELIG_UNPASSED_THIN default OFF)."""
    assert not elig.unpassed_on() and elig.failed_on()
    assert elig.failed_thin({'thin_model': {'version': 'thin-t1', 'games': 3, 'tier': 'failed'}}, model.MIN_GAMES)
    for shape in ({'thin_model': {'games': 2, 'tier': 'untested'}}, {'thin_model': {'games': 1, 'tier': 'close'}},
                  {'thin_model': {'games': 4}}, {'thin_model': {'games': 3, 'tier': 'passed'}}):
        assert not elig.failed_thin(shape, model.MIN_GAMES), shape
    monkeypatch.setenv('EXPANSION_ELIG_UNPASSED_THIN', '1')
    assert elig.failed_thin({'thin_model': {'games': 1, 'tier': 'close'}}, model.MIN_GAMES)


def test_passed_tier_thin_letter_is_kept_by_the_forecast(monkeypatch):
    """Miguel Rodriguez shape (thin-1 shots on target, passed on synthetic lines, 3 games): the forecast keeps its letter and its
    stored 0U ("stakes wait for settled real lines"); only the member stake layer (elig-1p) shows 0U."""
    offer, facts = soccer('shots_on_target', 0.5, values=[0, 0, 0], role='Defender')
    f, _ = model.make_forecast(offer, facts, NOW)
    assert f['thin_model']['tier'] == 'passed' and f['thin_model']['games'] == 3
    assert f['grade'] not in (None, policy.LEAN) and 'lean_cap' not in f
    assert f['units'] == 0.0 and f['stake_reason'] == model.THIN_REASONS['passed']


def test_xrg1_ratio_guard_holds_extreme_far_from_line_letters_both_sides(monkeypatch):
    for name, side in (('hodzic_shape', 'over'), ('soccer_shots_ratio_under', 'under')):
        offer, facts = ROUND2_CASES()[name]
        off(monkeypatch)
        before, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
        assert before['side'] == side and before['p_side'] >= 0.85 and before['sample'] >= 5 and not before.get('thin_model')
        ratio = before['projection'] / before['line']
        assert ratio > 2 if side == 'over' else ratio < 0.5
        on(monkeypatch)
        after, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
        assert (after['grade'], after['units']) == (policy.LEAN, 0.0)
        assert after['lean_cap'] == {'version': 'xrg-1', 'model_letter': before['grade'], 'projection': before['projection'],
                                     'line': before['line']}
        assert after['p_side'] == before['p_side'] and after['projection'] == before['projection']
        monkeypatch.setenv('EXPANSION_RATIO_GUARD', '0')
        assert model.make_forecast(offer, copy.deepcopy(facts), NOW)[0] == before


@pytest.mark.parametrize('p,proj,line,side,held', [
    (0.85, 3.01, 1.5, 'over', True), (0.8499, 3.5, 1.5, 'over', False), (0.9, 3.0, 1.5, 'over', False),   # > 2x, not >=
    (0.9, 0.74, 1.5, 'under', True), (0.9, 0.75, 1.5, 'under', False), (0.95, 0.1, 0.5, 'under', False),   # line >= 1
    (0.95, 0.4, 1.0, 'under', True), (0.95, 9.0, 1.5, 'under', False), (0.95, None, 1.5, 'over', False)])
def test_xrg1_boundaries_are_the_extreme_check_constants(p, proj, line, side, held):
    f = {'p_side': p, 'projection': proj, 'line': line, 'side': side}
    assert elig.ratio_extreme(f) is held
    wx = _wx()
    assert wx.ratio_extreme(f) is held                    # the web mirror agrees on every boundary


def test_round2_holds_run_after_step4_so_step4_rows_keep_their_bytes(monkeypatch):
    """A 0-game row is elig-1's and a coverage gap is hc-1's whatever the round-2 flags say (same bytes / ids as step 4)."""
    for name in ('zero_fantasy_tennis_21.5', 'thin_bp_2', 'soccer_fm_3', 'thin_bp_cut'):
        offer, facts = replay_cases()[name]
        on(monkeypatch)
        a, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
        monkeypatch.setenv('EXPANSION_ELIG_FAILED_THIN', '0')
        monkeypatch.setenv('EXPANSION_RATIO_GUARD', '0')
        b, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
        assert a == b and a['lean_cap']['version'] == EXPECTED_ON_DIFF[name]


def test_carry_declines_a_failed_tier_or_ratio_letter_on_and_off_the_board(monkeypatch):
    inputs = model.forecast_inputs()
    for name in ('soccer_saves_2', 'hodzic_shape'):
        offer, facts = ROUND2_CASES()[name]
        off(monkeypatch)
        stored, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)      # a pre-round-2 publication with its letter
        assert elig.carry_ok(stored, None, inputs, model.MIN_GAMES)            # flags off: main's carry
        on(monkeypatch)
        assert not elig.carry_ok(stored, None, inputs, model.MIN_GAMES)        # off the board (no research entry)
        assert not elig.carry_ok(stored, facts, inputs, model.MIN_GAMES)       # on the board
    offer, facts = ROUND2_CASES()['soccer_sot_3_passed']
    stored, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
    assert elig.carry_ok(stored, None, inputs, model.MIN_GAMES)                # a passed-tier letter is carried


def test_web_mirrors_the_round2_constants(monkeypatch):
    on(monkeypatch)
    wx = _wx()
    assert wx.ELIG_HOLD_VERSIONS == elig.HOLD_VERSIONS
    assert (wx.RATIO_P_MIN, wx.RATIO_LOW, wx.RATIO_HIGH, wx.RATIO_MIN_LINE) == (
        elig.RATIO_P_MIN, elig.RATIO_LOW, elig.RATIO_HIGH, elig.RATIO_MIN_LINE)
    assert wx.ELIG_PASSED_TIER == elig.PASSED_TIER and wx.ELIG_MIN_GAMES == model.MIN_GAMES
    assert wx.TT_CAP_VERSION == model.TENNIS_CAP_VERSION
    # elig-1c (PREREG_ADDENDUM_4 section 2): the tiers it acts on = the component stake reasons other than 'passed'
    assert set(wx.COMPONENT_UNPASSED) == set(stats.STAKE_REASONS) - {elig.PASSED_TIER}
    assert set(stats.STAKE_TIERS.values()) <= set(stats.STAKE_REASONS)
    for name, (offer, facts) in ROUND2_CASES().items():   # the web's held kind = the worker's hold on the same stored forecast
        f, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
        kind = {'elig-1f': 'failed', 'xrg-1': 'ratio'}.get((f.get('lean_cap') or {}).get('version'))
        assert wx.elig_hold(f) == kind, name
        assert wx.elig_passed(f) is (name == 'soccer_sot_3_passed'), name
    # the web's pure tier rule = failed_thin on the edge shapes too (a doubles row is never thin-held, even an empty doubles_model)
    shapes = ({'thin_model': {'games': 3, 'tier': 'passed'}}, {'thin_model': {'games': 5, 'tier': 'failed'}},
              {'thin_model': {'games': 2, 'tier': 'failed'}, 'doubles_model': {}}, {'thin_model': {'games': 4}},
              {'thin_model': {'games': 2, 'tier': 'failed'}, 'doubles_model': {'tier': 'failed'}},
              {'thin_model': {'games': 1, 'tier': 'close'}}, {'thin_model': {'games': 2, 'tier': 'untested'}})
    for s in shapes:
        assert (wx.elig_hold(dict(s, grade='A')) == 'failed') is elig.failed_thin(s, model.MIN_GAMES), s
    for k in DEFAULT_OFF_FLAGS:                      # the shipped defaults: the two mirrors still agree on every shape
        monkeypatch.delenv(k)
    for s in shapes:
        assert (wx.elig_hold(dict(s, grade='A')) == 'failed') is elig.failed_thin(s, model.MIN_GAMES), s
    for name, (offer, facts) in ROUND2_CASES().items():
        f, _ = model.make_forecast(offer, copy.deepcopy(facts), NOW)
        kind = {'elig-1f': 'failed', 'xrg-1': 'ratio'}.get((f.get('lean_cap') or {}).get('version'))
        assert wx.elig_hold(f) == kind, name


def test_ir1_declaration_strips_nothing_that_existed_and_borrowed_rows_only_get_fewer(tmp_path):
    """ir-1 pre-ship invariant (FINAL step 4 blocker 7): a ramp is declared only for a store holding no stat row of that source,
    so at declaration the strip removes nothing research read from that store. strip() filters by source across the list: a
    row borrowed from another competition (xc-1, inactive: XCOMP_PASSED_TARGETS is empty) of the ramping source is dropped
    too - only ever fewer games (toward Lean), never a letter."""
    import sqlite3
    from sports import expansion_ingest as ingest
    root = tmp_path / 'exp'
    store = root / 'soccer' / 'eng.1'
    store.mkdir(parents=True)
    con = sqlite3.connect(store / 'canonical.db')
    con.execute("CREATE TABLE records (kind TEXT, source TEXT)")
    con.execute("INSERT INTO records VALUES ('stat', 'espn')")
    con.commit()
    con.close()
    sport_dir = root / 'soccer'
    assert ingest.collector_pass(sport_dir, {'eng.1': (40, 0)}, 'fotmob', '2026-12-04T03:00:00Z') == {'eng.1'}
    assert not ingest.collector_pass(sport_dir, {'eng.1': (40, 0)}, 'espn', '2026-12-04T03:00:00Z')   # espn rows exist
    native = [{'event_id': f'e{i}', 'source': 'espn', 'value': 1} for i in range(6)]
    assert ingest.strip(native, ingest.incomplete(ingest.load(sport_dir), 'eng.1')) == native   # nothing that existed
    borrowed = native + [{'event_id': 'x1', 'source': 'fotmob', 'competition': 'esp.1', 'value': 9}]
    assert ingest.strip(borrowed, frozenset({'fotmob'})) == native
    assert model.XCOMP_PASSED_TARGETS == frozenset()


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
