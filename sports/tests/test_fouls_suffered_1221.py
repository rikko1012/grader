"""Underdog Fouls Drawn uses reported fouls suffered, never fouls committed."""
from contextlib import closing

import pytest

from sports import expansion_forecasts as model, expansion_history as history, expansion_offers
from sports import expansion_review_worker as worker, store
from sports.contracts import Event
from sports.expansion import isolated_database
from sports.expansion_soccer import parse_summary
from sports.tests.test_expansion_forecasts import NOW, fixture
from sports.tests.test_expansion_offers import ud_soccer
from sports.tests.test_soccer_subvoid_1220 import STARTER, SUB, _forecast, _reviews, _squad, _store


def offer_and_facts():
    raw = ud_soccer('period_1_2_fouls_for')
    line = raw['over_under_lines'][0]
    line['over_under']['appearance_stat']['display_stat'] = 'Fouls Drawn'
    line['stat_value'] = '2'
    offer, = expansion_offers.underdog_soccer(raw, NOW)
    _, facts = fixture()
    facts['event']['start'] = offer['start']
    facts['identity']['player_id'] = STARTER
    return offer, facts


def test_drawn_match_denominator_and_existing_grade_rules(tmp_path, monkeypatch):
    offer, facts = offer_and_facts()
    assert (offer['stat'], offer['scope'], list(offer['sides'])) == ('fouls_suffered', 'full_game', ['over'])
    monkeypatch.setenv('SOCCER_FM_ZERO_FILL', '1')
    path = isolated_database(tmp_path, 'eng.1')
    with closing(store.connect(path)) as c:
        for i, values in enumerate([[0], [1], [1], [2], [3], [], [None], [False], [0, 2], [1.5], [9], [8]], 1):
            start, known = (f'2026-11-{i:02}T{hour}:00:00Z' for hour in ('12', '16'))
            body = _squad()
            match = body['header']['competitions'][0]
            body['header']['id'] = match['id'] = str(i)
            if i == 11:
                match['status']['period'] = 4
            if i == 12:
                match['status']['type']['completed'] = False
            stats = body['rosters'][0]['roster'][0]['stats']
            stats.append({'name': 'foulsCommitted', 'value': 7})
            stats.extend({'name': 'foulsSuffered', 'value': v} for v in values)
            event = Event(f'soccer:espn:eng.1:{i}:{i}', 'soccer', 2026, 'unknown', None, None, start, 'espn',
                          status='final', observed_at=known, known_at=known)
            records = parse_summary(body, 'eng.1', str(i), known).records
            assert not store.put_many(c, [event, *records]).get('quarantined', 0)
    facts['games'] = history.history_games(str(path), history._file_signature(path), STARTER,
                                          offer['stat'], 'regulation', NOW)
    assert [g['value'] for g in facts['games']] == [3, 2, 1, 1, 0]
    f, reason = model.make_forecast(offer, facts, NOW)
    assert reason is None and f['sample'] == 5 and f['history_scope'] == 'regulation'
    assert 0 < f['p_push'] < 1 and f['p_side'] == pytest.approx(f['p_over'] / (1 - f['p_push']))
    assert f['side'] == 'over' and f['p_side'] < .5 and f['units'] in (None, 0)
    same_counts, _ = model.make_forecast(dict(offer, stat='fouls'), facts, NOW)
    for k in ('distribution', 'projection', 'p_over', 'p_under', 'p_push', 'grade', 'units'):
        assert f[k] == same_counts[k]
    # Removing even the explicit zero leaves four games. No imputation or committed-foul prior.
    facts['games'][-1]['zero_filled'] = True
    assert model.fit(offer, facts, NOW) == (None, 'more_exact_history_needed')


def test_only_authorized_full_match_input():
    offer, facts = offer_and_facts()
    assert offer['pickem_stat'] == 'period_1_2_fouls_for'
    for change in (dict(platform='prizepicks'), dict(scope='first_half'), dict(scope='second_half'),
                   dict(pickem_stat=None), dict(pickem_stat='period_1_2_fouls_against')):
        assert model.fit(dict(offer, **change), facts, NOW)[0] is None
    assert model.fit(offer, dict(facts, scope='full_game'), NOW)[0] is None
    assert model.fit(offer, dict(facts, scope_rule={'extra_time': 'possible'}), NOW)[0] is None
    facts['identity']['competition'] = 'uefa.champions'
    assert model.fit(offer, facts, NOW)[0] is None
    facts['scope_rule'] = {'extra_time': 'possible'}
    assert model.fit(offer, facts, NOW)[0] is None
    facts['scope_rule'] = {'extra_time': 'none', 'basis': 'first_leg'}
    assert model.fit(offer, facts, NOW)[0]['settlement_scope'] == 'regulation'
    facts['identity']['competition'] = 'aus.1'  # committed was promoted, drawn was not
    assert model.fit(offer, facts, NOW) == (None, 'more_exact_history_needed')


@pytest.mark.parametrize('drawn, outcome', [(None, None), (0, 'under'), (2, 'push'), (3, 'over')])
def test_exact_review_and_substitute_void(tmp_path, monkeypatch, drawn, outcome):
    body = _squad()
    for row in body['rosters'][0]['roster']:
        row['stats'].append({'name': 'foulsCommitted', 'value': 9})
        if drawn is not None:
            row['stats'].append({'name': 'foulsSuffered', 'value': drawn})
    _store(tmp_path, monkeypatch, body)
    for pid in (STARTER, SUB):
        _forecast(pid, pid=pid, platform='underdog', stat='fouls_suffered', line=2, side='over')
    worker.settle('soccer', now='2026-11-19T00:00:00Z')
    assert _reviews(SUB)[0]['void_rule'] and _reviews(SUB)[0]['actual'] is None
    if drawn is None:
        assert not _reviews(STARTER)
    else:
        review, = _reviews(STARTER)
        assert (review['actual'], review['outcome'], review['book_settlement']) == (drawn, outcome, False)
