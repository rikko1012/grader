"""The research job may write only Dota-owned research state, never live grades."""
import pytest
import dota_projection_job as job


class Cursor:
    def __init__(self,size=0): self.queries=[];self.size=size;self.last=''
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def execute(self,sql,args=None): self.queries.append((sql,args));self.last=sql
    def fetchone(self): return (self.size,) if 'pg_total_relation_size' in self.last else None
    def fetchall(self): return []


class Connection:
    def __init__(self,cursor): self.c=cursor;self.closed=False
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def cursor(self): return self.c
    def close(self): self.closed=True


def prepare(monkeypatch,size=0):
    import psycopg2,dota_history,workspace_dota
    c=Cursor(size);con=Connection(c)
    monkeypatch.setattr(psycopg2,'connect',lambda *a,**k:con)
    monkeypatch.setattr(job,'load_maps',lambda:[])
    monkeypatch.setattr(job,'load_fixtures',lambda:[])
    monkeypatch.setattr(job,'training_examples',lambda x:[])
    monkeypatch.setattr(job,'evaluate',lambda x:({'id':'old'},[],{}))
    monkeypatch.setattr(dota_history,'board',lambda:({'data':[]},'2026-12-02T00:00:00+00:00'))
    monkeypatch.setattr(dota_history,'read',lambda x:{})
    monkeypatch.setattr(workspace_dota,'normalize',lambda *a:[])
    return c,con


def test_worker_does_not_mutate_source_or_live_grades(monkeypatch):
    c,con=prepare(monkeypatch)
    result=job.run()
    assert not result['release_allowed'] and con.closed
    assert all('DELETE ' not in sql and 'TRUNCATE ' not in sql for sql,_ in c.queries)
    writes=[sql for sql,_ in c.queries if sql.startswith(('INSERT','CREATE','UPDATE'))]
    assert writes and all('dota.projection_' in sql or 'dota.scraper_state' in sql for sql in writes)


def test_storage_cap_stops_without_deleting_history(monkeypatch):
    c,con=prepare(monkeypatch,501*1024*1024)
    with pytest.raises(ValueError,match='storage budget'): job.run()
    assert con.closed and not any(sql.startswith('INSERT') for sql,_ in c.queries)
