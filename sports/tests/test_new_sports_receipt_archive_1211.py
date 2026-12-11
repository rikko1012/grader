"""ns-archive-1 (sports/new_sports/receipt_archive.py): lossless sealed-segment archive of the shadow runner's own stores.
Round trip byte-identical through every reader, hot rows stay, a kill at every step recovers with nothing lost or
duplicated, a corrupt segment deletes nothing, the disk reserve refuses, and the runner archives then captures again."""
import errno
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
    files = [x for x in archive_files(root) if x not in (ra.MIRROR, ra.LOCK)]
    assert sorted(e['file'].replace('/', os.sep) for e in segs) == sorted(files)      # no orphan, no temp, none missing
    states = ra.mirror_states(root)
    assert {k for k, v in states.items() if v == 'committed'} == {e['segment_id'] for e in segs}
    assert 'intent' not in states.values()                                          # every intent resolved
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

STEPS = ('candidates', 'reserve_ok', 'segment_written', 'segment_renamed', 'segment_verified', 'manifest_durable',
         'manifest_inserted', 'rows_deleted', 'committed', 'mirrored')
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
    assert [x for x in archive_files(root) if x not in (ra.MIRROR, ra.LOCK)] == []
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
    assert live_counts(root) == counts and snapshot(root, ks) == before
    assert [x for x in archive_files(root) if x not in (ra.MIRROR, ra.LOCK)] == []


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


# ---------------------------------------------------------------- Codex review of dc24a140 (each fails on dc24a140)

def test_M_archived_decided_pick_gets_a_late_correction_exactly_once_and_reruns_are_idempotent(prepared, tmp_path):
    """A decided pick archived after 60 days (queue row, forecast and receipts sealed), then a source correction: the runner
    appends exactly one corrected receipt per offered side, keeps the old chain, and unchanged reruns write nothing."""
    root = fresh(prepared, tmp_path)
    ks = keys(root)
    drain(root)
    f, s, l = _paths(root)
    with closing(sqlite3.connect(l)) as c:
        live_q = {k for (k,) in c.execute('SELECT qkey FROM settle_queue')}
    archived_wnba = [k for k in ks[2] if '"wnba"' in k and k not in live_q]
    assert archived_wnba                                                            # decided picks really archived
    wnba = [k for k in ks[1] if k.startswith('wnba')]
    chains = {k: settle.history_of(s, k) for k in wnba}
    assert all(chains.values())
    at = LATER + timedelta(days=1)
    corr = game('p1', 0, pts=25, event='wnba:espn:E1', start=START)
    store.append(root / 'wnba' / 'history.db', [{**corr, 'observed_at': iso(at), 'known_at': iso(at)}])
    out = shadow.run(root, env=ON, now=iso(at + timedelta(hours=1)))
    assert out['archive_sweep']['rows_checked'] >= len(archived_wnba)
    after = {k: settle.history_of(s, k) for k in wnba}
    for k in wnba:
        assert after[k][:-1] == chains[k]                                            # the old receipts preserved
        assert len(after[k]) == len(chains[k]) + 1                                   # exactly ONE corrected receipt
        assert after[k][-1]['supersedes'] == chains[k][-1]['id'] and after[k][-1]['value'] == 25
    for h in (2, 3):                                                                # nothing changed: idempotent
        shadow.run(root, env=ON, now=iso(at + timedelta(hours=h)))
        assert {k: settle.history_of(s, k) for k in wnba} == after


def _fsync_injector(monkeypatch, root, tmp_path, point, err):
    """Make os.fsync raise `err` for exactly one durability point, identified by the file it syncs (fstat inode), and
    give directories a stand-in descriptor so the directory fsync path is exercised on Windows too."""
    adir = ra.archive_dir(root)
    seg_dir = adir / 'forecasts'
    real_open, real_fsync = os.open, os.fsync
    dir_fds = {}

    def fake_open(path, flags, *a, **k):
        if Path(path).is_dir():
            fd = real_open(str(tmp_path / f'dirfd-{len(dir_fds)}'), os.O_RDWR | os.O_CREAT)
            dir_fds[fd] = Path(path).resolve()
            return fd
        return real_open(path, flags, *a, **k)

    def ino(p):
        try:
            return os.stat(p).st_ino
        except OSError:
            return None

    def fake_fsync(fd):
        hit = False
        if fd in dir_fds:
            d = dir_fds.pop(fd)
            hit = (point == 'segment_dir' and d == seg_dir.resolve()) or (point == 'manifest_dir' and d == adir.resolve())
        else:
            me = os.fstat(fd).st_ino
            if point == 'segment_file':
                hit = any(ino(x) == me for x in seg_dir.glob('*.sqlite')) if seg_dir.exists() else False
            elif point == 'manifest_file':
                hit = ino(adir / ra.MIRROR) == me
        if hit:
            raise OSError(err, os.strerror(err))
        return real_fsync(fd)
    monkeypatch.setattr(os, 'open', fake_open)
    monkeypatch.setattr(os, 'fsync', fake_fsync)


@pytest.mark.parametrize('err', [errno.EIO, errno.ENOSPC])
@pytest.mark.parametrize('point', ['segment_file', 'segment_dir', 'manifest_file', 'manifest_dir'])
def test_K_fsync_failure_at_any_point_deletes_nothing(prepared, tmp_path, monkeypatch, point, err):
    root = fresh(prepared, tmp_path)
    ks = keys(root)
    before, counts = snapshot(root, ks), live_counts(root)
    _fsync_injector(monkeypatch, root, tmp_path, point, err)
    try:
        r = ra.rotate(root, 'forecasts', now=LATER, max_rows=3)
    except OSError:
        r = {'status': 'raised'}
    monkeypatch.undo()
    assert r['status'] == 'durability_failed' and r['errno'] == err and r['point'] == point, r
    assert live_counts(root) == counts                                              # zero live deletions
    assert ra.segments(root) == []                                                  # no manifest commit
    assert snapshot(root, ks) == before                                             # originals intact
    assert [x for x in archive_files(root) if x not in (ra.MIRROR, ra.LOCK)] == []
    ra.recover(root)
    drain(root)
    assert snapshot(root, ks) == before
    assert_consistent(root)


def test_fsync_dir_handles_only_the_windows_directory_case(tmp_path, monkeypatch):
    if os.name == 'nt':
        assert ra._fsync_dir(tmp_path) == 'unsupported_windows_directory'
    else:
        assert ra._fsync_dir(tmp_path) == 'ok'

    def boom(*a, **k):
        raise PermissionError(errno.EACCES, 'denied')
    monkeypatch.setattr(os, 'open', boom)
    f = tmp_path / 'file.bin'
    f.write_bytes(b'x')
    with pytest.raises(PermissionError):
        ra._fsync_dir(f)                                                            # not a directory: never excused
    with pytest.raises(PermissionError):
        ra._fsync_file(f)


COLLIDE = """
import json, sys, time
from datetime import datetime
from sports.new_sports import receipt_archive as ra
root = sys.argv[1]
def hook(name):
    if name in ('segment_renamed', 'segment_verified', 'manifest_durable'):
        time.sleep(0.15)
ra._step = hook
out, deadline = [], time.time() + 90
while time.time() < deadline:
    ra.recover(root)
    r = ra.rotate(root, 'forecasts', now=datetime.fromisoformat(sys.argv[2]), max_rows=2)
    out.append(r['status'])
    if r['status'] == 'nothing_to_archive':
        break
    if r['status'] == 'locked':
        time.sleep(0.02)
print(json.dumps(out))
"""


def test_L_two_processes_rotating_one_root_collide_safely(prepared, tmp_path):
    root = fresh(prepared, tmp_path)
    ks = keys(root)
    before = snapshot(root, ks)
    procs = [subprocess.Popen([sys.executable, '-c', COLLIDE, str(root), LATER.isoformat()], cwd=REPO,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
    results = [p.communicate(timeout=180) for p in procs]
    for p, (out, err) in zip(procs, results):
        assert p.returncode == 0, err[-2000:]
    statuses = [json.loads(out.strip().splitlines()[-1]) for out, _ in results]
    flat = [x for st in statuses for x in st]
    assert 'locked' in flat                                                         # they really contended
    assert set(flat) <= {'archived', 'locked', 'nothing_to_archive'}
    assert flat.count('archived') == len(ra.segments(root)) >= 3
    ra.recover(root)
    assert snapshot(root, ks) == before                                             # nothing lost or duplicated
    assert_consistent(root)                                                         # no orphan, manifest consistent
    seen = []
    for e in ra.segments(root):
        with closing(ra._seg_ro(ra._seg_path(root, e))) as c:
            seen += [r[0] for r in c.execute('SELECT _rowid FROM seg_rows')]
    assert len(seen) == len(set(seen))                                              # no row in two segments


def test_L_nested_rotate_at_segment_verified_cannot_overlap(prepared, tmp_path, monkeypatch):
    """Codex repro on dc24a140: a second rotate started at the outer rotate's segment_verified committed its own segment,
    the outer one then unlinked it -> segment_missing. With the per-root lock the nested rotate is refused ('locked')."""
    root = fresh(prepared, tmp_path)
    ks = keys(root)
    before = snapshot(root, ks)
    nested = []

    def hook(name):
        if name == 'segment_verified' and not nested:
            nested.append(ra.rotate(root, 'forecasts', now=LATER, max_rows=15))
    monkeypatch.setattr(ra, '_step', hook)
    outer = ra.rotate(root, 'forecasts', now=LATER, max_rows=3)
    monkeypatch.setattr(ra, '_step', lambda name: None)
    assert nested and nested[0]['status'] == 'locked' and outer['status'] == 'archived'
    rec = ra.recover(root)
    assert rec['missing'] == [] and ra.verify(root) == []                            # no segment_missing
    assert snapshot(root, ks) == before                                             # no lost rows
    assert_consistent(root)


def test_a_committed_segment_is_never_unlinked(prepared, tmp_path):
    root = fresh(prepared, tmp_path)
    assert ra.rotate(root, 'forecasts', now=LATER, max_rows=3)['status'] == 'archived'
    seg = ra._seg_path(root, ra.segments(root)[0])
    with pytest.raises(ra.ArchiveCorrupt):
        ra._discard(root, 'forecasts', seg)
    assert seg.is_file() and ra.verify(root) == []


def test_M2_live_backlog_cannot_starve_the_archive_sweep(prepared, tmp_path, monkeypatch):
    """Codex review of 8ed04e9e: runs whose budget is exhausted by live due work must advance BOTH the live queue and
    the archive sweep cursor (the sweep has a reserved share and runs first)."""
    root = fresh(prepared, tmp_path)
    drain(root)
    f, s, l = _paths(root)
    with closing(sqlite3.connect(f)) as c:
        frow = c.execute('SELECT MAX(rowid) FROM forecasts').fetchone()[0]
    with closing(sqlite3.connect(l)) as c:                        # a live backlog of 60 pending due picks
        c.executemany('INSERT INTO settle_queue VALUES(?,?,?,?,0,0)',
                      [(f'backlog-{i:03d}', frow, iso(START), iso(START)) for i in range(60)])
        c.commit()
    t = [0.0]
    real = settle.settle_from_history

    def slow(*a, **k):                                            # every settled side costs 1 s of the run budget
        t[0] += 1.0
        return real(*a, **k)
    monkeypatch.setattr(settle, 'settle_from_history', slow)
    cursors, live = [], []
    for k in range(3):
        at = LATER + timedelta(days=k + 1)
        def sweep_cursor():
            with closing(sqlite3.connect(l)) as c:
                row = c.execute("SELECT value FROM cursors WHERE name='archive_sweep'").fetchone()
            return row[0] if row else None
        was = sweep_cursor()
        out = shadow.run(root, env=ON, now=iso(at), budget_s=40, clock=lambda: t[0], sports=('wnba',))
        assert out['status'] == 'budget'                                            # live work exhausted the budget
        now_c = sweep_cursor()
        assert now_c is not None and now_c != was                                   # the durable archive cursor advanced
        assert out['archive_sweep']['rows_checked'] >= 1
        cursors.append(now_c)
        with closing(sqlite3.connect(l)) as c:
            live.append(c.execute("SELECT SUM(attempts) FROM settle_queue WHERE qkey LIKE 'backlog-%'").fetchone()[0])
        assert out['queue_due_taken'] > 0 and out['settle'].get('not_attempted_budget', 0) > 0
    assert live[0] > 0 and live[0] < live[1] < live[2]                              # the live queue advanced too
    assert len(set(cursors)) == 3
