"""Sealed forecast files remain usable by plain SQLite, even after disabling the writer."""
import json
import sqlite3
from contextlib import closing
from datetime import timedelta

import pytest

from sports.new_sports import forecast, receipt_archive as ra, receipt_packing, shadow
from sports.tests.test_physical_evidence_1221 import START, market


def populate(root, *, unique_after=999, count=121):
    path = root / forecast.DB_NAME
    samples = [market(s)[0] for s in ('cbb', 'nhl', 'mlb')]
    with closing(forecast._connect(path)) as con, closing(shadow._ledger(root / shadow.LEDGER)) as led:
        for i in range(count):
            r = samples[i % len(samples)]
            r['offer_id'] = r['quote']['offer_id'] = r['shadow']['offer']['offer_id'] = str(i)
            if i >= unique_after:
                r['prior'][0]['population_fingerprint']['count'] = 10000 + i
            r['detail'] = 'Café · plain text' if i % 7 == 0 else 'same'
            payload = json.dumps(r, ensure_ascii=False, separators=(',', ':'), sort_keys=i % 17 != 0)
            key = (r['sport'], r['platform'], str(i), r['event_id'], r['player_id'], r['market'], r['period'], r['line'])
            con.execute('INSERT INTO forecasts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (str(i), r['version'], *key, r['forecast_at'], r['start_at'], r['inputs_hash'], 'ok', payload))
            qkey = shadow.queue_key(*key, r['quote']['sides'])
            led.execute('INSERT INTO settle_queue VALUES(?,?,?,?,?,1)', (qkey, i+1, r['start_at'], r['start_at'], 1))
        shadow._set_cursor(led, 'settle_rowid', count)
        con.commit()
        return con.execute('SELECT rowid,* FROM forecasts ORDER BY rowid').fetchall()


def seal(root, n=120):
    result = ra.rotate(root, 'forecasts', max_rows=n, now=START + timedelta(days=21))
    assert result['status'] == 'archived' and result['rows'] == n
    return ra.archive_dir(root) / ra.segments(root)[-1]['file']


def test_native_segment_and_rollback_preserve_bytes_and_indexes(tmp_path, monkeypatch):
    before = populate(tmp_path, count=241)
    path = tmp_path / forecast.DB_NAME
    monkeypatch.setenv('NS_PACK_FORECAST_ARCHIVE_1221', '1')
    compact = seal(tmp_path)
    monkeypatch.setenv('NS_PACK_FORECAST_ARCHIVE_1221', '0')
    plain = seal(tmp_path)
    assert compact.stat().st_size <= sum(len(row[-1]) for row in before[:120]) * .96
    assert compact.stat().st_size < plain.stat().st_size
    for file, kind, offset in ((compact, 'view', 0), (plain, 'table', 120)):
        with closing(sqlite3.connect(file.as_uri() + '?mode=ro&immutable=1', uri=True)) as con:
            assert con.execute("SELECT type FROM sqlite_master WHERE name='seg_rows'").fetchone()[0] == kind
            assert con.execute('SELECT * FROM seg_rows ORDER BY _rowid').fetchall() == before[offset:offset + 120]
            assert con.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
            sql = 'SELECT payload FROM seg_rows WHERE id=?'
            assert 'rows_i0' in str(con.execute('EXPLAIN QUERY PLAN ' + sql, ('22',)).fetchall())
            assert con.execute(sql, (str(offset+1),)).fetchone() == (before[offset+1][-1],)
            sql = 'SELECT _rowid,id,payload FROM seg_rows WHERE _rowid>? AND sport=? ORDER BY _rowid LIMIT 10'
            plan = str(con.execute('EXPLAIN QUERY PLAN ' + sql, (offset, 'nhl')).fetchall())
            assert 'INTEGER PRIMARY KEY' in plan and 'TEMP B-TREE' not in plan
    assert not ra.verify(tmp_path)
    assert [f['id'] for f in ra.forecast_receipts(path)] == [r[1] for r in before]
    assert [ra.forecast_payload(path, r[0]) for r in before] == [r[-1] for r in before]


@pytest.mark.parametrize('case', ['no_repeats', 'sample_not_representative', 'writer_error', 'mismatch'])
def test_aborted_trial_reverts_to_original_table(tmp_path, monkeypatch, case):
    monkeypatch.setenv('NS_PACK_FORECAST_ARCHIVE_1221', '1')
    monkeypatch.setenv('NS_PACK_FORECAST_SHARED_1222', '0')             # the Dec 21 layout; the Dec 22 one is tested below
    before = populate(tmp_path, unique_after={'no_repeats': 0, 'sample_not_representative': 48}.get(case, 999))
    write = receipt_packing._write
    attempts = []

    def attempt(seg, *args):
        attempts.append(True)
        result = write(seg, *args)
        if case == 'writer_error':
            raise sqlite3.OperationalError('simulated writer failure')
        if case == 'mismatch':
            seg.execute("UPDATE evidence SET body='wrong'")
        return result

    monkeypatch.setattr(receipt_packing, '_write', attempt)
    file = seal(tmp_path)
    assert bool(attempts) == (case != 'no_repeats')
    with closing(ra._seg_ro(file)) as con:
        assert ra._names(con) == {'seg_rows'}
        assert con.execute('SELECT * FROM seg_rows ORDER BY _rowid').fetchall() == before[:-1]
    assert not ra.verify(tmp_path)


def layout(file):
    with closing(ra._seg_ro(file)) as con:
        return ra._names(con), con.execute('SELECT * FROM seg_rows ORDER BY _rowid').fetchall()


def test_shared_layout_is_smaller_and_reads_back_byte_for_byte(tmp_path, monkeypatch):
    before = populate(tmp_path, count=241)                              # every 17th payload has its keys in another order
    file = seal(tmp_path)
    monkeypatch.setenv('NS_PACK_FORECAST_SHARED_1222', '0')
    older = seal(tmp_path)
    assert file.stat().st_size < older.stat().st_size                    # only three different receipts here; real ones share more
    names, rows = layout(file)
    assert {'evidence', 'packed'} <= names and rows == before[:120]
    with closing(sqlite3.connect(file)) as con:                         # some rows whole, the others in parts
        assert 0 < con.execute('SELECT COUNT(*) FROM packed WHERE p1 IS NULL').fetchone()[0] < 60
    path = tmp_path / forecast.DB_NAME
    assert not ra.verify(tmp_path)
    assert [ra.forecast_payload(path, r[0]) for r in before] == [r[-1] for r in before]


@pytest.mark.parametrize('case', ['writer_error', 'mismatch', 'too_big'])
def test_shared_layout_that_fails_leaves_the_older_one(tmp_path, monkeypatch, case):
    before = populate(tmp_path)
    write = receipt_packing._write_shared

    def attempt(seg, *args):
        packed, chars = write(seg, *args)
        if case == 'writer_error':
            raise sqlite3.OperationalError('simulated writer failure')
        if case == 'mismatch':
            seg.execute("UPDATE evidence SET body='wrong' WHERE k=0")
        return packed, chars if case != 'too_big' else 1000
    monkeypatch.setattr(receipt_packing, '_write_shared', attempt)
    file = seal(tmp_path)
    assert layout(file)[1] == before[:120] and not ra.verify(tmp_path)
    with closing(sqlite3.connect(file)) as con:
        assert 'p1' not in [r[1] for r in con.execute('PRAGMA table_info(packed)')]


@pytest.mark.parametrize('text', ['', '{}', ',"inputs":[', ',"inputs_hash":,"inputs":[,"pmf":[,"prior":[', 'x' + ''.join(receipt_packing.CUTS) + '\u00e9'])
def test_a_payload_is_the_sum_of_its_parts(text):
    parts = receipt_packing._parts(text)
    assert parts is None or (''.join(parts) == text and len(parts) == len(receipt_packing.CUTS) + 1)
    assert receipt_packing._parts(None) is None


def test_modified_sealed_dictionary_never_commits(tmp_path, monkeypatch):
    before = populate(tmp_path)
    monkeypatch.setenv('NS_PACK_FORECAST_ARCHIVE_1221', '1')

    def corrupt(step):
        if step == 'segment_renamed':
            segment, = (ra.archive_dir(tmp_path) / 'forecasts').glob('*.sqlite')
            with closing(sqlite3.connect(segment)) as con, con:
                con.execute("UPDATE evidence SET body='wrong'")

    monkeypatch.setattr(ra, '_step', corrupt)
    report = ra.rotate(tmp_path, 'forecasts', now=START + timedelta(days=21))
    assert report['status'] == 'segment_mismatch'
    assert not ra.segments(tmp_path)
    with closing(ra._ro(tmp_path / forecast.DB_NAME)) as con:
        assert con.execute('SELECT rowid,* FROM forecasts ORDER BY rowid').fetchall() == before
