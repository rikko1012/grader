"""Public and research results both get time when the forecast archive is large."""
from contextlib import closing
import json
import time

import pytest

from sports import expansion_archive as archive
from sports import expansion_forecasts as fc
from sports import expansion_learning as learn
from sports import expansion_review_worker as worker
from sports import expansion_scan


def maintain(mod, *args, **kwargs):
    run = expansion_scan.compact_forecasts if mod is fc else mod.compact
    return run(*args, **kwargs)

NOW = '2026-12-17T12:00:00Z'
OLD = '2026-11-10T03:00:00Z'
NEXT = '2026-12-21T03:00:00Z'


@pytest.fixture()
def root(tmp_path, monkeypatch):
    monkeypatch.setenv('SCOUT_EXPANSION_DATA_DIR', str(tmp_path))
    monkeypatch.setenv('SPORTS_PAGED_UPKEEP_1217', '1')
    monkeypatch.setenv('SPORTS_EARLY_CAPTURE_1213', '1')
    monkeypatch.setenv('SPORTS_FORECAST', '1')
    return tmp_path


@pytest.mark.parametrize('limit,count', [(117., 1), (101., 0), (None, 0)])
def test_slow_queue_gets_a_visit_if_slack_exists(root, monkeypatch, limit, count):
    with closing(fc.connect('soccer')):
        pass
    now = [100.]
    monkeypatch.setattr(time, 'monotonic', lambda: now[0])

    def queue(db, clock):
        now[0] += 2.0066
        return [dict(competition='eng.1', event_id='test') for _ in range(12)]

    def process(*a):
        now[0] += 1.
        return 3

    monkeypatch.setattr(worker, '_queue', queue)
    monkeypatch.setattr(worker, 'stat_reader', lambda sport: lambda *a: ('signature', {}))
    monkeypatch.setattr(worker, '_event', process)
    kwargs = {} if limit is None else {'queue_limit': limit}
    report = worker.settle('soccer', NOW, budget_s=2, **kwargs)
    assert report['visited'] == count and report['added'] == 3 * count
    assert report.get('queue_extension_s', 0) == (1.0066 if count else 0)


@pytest.mark.parametrize('sport', ['soccer', 'tennis'])
def test_learning_review_precedes_secondary_repacking(root, monkeypatch, sport):
    from sports import expansion_feedback as feedback, expansion_record_links as links
    now = [100.]
    order = []
    monkeypatch.setattr(time, 'monotonic', lambda: now[0])

    def job(name, duration):
        def run(*args, **kw):
            order.append(name)
            now[0] += duration
            return {'ok': True}
        return run

    for module, method, name, dt in [(fc,'publish','publish',6), (learn,'capture','capture',3),
                                     (worker,'settle','settle',2), (expansion_scan,'compact_forecasts','compact',1),
                                     (learn,'compact','repack',11), (links,'append_corrections','correction',0),
                                     (learn,'settle_reviews','review',1), (feedback,'run','feedback',0)]:
        monkeypatch.setattr(module, method, job(name, dt))
    result = learn.cycle(sport, NOW)
    assert result['reviews'] == {'ok': True}
    assert order[:6] == ['publish','capture','settle','compact','review','repack']
    assert result['release_allowed'] is False


def populate(c, stage, start=1, stop=463):
    payload = lambda i: json.dumps({'baseline': i, 'history': [i] * 1300})
    for i in range(start, stop):
        when = NEXT if i % 5 == 0 else OLD
        if stage == 'forecasts':
            c.execute('CREATE TABLE IF NOT EXISTS checked(event_key TEXT PRIMARY KEY, at TEXT)')
            c.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?)', (str(i),str(i),'test',str(i),when,payload(i)))
            if i % 3:
                c.execute('INSERT INTO checked VALUES (?,?)', ('test|'+str(i), NOW))
        else:
            c.execute('INSERT INTO predictions VALUES (?,?,?,?,?,?,?,?,?)',
                      (str(i),'test',str(i),'p','stat','full',when,OLD,payload(i)))
            if i % 3:
                c.execute("INSERT INTO reviews VALUES (NULL,?,?,?,?)", (str(i),str(i),NOW,'{}'))
    c.commit()


@pytest.mark.parametrize('stage,mod,table', [('forecasts',fc,'forecasts'), ('learning',learn,'predictions')])
def test_resume_does_not_skip_qualifying_rows_or_rearchive(root, monkeypatch, stage, mod, table):
    from sports import expansion_scan as scan
    with closing(mod.connect('tennis')) as db:
        populate(db, stage)
        originals = dict(db.execute('SELECT id,payload FROM '+table))
        ticks = [0.]
        clock = lambda: ticks[0]
        old = scan.time

        class ReaderClock:
            @staticmethod
            def monotonic():
                ticks[0] += .12
                return clock()

        monkeypatch.setattr(scan, 'time', ReaderClock)
        visit = scan.Scan(db, stage, .52, NOW)
        rows = visit.take()
        assert rows and visit.stop < visit.end
        # An interrupted writer never checkpoints an uncommitted part.
        assert not db.execute('SELECT * FROM maintenance_progress').fetchall()
        monkeypatch.setattr(scan, 'time', old)
    monkeypatch.setattr(scan, 'BATCH', scan.PAGE)
    original = archive.archive_part
    clock = [0.]

    def one(*args, **kwargs):
        out = original(*args, **kwargs)
        clock[0] += 20.
        return out

    with monkeypatch.context() as patch:
        patch.setattr(time, 'monotonic', lambda:clock[0])
        patch.setattr(archive,'archive_part',one)
        first = maintain(mod, 'tennis',NOW, budget_s=5)
        assert first['rows'] and not first['scan']['complete']
    with closing(mod.connect('tennis')) as db:
        marker = db.execute('SELECT last_row,end_row FROM maintenance_progress WHERE stage=?',(stage,)).fetchone()
        assert tuple(marker) == (scan.PAGE,462)
        # Added data must not move the end of an in-flight pass.
        populate(db, stage,463,466)
        originals.update(db.execute('SELECT id,payload FROM '+table+' WHERE rowid>462'))
    next_pass = maintain(mod, 'tennis',NOW,budget_s=20)
    assert next_pass['scan']['complete']
    assert maintain(mod, 'tennis',NOW,budget_s=20)['rows'] == 2
    assert maintain(mod, 'tennis',NOW,budget_s=20)['rows'] == 0
    target = fc.boards.root('tennis') / 'archive' / stage
    with closing(mod.connect('tennis')) as db:
        assert archive.verify(db,target)['bad'] == []
        rows = list(archive.read(db,target,table))
        expected = {k:v for k,v in originals.items() if int(k)%3 and int(k)%5}
        assert len(rows) == len(expected)
        assert {r['id']:r['payload'] for r in rows} == expected
        for k,p in db.execute('SELECT id,payload FROM '+table):
            assert json.loads(p)['baseline'] == int(k)
            assert ('archived' in json.loads(p)) == (k in expected)
            if k not in expected:
                assert p == originals[k]
        if stage == 'forecasts':
            db.execute('INSERT INTO checked VALUES (?,?)', ('test|3', NOW))
        else:
            db.execute("INSERT INTO reviews VALUES (NULL,'3','later',?,?)", (NOW,'{}'))
        db.commit()
    # A check that arrived behind the cursor is picked up on the next sweep.
    assert maintain(mod, 'tennis',NOW,budget_s=10)['rows']==1


@pytest.mark.parametrize('stage,mod,table', [('forecasts',fc,'forecasts'), ('learning',learn,'predictions')])
def test_archive_rejects_a_late_payload_change(root, monkeypatch, stage, mod, table):
    with closing(mod.connect('soccer')) as db:
        populate(db,stage,1,5)
    old = archive.archive_part

    def concurrent(*args, **kw):
        with closing(mod.connect('soccer')) as other:
            other.execute("UPDATE "+table+" SET payload=? WHERE id='1'", ('{"baseline": 27}',))
            other.commit()
        return old(*args, **kw)

    with monkeypatch.context() as patch:
        patch.setattr(archive, 'archive_part', concurrent)
        with pytest.raises(RuntimeError,match='change touched'):
            maintain(mod, 'soccer',NOW,budget_s=5)
    with closing(mod.connect('soccer')) as db:
        assert json.loads(db.execute("SELECT payload FROM "+table+" WHERE id='1'").fetchone()[0])['baseline']==27
        assert not db.execute('SELECT * FROM exp_archive').fetchall()
        assert not db.execute('SELECT * FROM maintenance_progress').fetchall()
    assert maintain(mod, 'soccer',NOW,budget_s=5)['rows']==3



def test_runtime_retries_only_the_unverified_page(root):
    from sports import expansion_scan as scan
    # The first two pages have already been repacked. A deadline during
    # verification of the next page must still leave the first two behind.
    with closing(learn.connect('tennis')) as db:
        populate(db, "learning", 1, 3 * scan.PAGE + 1)
        db.execute("UPDATE predictions SET payload=?", ('{"archived":"checked.xz","storage_version":2}',))
        db.execute("UPDATE predictions SET payload=? WHERE rowid>?", ('{"archived":"verify.xz"}', 2 * scan.PAGE))
        db.commit()
        sweep = scan.Scan(db, "runtime", time.monotonic()+5.)
        assert len(sweep.take()) == scan.PAGE
        assert sweep.finish() == {'scanned': 3 * scan.PAGE, 'complete': False}
    with closing(learn.connect('tennis')) as db:
        sweep = scan.Scan(db, "runtime", time.monotonic()+5.)
        assert sweep.last == 2 * scan.PAGE
        assert len(sweep.take()) == scan.PAGE and sweep.examined == scan.PAGE
        assert sweep.take()[0]['id'] == str(2 * scan.PAGE + 1)


def test_rollback_retains_archive_verification(root, monkeypatch):
    monkeypatch.setenv("SPORTS_PAGED_UPKEEP_1217", "0")
    with closing(fc.connect('tennis')) as db:
        populate(db, "forecasts", 1, 5)
    legacy = maintain(fc, "tennis", NOW, budget_s=5)
    assert legacy['rows'] == 3 and "scan" not in legacy
    monkeypatch.setenv("SPORTS_PAGED_UPKEEP_1217", "1")
    assert maintain(fc, "tennis", NOW, budget_s=5)['rows'] == 0
    with closing(fc.connect("tennis")) as db:
        assert archive.verify(db,fc.boards.root("tennis") / "archive" / "forecasts")['bad'] == []
