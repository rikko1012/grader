"""Bounded GitHub-only history worker. Never writes to a serving database."""
import argparse
import json
import os
from pathlib import Path
import time

SPORTS=('nba','nfl','soccer','tennis','mlb','nhl','wnba','cbb','cfb','valorant','cod')


def outcome(sport, report):
    """A source outage cannot become a green empty collection."""
    if sport in ('nba','nfl'):
        sections=[v for k,v in report.items() if k.startswith(sport+':') and isinstance(v,dict)]
        if not sections:return 'idle'
        return 'failed' if all(v.get('errors',0)>0 and not (v.get('stored',0) or v.get('have',0))
                               for v in sections) else 'collected'
    if sport in ('soccer','tennis'):
        return 'failed' if not report.get('records') and (report.get('errors') or
                            report.get('storage') in ('full','backfill_paused')) else 'collected'
    if report.get('status')=='collected':
        return 'failed' if report.get('errors') and not report.get('new_rows') else 'collected'
    return 'failed' if report.get('status') in ('retry_scheduled','lease_lost') else 'idle'


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--sport',choices=SPORTS,required=True)
    p.add_argument('--minutes',type=int,default=40)
    a=p.parse_args()
    if os.environ.get('GITHUB_ACTIONS')!='true':
        raise SystemExit('This backfill worker runs in GitHub Actions only')
    if not 1<=a.minutes<=180:raise SystemExit('minutes must be 1..180')
    root=Path(os.environ['SPORTS_DATA_DIR']).resolve()
    runner=Path(os.environ['RUNNER_TEMP']).resolve()
    if not root.is_relative_to(runner):raise SystemExit('isolated runner data directory required')
    if os.environ.get('SPORTS_DB_DSN') or os.environ.get('CS2_DATA_DIR'):
        raise SystemExit('production database configuration is forbidden')
    root.mkdir(parents=True,exist_ok=True)
    end=time.monotonic()+a.minutes*60; successes=0;failures=0;reports=[]
    while time.monotonic()<end-25:
        if a.sport in ('nba','nfl'):
            from sports.games import backfill_job,store
            db=store.connect()
            try:report=backfill_job.run(db,[a.sport],min(120,end-time.monotonic()-20))
            finally:db.close()
        elif a.sport in ('soccer','tennis'):
            from sports.expansion_history import collect
            report=collect(a.sport,max_requests=12,max_seconds=min(120,end-time.monotonic()-20))
        else:
            from sports.new_sports.automatic import tick
            report=tick(root/'new_sports',sport=a.sport,
                        kind='archive' if a.sport in ('valorant','cod') else 'backfill',catch_up=True)
        reports.append(report)
        # Keep a bounded progress report. Databases/cursors contain full history.
        reports=reports[-100:]
        state=outcome(a.sport,report)
        successes+=int(state=='collected');failures+=int(state=='failed')
        summary={'sport':a.sport,'batches':successes,'failed_batches':failures,
                 'reports':reports,'production_changed':False}
        # The NBA/NFL collector persists its next relist time. Reopening it every
        # 30 seconds cannot advance history once every section is deferred.
        no_work_due = a.sport in ('nba','nfl') and state == 'idle' and report.get('budget') == 'left'
        if no_work_due:
            summary['stop_reason']='no_work_due_until_collector_relist'
            summary['coverage_complete']=False
        (root/'backfill-report.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
        print(json.dumps(report),flush=True)
        if no_work_due:
            break
        time.sleep(min(30,max(0,end-time.monotonic())))
    if failures and not successes:raise SystemExit('No successful collection batch; inspect preserved progress report')


if __name__=='__main__':main()
