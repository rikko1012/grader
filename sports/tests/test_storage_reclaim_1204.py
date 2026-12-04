import sqlite3
import pytest

from sports import expansion_archive as xa, service


def fragmented(tmp_path):
    path = tmp_path / 'learning #1.db'
    with sqlite3.connect(path) as c:
        c.execute('CREATE TABLE records(id INTEGER PRIMARY KEY, payload TEXT)')
        c.executemany('INSERT INTO records VALUES (?,?)', [(i, 'x'*3000) for i in range(300)])
        c.execute("UPDATE records SET payload=substr(payload,1,400)")
    return path


def rows(path):
    with sqlite3.connect(path) as c:
        assert c.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
        return c.execute('SELECT * FROM records ORDER BY id').fetchall()


def test_repack_releases_fragmented_pages_without_changing_any_row(tmp_path):
    p = fragmented(tmp_path)
    before = rows(p)
    size = xa.live_bytes(p)
    out = xa.reclaim_space(p, size, budget_s=5)
    if out.get('error') == 'no such table: dbstat':
        pytest.skip('This SQLite build lacks dbstat; Linux production/CI covers actual repacking')
    assert out['state'] == 'repacked', out
    assert xa.live_bytes(p) < size * .5
    assert rows(p) == before
    assert xa.reclaim_space(p, size)['state'] == 'not_due'


def test_low_disk_and_no_budget_keep_every_row(tmp_path, monkeypatch):
    p = fragmented(tmp_path)
    before = rows(p)
    assert xa.reclaim_space(p, 1, 0)['state'] == 'not_due'
    monkeypatch.setattr(xa.shutil, 'disk_usage', lambda _: type('D', (), {'free': 0})())
    assert xa.reclaim_space(p, 1)['state'] == 'disk_floor'
    assert rows(p) == before


def test_busy_writer_defers_without_changing_rows(tmp_path):
    p = fragmented(tmp_path)
    before = rows(p)
    c = sqlite3.connect(p)
    try:
        c.execute('BEGIN IMMEDIATE')
        out = xa.reclaim_space(p, 1, 1)
        assert out['state'] == 'deferred', out
    finally:
        c.rollback()
        c.close()
    assert rows(p) == before


def test_expired_deadline_interrupts_safely(tmp_path, monkeypatch):
    p = fragmented(tmp_path)
    before = rows(p)
    ticks = iter([0])
    monkeypatch.setattr(xa.time, 'monotonic', lambda: next(ticks, 100))
    out = xa.reclaim_space(p, 1, .01)
    assert out['state'] == 'deferred', out
    assert rows(p) == before


def test_capture_cap_alert_survives_later_storage_drop():
    o = {'flags': {}, 'feeds': {}, 'scheduler': {}, 'service': {'requests': 0, 'rejected_busy': 0, 'errors_5xx': 0},
         'db_pool': {}, 'expansion_learning': {'tennis': {'enabled': True, 'report': {
        'at': '2026-12-04T05:13:11Z', 'forecasts': {'saved': 0, 'reason': 'storage_full'},
        'storage': {'learning': {'live_mb': 99, 'cap_mb': 100, 'full': False}}}}}}
    assert any(a['code'] == 'expansion_capture_storage_full' and a['detail']['sport'] == 'tennis'
               for a in service.alerts(o))
