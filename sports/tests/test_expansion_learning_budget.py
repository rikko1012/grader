"""Busy upkeep must not starve prospective records on every scheduled run."""
import pytest

from sports import expansion_learning as learn, expansion_forecasts as forecasts
from sports import expansion_record_links as links


@pytest.mark.parametrize('sport', ['soccer', 'tennis'])
def test_full_upkeep_budgets_leave_capture_time(tmp_path, monkeypatch, sport):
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

    def reviews(c, sport, now, deadline):
        assert deadline >= clock[0]
        clock[0] = deadline
        return {'added': 0}

    def capture(c, sport, now, deadline):
        remaining = deadline - clock[0]
        assert remaining >= 3.0 - 1e-8, 'upkeep consumed prospective capture time'
        clock[0] = deadline
        return {'saved': 0, 'available_seconds': remaining}

    monkeypatch.setattr(learn, 'settle_reviews', reviews)
    monkeypatch.setattr(learn, 'capture', capture)
    out = learn.cycle(sport, '2026-12-11T09:00:00Z', budget_s=20)
    assert 'error' not in out['forecasts']
    assert out['forecasts']['available_seconds'] >= 3.0 - 1e-8
    assert clock[0] <= 120.0
    assert not out['release_allowed']
