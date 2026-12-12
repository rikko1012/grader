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


def held_retry_on():
    """SCOUT_NEW_SPORTS_HELD_RETRY=1 (default OFF): a held PrizePicks read retries
    at the hold end instead of 300 s later. OFF by default because it turns idle
    starts into sends (more PrizePicks load); Codex / owner decide when to enable.
    Real 429 / 403 / other failures keep their schedule either way."""
    import os
    return os.environ.get('SCOUT_NEW_SPORTS_HELD_RETRY','0')=='1'


EMPTY_BACKOFF_S=900


def empty_backoff_on():
    """SCOUT_NEW_SPORTS_EMPTY_BACKOFF (default on; =0 keeps every empty league on the 5 min recheck). PrizePicks
    only (it frees shared PrizePicks slots); capture_health.EMPTY_LIMIT_S keeps these rows 'empty', not 'stale'."""
    import os
    return os.environ.get('SCOUT_NEW_SPORTS_EMPTY_BACKOFF','1')!='0'


def _prior_empty(path,sport):
    """True only when this sport's last status was a captured answer with 0 projections. Missing / unreadable /
    failed / non-empty -> False (missing is not zero)."""
    try:
        with open(path,'rb') as f:raw=f.read(65537)
        if len(raw)>65536:return False
        data=json.loads(raw)
        return data.get('sport')==sport and data.get('status')=='captured' and data.get('received')==0
    except (OSError,ValueError,TypeError,AttributeError):
        return False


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
        status_path=directory/('quote-status.json' if platform=='prizepicks' else 'underdog-quote-status.json')
        prior_empty=_prior_empty(status_path,sport)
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
                    'received':parsed['received'],'excluded':parsed['excluded'],'history_error':history_error}
            # An empty board can gain markets at any time. Revisit in five
            # minutes instead of leaving newly listed lines unseen for an hour.
            # The durable provider pacing and Retry-After holds still win.
            due=now+(180 if parsed['received'] else 300)
            if platform=='prizepicks' and not parsed['received'] and prior_empty and empty_backoff_on():
                # nsx-empty-1212: a second empty answer in a row (an off-season
                # league) is rechecked in 15 min, freeing shared PrizePicks
                # slots for leagues with lines. The first empty after lines
                # keeps the 5 min recheck.
                due=now+EMPTY_BACKOFF_S
            error=history_error
        except Exception as exc:
            code=getattr(exc,'status',None)
            held=getattr(exc,'not_before',None)
            if platform=='prizepicks' and getattr(exc,'held',False) and held and held_retry_on():
                # nsx-held-1212: a shared hold / 429 pause was still in force,
                # so NOTHING was sent. Retry when the hold ends (the shared
                # pacing still decides the send), not 300 s later: 300 s is the
                # member quote TTL, so the old delay took this sport off the
                # member board unless its last capture was still very recent.
                due=max(now+1,held+1)
                error='HttpError held'
            else:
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
        save(status_path,{**result,'checked_at':now})
        return result


def main():
    from ..config import DATA_DIR
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=DATA_DIR/'new_sports')
    p.add_argument('--platform',choices=('prizepicks','underdog'),default='prizepicks');a=p.parse_args()
    print(json.dumps(tick(a.root,platform=a.platform),sort_keys=True))


if __name__=='__main__':main()
