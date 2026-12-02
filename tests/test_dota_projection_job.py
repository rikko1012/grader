"""The research job reads schema dota and writes ONLY grader-owned local storage."""
import sqlite3
import pytest
import dota_projection_job as job


def prepare(monkeypatch):
    import psycopg2,dota_history,workspace_dota
    def refuse(*a,**k):
        raise AssertionError('the research job must not open a Postgres connection for writing')
    monkeypatch.setattr(psycopg2,'connect',refuse)
    monkeypatch.setattr(job,'load_maps',lambda:[])
    monkeypatch.setattr(job,'load_fixtures',lambda:[])
    monkeypatch.setattr(job,'load_prop_lines',lambda:None)
    monkeypatch.setattr(job,'training_examples',lambda x:[])
    monkeypatch.setattr(job,'evaluate',lambda x,lines=None:({'id':'old'},[],{'metrics':{}}))
    monkeypatch.setattr(dota_history,'board',lambda:({'data':[]},'2026-12-02T00:00:00+00:00'))
    monkeypatch.setattr(dota_history,'read',lambda x:{})
    monkeypatch.setattr(workspace_dota,'normalize',lambda *a:[])


def test_worker_never_writes_schema_dota(monkeypatch,tmp_path):
    prepare(monkeypatch)
    statements=[]
    real=sqlite3.connect
    def spy(*a,**k):
        con=real(*a,**k);con.set_trace_callback(statements.append);return con
    monkeypatch.setattr(sqlite3,'connect',spy)
    path=tmp_path/'research.db'
    result=job.run(path)
    assert not result['release_allowed'] and result['journal']==str(path)
    assert statements and not any('dota.' in s or 'scraper_state' in s for s in statements)
    assert all('DELETE ' not in s and 'TRUNCATE ' not in s for s in statements)
    with real(path) as c:
        tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {'dota_models','dota_source_snapshots','dota_results','dota_state','dota_reports'}<=tables


def test_job_source_has_no_postgres_writes():
    import inspect
    source=inspect.getsource(job)
    assert 'psycopg2' not in source and 'dota.scraper_state' not in source and 'dota.projection_' not in source


def test_storage_cap_stops_without_deleting_history(monkeypatch,tmp_path):
    prepare(monkeypatch)
    path=tmp_path/'research.db';path.write_bytes(b'x')
    monkeypatch.setattr(job,'STORAGE_BUDGET',0)
    with pytest.raises(ValueError,match='storage budget'): job.run(path)
    assert path.read_bytes()==b'x'


def test_first_seen_timing_used_when_every_map_has_it():
    maps=[{'ended_at':'2026-06-01T03:00:00+00:00','observed_at':'2026-06-01T02:40:00+00:00','timing_verified':True}]
    same,verified=job.timed_maps(maps)
    assert verified and same==maps
    old,verified=job.timed_maps([{**maps[0],'timing_verified':False}])
    assert not verified and old[0]['observed_at']==maps[0]['ended_at']


def test_mixed_database_keeps_verified_timing_and_lane_fetch_times():
    """One legacy map (NULL first_seen_at) must not move every map's availability back to
    match end, and the fallback never moves lane facts earlier than their fetched_at."""
    from datetime import timedelta
    from dota_projection import History
    from tests.test_dota_projection import BASE, roster, game
    from tests.test_dota_projection_engine import with_lanes
    fetched=(BASE+timedelta(days=40)).isoformat()
    past=[{**with_lanes(game(n)),'lanes_available':fetched,'timing_verified':True} for n in range(10)]
    legacy={**with_lanes(game(15)),'series_id':999,'map_id':9991,'timing_verified':False,'lanes_available':fetched}
    selected,verified=job.timed_maps(past+[legacy])
    assert not verified and job.verified_share(past+[legacy])==pytest.approx(10/11)
    assert selected[:10]==past                                   # verified maps untouched
    assert selected[10]['observed_at']==legacy['ended_at'] and selected[10]['lanes_available']==fetched
    asof=(BASE+timedelta(days=20)).isoformat()                   # before the lanes were fetched
    v=History(selected).features(roster(1)[0],roster(1),roster(2),asof)['values']
    assert v['player_lane_observed_maps']==0 and v.get('pred_lane_gold_diff10') is None
    # Lanes fetched before match end (clock skew) are still not available before the result.
    early={**legacy,'lanes_available':(BASE-timedelta(days=1)).isoformat()}
    assert job.timed_maps([early])[0][0]['lanes_available']==early['ended_at']


def test_retrospective_run_keeps_lane_fetch_times(tmp_path,monkeypatch):
    import dota_projection_run as R
    seen={}
    monkeypatch.setattr(R,'training_examples',lambda maps:seen.setdefault('maps',maps) and [])
    maps=[{'map_id':1,'series_id':1,'ended_at':'2026-06-01T00:40:00+00:00','observed_at':'2026-06-05T00:00:00+00:00',
           'lanes':{'11':{'lane_role':1}},'lanes_available':'2026-07-01T00:00:00+00:00','players':[]}]
    R.run(maps,tmp_path,retrospective=True)
    assert seen['maps'][0]['observed_at']==maps[0]['ended_at']
    assert seen['maps'][0]['lanes_available']=='2026-07-01T00:00:00+00:00'
