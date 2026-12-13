"""Busy upkeep must not starve prospective records on every scheduled run."""
import pytest

from sports import expansion_learning as learn, expansion_forecasts as forecasts
from sports import expansion_record_links as links


@pytest.mark.parametrize('sport', ['soccer', 'tennis'])
@pytest.mark.parametrize('overrun', [0, 2, 6])
def test_full_upkeep_budgets_leave_capture_time(tmp_path, monkeypatch, sport, overrun):
    # Keep the rollback path and its original timing assertions. Under the
    # new order even a 22s settlement stall must allow capture (queue tests).
    monkeypatch.setenv('SPORTS_EARLY_CAPTURE_1213', '0')
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('SPORTS_FORECAST', '1')
    clock = [100.0]
    monkeypatch.setattr(learn.time, 'monotonic', lambda: clock[0])

    def work(*args, budget_s, **kwargs):
        assert budget_s >= 0
        clock[0] += budget_s
        return {'seconds': budget_s}

    for module, name in [(forecasts, 'publish'), (forecasts, 'settle'),
                         (forecasts, 'compact'), (learn, 'compact'),
                         (links, 'append_corrections')]:
        monkeypatch.setattr(module, name, work)

    def slow_compact(*args, budget_s, **kwargs):
        clock[0] += budget_s + overrun
        return {'seconds': budget_s + overrun}
    monkeypatch.setattr(learn, 'compact', slow_compact)

    def reviews(c, sport, now, deadline):
        assert deadline >= clock[0]
        clock[0] = deadline
        return {'added': 0}

    def capture(c, sport, now, deadline):
        remaining = max(0, deadline - clock[0])
        if overrun <= 2:
            assert remaining >= 3.0 - 1e-8, 'upkeep consumed prospective capture time'
        clock[0] = max(clock[0], deadline)
        return {'saved': 0, 'available_seconds': remaining}

    monkeypatch.setattr(learn, 'settle_reviews', reviews)
    monkeypatch.setattr(learn, 'capture', capture)
    out = learn.cycle(sport, '2026-12-11T09:00:00Z', budget_s=20)
    assert 'error' not in out['forecasts']
    if overrun <= 2:
        assert out['forecasts']['available_seconds'] >= 3.0 - 1e-8
        assert clock[0] <= 120.0
    else:
        assert out['forecasts']['available_seconds'] == 0
        assert out['cycle_budget']['capture_starved']
    if overrun == 6 or (overrun == 2 and sport == 'tennis'):
        assert out['reviews']['state'] == 'deferred_cycle_budget'
        assert out['cycle_budget']['deferred_total']['reviews'] == 1
        if sport == 'tennis' and overrun == 6:
            assert out['upkeep']['record_corrections']['state'] == 'deferred_cycle_budget'
        assert out['cycle_budget']['stages']['learning_compact']['seconds'] == 5 + overrun
        second = learn.cycle(sport, '2026-12-11T09:05:00Z', budget_s=20)
        assert second['cycle_budget']['deferred_total']['reviews'] == 2
    if overrun == 2 and sport == 'soccer':
        assert out['cycle_budget']['stages']['reviews']['seconds'] == 1
    assert not out['release_allowed']
