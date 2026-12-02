"""Isolated scheduled Dota research worker. Writes only new Dota-owned tables.

No release switch: all forecasts remain candidates. Training runs outside Render.
Existing member models, source tables and saved grades are never updated.
"""
import json
import os
import tempfile
from pathlib import Path
from datetime import datetime,timezone
from collections import Counter
from dota_projection import History,training_examples,digest,timestamp
from dota_projection_data import load_maps,load_fixtures,coverage
from dota_projection_fit import evaluate
from dota_projection_candidate import project,card_context,observed_result


def run():
    import psycopg2
    import dota_history
    import workspace_dota
    import hltv
    now=datetime.now(timezone.utc)
    maps=load_maps()
    # Explicit development-only fitting. Original observations retained separately.
    examples=training_examples([{**g,'observed_at':g['ended_at']} for g in maps])
    artifact,residuals,report=evaluate(examples)
    artifact['timing_verified']=False
    artifact['id']=digest({k:v for k,v in artifact.items() if k!='id'})
    bundle={'artifact':artifact,'residuals':residuals}
    body,observed=dota_history.board()
    records=workspace_dota.normalize(body,now.timestamp())
    names=dota_history.read(records);fixtures=load_fixtures();history=History(maps)
    candidates=[];excluded=Counter()
    for record in records:
        dota_history.attach(record,names);record['offer']['seen_at']=observed
        pid=record['player'].get('source_id')
        matches=[f for f in fixtures if pid and any(str(p['player_id'])==pid for p in f['players']) and
                 abs((timestamp(f['started_at'])-timestamp(record['event']['start_utc'])).total_seconds())<=900]
        if len(matches)!=1:
            excluded['missing_or_ambiguous_fixture']+=1;continue
        try:
            candidates.append(project(record,matches[0],history,bundle,now.isoformat()))
        except ValueError as exc:
            excluded[str(exc)]+=1
    con=psycopg2.connect(os.environ.get('DOTA_DB_DSN') or hltv.dsn(),connect_timeout=5)
    try:
        with con,con.cursor() as c:
            c.execute('SET statement_timeout=15000')
            c.execute('''CREATE TABLE IF NOT EXISTS dota.projection_candidates (
                forecast_key text PRIMARY KEY, made_at timestamptz NOT NULL,
                body jsonb NOT NULL)''')
            c.execute('''CREATE TABLE IF NOT EXISTS dota.projection_source_snapshots (
                content_hash text PRIMARY KEY, observed_at timestamptz NOT NULL DEFAULT now(),
                body jsonb NOT NULL)''')
            c.execute('''CREATE TABLE IF NOT EXISTS dota.projection_models (
                artifact_id text PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT now(), body jsonb NOT NULL)''')
            c.execute('''CREATE TABLE IF NOT EXISTS dota.projection_results (
                revision_id text PRIMARY KEY, observed_at timestamptz NOT NULL DEFAULT now(), body jsonb NOT NULL)''')
            c.execute("SELECT pg_total_relation_size('dota.projection_candidates')+pg_total_relation_size('dota.projection_source_snapshots')+pg_total_relation_size('dota.projection_models')+pg_total_relation_size('dota.projection_results')")
            if c.fetchone()[0]>500*1024*1024:
                raise ValueError('Dota candidate storage budget reached; archive review required')
            c.execute('''INSERT INTO dota.projection_source_snapshots(content_hash,body)
                VALUES (%s,%s::jsonb) ON CONFLICT DO NOTHING''',(digest(maps),json.dumps(maps)))
            c.execute('INSERT INTO dota.projection_models(artifact_id,body) VALUES(%s,%s::jsonb) ON CONFLICT DO NOTHING',
                      (artifact['id'],json.dumps(bundle)))
            contexts=[]
            for f in candidates:
                f['source_snapshot_id']=digest(maps)
                # Re-reading one unchanged offer/model keeps its first forecast.
                key=digest({'identity':f['identity'],'artifact_id':f['artifact_id']})
                c.execute('''INSERT INTO dota.projection_candidates VALUES(%s,%s,%s::jsonb)
                    ON CONFLICT DO NOTHING''',(key,f['made_at'],json.dumps(f)))
                contexts.append({'identity':f['identity'],'rows':card_context(f)})
            c.execute('''INSERT INTO dota.scraper_state(key,value,updated_at) VALUES
                ('dota_lane_context_v1',%s,now()) ON CONFLICT(key)
                DO UPDATE SET value=EXCLUDED.value,updated_at=EXCLUDED.updated_at''',
                (json.dumps({'observed_at':now.isoformat(),'contexts':contexts}),))
            # Bounded, resumable correction scan. Previous result revisions remain.
            c.execute("SELECT value FROM dota.scraper_state WHERE key='dota_result_cursor_v1'")
            cursor=c.fetchone();cursor=cursor[0] if cursor else ''
            c.execute('SELECT forecast_key,body FROM dota.projection_candidates WHERE forecast_key>%s ORDER BY forecast_key LIMIT 500',(cursor,))
            batch=c.fetchall()
            for _,forecast in batch:
                outcome=observed_result(forecast,maps)
                if outcome:
                    c.execute('INSERT INTO dota.projection_results(revision_id,body) VALUES(%s,%s::jsonb) ON CONFLICT DO NOTHING',
                              (digest(outcome),json.dumps(outcome)))
            next_cursor=batch[-1][0] if len(batch)==500 else ''
            c.execute('''INSERT INTO dota.scraper_state(key,value) VALUES('dota_result_cursor_v1',%s)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=now()''',(next_cursor,))
    finally:
        con.close()
    return {'coverage':coverage(maps),'comparison':report,'forecasts':len(candidates),
            'excluded':dict(excluded),'release_allowed':False}


if __name__=='__main__':
    print(json.dumps(run(),indent=2))
