"""ns-archive-1 (sports/new_sports/receipt_archive.py): lossless sealed-segment archive of the shadow runner's own stores.
Round trip byte-identical through every reader, hot rows stay, a kill at every step recovers with nothing lost or
duplicated, a corrupt segment deletes nothing, the disk reserve refuses, and the runner archives then captures again."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest

from gradecore import new_sports_protocol as proto
from sports.new_sports import forecast as fc, receipt_archive as ra, settle, shadow, store
from sports.tests.test_new_sports_shadow_1211 import NOW, ON, START, build, game, iso, offer

LATER = START + timedelta(days=70)          # every wnba row is closed and old enough; the queue horizon has passed
REPO = Path(__file__).resolve().parents[2]


def _paths(root):
    return root / fc.DB_NAME, root / settle.DB_NAME, root / shadow.LEDGER


def prepare(root):
    """A real shadow history: 2 capture rounds (wnba + one cbb offer that never settles), a final, a later correction."""
    build(root, [offer(f'o{i}', 10.5 + i) for i in range(8)])
    build(root, [offer('c1', 12.5, sport='cbb')], sport='cbb')
    shadow.run(root, env=ON, now=iso(NOW))
    at = NOW + timedelta(hours=2)
    build(root, [offer(f'o{i}', 10.5 + i, revision=f'r2-{i}', observed_at=iso(at - timedelta(minutes=1))) for i in range(8)],
          at=at, history=False)
    build(root, [offer('c1', 12.5, sport='cbb', revision='r2', observed_at=iso(at - timedelta(minutes=1)))], at=at,
          sport='cbb')
    shadow.run(root, env=ON, now=iso(at))
    db = root / 'wnba' / 'history.db'
    final = game('p1', 0, pts=19, event='wnba:espn:E1', start=START)
    store.append(db, [final])
    shadow.run(root, env=ON, now=iso(START + timedelta(hours=5)))
    fixed = {**final, 'stats': {**final['stats'], 'pts': 13}, 'observed_at': iso(START + timedelta(days=2)),
             'known_at': iso(START + timedelta(days=2))}
    store.append(db, [fixed])
    shadow.run(root, env=ON, now=iso(START + timedelta(days=3)))
    return root


@pytest.fixture(scope='module')
def prepared(tmp_path_factory):
    return prepare(tmp_path_factory.mktemp('prepared'))


def fresh(prepared, tmp_path):
    root = tmp_path / 'root'
    shutil.copytree(prepared, root)
    return root


def keys(root):
    """Every identity the readers are asked about (taken from the store BEFORE any archiving)."""
    f, s, l = _paths(root)
    with closing(sqlite3.connect(f)) as c:
        n = c.execute('SELECT MAX(rowid) FROM forecasts').fetchone()[0]
    with closing(sqlite3.connect(s)) as c:
        offer_keys = sorted({k for (k,) in c.execute('SELECT offer_key FROM receipts')})
    with closing(sqlite3.connect(l)) as c:
        qkeys = sorted(k for (k,) in c.execute('SELECT qkey FROM settle_queue'))
    return n, offer_keys, qkeys


def snapshot(root, ks):
    """Byte string of everything every reader returns."""
    n, offer_keys, qkeys = ks
    f, s, l = _paths(root)
    receipts = list(ra.forecast_receipts(f))
    chosen, counts = proto.select_captures(receipts)
    out = {'forecasts': receipts,
           'by_rowid': [ra.forecast_payload(f, i) for i in range(1, n + 2)],
           'captures': sorted((json.dumps(k), v['id']) for k, v in chosen.items()), 'capture_counts': counts,
           'settlements': {k: settle.history_of(s, k) for k in offer_keys},
           'queue': {k: ra.queue_row(l, k) for k in qkeys}}
    return json.dumps(out, sort_keys=True).encode()


def live_counts(root):
    f, s, l = _paths(root)
    out = []
    for p, t in ((f, 'forecasts'), (s, 'receipts'), (l, 'settle_queue')):
        with closing(sqlite3.connect(p)) as c:
            out.append(c.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0])
    return out


def drain(root, max_rows=3):
    done = {}
    for st in ('forecasts', 'settlements', 'ledger'):
        while True:
            r = ra.rotate(root, st, now=LATER, max_rows=max_rows)
            assert r['status'] in ('archived', 'nothing_to_archive'), r
            if r['status'] != 'archived':
                break
            done[st] = done.get(st, 0) + r['rows']
    return done


def triggers(root):
    f, s, _ = _paths(root)
    out = set()
    for p in (f, s):
        with closing(sqlite3.connect(p)) as c:
            out |= {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    return out


def archive_files(root):
    return sorted(str(p.relative_to(ra.archive_dir(root))) for p in ra.archive_dir(root).rglob('*') if p.is_file()) \
        if ra.archive_dir(root).exists() else []


def assert_consistent(root):
    segs = ra.segments(root)
    files = [x for x in archive_files(root) if x != ra.MIRROR]
    assert sorted(e['file'].replace('/', os.sep) for e in segs) == sorted(files)      # no orphan, no temp, none missing
    mirror = ra.archive_dir(root) / ra.MIRROR
    if segs:
        lines = [json.loads(x) for x in mirror.read_text().splitlines()]
        assert [e['segment_id'] for e in lines] == [e['segment_id'] for e in segs] or \
            sorted(e['segment_id'] for e in lines) == sorted(e['segment_id'] for e in segs)
    assert ra.verify(root) == []
    assert {'forecasts_no_delete', 'forecasts_no_update', 'receipts_no_delete', 'receipts_no_update'} <= triggers(root)


# ---------------------------------------------------------------- round trip

def test_round_trip_every_reader_is_byte_identical_and_hot_rows_stay(prepared, tmp_path):
    root = fresh(prepared, tmp_path)
    ks = keys(root)
    before = snapshot(root, ks)
    # the read-through readers return exactly what the old live-only reads returned
    f, s, l = _paths(root)
    with closing(sqlite3.connect(f)) as c:
        raw = [{**json.loads(p), 'id': i} for i, p in c.execute('SELECT id, payload FROM forecasts ORDER BY rowid')]
    assert list(ra.forecast_receipts(f)) == raw
    counts0 = live_counts(root)
    done = drain(root)
    assert set(done) == {'forecasts', 'settlements', 'ledger'}                       # every store sealed segments
    assert len(ra.segments(root)) >= 6
    assert snapshot(root, ks) == before                                             # byte-identical after archiving
    assert_consistent(root)
    counts1 = live_counts(root)
    assert all(a < b for a, b in zip(counts1, counts0))
    # hot rows stay live: the never-settled cbb forecasts, their pending queue row and pending receipts, every max rowid
    with closing(sqlite3.connect(f)) as c:
        assert {r[0] for r in c.execute('SELECT sport FROM forecasts')} >= {'cbb'}
        assert c.execute('SELECT MAX(rowid) FROM forecasts').fetchone()[0] == ks[0]
    with closing(sqlite3.connect(l)) as c:
        assert c.execute('SELECT COUNT(*) FROM settle_queue WHERE decided=0').fetchone()[0] >= 1
        assert c.execute("SELECT COUNT(*) FROM settle_queue WHERE decided=0 AND qkey LIKE '%cbb%'").fetchone()[0] >= 1
    with closing(sqlite3.connect(s)) as c:
        pending = c.execute("SELECT COUNT(*) FROM receipts WHERE status='pending' AND offer_key LIKE 'cbb%'").fetchone()[0]
        assert pending >= 1
    # rowids are never reused: a new forecast receipt gets a rowid above every archived one
    assert drain(root) == {}                                                        # idempotent: nothing left to seal


def test_settlement_record_reads_through_the_archive(prepared, tmp_path):
    root = fresh(prepared, tmp_path)
    f, s, l = _paths(root)
    with closing(sqlite3.connect(s)) as c:
        key, payload = c.execute("SELECT offer_key, payload FROM receipts WHERE offer_key LIKE 'wnba%' "
                                 "ORDER BY seq DESC LIMIT 1").fetchone()
    latest = json.loads(payload)
    drain(root)
    with closing(sqlite3.connect(s)) as c:
        assert c.execute('SELECT COUNT(*) FROM receipts WHERE offer_key=?', (key,)).fetchone()[0] == 0   # all archived
    chain = settle.history_of(s, key)
    assert chain[-1]['seq'] == latest['seq']
    body = {k: v for k, v in latest.items() if k not in ('offer_key', 'supersedes', 'seq', 'id')}
    again = {**body, 'settled_at': iso(LATER)}
    assert settle.record(s, again) == 'unchanged'                                   # not a fresh seq-1 receipt
    assert settle.record(s, {**again, 'status': 'pending', 'outcome': None, 'reason': 'no_final_row'}) == 'kept'
    corrected = {**again, 'value': (again.get('value') or 0) + 100}
    assert settle.record(s, corrected) == 'correction'
    chain2 = settle.history_of(s, key)
    assert chain2[:-1] == chain and chain2[-1]['seq'] == latest['seq'] + 1 and chain2[-1]['supersedes'] == chain[-1]['id']
    with pytest.raises(ValueError, match='backdated'):
        settle.record(s, {**body, 'settled_at': iso(START), 'value': 1})


def test_forecasts_are_identical_with_and_without_the_archive(prepared, tmp_path):
    """No forecast input is read from the receipt stores: the same offer forecasts identically before / after."""
    root = fresh(prepared, tmp_path)
    from sports.new_sports import discover, identity
    at = iso(NOW + timedelta(hours=2))
    o = json.loads((root / 'wnba' / 'offers.json').read_text())['offers'][0]
    ev, pl = discover.load(root / 'wnba', at)
    proof = identity.resolve(o, ev, pl, now=at)
    one = fc.forecast_from_history(root, o, proof, forecast_at=at)
    drain(root)
    two = fc.forecast_from_history(root, o, proof, forecast_at=at)
    assert json.dumps(one, sort_keys=True) == json.dumps(two, sort_keys=True)
    assert fc.ARTIFACT_SHA256 == proto.MODEL_ARTIFACT_SHA256                       # forecast.py untouched


def test_runner_settles_a_decided_row_whose_forecast_was_archived(prepared, tmp_path, monkeypatch):
    """A decided queue row inside the recheck horizon re-reads its forecast payload from the segment (not
    no_offer_snapshot), and the unchanged reread writes nothing."""
    root = fresh(prepared, tmp_path)
    ks = keys(root)
    monkeypatch.setattr(ra, 'FORECAST_DAYS', 1)
    monkeypatch.setattr(ra, 'SETTLEMENT_DAYS', 1)
    at = START + timedelta(days=10)                                                # queue rows stay (QUEUE_DAYS 60)
    for st in ('forecasts', 'settlements'):
        while ra.rotate(root, st, now=at, max_rows=50)['status'] == 'archived':
            pass
    f, s, l = _paths(root)
    with closing(sqlite3.connect(l)) as c:
        c.execute('UPDATE settle_queue SET next_due=? WHERE decided=1', (iso(at - timedelta(hours=1)),))
        c.commit()
    with closing(sqlite3.connect(s)) as c:                       # sides whose whole chain is sealed (the table's max
        live = {k for (k,) in c.execute('SELECT offer_key FROM receipts')}    # rowid always stays live)
    wnba = [k for k in ks[1] if k.startswith('wnba') and k not in live]
    assert len(wnba) >= 15
    chains = {k: settle.history_of(s, k) for k in wnba}
    n0 = len(list(ra.forecast_receipts(f)))
    out = shadow.run(root, env=ON, now=iso(at))
    assert out['settle'].get('no_offer_snapshot', 0) == 0 and out['settlements_attempted'] >= 8
    # every wnba side reread from the segment-held forecast: unchanged, never a fresh seq-1 receipt or a correction
    assert {k: settle.history_of(s, k) for k in wnba} == chains
    assert not any(k.startswith(('inserted:win', 'inserted:loss', 'correction')) for k in out['settle'])
    assert out['settle'].get('unchanged:win', 0) + out['settle'].get('unchanged:loss', 0) >= 16
    assert len(list(ra.forecast_receipts(f))) == n0


# ---------------------------------------------------------------- crash safety: a real process kill at every step

STEPS = ('candidates', 'reserve_ok', 'segment_written', 'segment_renamed', 'segment_verified', 'manifest_inserted',
         'rows_deleted', 'committed', 'mirrored')
KILL = """
import os, sys
from datetime import datetime
from sports.new_sports import receipt_archive as ra
step = sys.argv[3]
def hook(name):
    if name == step:
        os._exit(9)
ra._step = hook
ra.rotate(sys.argv[1], sys.argv[2], now=datetime.fromisoformat(sys.argv[4]), max_rows=3)
os._exit(0)
"""


@pytest.mark.parametrize('store_name,step', [('forecasts', s) for s in STEPS] +
                         [('ledger', 'manifest_inserted'), ('ledger', 'rows_deleted'), ('settlements', 'rows_deleted')])
def test_a_kill_at_every_step_loses_and_duplicates_nothing(prepared, tmp_path, store_name, step):
    root = fresh(prepared, tmp_path)
    ks = keys(root)
    before = snapshot(root, ks)
    counts = live_counts(root)
    proc = subprocess.run([sys.executable, '-c', KILL, str(root), store_name, step, LATER.isoformat()], cwd=REPO,
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 9, proc.stderr[-2000:]
    committed = step in ('committed', 'mirrored')
    assert snapshot(root, ks) == before                                             # readable right after the kill
    rec = ra.recover(root)
    assert rec['missing'] == []
    assert snapshot(root, ks) == before
    assert (live_counts(root) == counts) == (not committed)
    assert len(ra.segments(root)) == (1 if committed else 0)
    assert_consistent(root)
    drain(root)
    assert snapshot(root, ks) == before
    assert_consistent(root)


# ---------------------------------------------------------------- corruption / disk reserve

def test_a_corrupt_segment_is_detected_and_nothing_is_deleted(prepared, tmp_path, monkeypatch):
    root = fresh(prepared, tmp_path)
    ks = keys(root)
    before, counts = snapshot(root, ks), live_counts(root)

    def tamper(name):
        if name == 'segment_renamed':
            seg = next((ra.archive_dir(root) / 'forecasts').glob('*.sqlite'))
            with closing(sqlite3.connect(seg)) as c:
                c.execute("UPDATE seg_rows SET payload=replace(payload, 'wnba', 'wnbA') WHERE _rowid=(SELECT MIN(_rowid) FROM seg_rows)")
                c.commit()
    monkeypatch.setattr(ra, '_step', tamper)
    r = ra.rotate(root, 'forecasts', now=LATER, max_rows=3)
    assert r['status'] == 'segment_mismatch'
    assert live_counts(root) == counts and snapshot(root, ks) == before and ra.segments(root) == []
    assert archive_files(root) == []
    # corruption AFTER a committed rotation: verify() names it and the runner stops as storage_corrupt
    monkeypatch.setattr(ra, '_step', lambda name: None)
    assert ra.rotate(root, 'forecasts', now=LATER, max_rows=3)['status'] == 'archived'
    seg = ra._seg_path(root, ra.segments(root)[0])
    data = bytearray(seg.read_bytes())
    data[-100] ^= 0xFF
    seg.write_bytes(bytes(data))
    assert ra.verify(root) == [f"segment_sha256:{ra.segments(root)[0]['segment_id']}"]
    out = shadow.run(root, env=ON, now=iso(LATER))
    assert out['status'] == 'storage_corrupt' and 'segment_sha256' in out['detail']
    seg.unlink()
    assert ra.recover(root)['missing'] == [ra.segments(root)[0]['segment_id']]       # never silently "repaired"


def test_disk_reserve_refuses_before_writing_anything(prepared, tmp_path, monkeypatch):
    root = fresh(prepared, tmp_path)
    ks = keys(root)
    before, counts = snapshot(root, ks), live_counts(root)
    real = shutil.disk_usage
    monkeypatch.setattr(ra.shutil, 'disk_usage', lambda p: real(p)._replace(free=ra.RESERVE_BYTES + 1000))
    r = ra.rotate(root, 'forecasts', now=LATER, max_rows=3)
    assert r['status'] == 'disk_reserve' and r['need_bytes'] > r['free_bytes']
    assert live_counts(root) == counts and snapshot(root, ks) == before and archive_files(root) == []


# ---------------------------------------------------------------- the runner end to end

def test_runner_at_90_percent_archives_then_captures_again(prepared, tmp_path):
    root = fresh(prepared, tmp_path)
    f, _, _ = _paths(root)
    cap = ra.live_bytes(f) / 1e6 / 0.92                         # the forecast store sits at 92% of its cap
    at = LATER
    later_start = at + timedelta(days=2)
    build(root, [offer('n1', 13.5, start=later_start, observed_at=iso(at - timedelta(minutes=1)))], at=at,
          history=False, start=later_start)
    out = shadow.run(root, env=ON, now=iso(at), store_caps_mb={'forecasts': cap}, sports=('wnba',))
    assert out['archive']['forecasts']['status'] == 'archived'
    assert out['capture'].get('archive_required', 0) == 0
    assert any(k.startswith('inserted:') for k in out['capture'])                   # captured in the same run
    assert out['store_live_mb']['forecasts'] < cap * shadow.ARCHIVE_AT
    assert out['status'] in ('ok', 'archive_required') and 'forecasts' not in out.get('archive_required', [])
    assert_consistent(root)
