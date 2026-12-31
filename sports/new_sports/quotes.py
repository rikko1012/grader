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
from . import player_images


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


# pp-sched-1212: PrizePicks capture spends a FIXED send budget on the leagues whose member lines expire first.
# Why not one read for all leagues: the partner API answers a comma list of league ids with 200 and an empty body
# (2026-11-19 fetch log; expansion_board's empty_listed_tab guard), and an unfiltered read is untested - no reader
# ever made one (the whole board is ~38k projections, ~45 MB, past this read's 8 MB guard; `page` is
# ignored, so it cannot be chunked). So each league stays one request; this decides WHICH league gets each send.
MEMBER_TTL_S=300        # = member.QUOTE_MAX_AGE_S (not imported: member pulls in gradecore; pinned by a test)
LIVE_REFRESH_S=240      # a league with lines is re-read no sooner than this (inside the 300 s member TTL)
SEND_WINDOW_S=1800      # send budget window (30 min: sends bunch after a shared hold; a short window wastes them)
SEND_CAP=28             # PrizePicks sends per SEND_WINDOW_S at most (56/h): the old schedule's own send rate when
                        # PrizePicks is calm (56.6/h in receipt replay; ~50/h in the throttled 2026-12-12 04:04-04:43Z
                        # receipts). Replay: sends <= the old schedule's in every regime - the budget adds no load.
                        # Real 429 / 403 / other failures keep their old schedule (300 s / 3600 s / Retry-After).


def sched_on():
    """SCOUT_NEW_SPORTS_PP_SCHED (default on; =0 is the exact earlier schedule, incl. the nsx flags)."""
    import os
    return os.environ.get('SCOUT_NEW_SPORTS_PP_SCHED','1')!='0'


def send_cap():
    """SEND_CAP, or a LOWER value from SCOUT_NEW_SPORTS_PP_SEND_CAP (never higher: no added PrizePicks load)."""
    import os
    try:return max(1,min(SEND_CAP,int(os.environ.get('SCOUT_NEW_SPORTS_PP_SEND_CAP',SEND_CAP))))
    except (TypeError,ValueError):return SEND_CAP


def _deadline(job):
    """When this league's member lines run out: a league with lines -> its last good capture + the member TTL
    (already past = first in line, oldest first); an empty / never-read / failing league -> its due + the TTL, so
    a league that keeps losing the race still gets a send within one TTL of falling due (no starvation)."""
    if job['live'] and job['last_ok'] is not None:return job['last_ok']+MEMBER_TTL_S
    return job['due']+MEMBER_TTL_S


def _migrate(con):
    # Own tables only: the jobs table keeps its 4 columns, so older code (a reverted deploy) still runs on this db.
    con.execute('CREATE TABLE IF NOT EXISTS sched(sport TEXT PRIMARY KEY,live INTEGER,empties INTEGER)')
    con.execute('CREATE TABLE IF NOT EXISTS sends(token TEXT PRIMARY KEY,at REAL NOT NULL)')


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
        sched=platform=='prizepicks' and sched_on()
        if sched:_migrate(con)
        con.commit();con.execute('BEGIN IMMEDIATE')
        for sport in leagues:con.execute('INSERT OR IGNORE INTO jobs VALUES(?,?,NULL,NULL)',(sport,now))
        lease=con.execute('SELECT expires FROM lease WHERE id=1').fetchone()
        if lease and lease['expires']>now:con.commit();return {'status':'busy'}
        pacing=con.execute('SELECT next_at FROM pacing WHERE id=1').fetchone()
        if pacing and pacing['next_at']>now:
            con.commit();return {'status':'paced','retry_at':pacing['next_at']}
        if sched:
            con.execute('DELETE FROM sends WHERE at<=?',(now-SEND_WINDOW_S,))
            spent=con.execute('SELECT COUNT(*),MIN(at) FROM sends').fetchone()
            if spent[0]>=send_cap():
                # The window's PrizePicks sends are spent: nothing is sent, no league changes.
                con.commit();return {'status':'budget','retry_at':spent[1]+SEND_WINDOW_S}
            due_rows=con.execute('SELECT j.*,s.live,s.empties FROM jobs j LEFT JOIN sched s USING(sport) '
                                 'WHERE j.due<=? AND j.sport IN (%s)'%','.join('?'*len(leagues)),
                                 (now,*leagues)).fetchall()
            job=min(due_rows,key=lambda j:(_deadline(j),j['sport'])) if due_rows else None
        else:
            job=con.execute('SELECT * FROM jobs WHERE due<=? ORDER BY due,sport LIMIT 1',(now,)).fetchone()
        if not job:con.commit();return {'status':'idle'}
        con.execute('INSERT OR REPLACE INTO lease VALUES(1,?,?)',(token,now+90))
        con.execute('INSERT OR REPLACE INTO pacing VALUES(1,?)',(now+30,))
        # The send is booked BEFORE the request (a run killed mid-read still counted); refunded only when the
        # shared hold proves nothing left this worker.
        if sched:con.execute('INSERT INTO sends VALUES(?,?)',(token,now))
        con.commit()
        sport=job['sport'];directory=root/sport
        status_path=directory/('quote-status.json' if platform=='prizepicks' else 'underdog-quote-status.json')
        # sched: the last ANSWER was empty (a held / failed read between two empty answers does not reset it)
        prior_empty=(job['empties'] or 0)>=1 if sched else _prior_empty(status_path,sport)
        try:
            body=reader(sport)
            observed=datetime.fromtimestamp(now,timezone.utc).isoformat() if fixed_now else datetime.now(timezone.utc).isoformat()
            parsed=parser(body,sport,observed)
            audit=parsed.pop("market_audit",{})
            if sport == "cfb" and platform == "prizepicks":
                from . import cfb_price_panel
                cfb_price_panel.capture(parsed, audit, body, observed)
            ensure_quote_history(directory,sport)
            board=_inventory(sport,platform,observed,parsed,directory=directory,audit=audit)
            save(directory/('offers.json' if platform=='prizepicks' else 'underdog-offers.json'),board)
            player_images.remember(directory,sport,platform,body)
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
                    'received':parsed['received'],'excluded':parsed['excluded'],'observed_at':observed,**audit,
                    **({'excluded_markets':parsed['excluded_markets']} if parsed.get('excluded_markets') else {}),
                    'history_error':history_error}
            # An empty board can gain markets at any time. Revisit in five
            # minutes instead of leaving newly listed lines unseen for an hour.
            # The durable provider pacing and Retry-After holds still win.
            due=now+(180 if parsed['received'] else 300)
            if sched and parsed['received']:due=now+LIVE_REFRESH_S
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
            if platform=='prizepicks' and getattr(exc,'held',False) and held and (sched or held_retry_on()):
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
            if sched and result['status']=='captured':
                # live = this answer had projections; a failed / held read leaves live, last_ok and empties alone
                con.execute('INSERT OR REPLACE INTO sched VALUES(?,?,?)',
                            (sport,1 if result['received'] else 0,0 if result['received'] else (job['empties'] or 0)+1))
            if sched and result.get('error')=='HttpError held':
                con.execute('DELETE FROM sends WHERE token=?',(token,))     # nothing was sent: refund the slot
            con.execute('DELETE FROM lease WHERE token=?',(token,));con.commit()
        else:con.rollback()
        save(status_path,{**result,'checked_at':now})
        return result


def _inventory(sport, platform, observed, parsed, *, directory=None, audit=None):
    # Stamp only successful complete parses. An error/retry leaves the last
    # captured file and all its original timestamps untouched.
    board = {**parsed, 'sport': sport, 'platform': platform, 'built_at': observed,
             'inventory_v': 1, 'inventory_rows': len(parsed['offers']), 'member_ready': False}
    if directory is not None and sport == "nhl" and platform == "prizepicks":
        from . import nhl_full
        nhl_full.preceding(directory, board, audit=audit)
    return board


# pp-left-out-1223: the one PrizePicks list can leave a league out (NHL, 2026-12-23: 0 rows under its number while
# Underdog listed the games). Such a league is read on its own, inside the send budget the per-league schedule reserved:
# the list takes SEND_WINDOW_S / 120 s = 15 of the 28 sends of a window, these reads at most OWN_CAP. Nothing is asked for a
# league no other app lists. OFF since Dec 23, 2026: the list was right. PrizePicks had no hockey that night until 08:13Z, when all of
# it came through the one list; the extra reads only asked for an empty page. SCOUT_NEW_SPORTS_OWN_READ=1 turns them on.
OWN_EVERY_S=180         # while its own read has rows (inside the 300 s member TTL)
OWN_EMPTY_S=900         # while its own read is empty too
OWN_CAP=12
OWN_FILE='own-prizepicks.zip'


def own_read_on():
    import os
    return os.environ.get('SCOUT_NEW_SPORTS_OWN_READ','0')=='1'


def _other_app_lists(root,sport,now):
    """True when Underdog's last good read (at most 15 min old) had rows of this league."""
    try:
        with open(Path(root)/sport/'underdog-quote-status.json','rb') as f:data=json.loads(f.read(65537))
        return data.get('status')=='captured' and (data.get('received') or 0)>0 and 0<=now-data['checked_at']<=900
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return False


def _own_table(db):
    db.execute('CREATE TABLE IF NOT EXISTS own_reads(sport TEXT PRIMARY KEY,due REAL,rows INTEGER,at REAL)')


def _own_live(db,now):
    """Leagues whose own read had rows within the member TTL: the list's empty answer must not clear them."""
    return {r[0] for r in db.execute('SELECT sport FROM own_reads WHERE rows>0 AND at>?',(now-MEMBER_TTL_S,))}


def _own_due(db,now):
    if not own_read_on():return None
    row=db.execute('SELECT sport FROM own_reads WHERE due<=? ORDER BY due LIMIT 1',(now,)).fetchone()
    if not row or row[0] not in PP_LEAGUES:return None
    used=db.execute("SELECT count(*) FROM sends WHERE token LIKE 'own-%' AND at>?",(now-SEND_WINDOW_S,)).fetchone()[0]
    return row[0] if used<min(OWN_CAP,max(0,send_cap()-SEND_WINDOW_S//120-1)) else None


def _own_read(db,root,sport,token,now,clock,reader):
    """Read one left-out league and publish it like any other. An empty or failed read changes no file."""
    from .. import pp_slate
    league=PP_LEAGUES[sport];path=root/sport/OWN_FILE;rows,at,error,refund=0,None,None,False
    due=now+OWN_EMPTY_S
    try:
        path.parent.mkdir(parents=True,exist_ok=True)
        (reader or pp_slate.fetch_one)(path,league)
        with pp_slate.Current(path,clock()) as snap:
            rows=snap.header['counts'][str(league)]
            if rows:
                report={**_publish_series(root,sport,snap,'prizepicks',league,prizepicks,''),'source':'own'}
                save(root/sport/'quote-status.json',report)
                at=snap.at;due=at+OWN_EVERY_S
    except Exception as exc:
        rows=0;refund=bool(getattr(exc,'held',False))
        status=getattr(exc,'status',None)
        error='HttpError held' if refund else (f'HTTP {status}' if status else type(exc).__name__)
        due=max(clock()+(60 if status or refund else OWN_EMPTY_S),(getattr(exc,'not_before',None) or 0)+1)
    db.execute('BEGIN IMMEDIATE')
    if not db.execute('SELECT 1 FROM lease WHERE token=?',(token,)).fetchone():
        db.rollback();return {'status':'lease_lost'}
    # a failed read keeps the last good one in force for the rest of its member TTL
    db.execute('UPDATE own_reads SET due=?,rows=CASE WHEN ? THEN rows ELSE ? END,at=COALESCE(?,at) WHERE sport=?',
               (due,error is not None and (refund or error.startswith('HTTP')),rows,at,sport))
    if refund:db.execute('DELETE FROM sends WHERE token=?',(token,))
    db.execute('DELETE FROM lease WHERE token=?',(token,));db.commit()
    return {'status':'captured' if rows else 'empty' if not error else 'retry_scheduled','sport':sport,'source':'own',
            'received':rows,'error':error,'retry_at':due}


def _publish_series(root, sport, snap, platform, league, parser, prefix):
    """One failed league cannot suppress another. Archive only verified records."""
    directory = root/sport
    body = snap.league(league)
    parsed = parser(body,sport,snap.observed,**({'league':league} if platform=='prizepicks' and league!=PP_LEAGUES[sport] else {}))
    observed = snap.observed
    audit = parsed.pop("market_audit", {})
    art = []
    if platform == "prizepicks":
        from . import pp_period_prices
        if parsed.get("price_capacity"):
            audit["price_capacity"] = parsed.pop("price_capacity")
        observed_prices = pp_period_prices.merge(parsed, sport, snap, body, parser, art=art)
        if observed_prices:
            audit["period_prices"] = observed_prices
        if sport == "cfb":
            from . import cfb_price_panel
            cfb_price_panel.capture(parsed, audit, body, observed)
    directory.mkdir(parents=True,exist_ok=True)
    save(directory/(prefix+'offers.json'),_inventory(sport,platform,observed,parsed,directory=directory,audit=audit))
    player_images.remember(directory,sport,platform,body,period=art)
    del body
    problem = None
    try:
        ensure_quote_history(directory,sport)
        hist = record_quote_history(directory,parsed['offers'],observed,budget_s=2)
        if not isinstance(hist,dict) or hist.get('state')!='ok' or (hist.get('archive') or {}).get('error'):
            problem = 'quote_archive_error'
    except Exception as exc:
        problem = type(exc).__name__
    return {'status':'captured','platform':platform,'sport':sport,'offers':len(parsed['offers']),
            'received':parsed['received'],'excluded':parsed['excluded'],'history_error':problem,
            'observed_at':observed,**audit,
            'source':'combined','checked_at':snap.at,
            **({'excluded_markets':parsed['excluded_markets']} if parsed.get('excluded_markets') else {})}


def _inventory_gap(root, provider, platform, at, started):
    """Only an independent comparison against this completed source can advance a turn."""
    import os
    from .. import listed_coverage
    if (os.environ.get("SCOUT_INVENTORY_RECHECK_1229", "1") != "1"
            or not listed_coverage.enabled() or at < started):
        return False
    path = root / provider.FILE
    src = provider.listed_now(path) if platform == "prizepicks" else provider.listed_now(path, at)
    if src.get("at") != at:
        return False
    for item in listed_coverage.status(root, {platform:src}, at):
        proof = item.get('last_gap') or {}
        if (item.get('missing') and proof.get('at') == at and proof.get('missing') == item['missing']
                and not any(item.get(k) for k in listed_coverage.FAILURES if k != 'missing')
                and item['missing'] > proof['observations'].get('live_fixture',0)):
            return True
    return False


def _reserve_recheck(db, platform, now):
    """Advance one ordinary read per budget window. Never send from the audit or a member request."""
    cap = send_cap() if platform == "prizepicks" else SEND_CAP
    # Preserve the normal 120s cadence and at least one free recovery slot.
    if cap <= SEND_WINDOW_S // 120 or db.execute('SELECT count(*) FROM sends').fetchone()[0] >= cap - 1:
        return False
    db.execute('CREATE TABLE IF NOT EXISTS inventory_recheck(id INTEGER PRIMARY KEY, at REAL)')
    if db.execute('SELECT 1 FROM inventory_recheck WHERE at>?', (now-SEND_WINDOW_S,)).fetchone():
        return False
    db.execute('INSERT OR REPLACE INTO inventory_recheck VALUES(1,?)', (now,))
    return True


def combined(root, *, platform="prizepicks", clock=time.time, reader=None, own_reader=None):
    """Spend one reserved send on all leagues. Share the existing lease, budget,
    network holds and member TTL. The regular per-league scheduler is the fallback.
    """
    if platform=="prizepicks":
        from .. import pp_slate as provider
        leagues,parser,prefix=PP_LEAGUES,prizepicks,""
        if not sched_on():
            return tick(root)
    elif platform=="underdog":
        from .. import ud_slate as provider
        from . import underdog
        leagues,parser,prefix=underdog.SPORT_IDS,underdog.parse,"underdog-"
    else:
        raise ValueError("unknown platform")
    if not provider.enabled():
        return tick(root,platform=platform)
    now = clock()
    root = Path(root)
    root.mkdir(parents=True,exist_ok=True)
    token = uuid.uuid4().hex
    with closing(sqlite3.connect(root/(prefix+'quote-jobs.db'),timeout=3)) as db:
        _migrate(db)
        db.execute('CREATE TABLE IF NOT EXISTS lease(id INTEGER PRIMARY KEY,token TEXT,expires REAL)')
        db.execute('CREATE TABLE IF NOT EXISTS pacing(id INTEGER PRIMARY KEY,next_at REAL)')
        db.execute('CREATE TABLE IF NOT EXISTS jobs(sport TEXT PRIMARY KEY,due REAL,last_ok REAL,error TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS combined(id INTEGER PRIMARY KEY,due REAL,fallback REAL,error TEXT)')
        _own_table(db)
        db.commit()
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT due,fallback FROM combined WHERE id=1').fetchone()
        if row and row[1]>now:
            db.commit()
            return tick(root,platform=platform)
        own = None
        if row and row[0]>now:
            own = _own_due(db,now) if platform=='prizepicks' else None
            if not own:
                return {'status':'paced','retry_at':row[0]}
            token = 'own-'+token
        if db.execute('SELECT 1 FROM lease WHERE expires>?',(now,)).fetchone():
            return {'status':'busy'}
        if db.execute('SELECT 1 FROM pacing WHERE next_at>?',(now,)).fetchone():
            return {'status':'paced'}
        db.execute('DELETE FROM sends WHERE at<=?',(now-SEND_WINDOW_S,))
        if db.execute('SELECT count(*) FROM sends').fetchone()[0]>=(send_cap() if platform=='prizepicks' else SEND_CAP):
            db.commit()
            return {'status':'budget'}
        db.execute('INSERT OR REPLACE INTO lease VALUES(1,?,?)',(token,now+90))
        db.execute('INSERT OR REPLACE INTO pacing VALUES(1,?)',(now+30,))
        db.execute('INSERT INTO sends VALUES(?,?)',(token,now))
        db.commit()
        if own:
            return _own_read(db,root,own,token,now,clock,own_reader)
        error, fallback, refund, reports = None,0,False,{}
        kept = _own_live(db,now) if platform=='prizepicks' and own_read_on() else set()
        left_out, listed = [], []
        try:
            path = root/provider.FILE
            (reader or provider.fetch)(path)
            with provider.Current(path,clock()) as snap:
                due=snap.at + provider.REFRESH
                now_at = provider.moved(snap.header) if platform=='prizepicks' else {}
                for sport in leagues:
                    if platform=='prizepicks':
                        league = now_at.get(sport)
                        if str(league) not in snap.header['counts']:    # found in this very list: its rows are kept from the next one
                            league = leagues[sport]
                        rows = snap.header['counts'].get(str(league),0)
                        if rows:
                            listed.append(sport); kept.discard(sport)
                        elif sport in kept:
                            continue            # its own read is still good: the list's silence does not clear it
                        elif own_read_on() and _other_app_lists(root,sport,now):
                            left_out.append(sport)
                    else:
                        league = leagues[sport]
                    try:
                        report = _publish_series(root,sport,snap,platform,league,parser,prefix)
                    except Exception as exc:
                        report = dict(status='retry_scheduled',sport=sport,platform=platform,source='combined',error=type(exc).__name__,
                                      checked_at=clock(),retry_at=due)
                    reports[sport] = report
                    try:
                        save(root/sport/(prefix+'quote-status.json'),report)
                    except OSError:
                        report['history_error']='status_write_failed'
        except Exception as exc:
            refund = bool(getattr(exc,'held',False))
            status = getattr(exc,'status',None)
            error = 'HttpError held' if refund else (f'HTTP {status}' if status else type(exc).__name__)
            cooldown = 1 if refund else 3600 if status==403 else 60
            due = max(clock()+cooldown,(getattr(exc,'not_before',None) or 0)+1)
            if not refund and not status and isinstance(exc,(ValueError,KeyError,TypeError)):
                # The endpoint changed shape. Retain good files, fall back on the
                # next paced tick, and automatically probe the fast path later.
                fallback = clock()+900
            for sport in leagues:
                if sport not in reports and sport not in kept:
                    report=dict(status='retry_scheduled',platform=platform,source='combined',
                                sport=sport,error=error,checked_at=now,retry_at=due)
                    try:
                        save(root/sport/(prefix+'quote-status.json'),report)
                    except OSError:
                        pass
        candidate = False
        if not error:
            try:
                candidate = _inventory_gap(root, provider, platform, snap.at, now)
            except Exception:
                # A missing diagnostic must never interfere with primary publishing.
                pass
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM lease WHERE token=?',(token,)).fetchone():
            return {'status':'lease_lost'}
        recheck = False
        if candidate and clock() < snap.at + 60 < due:
            try:
                recheck = _reserve_recheck(db, platform, now)
            except sqlite3.Error:
                pass
            if recheck:
                due = snap.at + 60
        for sport, report in reports.items():
            if report['status']!='captured':
                continue
            db.execute('INSERT OR REPLACE INTO jobs VALUES(?,?,?,?)',
                       (sport,due,report['checked_at'],report.get('history_error')))
            db.execute('INSERT OR REPLACE INTO sched VALUES(?,?,?)',
                       (sport,int(bool(report['received'])),int(not report['received'])))
        if refund:
            db.execute('DELETE FROM sends WHERE token=?',(token,))
        for sport in listed:
            db.execute('DELETE FROM own_reads WHERE sport=?',(sport,))
        for sport in left_out:
            db.execute('INSERT OR IGNORE INTO own_reads VALUES(?,?,0,NULL)',(sport,now))
        db.execute('INSERT OR REPLACE INTO combined VALUES(1,?,?,?)',(due,fallback,error))
        db.execute('DELETE FROM lease WHERE token=?',(token,))
        db.commit()
        return dict(status='retry_scheduled' if error else 'partial' if any(
            r['status']!='captured' or r.get('history_error') for r in reports.values()) else 'captured',
            error=error,retry_at=due,sports=reports,**({'inventory_recheck': True} if recheck else {}))


def main():
    from ..config import DATA_DIR
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=DATA_DIR/'new_sports')
    p.add_argument('--platform',choices=('prizepicks','underdog'),default='prizepicks');a=p.parse_args()
    report=combined(a.root,platform=a.platform)
    print(json.dumps(report,sort_keys=True))


if __name__=='__main__':main()
