"""Background offer capture for the expansion; never enables a member tab.

One paced source request per invocation. Last-good snapshots retain original
observation times on failure. Revisions use the existing append/archive system.
"""
import argparse
import json
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path

from .. import net
from ..lines import PP_URL,PP_HEADERS
from ..expansion_sources import pp_consumer_read
from ..expansion_board import record_quote_history,ensure_quote_history
from .offers import PP_LEAGUES,prizepicks
from .archive import save


def fetch(sport):
    return pp_consumer_read('new_sports_'+sport,PP_URL,
        lambda:net.get_json(PP_URL,params={'league_id':PP_LEAGUES[sport],'per_page':1000,
                            'single_stat':'true','game_mode':'pickem'},headers=PP_HEADERS,
                            timeout=25,tries=1,max_bytes=8_000_000),budget=[5.0])


def tick(root,*,now=None,reader=None,platform='prizepicks'):
    if platform=='prizepicks':leagues=PP_LEAGUES;parser=prizepicks;reader=reader or fetch
    elif platform=='underdog':
        from . import underdog
        leagues=underdog.SPORT_IDS;parser=underdog.parse;reader=reader or underdog.fetch
    else:raise ValueError('unsupported quote platform')
    fixed_now=now is not None
    now=time.time() if now is None else now
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    token=uuid.uuid4().hex
    jobs_file='quote-jobs.db' if platform=='prizepicks' else 'underdog-quote-jobs.db'
    with closing(sqlite3.connect(root/jobs_file,timeout=3)) as con:
        con.row_factory=sqlite3.Row
        con.execute('CREATE TABLE IF NOT EXISTS jobs(sport TEXT PRIMARY KEY,due REAL,last_ok REAL,error TEXT)')
        con.execute('CREATE TABLE IF NOT EXISTS lease(id INTEGER PRIMARY KEY,token TEXT,expires REAL)')
        con.execute('CREATE TABLE IF NOT EXISTS pacing(id INTEGER PRIMARY KEY,next_at REAL)')
        con.commit();con.execute('BEGIN IMMEDIATE')
        for sport in leagues:con.execute('INSERT OR IGNORE INTO jobs VALUES(?,?,NULL,NULL)',(sport,now))
        lease=con.execute('SELECT expires FROM lease WHERE id=1').fetchone()
        if lease and lease['expires']>now:con.commit();return {'status':'busy'}
        pacing=con.execute('SELECT next_at FROM pacing WHERE id=1').fetchone()
        if pacing and pacing['next_at']>now:
            con.commit();return {'status':'paced','retry_at':pacing['next_at']}
        job=con.execute('SELECT * FROM jobs WHERE due<=? ORDER BY due,sport LIMIT 1',(now,)).fetchone()
        if not job:con.commit();return {'status':'idle'}
        con.execute('INSERT OR REPLACE INTO lease VALUES(1,?,?)',(token,now+90))
        con.execute('INSERT OR REPLACE INTO pacing VALUES(1,?)',(now+30,));con.commit()
        sport=job['sport'];directory=root/sport
        try:
            body=reader(sport)
            observed=datetime.fromtimestamp(now,timezone.utc).isoformat() if fixed_now else datetime.now(timezone.utc).isoformat()
            parsed=parser(body,sport,observed)
            ensure_quote_history(directory,sport)
            board={'sport':sport,'built_at':observed,**parsed,'member_ready':False}
            save(directory/('offers.json' if platform=='prizepicks' else 'underdog-offers.json'),board)
            # Quotes cannot disappear because history archival is temporarily busy.
            history_error=None
            try:
                history_status=record_quote_history(directory,parsed['offers'],observed,budget_s=3)
                if not isinstance(history_status,dict) or history_status.get('state')!='ok':
                    history_error='quote_history_'+str((history_status or {}).get('state','missing_status'))
                elif (history_status.get('archive') or {}).get('error'):
                    history_error='quote_archive_error'
            except Exception as exc:history_error=type(exc).__name__
            result={'status':'captured','platform':platform,'sport':sport,'offers':len(parsed['offers']),
                    'received':parsed['received'],'excluded':parsed['excluded'],
                    **({'excluded_markets':parsed['excluded_markets']} if parsed.get('excluded_markets') else {}),
                    'history_error':history_error}
            # An empty board can gain markets at any time. Revisit in five
            # minutes instead of leaving newly listed lines unseen for an hour.
            # The durable provider pacing and Retry-After holds still win.
            due=now+(180 if parsed['received'] else 300)
            error=history_error
        except Exception as exc:
            code=getattr(exc,'status',None)
            held=getattr(exc,'not_before',None)
            due=max(now+(3600 if code==403 else 300),held or 0)
            error=type(exc).__name__+(f' HTTP {code}' if code else '')
            result={'status':'retry_scheduled','sport':sport,'error':error,'retry_at':due}
        con.execute('BEGIN IMMEDIATE')
        current=con.execute('SELECT token FROM lease WHERE id=1').fetchone()
        if current and current['token']==token:
            con.execute('UPDATE jobs SET due=?,last_ok=COALESCE(?,last_ok),error=? WHERE sport=?',
                        (due,now if result['status']=='captured' else None,error,sport))
            con.execute('DELETE FROM lease WHERE token=?',(token,));con.commit()
        else:con.rollback()
        save(directory/('quote-status.json' if platform=='prizepicks' else 'underdog-quote-status.json'),{**result,'checked_at':now})
        return result


def main():
    from ..config import DATA_DIR
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=DATA_DIR/'new_sports')
    p.add_argument('--platform',choices=('prizepicks','underdog'),default='prizepicks');a=p.parse_args()
    print(json.dumps(tick(a.root,platform=a.platform),sort_keys=True))


if __name__=='__main__':main()
