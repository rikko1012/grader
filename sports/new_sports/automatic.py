"""Durable, bounded history automation. No source work happens in member requests.

One invocation performs one small batch. Recent games, yesterday's late finals,
and the rolling year backfill have independent cursors and retry state. This job
does NOT yet run odds, projections or settlement; those require separate adapters.
"""
import argparse
import json
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .catalog import NEW_SPORTS
from .collect import collect

LEASE_SECONDS = 240
DATE_SPORTS = tuple(s for s in NEW_SPORTS if s not in ('cod', 'valorant'))


def connect(root):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    con=sqlite3.connect(root/'automation.db', timeout=5)
    con.row_factory=sqlite3.Row
    con.execute('PRAGMA journal_mode=WAL')
    con.execute('''CREATE TABLE IF NOT EXISTS jobs (
        sport TEXT NOT NULL, kind TEXT NOT NULL, day TEXT NOT NULL,
        due REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
        last_success REAL, last_error TEXT, report TEXT,
        PRIMARY KEY(sport,kind))''')
    con.execute('CREATE TABLE IF NOT EXISTS lease (id INTEGER PRIMARY KEY CHECK(id=1), token TEXT, expires REAL)')
    con.execute('CREATE TABLE IF NOT EXISTS source_holds (source TEXT PRIMARY KEY, until REAL NOT NULL)')
    return con


def source(sport):
    return 'espn' if sport in ('wnba','cbb','cfb') else sport


def seed(con, today, now):
    for sport in NEW_SPORTS:
        kinds=('recent','previous','backfill','entities','priority') if sport in DATE_SPORTS else ('recent','archive','entities')
        for kind in kinds:
            day=today-timedelta(days=1 if kind=='previous' else 2 if kind=='backfill' else 0)
            con.execute('INSERT OR IGNORE INTO jobs(sport,kind,day,due) VALUES(?,?,?,?)',
                        (sport,kind,str(day),now))


def tick(root, *, now=None, collector=collect, archive_collector=None, entity_collector=None, priority_collector=None,
         sport=None, kind=None, catch_up=False, recent_only=False, include_splits=False):
    """Persistent single-writer lease, automatic retry, no deletes of player data.

    The parent scheduler's 180 s kill is shorter than the 240 s lease. A killed
    invocation is safely reclaimable; an expired owner may not update job state.
    """
    if sport is not None and sport not in NEW_SPORTS:raise ValueError('unsupported sport worker')
    if kind is not None and kind not in ('recent','previous','backfill','entities','priority','archive'):
        raise ValueError('unsupported worker kind')
    now=time.time() if now is None else float(now)
    today=datetime.fromtimestamp(now,timezone.utc).date()
    token=uuid.uuid4().hex
    with closing(connect(root)) as con:
        con.execute('BEGIN IMMEDIATE')
        seed(con,today,now)
        split_run=include_splits and catch_up and not recent_only and sport in ('cfb','nhl')
        allow_gaps=catch_up and not recent_only and sport in ('nhl','cbb') and kind is None
        if allow_gaps:
            from .collect import cbb_gaps, hockey_gaps
            targets=cbb_gaps(root,now) if sport=="cbb" else hockey_gaps(root,now)
            if targets:
                con.execute("INSERT OR IGNORE INTO jobs(sport,kind,day,due) VALUES(?,?,?,?)",
                            (sport,'late_boxes',str(today),now))
        if split_run:
            con.execute("INSERT OR IGNORE INTO jobs(sport,kind,day,due) VALUES(?,?,?,?)",
                        (sport,'splits',str(today),now))
        lease=con.execute('SELECT expires FROM lease WHERE id=1').fetchone()
        if lease and lease['expires']>now:
            con.commit();return {'status':'busy'}
        jobs=con.execute('SELECT * FROM jobs WHERE due<=? ORDER BY due, sport, kind',(now,)).fetchall()
        holds={r['source']:r['until'] for r in con.execute('SELECT * FROM source_holds')}
        job=next((r for r in jobs if holds.get(source(r['sport']),0)<=now
                  and (r['kind']!='splits' or split_run)
                  and (r['kind']!='late_boxes' or (allow_gaps and targets))
                  and (sport is None or r['sport']==sport) and (kind is None or r['kind']==kind)
                  and (not recent_only or r['kind'] in ('recent','previous','entities'))),None)
        if job is None:
            con.commit();return {'status':'idle'}
        con.execute('INSERT OR REPLACE INTO lease VALUES(1,?,?)',(token,now+LEASE_SECONDS))
        con.commit()
        sport,kind=job['sport'],job['kind']
        day=today if kind=='recent' else today-timedelta(days=1) if kind=='previous' else datetime.fromisoformat(job['day']).date()
        try:
            if kind=='late_boxes':
                report=collector(sport,today,root,max_details=4,target_list=targets,cursor_name='late-boxes')
            elif kind=='splits':
                from .split_collect import batch
                report=batch(sport,today,root,max_details=4)
            elif kind=='priority':
                from .priority import batch
                report=(priority_collector or batch)(sport,today,root,max_details=4)
            elif kind=='archive':
                from .archive import batch
                report=(archive_collector or batch)(sport,today,root,max_details=4)
            elif kind=='entities':
                from .discover import batch
                report=(entity_collector or batch)(sport,today,root,max_details=4)
            else:
                report=collector(sport,day,root,max_details=4)
            if not isinstance(report,dict) or 'cycle_complete' not in report:
                raise ValueError('collector did not report coverage progress')
        except Exception as exc:
            attempts=job['attempts']+1
            delay=min(21600,300*2**min(attempts-1,7))
            response=getattr(exc,'response',None)
            code=getattr(response,'status_code',None)
            if code in (403,429):
                delay=max(delay,3600)
                retry=(getattr(response,'headers',{}) or {}).get('Retry-After','')
                try:delay=max(delay,min(86400,max(0,int(retry))))
                except (TypeError,ValueError):pass
            # Do not copy arbitrary exception text: HTTP errors may contain query credentials.
            error=type(exc).__name__+(f' HTTP {code}' if code else '')
            con.execute('BEGIN IMMEDIATE')
            current=con.execute('SELECT token FROM lease WHERE id=1').fetchone()
            if not current or current['token']!=token:
                con.rollback();return {'status':'lease_lost'}
            con.execute('UPDATE jobs SET attempts=?,last_error=?,due=? WHERE sport=? AND kind=?',
                        (attempts,error,now+delay,sport,kind))
            if code in (403,429):
                con.execute('INSERT OR REPLACE INTO source_holds VALUES(?,?)',(source(sport),now+delay))
            con.execute('DELETE FROM lease WHERE token=?',(token,));con.commit()
            result={'status':'retry_scheduled','sport':sport,'kind':kind,'error':error,'retry_at':now+delay}
            if sport == "nhl" and kind == "splits" and error == "ReadTimeout":
                tag = getattr(exc, "nhl_split_target", None)
                if isinstance(tag, str) and len(tag) == 64 and all(c in "0123456789abcdef" for c in tag):
                    result["failed_target"] = tag
            target = getattr(exc, 'failed_target', None)
            if (sport == 'cbb' and kind == 'backfill' and error == 'SSLError'
                    and isinstance(target, str) and (target == 'index'
                         or (target.isascii() and target.isdigit() and len(target) <= 20))):
                result.update(failed_date=str(day), failed_target=target)
            return result
        else:
            complete=report['cycle_complete']
            if kind=='backfill' and complete:
                day-=timedelta(days=1)
                if day<today-timedelta(days=365):day=today-timedelta(days=2)
            interval=300 if not complete or kind in ('backfill','archive') else 900 if kind in ('recent','entities') else 1800
            if kind=='entities' and report.get('needs_calendar_followup'):
                interval=300  # use the normal incomplete cadence until new fixture dates have been seen
            if kind=='archive' and report.get('year_cycle_complete'):interval=86400
            if kind=='splits':interval=1800 if complete else 30
            if kind=='late_boxes':interval=300 if report.get('errors') else 60
            if catch_up and kind in ('backfill','archive') and not report.get('year_cycle_complete'):
                interval=30
            con.execute('BEGIN IMMEDIATE')
            current=con.execute('SELECT token FROM lease WHERE id=1').fetchone()
            if not current or current['token']!=token:
                con.rollback();return {'status':'lease_lost'}
            con.execute('UPDATE jobs SET day=?,attempts=0,last_error=NULL,last_success=?,due=?,report=? WHERE sport=? AND kind=?',
                        (str(day),now,now+interval,json.dumps(report),sport,kind))
            con.execute('DELETE FROM lease WHERE token=?',(token,));con.commit()
            if sport == "nhl" and kind == "splits" and report.get("verified_split_reads"):
                report["split_started_at"] = now
            return {'status':'collected','kind':kind,**report}


def main():
    from ..config import DATA_DIR
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=DATA_DIR/'new_sports')
    p.add_argument('--batches',type=int,default=6)
    p.add_argument('--recent-only',action='store_true',
                   help='Serving workers refresh current data; historical backfills run on GitHub')
    args=p.parse_args()
    if not 1<=args.batches<=6:p.error('batches must be 1..6')
    # Amortize scheduler startup without one long uncheckpointed backfill. Each
    # tick retains its own durable progress and lease. Never start another batch
    # after 90 s; the parent hard timeout remains 180 s for a slow final request.
    started=time.monotonic()
    for _ in range(args.batches):
        if time.monotonic()-started>=90:break
        result=tick(args.root,recent_only=args.recent_only);print(json.dumps(result,sort_keys=True),flush=True)
        if result.get('status') in ('idle','busy','lease_lost'):break


def status(root, *, now=None, recent_only=False):
    """Small, read-only owner status. A successful empty slate is not fresh stats."""
    path=Path(root)/'automation.db'
    now=time.time() if now is None else float(now)
    if not path.exists():return {'state':'not_started','jobs':[]}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=0.2)) as con:
            con.row_factory=sqlite3.Row
            jobs=[]
            for row in con.execute('SELECT * FROM jobs ORDER BY sport,kind LIMIT 32'):
                r=dict(row)
                if recent_only and r['kind'] not in ('recent','previous','entities'):
                    continue
                r['report']=json.loads(r['report']) if r['report'] else None
                r['overdue_s']=max(0,now-r['due'])
                r['state']='retrying' if r['last_error'] else 'never_completed' if r['last_success'] is None else 'coverage_gaps' if any((r['report'] or {}).get(k) for k in ('errors','series_only')) else 'overdue' if r['overdue_s']>3600 else 'scheduled'
                jobs.append(r)
            return {'state':'attention' if any(r['state']!='scheduled' for r in jobs) else 'scheduled',
                    'jobs':jobs,'history_only':True,
                    'historical_backfill_location':'github' if recent_only else 'this_worker'}
    except (sqlite3.Error,ValueError):
        return {'state':'unavailable','jobs':[]}


if __name__=='__main__':main()
