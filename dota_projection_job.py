"""Isolated scheduled Dota research worker.

The grader's login is READ-ONLY on schema dota (the collector's schema): this job only
reads it. Every grader-owned write (candidates, model bundles, source snapshots, result
revisions, cursors, reports) goes to a local SQLite research store
(DOTA_CANDIDATE_JOURNAL, the same journal the card bridge reads). Nothing is ever
written to Postgres.

No release switch: all forecasts remain candidates. Training runs outside Render.
Existing member models, source tables and saved grades are never updated.
"""
import json
import os
import sqlite3
from pathlib import Path
from datetime import datetime,timezone
from collections import Counter
from dota_projection import History,training_examples,digest,timestamp
from dota_projection_data import load_maps,load_fixtures,load_prop_lines,coverage,fallback_timing
from dota_projection_fit import evaluate
from dota_projection_candidate import project,observed_result,save

STORAGE_BUDGET=500*1024*1024
DEFAULT_JOURNAL='dota_candidates.db'


def research_store(path):
    """Grader-owned SQLite research tables (append-only except the small state table)."""
    con=sqlite3.connect(path,timeout=5)
    con.executescript('''
        CREATE TABLE IF NOT EXISTS dota_source_snapshots(content_hash TEXT PRIMARY KEY, observed_at TEXT NOT NULL, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS dota_models(artifact_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS dota_results(revision_id TEXT PRIMARY KEY, observed_at TEXT NOT NULL, forecast_id TEXT NOT NULL, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS dota_reports(id TEXT PRIMARY KEY, created_at TEXT NOT NULL, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS dota_state(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
    ''')
    return con


def timed_maps(maps):
    """Per-map timing: collector first_seen_at availability for timing_verified maps, the
    development fallback (match result reconstructed from match end, lane facts kept at
    their real fetched_at) for the rest. Returns (maps, all_verified); a mixed export is
    the normal case while legacy rows without first_seen_at stay in the 6-month window."""
    selected=[g if g.get('timing_verified') else fallback_timing(g) for g in maps]
    return selected,bool(maps) and all(g.get('timing_verified') for g in maps)


def verified_share(maps):
    return sum(bool(g.get('timing_verified')) for g in maps)/len(maps) if maps else None


def run(journal=None):
    import dota_history
    import workspace_dota
    journal=str(journal or os.environ.get('DOTA_CANDIDATE_JOURNAL') or DEFAULT_JOURNAL)
    now=datetime.now(timezone.utc)
    if Path(journal).is_file() and Path(journal).stat().st_size>STORAGE_BUDGET:
        raise ValueError('Dota candidate storage budget reached; archive review required')
    maps=load_maps()
    selected,verified=timed_maps(maps)
    examples=training_examples(selected)
    artifact,residuals,report=evaluate(examples,load_prop_lines())
    artifact['timing_verified']=verified
    artifact['timing_verified_share']=verified_share(maps)
    artifact['id']=digest({k:v for k,v in artifact.items() if k!='id'})
    bundle={'artifact':artifact,'residuals':residuals}
    import dota_pp_direct
    body,observed=dota_pp_direct.research_board()
    records=workspace_dota.normalize(body,now.timestamp())
    names=dota_history.read(records);fixtures=load_fixtures();history=History(selected)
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
    stamp=now.isoformat()
    snapshot_id=digest(maps)
    for f in candidates:
        f['source_snapshot_id']=snapshot_id
        save(journal,f)
    con=research_store(journal)
    try:
        with con:
            con.execute('INSERT OR IGNORE INTO dota_source_snapshots VALUES(?,?,?)',(snapshot_id,stamp,json.dumps(maps)))
            con.execute('INSERT OR IGNORE INTO dota_models VALUES(?,?,?)',(artifact['id'],stamp,json.dumps(bundle)))
            con.execute('INSERT OR IGNORE INTO dota_reports VALUES(?,?,?)',(digest(report),stamp,json.dumps(report)))
            # Bounded, resumable correction scan. Previous result revisions remain.
            con.execute('CREATE TABLE IF NOT EXISTS dota_candidates(id TEXT PRIMARY KEY, made_at TEXT NOT NULL, body TEXT NOT NULL)')
            row=con.execute("SELECT value FROM dota_state WHERE key='result_cursor_v1'").fetchone()
            cursor=row[0] if row else ''
            batch=con.execute('SELECT id,body FROM dota_candidates WHERE id>? ORDER BY id LIMIT 500',(cursor,)).fetchall()
            for _,saved in batch:
                outcome=observed_result(json.loads(saved),maps)
                if outcome:
                    con.execute('INSERT OR IGNORE INTO dota_results VALUES(?,?,?,?)',
                                (digest(outcome),stamp,outcome['forecast_id'],json.dumps(outcome)))
            next_cursor=batch[-1][0] if len(batch)==500 else ''
            con.execute('''INSERT INTO dota_state VALUES('result_cursor_v1',?,?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at''',(next_cursor,stamp))
    finally:
        con.close()
    return {'coverage':coverage(maps),'comparison':report,'forecasts':len(candidates),'timing_verified':verified,
            'timing_verified_share':verified_share(maps),
            'journal':journal,'excluded':dict(excluded),'release_allowed':False}


if __name__=='__main__':
    print(json.dumps(run(),indent=2))
