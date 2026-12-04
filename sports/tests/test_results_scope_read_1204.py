"""Skip needless history reads, never change which settled forecasts are scored."""
from types import SimpleNamespace

from sports import results_public as rp, snapshots, settlement
from sports.model import shown
from sports.tests import helpers as h


def test_only_preexisting_eligible_scopes_reach_all_shown_stores(monkeypatch):
    fcs = {name: h.forecast(scope=scope, league=league) for name, scope, league in (
        ('full', 'full_game', 'nba'), ('half', 'first_half', 'nba'),
        ('quarter', 'first_quarter', 'nba'), ('other', 'full_game', 'nfl'))}
    s = SimpleNamespace(platform='prizepicks', offer_id='o', status='win', source_value=24., settled_at=h.T0)
    monkeypatch.setattr(snapshots, 'settled_forecast_links', lambda con, setts: ({('prizepicks', 'o'): list(fcs)}, fcs))
    monkeypatch.setattr(settlement, 'at_line', lambda *a: ('win', 'over'))
    calls = []
    def read(ids):
        calls.append(list(ids))
        return {}
    monkeypatch.setattr(shown, 'get_many', read)
    monkeypatch.setattr(shown, 'fallback_many', read)
    monkeypatch.setattr(shown, 'as_shown_many', read)
    rows = rp._rows_from(None, 'nba', [s])
    assert [r['forecast_id'] for r in rows] == ['full']
    assert calls == [['full'], ['full'], ['full']]
    assert rows[0]['actual'] == 24.
    assert rows[0]['p_over'] == fcs['full'].p_over
