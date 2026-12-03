"""Dota integration (claude/dota-integ-1203 = fantasy cohort + cohort c2 on main): one pass child with BOTH flags on.

What must hold: cohort 1 writes exactly what it writes with every flag off; c2 and fantasy each write their own journal in the
same pass; neither starves the other (c2 runs first and never raises; a fantasy failure, even its memory guard, cannot undo
c2's rows; a c2 failure never stops fantasy); status.json carries both blocks. No network, no database."""
import json
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import dota_capture as cap
import dota_cohort2 as c2
import dota_fantasy as F
import dota_forecast_worker as w
from tests.test_dota_fantasy import FANTASY, _lh_rows
from tests.test_dota_forecast_worker import capture, fixture, maps, state  # noqa: F401
from tests.test_dota_forecast_worker import journal, heavy_lock  # noqa: F401  (autouse fixtures)

C2_FLAG = 'SCOUT_DOTA_FORECAST_C2'


def _bodies(journal_dir, name):
    p = journal_dir / name
    if not p.exists():
        return []
    con = sqlite3.connect(str(p))
    try:
        return [json.loads(r[0]) for r in con.execute('SELECT body FROM forecasts ORDER BY made_at, id')]
    finally:
        con.close()


def _pass(m, now, reads):
    return w.run_pass(read_maps_fn=lambda: m, read_fixtures_fn=lambda: [fixture()], now_fn=lambda: now.timestamp(),
                      read_lh_fn=lambda: reads.append(1) or _lh_rows(m))


@pytest.fixture
def both(monkeypatch, tmp_path):
    """A captured kills offer + an Underdog fantasy offer, a fitted c2 bundle, both flags on, a fixed clock."""
    fixed = (datetime.now(timezone.utc) + timedelta(minutes=5)).replace(microsecond=0)
    d = tmp_path / 'both'
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(d))
    monkeypatch.setenv('SCOUT_DOTA_FORECAST_JOB', '1')
    monkeypatch.setattr(w, 'admission', lambda reserve: {'allowed': True})
    monkeypatch.setattr(w, 'now_iso', lambda: (fixed - timedelta(seconds=30)).isoformat())
    monkeypatch.setattr(c2, 'now_iso', lambda: (fixed - timedelta(seconds=30)).isoformat())
    capture([state(), state(**FANTASY)])
    shutil.copytree(d, tmp_path / 'off')             # the same capture for a flags-off pass (before any c2 file exists)
    m = maps()
    monkeypatch.setenv(C2_FLAG, '1')
    assert c2.run_fit(read_maps_fn=lambda: m).get('fit', {}).get('artifact_id')
    monkeypatch.setenv(F.FLAG, '1')
    return d, m, fixed


def test_both_flags_on_one_pass_writes_all_three_journals_and_cohort1_is_unchanged(monkeypatch, tmp_path, both):
    d, m, fixed = both
    off_dir = tmp_path / 'off'                       # the same capture, every new flag off (main's behaviour)
    reads = []
    st = _pass(m, fixed, reads)
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(off_dir))
    monkeypatch.delenv(C2_FLAG)
    monkeypatch.delenv(F.FLAG)
    off = _pass(m, fixed, [])
    assert 'c2' not in off and 'fantasy' not in off and not (off_dir / 'fantasy.db').exists()
    assert not (off_dir / 'forecasts_c2.db').exists()

    one_on, one_off = _bodies(d, 'forecasts.db'), _bodies(off_dir, 'forecasts.db')
    assert len(one_off) == 1 and [json.dumps(b, sort_keys=True) for b in one_on] == [json.dumps(b, sort_keys=True) for b in one_off]
    assert st['written'] == off['written'] == 1 and st['excluded'] == off['excluded'] and not st['errors'], st
    assert st['model_version'] == off['model_version'] == 'dota-lane-2+9338c51d5391'
    # c2: the kills offer (fantasy is not a c2 stat); fantasy: the Underdog fantasy line; one last-hit read
    assert st['c2']['written'] == 1 and st['c2']['excluded'] == {'unsupported_stat': 1} and not st['c2']['errors'], st['c2']
    assert st['fantasy']['written'] == 1 and not st['fantasy']['errors'], st['fantasy']
    assert reads == [1]
    two, fan = _bodies(d, 'forecasts_c2.db'), _bodies(d, 'fantasy.db')
    assert [b['identity']['model_version'] for b in two] == [c2.model_version()]
    assert [b['identity']['model_version'] for b in fan] == [st['fantasy']['model_version']]
    assert fan[0]['identity']['model_version'] == F.model_version(w.model_version())
    monkeypatch.setenv('DOTA_FORECAST_DIR', str(d))
    monkeypatch.setenv(C2_FLAG, '1')
    monkeypatch.setenv(F.FLAG, '1')
    status = w.status_doc(w.Capture(), {})
    assert status['c2']['forecasts']['total'] == 1 and status['fantasy']['total'] == 1


def test_a_c2_failure_never_stops_fantasy(monkeypatch, both):
    d, m, fixed = both
    monkeypatch.setattr(c2, 'load_bundle', lambda: (_ for _ in ()).throw(RuntimeError('c2 boom')))
    st = _pass(m, fixed, [])
    assert st['written'] == 1 and not st['errors'] and 'failed' not in st, st
    assert st['c2']['errors'] == {'RuntimeError': 1} and st['c2']['written'] == 0
    assert st['fantasy']['written'] == 1 and len(_bodies(d, 'fantasy.db')) == 1


def test_a_fantasy_failure_never_touches_c2_or_cohort1(monkeypatch, both):
    d, m, fixed = both
    monkeypatch.setattr(F, 'project', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('fantasy boom')))
    st = _pass(m, fixed, [])
    assert st['written'] == 1 and not st['errors'] and 'withdrawn' not in st and 'failed' not in st, st
    assert st['c2']['written'] == 1 and len(_bodies(d, 'forecasts_c2.db')) == 1
    assert st['fantasy']['errors'] == {'fantasy_offer:RuntimeError': 1} and _bodies(d, 'fantasy.db') == []


def test_a_fantasy_memory_stop_comes_after_c2_has_written(monkeypatch, both):
    """The fantasy cohort re-raises MemoryError (its _guard stops the pass child above the RSS cap). c2 runs before it, so a
    fantasy memory stop can never starve c2: c2's rows are already in forecasts_c2.db."""
    d, m, fixed = both
    monkeypatch.setattr(w, '_fantasy_pass', lambda *a, **k: (_ for _ in ()).throw(MemoryError('resident above cap')))
    st = _pass(m, fixed, [])
    assert st['failed'] and st['errors'] == {'MemoryError': 1}, st
    assert st['written'] == 1 and st['c2']['written'] == 1 and len(_bodies(d, 'forecasts_c2.db')) == 1
    assert _bodies(d, 'fantasy.db') == []
