"""dota-grading-1203 review fixes on the worker <-> display seam: a forecast whose roster changed or whose offer the worker no
longer forecasts is never left on the member display; a rescheduled match gets a forecast for its new start; the display checks
the row's CURRENT start. Worker helpers of tests/test_dota_forecast_worker (synthetic maps / fixture; no network, no database)."""
import copy
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest

import dota_capture as cap
import dota_estimates as est
import dota_forecast_worker as w
from tests.test_dota_forecast_worker import NOW, START, capture, fixture, forecasts, journal, run, state  # noqa: F401


@pytest.fixture(autouse=True)
def show(monkeypatch, tmp_path):
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_SHOW', '1')
    monkeypatch.setenv('DOTA_RELEASE_DIR', str(tmp_path / 'release'))
    monkeypatch.setenv('DOTA_HEAVY_LOCK', str(tmp_path / 'heavy.lock'))
    est.reset()
    yield
    est.reset()


def _row(s, start=None):
    """The member board row of a captured state (the parts estimate_for reads)."""
    return {'offer': {'platform': s['platform'], 'offer_id': s['offer_key'], 'revision': s['revision'], 'line': s['line'],
                      'over': {'offered': s['sides']['over']['offered']}, 'under': {'offered': s['sides']['under']['offered']}},
            'event': {'id': s['event_id'], 'start_utc': (start or s['start_utc'])}, 'player': {'id': s['player_id']},
            'market': {'stat': s['stat'], 'period': s['scope']}}


def _shown(s, start=None):
    index, stats = est.load(w.cap.journal_dir() / 'forecasts.db')
    assert stats['errors'] == 0, stats
    return est.estimate_for(_row(s, start), index), index, stats


def _swap(f, old, new_id, **extra):
    f = copy.deepcopy(f)
    for p in f['players']:
        if p['player_id'] == old:
            p.update(player_id=new_id, nickname=str(new_id), current_nickname=str(new_id), past_nicknames=[str(new_id)], **extra)
    return f


def _partners():
    con = w.forecasts_db()
    rows = [(json.loads(b)['lane']['partners']) for (b,) in con.execute('SELECT body FROM card_facts ORDER BY made_at')]
    con.close()
    return rows


def test_a_roster_change_writes_a_new_forecast_and_a_removed_player_withdraws_the_old_one():
    """Reviewer reproduction (dota_estimates major 1): pass 1 forecasts with partner 15; pass 2 (15 replaced by stand-in 16)
    used to be held by the 1 h gap ('recent'), leaving the old roster's chances on the card; pass 3 (player 11 left the lineup)
    used to exclude the offer but keep showing the pass-1 forecast."""
    s = state()
    capture([s])
    assert run()['written'] == 1
    e1, *_ = _shown(s)
    assert e1 and e1['lane']['partners'][0]['nickname'] == '15'
    f2 = _swap(fixture(), 15, 16, stand_in=True)
    capture([s])
    st2 = run(f=f2)
    assert st2['written'] == 1 and not st2['skipped'], st2           # a changed lineup is never held by the gap
    e2, *_ = _shown(s)
    assert e2['lane']['partners'][0]['nickname'] == '16' and e2['made_at'] > e1['made_at']
    f3 = _swap(f2, 11, 17)
    capture([s])
    st3 = run(f=f3)
    assert st3['excluded'] == {'identity_unmatched': 1} and st3['withdrawn'] == 1, st3
    e3, index, stats = _shown(s)
    assert e3 is None and index == {} and stats['withdrawn'] == 1
    st4 = run(f=f3)                                                   # still excluded: no second mark for the same forecast
    assert 'withdrawn' not in st4
    con = w.forecasts_db()
    assert con.execute('SELECT count(*) FROM withdrawals').fetchone()[0] == 1
    assert con.execute('SELECT count(*) FROM forecasts').fetchone()[0] == 2           # the frozen forecasts stay for evaluation
    for sql in ('UPDATE withdrawals SET reason=1', 'DELETE FROM withdrawals'):
        with pytest.raises(sqlite3.DatabaseError):
            with con:
                con.execute(sql)
    con.close()
    # the player is back: a new forecast after the mark shows again
    capture([s])
    assert run(f=f2)['written'] == 1
    e5, *_ = _shown(s)
    assert e5 is not None


def test_same_lineup_changed_inputs_are_still_rate_limited():
    s = state()
    capture([s])
    run()
    con = w.forecasts_db()
    doc = forecasts()[-1]
    doc2 = dict(doc, inputs_digest='other', id='x2')
    assert w.write_forecast(con, doc2) == 'recent'
    lineup = copy.deepcopy(doc)
    lineup['inputs']['lineup'] = lineup['inputs']['lineup'][:-1]
    assert w.write_forecast(con, dict(lineup, inputs_digest='other2', id='x3')) == 'written'
    con.close()


def test_a_rescheduled_match_gets_a_forecast_for_its_new_start_and_the_display_uses_the_current_start():
    """Reviewer minor (identity lens 3): the start is not in the offer revision. The old index dropped the forecast once the OLD
    start passed, and the worker answered 'unchanged' forever (same inputs digest)."""
    s = state()
    capture([s])
    run()
    later = START + timedelta(hours=2)
    s2 = state(start=later)                                          # same revision, same inputs, start moved two hours later
    assert s2['revision'] == s['revision']
    f2 = fixture()
    f2['started_at'] = f2['series_started_at'] = later.isoformat()  # DLTV moved the series too (identity checks the start)
    capture([s2])
    st = run(f=f2)
    assert st['written'] == 1, st
    rows = forecasts()
    assert [r['start_utc'] for r in rows] == [START.isoformat(), later.isoformat()]
    # the display follows the row's current start, not the frozen one
    index, _ = est.load(w.cap.journal_dir() / 'forecasts.db', now=START + timedelta(minutes=30))
    assert est.estimate_for(_row(s2), index, now=START + timedelta(minutes=30)) is not None
    assert est.estimate_for(_row(s2), index, now=later + timedelta(seconds=1)) is None        # started: hidden
    # a forecast made at or after the row's current start is never shown (start moved earlier)
    early = (NOW - timedelta(minutes=1)).isoformat()
    assert est.estimate_for(_row(s2, start=early), index, now=NOW - timedelta(minutes=2)) is None


def test_the_display_hides_a_row_whose_match_started_even_without_a_reload():
    s = state()
    capture([s])
    run()
    e, index, _ = _shown(s)
    assert e is not None
    assert est.estimate_for(_row(s), index, now=START + timedelta(seconds=1)) is None
