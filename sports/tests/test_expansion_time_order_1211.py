"""Serving-history regressions: UTC order, source availability, and corrections."""
from types import SimpleNamespace

import pytest

from sports import expansion_forecasts as forecasts, expansion_history as history
from sports.tests.test_expansion_forecasts import fixture, NOW


@pytest.mark.parametrize('sport', ['soccer', 'tennis'])
def test_latest_twenty_are_selected_by_instant_not_timestamp_text(sport):
    offer, facts = fixture(sport)
    base = facts['games'][0]
    facts['games'] = [dict(base, event_id=f'old:{i}', date=f'2026-10-{i+1:02d}T12:00:00Z')
                      for i in range(19)]
    facts['games'] += [dict(base, event_id='older', date='2026-11-17T02:00:00+02:00', value=1),
                       dict(base, event_id='newer', date='2026-11-16T23:00:00-02:00', value=6)]
    fitted, error = forecasts.fit(offer, facts, NOW)
    assert error is None
    assert fitted['inputs'][0]['event_id'] == 'newer'
    # Both recent games belong in the 20-game window; only the oldest drops out.
    assert {g['event_id'] for g in fitted['inputs']} == {'older', 'newer', *[f'old:{i}' for i in range(1, 19)]}


def test_latest_available_correction_wins_without_using_future_revision():
    offer, facts = fixture()
    original = facts['games'][0]
    corrected = dict(original, value=9, known_at='2026-11-17T10:00:00Z')
    future = dict(original, value=99, known_at='2026-11-18T10:00:00Z')
    facts['games'] = [original, corrected, future, *facts['games'][1:]]
    fitted, error = forecasts.fit(offer, facts, NOW)
    assert error is None
    assert fitted['inputs'][0]['value'] == 9


def test_agreed_history_retains_latest_contributing_source_time(monkeypatch):
    event = SimpleNamespace(start_utc='2026-11-16T12:00:00Z')
    observations = [SimpleNamespace(event_id='e', scope='regulation', final=True,
                    participation='played', value=2, source=source, known_at=known)
                    for source, known in [('espn', '2026-11-16T13:00:00Z'),
                                          ('fotmob', '2026-11-16T15:00:00Z')]]
    monkeypatch.setattr(history, '_history_reader', lambda *a: (None, False))
    monkeypatch.setattr(history.store, '_latest_rows', lambda *a: observations)
    monkeypatch.setattr(history.store, '_rec', lambda x: x)
    monkeypatch.setattr(history, '_event', lambda *a: event)
    history._history.cache_clear()
    try:
        rows = history._history('fake', ('test',), 'p', 'shots', 'regulation', NOW)
        assert rows[0]['known_at'] == '2026-11-16T15:00:00Z'
    finally:
        history._history.cache_clear()


def test_zero_fill_orders_mixed_offsets_by_instant():
    games = [{'event_id':'a', 'date':'2026-11-16T23:00:00-02:00', 'value':3}]
    minutes = [{'event_id':'b', 'date':'2026-11-17T00:00:00+00:00', 'value':90,
                'known_at':NOW, 'source':'fotmob'}]
    assert history.zero_fill(games, minutes, limit=1)[0]['event_id'] == 'a'
