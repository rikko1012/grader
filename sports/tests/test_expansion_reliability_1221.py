"""Real local stores only. Regressions for the December record cold-start / retry alerts."""
import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor

import pytest

from sports import expansion_archive as xa, expansion_record_links as rl, expansion_settle as es
from sports import expansion_forecasts as fc, service
from sports.tests.test_tennis_record_1203 import (
    _split_match, _seed, _catalogs, _raw_counts, _f, NOW, LOW, TOUR, P_LOW, P_TOUR,
)


@pytest.fixture(autouse=True)
def stores(tmp_path, monkeypatch):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path / 'expansion'))
    monkeypatch.setenv('SCOUT_TENNIS_ENABLED', '1')
    monkeypatch.setenv('SCOUT_SOCCER_ENABLED', '1')
    for key in ('_RECORD', '_RECORD_DONE', '_RECORD_REV', '_RECORD_SOURCE'):
        monkeypatch.setattr(es, key, {})
    monkeypatch.setattr(es, '_RECORD_BUSY', set())
    monkeypatch.setattr(rl, 'PAGE_SIZE', 2)
    monkeypatch.setattr(rl.shutil, 'disk_usage', lambda p: SimpleNamespace(free=4 * 1024**3))


def _response():
    return es.http_record(SimpleNamespace(query={'sport': 'tennis'}))


def test_relink_pages_resume_after_interruption_and_cross_boundary(monkeypatch, tmp_path):
    _split_match()
    _catalogs(tmp_path)
    _seed([(_f('same', TOUR, P_TOUR, 'underdog', 'u-1', .62, 'over', made=NOW), 6)])
    with monkeypatch.context() as patch:
        ticks = iter((0, 0, 2))
        patch.setattr(rl, 'time', SimpleNamespace(monotonic=lambda: next(ticks)))
        report = rl.append_corrections('tennis', NOW, budget_s=1)
    assert report['state'] == 'budget' and report['through_rowid'] == 2 and report['target_rowid'] == 3
    with closing(fc.connect('tennis')) as c:
        assert c.execute('SELECT count(*) FROM record_corrections_runs').fetchone()[0] == 0
        assert c.execute('SELECT count(*) FROM record_corrections').fetchone()[0] == 0

    # Append during the interruption. Keep both aliases when an unrelated
    # platform reuses a numeric offer id. Include a final partial page.
    _seed([(_f('next', LOW, P_LOW, 'prizepicks', 'u-1', .62, 'under'), 4),
           (_f('last', LOW, P_LOW, 'underdog', 'u-2', .61, 'over'), 7)])
    before = _raw_counts()
    report = rl.append_corrections('tennis', NOW)
    assert report['state'] == 'ok' and report['forecasts'] == 5
    assert report['added'] == {'offer_relink': 1, 'identity_link': 1, 'identity_unlink': 0}
    with closing(fc.connect('tennis')) as c:
        indexed = rl._correction_rows(c, 'tennis', float('inf'))[0]
        truth = c.execute(f'SELECT {rl._FIELDS} FROM forecasts ORDER BY rowid').fetchall()
        assert list(map(tuple, indexed)) == list(map(tuple, truth))
        assert rl.relinks(indexed) == rl.relinks(truth)
    assert _raw_counts() == before
    assert es.record('tennis') == es._record_in_memory('tennis')
    assert not any(rl.append_corrections('tennis', NOW, force=True)['added'].values())
    _seed([(_f('back', LOW, P_LOW, 'underdog', 'u-1', .67, 'under', made='2026-12-01T10:00:00Z'), 4)])
    assert rl.append_corrections('tennis', NOW, force=True)['added']['offer_relink'] == 1
    assert es.record('tennis') == es._record_in_memory('tennis')


@pytest.mark.parametrize('kind', ['hard_limit', 'disk_floor', 'disabled'])
def test_no_index_under_pressure(tmp_path, monkeypatch, kind):
    _split_match()
    _catalogs(tmp_path)
    if kind == 'hard_limit':
        monkeypatch.setattr(fc, 'HARD_BYTES', 1)
    if kind == 'disk_floor':
        monkeypatch.setattr(rl.shutil, 'disk_usage', lambda p: SimpleNamespace(free=0))
    if kind == 'disabled':
        monkeypatch.setenv('SPORTS_RECORD_PAGES_1221', '0')
    assert rl.append_corrections('tennis', NOW)['added']['identity_link'] == 1
    with closing(fc.connect('tennis')) as c:
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='record_inputs_v1'").fetchall()


def test_warm_before_expiry_one_reader_stale_and_failed_rebuilds_never_return(monkeypatch):
    _split_match()
    now, start, proceed = [0], threading.Event(), threading.Event()
    monkeypatch.setattr(es, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(es, 'RECORD_WAIT_S', .01)
    calls = []
    def blocked(sport):
        calls.append(sport)
        if len(calls) > 1:
            start.set()
            proceed.wait(3)
        return {'forecasts': len(calls)}
    monkeypatch.setattr(es, 'record', blocked)
    warm = lambda: es._record_response('tennis', warm=True)
    warm()
    assert _response() == (200, {'sport': 'tennis', 'forecasts': 1})
    now[0] = es.RECORD_TTL * .9
    with ThreadPoolExecutor(2) as pool:
        fut = pool.submit(warm)
        assert start.wait(2)
        assert warm() is None
        assert _response()[1]['forecasts'] == 1
        now[0] = es.RECORD_TTL + 1
        assert _response()[0] == 503
        proceed.set()
        assert fut.result()[0] == 200
    assert _response()[1]['forecasts'] == 2 and calls == ['tennis', 'tennis']


def test_warm_respects_store_and_updates_on_new_review_or_identity_correction(monkeypatch, tmp_path):
    _split_match()
    _catalogs(tmp_path)
    assert es._record_response('soccer', warm=True) is None
    assert not (tmp_path / 'expansion' / 'soccer').exists()
    es._record_response('tennis', warm=True)
    assert _response()[1]['forecasts'] == 2
    assert rl.append_corrections('tennis', NOW)['added']['identity_link'] == 1
    assert _response()[1]['forecasts'] == 1
    previous = _response()
    with closing(fc.connect('tennis')) as c:
        c.execute("INSERT INTO reviews VALUES ('correction','pp1',?,?)", (NOW, '{"actual":1,"outcome":"under"}'))
        c.commit()
    assert _response() != previous
    assert _response() == (200, {'sport': 'tennis', **es.record('tennis')})
    monkeypatch.setenv('SOCCER_TENNIS_RECORD_DEDUPE', '0')
    assert _response()[1]['forecasts'] == 2
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path / 'other'))
    assert _response()[1]['forecasts'] == 0


def test_warmer_disabled_or_missing_index_and_start_only_once(monkeypatch):
    _split_match()
    with closing(fc.connect('tennis')) as c:
        c.execute('DROP INDEX reviews_forecast')
    monkeypatch.setattr(es, 'record', lambda sport: pytest.fail('legacy record unexpectedly started'))
    assert es._record_response('tennis', warm=True) is None
    threads = []
    monkeypatch.setattr(service, '_WARM_STARTED', False)
    monkeypatch.setattr(service, 'threading', SimpleNamespace(Thread=lambda **kw: SimpleNamespace(start=lambda: threads.append(kw))))
    monkeypatch.setenv('SPORTS_RECORD_WARM_1221', '0')
    service.start_record_warmer()
    assert not threads
    monkeypatch.setenv('SPORTS_RECORD_WARM_1221', '1')
    service.start_record_warmer()
    service.start_record_warmer()
    assert len(threads) == 1 and threads[0]['daemon']


def test_learning_repack_backoff_is_bounded_and_never_changes_records(tmp_path, monkeypatch):
    path = tmp_path / 'learning.db'
    with closing(sqlite3.connect(path)) as c:
        c.execute('CREATE TABLE x(id INTEGER PRIMARY KEY, val TEXT)')
        c.executemany('INSERT INTO x VALUES (?, ?)', ((i, 'a'*3400) for i in range(300)))
        c.commit()
        before = c.execute('SELECT * FROM x ORDER BY id').fetchall()
    size = xa.live_bytes(path)
    # Windows CPython may omit dbstat. Supply only its 10.35% fragmentation
    # reading in that case; the vacuum, guard, metadata and rows remain real.
    class TestConnection(sqlite3.Connection):
        def execute(self, sql, *args):
            try:
                return super().execute(sql, *args)
            except sqlite3.OperationalError as exc:
                if 'no such table: dbstat' not in str(exc):
                    raise
                return super().execute('SELECT 118075392,12217738')
    monkeypatch.setattr(xa, 'sqlite3', SimpleNamespace(connect=TestConnection, Error=sqlite3.Error))
    result = xa.reclaim_space(path, size)
    assert result['state'] == 'repacked'
    assert xa.reclaim_space(path, size)['state'] == 'recent_low_yield'
    assert xa.reclaim_space(path, size / 2)['state'] == 'repacked'
    real = xa.time.time()
    monkeypatch.setattr(xa.time, 'time', lambda: real + 3601)
    assert xa.reclaim_space(path, size)['state'] == 'repacked'
    with closing(sqlite3.connect(path)) as c:
        assert c.execute('SELECT * FROM x ORDER BY id').fetchall() == before


def test_a_misrouted_store_is_never_held_in_the_cache():
    _split_match()
    assert _response()[0] == 200
    with closing(fc.connect('tennis')) as c:
        c.execute("UPDATE owner SET sport='soccer'")
        c.commit()
    assert _response() == (503, {'error': 'record_wrong_store', 'sport': 'tennis'})


def test_late_review_during_scan_does_not_publish_old_result(monkeypatch):
    _split_match()
    real = es.record
    def update_during_scan(sport):
        result = real(sport)
        with closing(fc.connect(sport)) as c:
            c.execute("INSERT INTO reviews VALUES ('newer','pp1',?,?)", (NOW, '{"actual":3,"outcome":"under"}'))
            c.commit()
        return result
    monkeypatch.setattr(es, 'record', update_during_scan)
    assert _response()[0] == 503
    assert not es._RECORD
    monkeypatch.setattr(es, 'record', real)
    assert _response()[1] == {'sport': 'tennis', **real('tennis')}
