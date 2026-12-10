"""ts-1 (tennis-sample-1210, DEFAULT OFF): with TENNIS_SAMPLE=1, tennis finite-score count lines made from TENNIS_SAMPLE_FROM
on use the tour-population pmf shrink (K = 40, SHRINK_POP); forecasts made before it - and every forecast with the flag
unset / 0 - are byte-identical to the previous release. Pre-registration + results: sports/research/TENNIS_SAMPLE_1210.md."""
import json

import pytest
from gradecore import policy

from sports import expansion_board as boards, expansion_forecasts as model, expansion_research as research
from sports import expansion_thin_tennis as tt
from sports.tests.test_expansion_forecasts import fixture

BEFORE = '2026-12-10T23:00:00Z'
AFTER = '2026-12-11T00:00:00Z'          # = TENNIS_SAMPLE_FROM_DEFAULT
START = '2026-12-20T18:00:00Z'


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    for k in ('TENNIS_SAMPLE', 'TENNIS_SAMPLE_FROM', 'TENNIS_POP_SHRINK', 'TENNIS_THIN_LEAN_CAP', 'TENNIS_UD_CHANCE_LETTER',
              'TENNIS_HISTORY_DEPTH'):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv('TENNIS_SAMPLE', '1')


def _line(stat='sets_won', values=(2, 2, 2, 2, 2, 2, 2, 1, 2, 2), line=0.5, scope='full_game', comp='atp'):
    """A player who won at least a set in each of 10 matches: the live Dirichlet prints (10 + 2/3) / 11 = 97.0%."""
    offer, facts = fixture('tennis')
    offer.update(stat=stat, scope=scope, line=line, start=START, platform='underdog', variant='standard',
                 sides={'over': {'multiplier': 1.0}, 'under': {'multiplier': 1.0}})
    facts.update(scope=scope, context={'best_of': 3} if scope == 'full_game' else {})
    facts['identity']['competition'] = comp
    facts['event']['start'] = START
    facts['games'] = facts['games'][:len(values)]
    for g, v in zip(facts['games'], values):
        g.update(value=v, best_of=3, source='espn' if comp in ('atp', 'wta') else '365scores')
    return offer, facts


def test_the_from_constant_and_its_override(monkeypatch):
    assert tt.TENNIS_SAMPLE_FROM_DEFAULT == "2026-12-11T00:00:00Z"
    for v in (None, '', '0', 'off', 'maybe'):                        # default OFF: only an explicit 1 / true / on / yes
        if v is None:
            monkeypatch.delenv('TENNIS_SAMPLE', raising=False)
        else:
            monkeypatch.setenv('TENNIS_SAMPLE', v)
        assert not tt.sample_on(AFTER)
    monkeypatch.setenv('TENNIS_SAMPLE', '1')
    assert not tt.sample_on(BEFORE) and tt.sample_on(AFTER)
    monkeypatch.setenv('TENNIS_SAMPLE_FROM', '2026-12-01T00:00:00Z')
    assert tt.sample_on(BEFORE)
    for bad in ('soon', '2026-12-01T00:00:00'):                     # unparseable / no zone: the default stands
        monkeypatch.setenv('TENNIS_SAMPLE_FROM', bad)
        assert not tt.sample_on(BEFORE) and tt.sample_on(AFTER)
    monkeypatch.setenv('TENNIS_SAMPLE', '0')
    assert not tt.sample_on(AFTER)
    assert not tt.sample_on(None)


def test_before_from_the_forecast_is_byte_identical_to_the_rollback(monkeypatch):
    offer, facts = _line()
    monkeypatch.setenv('TENNIS_SAMPLE', '1')
    on, _ = model.make_forecast(offer, facts, BEFORE)
    monkeypatch.setenv('TENNIS_SAMPLE', '0')
    off, _ = model.make_forecast(offer, facts, BEFORE)
    assert model.encode(on) == model.encode(off) and on['id'] == off['id']
    assert on['distribution'] == 'finite-score-dirichlet' and 'pop_shrink' not in on
    assert on['p_side'] == pytest.approx((10 + 2 / 3) / 11) and on['grade'] == 'A+'


def test_default_off_and_rollback_after_from_are_the_previous_release(monkeypatch):
    offer, facts = _line()
    default, _ = model.make_forecast(offer, facts, AFTER)               # flag unset (the shipped default)
    monkeypatch.setenv('TENNIS_SAMPLE', '0')
    off, _ = model.make_forecast(offer, facts, AFTER)
    monkeypatch.setenv('TENNIS_SAMPLE', '1')
    monkeypatch.setenv('TENNIS_SAMPLE_FROM', '2027-01-01T00:00:00Z')    # on, but FROM not reached yet
    late, _ = model.make_forecast(offer, facts, AFTER)
    assert model.encode(default) == model.encode(off) == model.encode(late)
    assert off['distribution'] == 'finite-score-dirichlet' and 'pop_shrink' not in off


def test_from_on_the_chance_is_shrunk_toward_the_tour_and_the_letter_follows_the_policy(on):
    offer, facts = _line()
    old, _ = model.fit(offer, facts, BEFORE)
    f, reason = model.make_forecast(offer, facts, AFTER)
    assert reason is None
    assert f['distribution'] == 'finite-score-population-shrink' and f['pop_shrink'] == {'version': 'ts-1', 'k': 40}
    pop = tt.SHRINK_POP['m|full_game|sets_won']
    want = (10 + 40 * sum(pop[1:]) / sum(pop)) / (10 + 40)                   # (count + K * pop) / (n + K), sets won >= 1
    assert f['p_over'] == pytest.approx(want, abs=1e-9) and f['p_over'] < old['p_over']
    assert f['side'] == 'over' and f['sample'] == 10
    assert f['grade'] == policy.grade(f['p_side'], 'underdog', 'standard', multiplier=1.0).letter == policy.letter_for(f['p_side'])
    assert sum(f['p_' + s] for s in ('over', 'under', 'push')) == pytest.approx(1)


def test_every_line_keeps_a_letter_or_lean_and_the_side_can_follow_the_tour(on):
    # 6 of 10 past matches with a tie-break: live says Over 0.5; the men's tour has one in ~33% of matches
    offer, facts = _line('tie_breakers_played', (1, 1, 1, 1, 1, 1, 0, 0, 0, 0))
    old, _ = model.make_forecast(offer, facts, BEFORE)
    f, _ = model.make_forecast(offer, facts, AFTER)
    assert old['side'] == 'over' and f['side'] == 'under'
    assert old['grade'] and f['grade'] in ('A+', 'A', 'A-', 'B+', 'B', policy.LEAN)


def test_set1_challenger_and_wta_use_their_tour_pmf_best_of_5_and_open_counts_unchanged(on):
    offer, facts = _line('games_won', (6, 6, 4, 6, 7, 3, 6, 6), line=4.5, scope='set1', comp='atp_challenger')
    f, _ = model.make_forecast(offer, facts, AFTER)
    assert f['distribution'] == 'finite-score-population-shrink'
    offer, facts = _line(comp='wta')
    assert model.make_forecast(offer, facts, AFTER)[0]['distribution'] == 'finite-score-population-shrink'
    offer, facts = _line()
    facts['context'] = {'best_of': 5}
    for g in facts['games']:
        g['best_of'] = 5
    assert model.make_forecast(offer, facts, AFTER)[0]['distribution'] == 'finite-score-dirichlet'
    offer, facts = _line('aces', (5, 7, 3, 9, 4, 6), line=5.5)
    for g in facts['games']:
        g['source'] = 'thescore'
    before, _ = model.make_forecast(offer, facts, BEFORE)
    after, _ = model.make_forecast(offer, facts, AFTER)
    assert after['distribution'] == before['distribution'] == 'overdispersed-count-predictive'
    assert after['p_over'] == before['p_over']


def test_soccer_is_untouched(on):
    offer, facts = fixture('soccer')
    offer['start'] = facts['event']['start'] = START
    a, _ = model.make_forecast(offer, facts, BEFORE)
    b, _ = model.make_forecast(offer, facts, AFTER)
    assert {k: v for k, v in a.items() if k not in ('made_at', 'id')} == {k: v for k, v in b.items() if k not in ('made_at', 'id')}


def test_pop_shrink_flag_keeps_its_own_tag_after_from(monkeypatch):
    monkeypatch.setenv('TENNIS_POP_SHRINK', '1')
    offer, facts = _line()
    f, _ = model.make_forecast(offer, facts, AFTER)
    g, _ = model.make_forecast(offer, facts, BEFORE)
    assert f['pop_shrink'] == g['pop_shrink'] == {'version': 'tp-shrink-1', 'k': 40}


def test_saved_rows_made_before_from_never_change(tmp_path, monkeypatch, on):
    """A forecast saved before FROM stays byte for byte in forecasts.db (and so in the record); the same offer re-published
    after FROM is a NEW row (its own id) carrying ts-1."""
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    offer, facts = _line()
    monkeypatch.setattr(boards, 'board', lambda req: (200, {'offers': [offer]}))
    monkeypatch.setattr(research, 'saved', lambda sport: {'players': {research.key(offer): facts}})
    assert model.publish('tennis', BEFORE)['published'] == 1
    with model.connect('tennis') as c:
        (rid, before), = [tuple(r) for r in c.execute('SELECT id, payload FROM forecasts')]
    assert model.publish('tennis', AFTER)['published'] == 1
    assert model.publish('tennis', '2026-12-11T00:05:00Z')['published'] == 1        # a repeat run adds nothing more
    with model.connect('tennis') as c:
        rows = [tuple(r) for r in c.execute('SELECT id, payload FROM forecasts ORDER BY rowid')]
    assert len(rows) == 2 and rows[0] == (rid, before)
    old, new = (json.loads(p) for _, p in rows)
    assert 'pop_shrink' not in old and old['made_at'] == BEFORE
    assert new['pop_shrink']['version'] == 'ts-1' and new['made_at'] == AFTER
    (pub,) = model.attach('tennis', {'offers': [offer]})['forecasts'].values()
    assert pub['id'] == rows[1][0]


# ---------------------------------------------------------------------------------------------------------------- tpay-1
def _publish(tmp_path, monkeypatch, offer, facts, sub, now=BEFORE):
    """publish() of one offer into its own data dir -> (saved id, saved payload dict, forecasts.json text)."""
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path / sub))
    monkeypatch.setattr(boards, 'board', lambda req: (200, {'offers': [offer]}))
    monkeypatch.setattr(research, 'saved', lambda sport: {'players': {research.key(offer): facts}})
    assert model.publish(offer['sport'], now)['published'] == 1
    with model.connect(offer['sport']) as c:
        (rid, payload), = [tuple(r) for r in c.execute('SELECT id, payload FROM forecasts')]
    return rid, json.loads(payload), (boards.root(offer['sport']) / 'forecasts.json').read_text(encoding='utf-8')


def _ud_line():
    offer, facts = _line()
    offer.update(variant='balanced', sides={'over': {'multiplier': 0.87}, 'under': {'multiplier': 1.08}})
    return offer, facts


def test_pc1_saves_the_offered_sides_real_payout_and_changes_nothing_else(tmp_path, monkeypatch):
    """tpay-1: the saved tennis row carries the graded side's real multiplier, both sides' multipliers, the platform's line type
    and the break-even graded against. make_forecast, the id, every other saved byte and the board publication are those of
    TENNIS_PAYOUT_CAPTURE=0; the admin export returns the capture with the offer revision."""
    from sports import expansion_settle as es
    offer, facts = _ud_line()
    made, _ = model.make_forecast(offer, facts, BEFORE)
    assert model.PAYOUT_CAPTURE_KEY not in made                        # never part of make_forecast / the id
    rid, saved, pub = _publish(tmp_path, monkeypatch, offer, facts, 'on')
    g = policy.grade(made['p_side'], 'underdog', 'balanced', multiplier=0.87)
    assert saved[model.PAYOUT_CAPTURE_KEY] == {'version': 'tpay-1', 'platform': 'underdog', 'line_type': 'balanced',
                                               'side': 'over', 'multiplier': 0.87, 'multipliers': {'over': 0.87, 'under': 1.08},
                                               'break_even': g.break_even}
    assert saved['grade'] == g.letter == made['grade'] and rid == made['id']
    assert g.break_even > policy.grade(made['p_side'], 'underdog', 'balanced', multiplier=1.0).break_even
    (row,) = es.export('tennis')['rows']
    assert row['offered_payout'] == saved[model.PAYOUT_CAPTURE_KEY] and row['offer_revision'] == offer['revision']
    monkeypatch.setenv('TENNIS_PAYOUT_CAPTURE', '0')
    rid_off, saved_off, pub_off = _publish(tmp_path, monkeypatch, offer, facts, 'off')
    assert rid_off == rid and model.PAYOUT_CAPTURE_KEY not in saved_off
    assert model.encode({k: v for k, v in saved.items() if k != model.PAYOUT_CAPTURE_KEY}) == model.encode(saved_off)
    assert pub == pub_off and 'offered_payout' not in pub                  # the board publication never carries it
    (row,) = es.export('tennis')['rows']
    assert 'offered_payout' not in row and 'offer_revision' not in row


def test_pc1_a_row_saved_before_pc1_keeps_its_bytes(tmp_path, monkeypatch):
    offer, facts = _ud_line()
    monkeypatch.setenv('TENNIS_PAYOUT_CAPTURE', '0')
    rid, before, _ = _publish(tmp_path, monkeypatch, offer, facts, 'x')
    monkeypatch.setenv('TENNIS_PAYOUT_CAPTURE', '1')
    assert model.publish('tennis', '2026-12-10T23:30:00Z')['published'] == 1            # same id: INSERT OR IGNORE
    with model.connect('tennis') as c:
        rows = [(r[0], json.loads(r[1])) for r in c.execute('SELECT id, payload FROM forecasts')]
    assert rows == [(rid, before)]


def test_pc1_with_ts1_on_prizepicks_and_a_one_sided_demon(tmp_path, monkeypatch, on):
    offer, facts = _line()
    _, saved, _ = _publish(tmp_path, monkeypatch, offer, facts, 'ts1', now=AFTER)
    assert saved['pop_shrink']['version'] == 'ts-1' and saved[model.PAYOUT_CAPTURE_KEY]['multiplier'] == 1.0
    offer, facts = _line()
    offer.update(platform='prizepicks', variant='standard', sides={'over': {'multiplier': None}, 'under': {'multiplier': None}})
    _, saved, _ = _publish(tmp_path, monkeypatch, offer, facts, 'pp')
    assert saved[model.PAYOUT_CAPTURE_KEY] == {'version': 'tpay-1', 'platform': 'prizepicks', 'line_type': 'standard',
                                               'side': 'over', 'multiplier': None, 'multipliers': {'over': None, 'under': None},
                                               'break_even': policy.grade(.9, 'prizepicks', 'standard').break_even}
    offer, facts = _line()
    offer.update(platform='prizepicks', variant='demon', sides={'over': {'multiplier': None}})
    _, saved, _ = _publish(tmp_path, monkeypatch, offer, facts, 'demon')
    assert saved['letter_basis'] == 'chance_payout_unknown'
    assert saved[model.PAYOUT_CAPTURE_KEY] == {'version': 'tpay-1', 'platform': 'prizepicks', 'line_type': 'demon', 'side': 'over',
                                               'multiplier': None, 'multipliers': {'over': None}, 'break_even': None}


def test_pc1_soccer_is_not_captured(tmp_path, monkeypatch):
    offer, facts = fixture('soccer')
    offer['start'] = facts['event']['start'] = START
    _, saved, _ = _publish(tmp_path, monkeypatch, offer, facts, 'soccer')
    assert model.PAYOUT_CAPTURE_KEY not in saved
