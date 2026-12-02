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
