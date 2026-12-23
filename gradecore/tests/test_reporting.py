import sqlite3
import pytest
from gradecore.capture import capture
from gradecore.reporting import comparisons
from gradecore.release import readiness
from gradecore.tests.test_capture import source


def test_comparisons_are_bounded_readonly_and_sport_isolated(tmp_path, monkeypatch):
    path = tmp_path / 'capture.db'
    assert comparisons(path, 'nba')['state'] == 'awaiting_capture'
    assert not path.exists()
    monkeypatch.setenv('SCOUT_GRADECORE_SHADOW', '1')
    with sqlite3.connect(path) as db:
        for sport in ('cs2', 'lol', 'nba', 'nfl'):
            kind, args = source(sport)
            assert capture(db, kind, *args) == 'captured'
    before = path.read_bytes()
    result = comparisons(path, 'nba', limit=1)
    assert len(result['rows']) == 1
    assert result['release_allowed'] is False
    assert comparisons(path, 'nba', before=result['next_before'])['rows'] == []
    assert path.read_bytes() == before
    with pytest.raises(ValueError): comparisons(path, 'other')


def test_a_version_that_did_better_is_eligible_from_day_one():
    now = '2026-11-01T06:00:00Z'
    history = {'unique_forecasts': 400, 'log_loss_delta': -.01, 'candidate': {'reliability': [{'gap': .01, 'n': 400}]}}
    live = {'started_at': '2026-11-01T00:00:00Z', 'unique_forecasts': 0}
    out = readiness(history, live, now)
    assert out['eligible'] and out['days'] == .25 and out['forecasts'] == 400        # days and counts are information only
    worse = dict(live, unique_forecasts=600, log_loss_delta=.02)                      # it stopped winning: switched back off
    assert not readiness(history, dict(worse, live=True), now)['eligible']
    assert not readiness({}, live, now)['eligible']                                   # nothing compared = nothing claimed
    assert not readiness(history, dict(live, side_balance_pass=False), now)['eligible']
    history['candidate']['reliability'][0]['gap'] = float('nan')
    assert not readiness(history, live, now)['eligible']


def test_a_live_version_does_not_flicker_and_a_tiny_gain_is_no_gain():
    from gradecore import autoswitch as a
    assert not a.choose(False, .002, 20) and a.choose(False, .002, 400)               # 20 results count for a sixth
    assert a.choose(True, .0001, 400) and not a.choose(True, -.0001, 400)             # on until the gain is gone
    assert a.choose(True, None, 0) and not a.choose(False, float('nan'), 50)          # no result changes nothing
    assert a.widen(-.05, [-.06, -.04], 2)[1] > 0 > a.widen(-.05, [-.06, -.04], 60)[1] # two matches are not an edge
    assert a.widen(-.05, None, 1) is None
    assert a.widen(-.3, [-.3, -.3], 3)[1] > 0 > a.widen(-.3, [-.3, -.3], 6)[1]            # three perfect matches, then six
    lo, hi = a.widen(-.05, [-.06, -.04], 400); assert -.0601 < lo < -.06 and -.04 < hi < -.0399     # many: as measured


def test_one_sided_success_cannot_release_both_sides():
    from gradecore.containment import verdict
    from gradecore.tests.test_phase1 import _rows
    rows = _rows(300, .64, .64, be=.5345)
    assert verdict(rows)['verdict'] == 'release'
    for r in rows: r['side'] = 'over'
    assert verdict(rows)['side_balance_pass'] is False
    assert verdict(rows)['verdict'] == 'contain'


def test_opposite_calibration_errors_cannot_cancel_each_other():
    from gradecore.containment import verdict
    from gradecore.tests.test_phase1 import _rows
    rows = _rows(300, .64, .64, be=.5345)
    for r in rows: r['p'] += .08 if r['side'] == 'over' else -.08
    result = verdict(rows)
    assert abs(result['gap']) < .025
    assert result['verdict'] == 'contain' and result['side_balance_pass'] is False
