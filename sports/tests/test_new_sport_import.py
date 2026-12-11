import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

import pytest

from sports.new_sports import store, import_history

NOW = datetime(2026,12,11,tzinfo=timezone.utc)


def row(value=10, observed='2026-12-01T12:00:00+00:00', event='1'):
    return dict(sport='mlb',source='mlb',event_id='mlb:mlb:'+event,
                player_id='mlb:mlb:7',name='Example',team=1,opponent=2,
                start='2026-11-30T12:00:00+00:00',observed_at=observed,
                known_at=observed,scope='full_game',stats={'hits':value},context={})


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def records(path):
    with closing(sqlite3.connect(path)) as c:
        return c.execute('SELECT * FROM observations ORDER BY revision').fetchall()


def test_resume_preserves_newer_live_correction_and_originals(tmp_path):
    src,dst=tmp_path/'source.db',tmp_path/'live.db'
    store.append(src,[row(),row(12,event='2')])
    store.append(dst,[row(14,'2026-12-09T12:00:00+00:00')])
    old=records(dst); digest=checksum(src)
    result=import_history.merge(src,dst,sport='mlb',sha256=digest,max_rows=1,now=NOW)
    assert result['added']==1 and not result['complete']
    result=import_history.merge(src,dst,sport='mlb',sha256=digest,max_rows=1,now=NOW)
    assert result['added']==1 and result['complete']
    assert set(old)<=set(records(dst)) and set(records(src))<=set(records(dst))
    assert import_history.merge(src,dst,sport='mlb',sha256=digest,now=NOW)['added']==0
    result=store.history(dst,'mlb','mlb:mlb:7',as_of='2026-12-10T00:00:00Z')
    assert len(result)==1 and result[0]['stats']['hits']==14
    result=store.history(dst,'mlb','mlb:mlb:7',as_of='2026-12-12T00:00:00Z')
    assert len(result)==2
    assert next(x for x in result if x['event_id']=='mlb:mlb:1')['stats']['hits']==14


@pytest.mark.parametrize('damage',['checksum','identity','future','payload','sport'])
def test_bad_snapshot_cannot_modify_live_rows(tmp_path,damage):
    src,dst=tmp_path/'source.db',tmp_path/'live.db'
    store.append(src,[row()]);store.append(dst,[row(14,event='3')])
    before=records(dst)
    if damage in ('identity','payload'):
        with sqlite3.connect(src) as c:
            c.execute("UPDATE observations SET player='mlb:mlb:999'" if damage=='identity'
                      else "UPDATE observations SET payload='{}'")
    elif damage=='future':
        store.append(src,[row(99,'2027-01-01T12:00:00+00:00',event='9')])
    digest='0'*64 if damage=='checksum' else checksum(src)
    with pytest.raises(ValueError):
        import_history.merge(src,dst,sport='nhl' if damage=='sport' else 'mlb',sha256=digest,now=NOW)
    assert records(dst)==before


def test_conflict_and_capacity_rollback_import_cursor(tmp_path):
    src,dst=tmp_path/'source.db',tmp_path/'live.db'
    store.append(src,[row(),row(12,event='2')])
    store.append(dst,[row()])
    with sqlite3.connect(dst) as c:c.execute("UPDATE observations SET payload='{}'")
    before=records(dst)
    with pytest.raises(ValueError,match='conflicts'):
        import_history.merge(src,dst,sport='mlb',sha256=checksum(src),now=NOW)
    assert records(dst)==before
    empty=tmp_path/'empty.db'
    with pytest.raises(RuntimeError,match='capacity'):
        import_history.merge(src,empty,sport='mlb',sha256=checksum(src),max_mb=.001,now=NOW)
    assert records(empty)==[]
    with sqlite3.connect(empty) as c:assert c.execute('SELECT COUNT(*) FROM history_imports').fetchone()[0]==0
    recovered=import_history.merge(src,empty,sport='mlb',sha256=checksum(src),now=NOW)
    assert recovered['added']==2 and recovered['complete']


def test_preexisting_identical_record_keeps_original_availability(tmp_path):
    src,dst=tmp_path/'source.db',tmp_path/'live.db'
    store.append(src,[row()]);store.append(dst,[row()])
    result=import_history.merge(src,dst,sport='mlb',sha256=checksum(src),now=NOW)
    assert result['added']==0
    assert len(store.history(dst,'mlb','mlb:mlb:7',as_of='2026-12-02T00:00:00Z'))==1


def test_pending_wal_refused_without_touching_destination(tmp_path):
    src,dst=tmp_path/'source.db',tmp_path/'live.db'
    with closing(store.open_store(src)) as c:
        c.execute("INSERT INTO coverage VALUES ('event','2026-12-01',0,NULL)")
        c.commit()
        with pytest.raises(ValueError,match='checkpointed'):
            import_history.merge(src,dst,sport='mlb',sha256=checksum(src),now=NOW)
    assert not dst.exists()


def test_repeat_import_does_not_move_first_available_time(tmp_path):
    src,dst=tmp_path/'source.db',tmp_path/'live.db'
    store.append(src,[row()]);digest=checksum(src)
    import_history.merge(src,dst,sport='mlb',sha256=digest,now=NOW)
    import_history.merge(src,dst,sport='mlb',sha256=digest,
                         now=datetime(2026,12,20,tzinfo=timezone.utc))
    assert store.history(dst,'mlb','mlb:mlb:7',as_of='2026-12-10T00:00:00Z')==[]
    assert len(store.history(dst,'mlb','mlb:mlb:7',as_of='2026-12-12T00:00:00Z'))==1
    current=store.history(dst,'mlb','mlb:mlb:7')[0]
    assert current['known_at']==NOW.isoformat()
    assert current['source_known_at']=='2026-12-01T12:00:00+00:00'
    from sports.new_sports.research import card
    research=card([current],'mlb','mlb:mlb:7','hits',1.5,
                  before='2026-12-10T12:00:00Z',known_by='2026-12-10T00:00:00Z')
    assert research['games']==[]


# ---- publication boundary (Codex availability review 2026-12-11): now= is a test clock only; these use the
# production path (no now=) with a fake handoff clock
from datetime import timedelta  # noqa: E402


class FakeClock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += timedelta(seconds=seconds)


class Killed(BaseException):
    """A process stopped between the STAGE and ACTIVATE transactions."""


def _fake(monkeypatch, during=None):
    """Fake importer clock; _commit records the clock after each COMMIT (0 = STAGE, 1 = ACTIVATE) and runs
    during(n) just before COMMIT n."""
    clk = FakeClock(datetime(2026,12,11,10,0,0,500000,tzinfo=timezone.utc))
    committed = []
    monkeypatch.setattr(import_history,'_clock',clk)

    def commit(con):
        if during:
            during(len(committed), clk)
        con.commit()
        committed.append(clk.t)
    monkeypatch.setattr(import_history,'_commit',commit)
    return clk, committed


def _iso(t):
    return t.astimezone(timezone.utc).isoformat()


def _raw(dst):
    """Observation rows any reader could see right now (read-only, no availability filter)."""
    with closing(sqlite3.connect(dst.resolve().as_uri()+'?mode=ro', uri=True, timeout=5)) as c:
        return c.execute('SELECT COUNT(*) FROM observations').fetchone()[0]


def _pending(dst):
    with closing(sqlite3.connect(dst)) as c:
        return c.execute('SELECT COUNT(*) FROM history_import_pending').fetchone()[0]


def _assert_activated_after_stage(dst, result, start, stage_commit):
    stamp = datetime.fromisoformat(result['available_from'])
    assert stamp >= stage_commit
    for at in (start, stage_commit - timedelta(microseconds=1), stamp - timedelta(microseconds=1)):
        assert store.history(dst,'mlb','mlb:mlb:7',as_of=_iso(at)) == []          # nothing before activation
    assert len(store.history(dst,'mlb','mlb:mlb:7',as_of=_iso(stamp))) == 2
    with closing(sqlite3.connect(dst)) as c:
        assert {r[0] for r in c.execute('SELECT imported_at FROM import_availability')} == {result['available_from']}
    assert _pending(dst) == 0
    return stamp


@pytest.mark.parametrize('phase',['copied','validated','locked','write'])
def test_slow_copy_validation_lock_or_write_activates_after_the_durable_stage(tmp_path, monkeypatch, phase):
    """30 s spent copying, validating, holding the lock or writing the staged batch: availability is sampled after the
    STAGE COMMIT returned, so after all of it."""
    src,dst=tmp_path/'source.db',tmp_path/'live.db'
    store.append(src,[row(),row(12,event='2')])
    clk, committed = _fake(monkeypatch, lambda n, c: c.advance(30) if (phase == 'write' and n == 0) else None)
    start = clk.t
    monkeypatch.setattr(import_history,'_step',lambda name: clk.advance(30) if name == phase else None)
    result = import_history.merge(src,dst,sport='mlb',sha256=checksum(src))
    assert result['added'] == 2 and committed[0] - start == timedelta(seconds=30)
    _assert_activated_after_stage(dst, result, start, committed[0])
    assert set(records(src)) <= set(records(dst))                                   # originals byte for byte


def test_lock_wait_activates_after_the_lock(tmp_path, monkeypatch):
    import threading
    import time
    src,dst=tmp_path/'source.db',tmp_path/'live.db'
    store.append(src,[row(),row(12,event='2')])
    with closing(store.open_store(dst)) as c:
        for ddl in ('CREATE TABLE IF NOT EXISTS history_imports (sha256 TEXT PRIMARY KEY, cursor INTEGER NOT NULL, complete INTEGER NOT NULL)',
                    'CREATE TABLE IF NOT EXISTS import_availability (revision TEXT PRIMARY KEY, imported_at TEXT NOT NULL, sha256 TEXT NOT NULL)',
                    import_history.PENDING_ROWS, import_history.PENDING_BATCHES):
            c.execute(ddl)
        c.commit()
    clk, committed = _fake(monkeypatch)
    start = clk.t
    holder = sqlite3.connect(dst, timeout=5, check_same_thread=False)
    holder.execute('BEGIN IMMEDIATE')

    def release():
        time.sleep(1.0)
        clk.advance(60)                                    # the other writer held the lock for a "minute"
        holder.rollback()
    th = threading.Thread(target=release)
    th.start()
    result = import_history.merge(src,dst,sport='mlb',sha256=checksum(src))
    th.join()
    holder.close()
    stamp = _assert_activated_after_stage(dst, result, start, committed[0])
    assert stamp >= start + timedelta(seconds=60)


def test_process_stopped_after_stage_then_retry_resumes_activation(tmp_path, monkeypatch):
    """Codex 5b52e699: a stop after the STAGE COMMIT leaves pending rows no reader sees; the next merge of the same
    snapshot RESUMES activation and samples the availability then."""
    src,dst=tmp_path/'source.db',tmp_path/'live.db'
    store.append(src,[row(),row(12,event='2')]);store.append(dst,[row(14,event='3')])
    before = records(dst)
    clk, committed = _fake(monkeypatch)

    def stop(name):
        if name == 'staged':
            raise Killed()
    monkeypatch.setattr(import_history,'_step',stop)
    with pytest.raises(Killed):
        import_history.merge(src,dst,sport='mlb',sha256=checksum(src))
    crash = clk.t
    assert records(dst) == before and _pending(dst) == 2
    assert [r['event_id'] for r in store.history(dst,'mlb','mlb:mlb:7')] == ['mlb:mlb:3']        # current read too
    with closing(sqlite3.connect(dst)) as c:
        assert c.execute('SELECT COUNT(*) FROM history_imports').fetchone()[0] == 0              # not 'done'
    clk.advance(3600)
    monkeypatch.setattr(import_history,'_step',lambda name: None)
    result = import_history.merge(src,dst,sport='mlb',sha256=checksum(src))
    stamp = datetime.fromisoformat(result['available_from'])
    assert result['added'] == 2 and result['complete'] and clk.t <= stamp < clk.t + timedelta(seconds=1) and stamp > crash and _pending(dst) == 0
    ev = lambda at: sorted(r['event_id'] for r in store.history(dst,'mlb','mlb:mlb:7',as_of=_iso(at)))  # noqa: E731
    assert ev(crash + timedelta(minutes=59)) == ['mlb:mlb:3']                  # production's own row only
    assert ev(stamp) == ['mlb:mlb:1','mlb:mlb:2','mlb:mlb:3']
    assert import_history.merge(src,dst,sport='mlb',sha256=checksum(src))['added'] == 0


def test_stalled_activation_commit_shows_nothing_until_it_commits(tmp_path, monkeypatch):
    src,dst=tmp_path/'source.db',tmp_path/'live.db'
    store.append(src,[row(),row(12,event='2')])
    during_stall = []

    def during(n, clk):
        if n == 1:
            clk.advance(120)
            during_stall.append(_raw(dst))
    clk, committed = _fake(monkeypatch, during)
    result = import_history.merge(src,dst,sport='mlb',sha256=checksum(src))
    stamp = datetime.fromisoformat(result['available_from'])
    # ns-import-2: T is sampled after the stalled ACTIVATE COMMIT returned (was: committed[0] <= T < committed[1])
    assert during_stall == [0] and committed[1] <= stamp < committed[2] + timedelta(seconds=1)
    for at in (committed[0] - timedelta(microseconds=1), committed[1] - timedelta(microseconds=1)):
        assert store.history(dst,'mlb','mlb:mlb:7',as_of=_iso(at)) == []


def test_manual_availability_correction_is_audited_and_off_by_default(tmp_path, monkeypatch):
    """Rows imported before the fix: a manual, flag-gated metadata correction moves availability later only, keeps
    every observation, records each change, and never corrects a revision twice."""
    src,dst=tmp_path/'source.db',tmp_path/'live.db'
    store.append(src,[row(),row(12,event='2')])
    import_history.merge(src,dst,sport='mlb',sha256=checksum(src),now=NOW)
    obs = records(dst)
    assert import_history.correct_availability(dst, 3600) == {'rows': 2, 'applied': False, 'shift_seconds': 3600}
    monkeypatch.delenv(import_history.CORRECTION_FLAG, raising=False)
    with pytest.raises(RuntimeError):
        import_history.correct_availability(dst, 3600, apply=True)
    monkeypatch.setenv(import_history.CORRECTION_FLAG, '1')
    assert import_history.correct_availability(dst, 3600, apply=True, now=NOW)['rows'] == 2
    assert records(dst) == obs                                                      # observations untouched
    with closing(sqlite3.connect(dst)) as c:
        assert {r[0] for r in c.execute('SELECT imported_at FROM import_availability')} == {'2026-12-11T01:00:00+00:00'}
        audit = c.execute('SELECT old_imported_at, new_imported_at FROM import_availability_corrections').fetchall()
    assert sorted(audit) == [(NOW.isoformat(), '2026-12-11T01:00:00+00:00')] * 2
    assert import_history.correct_availability(dst, 3600, apply=True, now=NOW)['rows'] == 0
    assert store.history(dst,'mlb','mlb:mlb:7',as_of='2026-12-11T00:30:00Z') == []


def test_slow_activation_inserts_are_stamped_after_them(tmp_path, monkeypatch):
    """Codex 3b009bff advisor check: 30 s inside ACTIVATE after the inserts; the availability is sampled after them,
    so no as-of read before the ACTIVATE COMMIT sees the rows."""
    src,dst=tmp_path/'source.db',tmp_path/'live.db'
    store.append(src,[row(),row(12,event='2')])
    clk, committed = _fake(monkeypatch)
    start = clk.t
    monkeypatch.setattr(import_history,'_step',lambda name: clk.advance(30) if name == 'activated_rows' else None)
    result = import_history.merge(src,dst,sport='mlb',sha256=checksum(src))
    stamp = datetime.fromisoformat(result['available_from'])
    assert stamp >= start + timedelta(seconds=30) and stamp >= committed[1]
    assert store.history(dst,'mlb','mlb:mlb:7',as_of=_iso(committed[1] - timedelta(microseconds=1))) == []


def test_worker_stopped_after_stage_resumes_through_the_live_drain(tmp_path, monkeypatch):
    """handoff.drain rebuilds its temporary snapshot per attempt; a batch staged by a stopped worker is activated by
    the next drain whatever the snapshot checksum, and nothing is visible before that."""
    from sports.new_sports import handoff
    source=tmp_path/'source.db'
    store.append(source,[row(),row(2,event='2')])
    body=handoff.pack('mlb',records(source));directory=tmp_path/'spool';target=tmp_path/'destination'
    handoff.flush(body,directory)
    clk, _ = _fake(monkeypatch)

    def stop(name):
        if name == 'staged':
            raise Killed()
    monkeypatch.setattr(import_history,'_step',stop)
    with pytest.raises(Killed):
        handoff.drain(directory,target)
    dst = target/'mlb'/'history.db'
    crash = clk.t
    assert records(dst) == [] and _pending(dst) == 2 and store.history(dst,'mlb','mlb:mlb:7') == []
    assert handoff.status(body['id'],directory)['state'] == 'queued'
    with closing(sqlite3.connect(dst)) as c:                       # a different snapshot checksum next time
        c.execute("UPDATE history_import_pending_batches SET sha256='f'||substr(sha256,2)")
        c.execute("UPDATE history_import_pending SET sha256='f'||substr(sha256,2)")
        c.commit()
    clk.advance(600)
    monkeypatch.setattr(import_history,'_step',lambda name: None)
    assert handoff.drain(directory,target)['applied'] == 1
    assert _pending(dst) == 0 and len(records(dst)) == 2
    ev = lambda at: store.history(dst,'mlb','mlb:mlb:7',as_of=_iso(at))  # noqa: E731
    assert ev(crash + timedelta(minutes=9)) == [] and len(ev(clk.t + timedelta(seconds=1))) == 2


# ---- new-seven activation boundary (Codex "new-seven import timing review" 2026-12-11). Production path (no now=),
# 2,000-row batch, all three as-of readers. Both fail on 98901a0f: T was sampled BEFORE the ACTIVATE COMMIT returned.
def _bulk(src, n=2000):
    store.append(src, [row(i, event=str(i)) for i in range(n)])


def _seen(dst, at):
    """What each as-of reader admits at `at`: store.history (player), forecast.population_rows (sport), settle.event_rows."""
    from sports.new_sports import forecast, settle
    t = _iso(at)
    return (len(store.history(dst, 'mlb', 'mlb:mlb:7', as_of=t, limit=500)),
            len(forecast.population_rows(dst, 'mlb', t)),
            len(settle.event_rows(dst, 'mlb', 'mlb:mlb:5', t)))


def test_new7_slow_validation_and_slow_writes_never_admit_rows_before_they_are_visible(tmp_path, monkeypatch):
    src, dst = tmp_path/'source.db', tmp_path/'live.db'
    _bulk(src)
    probes = []

    def during(n, clk):
        clk.advance(30 if n == 0 else 120 if n == 1 else 0)     # slow STAGE write, stalled ACTIVATE COMMIT
        probes.append(clk.t - timedelta(microseconds=1))
    clk, committed = _fake(monkeypatch, during)
    start = clk.t

    def slow(name):                                            # slow copy / whole-source validation / lock / inserts
        probes.append(clk.t)
        clk.advance(30)
    monkeypatch.setattr(import_history, '_step', slow)
    result = import_history.merge(src, dst, sport='mlb', sha256=checksum(src))
    assert result['added'] == 2000 and result['complete']
    visible = committed[1]                                     # the ACTIVATE COMMIT returned: rows physically visible
    stamp = datetime.fromisoformat(result['available_from'])
    assert stamp >= visible and stamp.microsecond == 0
    for at in [start, *probes, visible - timedelta(microseconds=1)]:
        if at < visible:
            assert _seen(dst, at) == (0, 0, 0), at
    assert _seen(dst, stamp) == (500, 2000, 1)
    assert set(records(src)) <= set(records(dst))              # source rows byte for byte (timestamps verbatim)


def test_new7_stop_after_activation_commit_resumes_with_its_actual_activation_time(tmp_path, monkeypatch):
    src, dst = tmp_path/'source.db', tmp_path/'live.db'
    _bulk(src)

    def during(n, clk):
        if n == 1:
            clk.advance(120)                                   # stalled ACTIVATE COMMIT
    clk, committed = _fake(monkeypatch, during)
    real = import_history._commit

    def stop_after_activation(con):
        real(con)
        if len(committed) == 2:
            raise Killed()                                     # process stopped right after the ACTIVATE COMMIT returned
    monkeypatch.setattr(import_history, '_commit', stop_after_activation)
    with pytest.raises(Killed):
        import_history.merge(src, dst, sport='mlb', sha256=checksum(src))
    visible = committed[1]
    for at in (visible - timedelta(seconds=121), visible - timedelta(microseconds=1), visible, visible + timedelta(minutes=59)):
        assert _seen(dst, at) == (0, 0, 0), at                 # nothing admitted while the activation is unconfirmed
    clk.advance(3600)
    resumed = clk.t
    monkeypatch.setattr(import_history, '_commit', real)
    again = import_history.merge(src, dst, sport='mlb', sha256=checksum(src))
    assert again['added'] == 0 and again['complete']
    with closing(sqlite3.connect(dst)) as c:
        stamps = {r[0] for r in c.execute('SELECT imported_at FROM import_availability')}
        assert c.execute('SELECT COUNT(*) FROM observations').fetchone()[0] == 2000
    assert len(stamps) == 1
    stamp = datetime.fromisoformat(stamps.pop())
    assert resumed <= stamp < resumed + timedelta(seconds=1)  # the resume's own activation time, never backdated
    assert _seen(dst, stamp - timedelta(microseconds=1)) == (0, 0, 0) and _seen(dst, stamp) == (500, 2000, 1)
    assert set(records(src)) <= set(records(dst))
