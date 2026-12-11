import copy
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace

import pytest
from scripts import github_sport_backfill as worker
from sports.new_sports import store
from sports.tests.test_new_sports_1210 import rows


def setup_worker(monkeypatch,tmp_path):
    monkeypatch.setenv('GITHUB_ACTIONS','true')
    monkeypatch.setenv('RUNNER_TEMP',str(tmp_path))
    root=tmp_path/'nba';root.mkdir()
    monkeypatch.setenv('SPORTS_DATA_DIR',str(root))
    monkeypatch.delenv('SPORTS_DB_DSN',raising=False)
    monkeypatch.delenv('CS2_DATA_DIR',raising=False)
    monkeypatch.setattr('sys.argv',['backfill','--sport','nba'])
    return root


def test_disk_reserve_stops_before_collector_and_preserves_saved_files(monkeypatch,tmp_path):
    root=setup_worker(monkeypatch,tmp_path)
    saved=root/'cursor.json';saved.write_text('{"offset":17}')
    monkeypatch.setattr(worker.shutil,'disk_usage',lambda p:SimpleNamespace(free=1024))
    from sports.games import store as games
    monkeypatch.setattr(games,'connect',lambda:pytest.fail('No collector may start below reserve'))
    with pytest.raises(SystemExit,match='Disk reserve'):worker.main()
    assert saved.read_text()=='{"offset":17}'
    report=json.loads((root/'backfill-report.json').read_text())
    assert report['stop_reason']=='disk_reserve' and not report['coverage_complete']


def test_github_advances_rosters_and_active_team_history_not_only_calendar(monkeypatch,tmp_path):
    from sports.new_sports import automatic
    root=setup_worker(monkeypatch,tmp_path)
    monkeypatch.setattr('sys.argv',['backfill','--sport','cbb','--minutes','2'])
    monkeypatch.setattr(worker,'storage_check',lambda root:{'state':'ok'})
    elapsed=[0.0]
    monkeypatch.setattr(worker.time,'monotonic',lambda:elapsed[0])
    monkeypatch.setattr(worker.time,'sleep',lambda seconds:elapsed.__setitem__(0,elapsed[0]+seconds))
    original=automatic.tick
    def collected(sport,day,root,max_details):
        return {'sport':sport,'cycle_complete':True,'new_rows':1}
    def tick(root,**kwargs):
        return original(root,now=1796947200+elapsed[0],collector=collected,
                        entity_collector=collected,priority_collector=collected,**kwargs)
    monkeypatch.setattr(automatic,'tick',tick)
    worker.main()
    with automatic.connect(root/'new_sports') as con:
        done={r['kind'] for r in con.execute("SELECT kind FROM jobs WHERE sport='cbb' AND last_success IS NOT NULL")}
        assert {'entities','priority','backfill'}<=done
        assert con.execute("SELECT COUNT(*) FROM jobs WHERE sport!='cbb' AND last_success IS NOT NULL").fetchone()[0]==0


def test_partial_failure_does_not_turn_green_after_idle(monkeypatch,tmp_path):
    root=setup_worker(monkeypatch,tmp_path)
    from sports.games import store as games,backfill_job
    class DB:
        def close(self):pass
    monkeypatch.setattr(games,'connect',DB)
    reports=iter([{'nba:2027:2':{'stored':10,'have':0,'errors':1}}, {'budget':'left'}])
    monkeypatch.setattr(backfill_job,'run',lambda *a:next(reports))
    monkeypatch.setattr(worker.time,'sleep',lambda *a:None)
    monkeypatch.setattr(worker,'storage_check',lambda root:{'state':'ok'})
    with pytest.raises(SystemExit,match='incomplete batches'):worker.main()
    report=json.loads((root/'backfill-report.json').read_text())
    assert report['degraded_batches']==1 and report['state']=='attention'


def test_capacity_does_not_reject_identical_reread_or_delete_history(tmp_path):
    path=tmp_path/'history.db';row=rows('valorant')[0]
    assert store.append(path,[row])==1
    assert store.append(path,[row],max_mb=0)==0
    changed=copy.deepcopy(row);changed['stats']['kills']+=1
    changed['known_at']=changed['observed_at']='2026-12-11T06:00:00+00:00'
    with pytest.raises(RuntimeError,match='capacity'):store.append(path,[changed],max_mb=0)
    returned=store.history(path,'valorant',row['player_id'])
    assert len(returned)==1
    with store.open_store(path) as con:
        revision,payload=con.execute('SELECT revision,payload FROM observations').fetchone()
    assert returned[0]['_revision']==revision
    assert {k:v for k,v in returned[0].items() if k!='_revision'}==row
    assert json.loads(payload)==row  # read metadata never rewrites the saved source


def test_seven_history_writers_run_concurrently_without_cross_sport_rows(tmp_path):
    sports=('wnba','cbb','cfb','mlb','nhl','valorant','cod')
    def run(sport):
        path=tmp_path/sport/'history.db';sample=rows(sport)
        assert sample
        first=store.append(path,sample)
        assert store.append(path,sample)==0
        got=store.history(path,sport,sample[0]['player_id'])
        assert got and all(r['sport']==sport for r in got)
        with store.open_store(path) as con:
            assert con.execute('pragma quick_check').fetchall()==[('ok',)]
        return first
    with ThreadPoolExecutor(max_workers=7) as pool:
        assert all(n>0 for n in pool.map(run,sports))


def test_capacity_reserves_entire_batch_and_rolls_back_without_losing_old_rows(tmp_path):
    path=tmp_path/'history.db'
    original=rows('valorant')[0]
    store.append(path,[original])
    with closing(store.open_store(path)) as con:
        saved=con.execute('SELECT * FROM observations').fetchall()
        current=sum(p.stat().st_size for p in (path,tmp_path/'history.db-wal') if p.exists())
        additions=[]
        for i in range(20):
            row=copy.deepcopy(original)
            row['event_id']=f"valorant:vlr:capacity-{i}"
            row['context']={**row.get('context',{}),'source_note':'x'*1000}
            additions.append(row)
        # There is room at entry, but not for the whole batch. The old check
        # reused only the starting file size and accepted every new row.
        with pytest.raises(RuntimeError,match='capacity'):
            store.append(path,additions,max_mb=(current+20000)/1024**2)
        assert con.execute('SELECT * FROM observations').fetchall()==saved
        assert con.execute('PRAGMA quick_check').fetchall()==[('ok',)]


def test_pregame_capacity_keeps_old_facts_and_accepts_identical_poll(tmp_path,monkeypatch):
    from sports.new_sports import facts
    at='2026-12-11T06:00:00Z'
    assert facts.append(tmp_path,'cbb','event','1',{'value':2},at)
    monkeypatch.setattr(facts,'MAX_BYTES',0)
    assert not facts.append(tmp_path,'cbb','event','1',{'value':2},at)
    with pytest.raises(RuntimeError,match='capacity'):
        facts.append(tmp_path,'cbb','event','1',{'value':3},at)
    assert facts.as_of(tmp_path,'cbb','event','1',at)['facts']=={'value':2}


def test_capacity_warning_before_hard_stop_includes_wal(tmp_path,monkeypatch):
    folder=tmp_path/'new_sports'/'cbb';folder.mkdir(parents=True)
    db=folder/'pregame.db'
    with db.open('wb') as f:f.truncate(90*1024**2)
    with (folder/'pregame.db-wal').open('wb') as f:f.truncate(8*1024**2)
    monkeypatch.setattr(worker.shutil,'disk_usage',lambda p:SimpleNamespace(free=8*1024**3))
    result=worker.storage_check(tmp_path)
    assert result['state']=='ok' and len(result['capacity_warnings'])==1
    assert result['capacity_warnings'][0]['bytes']==98*1024**2
