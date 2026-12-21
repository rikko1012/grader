import pytest
from datetime import timedelta

from lol.center import forecast, learning, store
from lol.tests.test_consolidation import con, _future_world, test_saved_forecast_settles_when_the_series_completes as settle_fixture


def test_evidence_deduplicates_book_lines_and_splits_model_versions(con, tmp_path, monkeypatch):
    settle_fixture(con, tmp_path, monkeypatch)
    original = dict(con.execute('SELECT * FROM lol_forecasts LIMIT 1').fetchone())
    cols = [k for k in original if k != 'id']
    duplicate = dict(original, market_key='other-book-line', platform='prizepicks', model_version='test-next',
                     fit_sha='new-fit', p_over=.7, p_under=.3, p_push=0, model_side='over', side_offered=0)
    con.execute(f"INSERT INTO lol_forecasts ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})", [duplicate[k] for k in cols])
    settlement = dict(con.execute('SELECT * FROM lol_settlements LIMIT 1').fetchone())
    settlement['unit_key'] = f"prizepicks|other-book-line|{duplicate['line']}"
    cols = [k for k in settlement if k != 'id']
    con.execute(f"INSERT INTO lol_settlements ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})", [settlement[k] for k in cols])
    con.commit()
    d = learning.dashboard(con)
    assert d['metrics']['all']['n'] == 2
    assert d['counts']['graded_distinct_player_props'] == 1
    assert d['evidence']['graded_player_markets'] == 1
    assert d['metrics']['model test-next']['n'] == 1
    assert d['metrics']['side not offered']['n'] == 1
    assert 'model test-next offered picks printed 60%+' not in d['metrics']
    offered = d['offered_side']
    assert offered['metrics']['all']['n'] == 1
    assert offered['settled_by_status']['graded'] == 1
    assert 'model test-next' not in offered['metrics']
    assert sum(v['n'] for k, v in offered['metrics'].items() if k.startswith('stat ')) == 1
    con.execute("UPDATE lol_settlements SET status='push' WHERE unit_key LIKE 'prizepicks|other-book-line|%'")
    con.commit()
    updated = learning.dashboard(con)
    assert updated['settled_by_status']['push'] == 1
    assert updated['offered_side']['settled_by_status'].get('push', 0) == 0


def test_member_printed_chance_is_not_no_push_probability(con, tmp_path, monkeypatch):
    settle_fixture(con, tmp_path, monkeypatch)
    con.execute("UPDATE lol_forecasts SET p_over=.6, p_under=.3, p_push=.1, cal_version=NULL, sides=?",
                ('{"higher":{"status":"active","offered":true},"lower":{"status":"active","offered":true}}',))
    con.commit()
    m = learning.dashboard(con)['offered_side']['metrics']['all']
    assert m['mean_p_side'] == .667
    assert m['mean_displayed_p_side'] == .6


def test_server_recheck_rejects_stale_quote_even_if_market_remains_open(con, tmp_path, monkeypatch):
    db, start, _ = _future_world(con, tmp_path, monkeypatch)
    forecast.run(con, db)
    f = con.execute('SELECT * FROM lol_forecasts LIMIT 1').fetchone()
    now = forecast.datetime.now(forecast.timezone.utc)
    con.execute('UPDATE market_state SET last_seen=?', (store.now_iso((now - timedelta(minutes=16)).timestamp()),))
    bad = forecast.slip_check(con, [f['id']], now=now)
    assert any('older than 15 minutes' in r for r in bad['reasons'])
    con.execute('UPDATE market_state SET last_seen=?', (store.now_iso(now.timestamp()),))
    fresh = forecast.slip_check(con, [f['id']], now=now)
    assert not any('line check' in r for r in fresh['reasons'])
    # Freshness never bypasses the existing stake/eligibility rules.
    assert not fresh['eligible']


@pytest.fixture(autouse=True)
def _ga1_rollback(monkeypatch):
    """ga-1 (owner 2026-12-21) opened the evidence gates these tests pin. They now pin the rollback GRADE_ALL_OPEN=0, which
    must restore the 2026-12-20 behaviour exactly; the opened defaults are covered by test_grade_all_1221.py."""
    monkeypatch.setenv("GRADE_ALL_OPEN", "0")
