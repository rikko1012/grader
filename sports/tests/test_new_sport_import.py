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
