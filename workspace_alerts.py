"""Opt-in saved-filter Whop push, independent of an open browser (SCOUT_BACKGROUND_ALERTS + WHOP_API_KEY +
WHOP_NOTIFICATION_EXPERIENCE_ID, all set by the owner in Render; any missing = off).

https://docs.whop.com/api-reference/notifications/create-notification
Requires notification:create and an explicitly configured experience. The
separate private delivery database holds consented Whop destinations; ordinary
workspace receipts still contain hashed member identities only.

Phase 4 delivery rules (one server-side job, never a member request):
  - cooldown: at most one message per member per SCOUT_ALERT_COOLDOWN_S (default 900 s); a match found inside the cooldown is
    kept for the next tick, never lost and never sent twice;
  - per-member daily cap: SCOUT_ALERT_DAILY messages per rolling 24 h (default 12); over the cap the matches are marked seen and
    not sent (no flood after the cap lifts);
  - deep link: each message opens the prop it names (SCOUT_ALERT_DEEPLINK, default on in the running server);
  - unsubscribe: every message ends with a one-tap link (signed per member) that turns delivery off; the in-page toggle does too;
  - dry run: preview() computes exactly what the next tick would send, without writing or sending (admin page).
The page-only feature (matches shown while the research screen is open) is called "Live highlight"; it never claims delivery.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from contextlib import contextmanager

_THREAD=None
_LOCK=threading.Lock()
_STATUS={'state':'not_started'}
COOLDOWN_DEFAULT=900
DAILY_DEFAULT=12
UNSUB_PATH='/alerts/unsubscribe'


def configured():
    return (os.getenv('SCOUT_BACKGROUND_ALERTS')=='1' and bool(os.getenv('WHOP_API_KEY'))
            and os.getenv('WHOP_NOTIFICATION_EXPERIENCE_ID','').startswith('exp_'))


def _int_env(name,default,low,high):
    try:v=int(os.getenv(name) or default)
    except ValueError:v=default
    return max(low,min(v,high))


def cooldown_s():
    return _int_env('SCOUT_ALERT_COOLDOWN_S',COOLDOWN_DEFAULT,60,86400)


def daily_cap():
    return _int_env('SCOUT_ALERT_DAILY',DAILY_DEFAULT,1,200)


@contextmanager
def connect(root):
    path=Path(root)/'workspace_alerts.db'
    db=sqlite3.connect(path,timeout=3)
    db.row_factory=sqlite3.Row
    db.execute('PRAGMA journal_mode=WAL')
    db.execute('CREATE TABLE IF NOT EXISTS subscriptions(member TEXT PRIMARY KEY, destination TEXT NOT NULL, '
               'sports TEXT NOT NULL, consent_at REAL NOT NULL, expires_at REAL NOT NULL, last_sent REAL NOT NULL DEFAULT 0, status TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS seen(member TEXT NOT NULL, rule TEXT NOT NULL, revision TEXT NOT NULL, '
               'at REAL NOT NULL, PRIMARY KEY(member,rule,revision))')
    db.execute('CREATE TABLE IF NOT EXISTS baselines(member TEXT NOT NULL, rule TEXT NOT NULL, PRIMARY KEY(member,rule))')
    db.execute('CREATE TABLE IF NOT EXISTS deliveries(member TEXT NOT NULL, at REAL NOT NULL)')
    db.commit()
    if os.name!='nt': path.chmod(0o600)
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:db.close()


def _forget(db,member):
    for table in ('subscriptions','seen','baselines','deliveries'):db.execute(f'DELETE FROM {table} WHERE member=?',(member,))
    import notify
    notify.forget(db,member)                         # notify-1227: every kind of message stops with it, whatever SCOUT_NOTIFY says


def subscription(root,member,enabled=None,destination=None,sports=(),now=None):
    now=time.time() if now is None else now
    with connect(root) as db:
        if enabled is False:
            _forget(db,member)
        elif enabled is True:
            if not configured() or not destination or not destination.startswith('user_'):
                raise ValueError('Whop push is not configured for this signed-in account')
            db.execute('INSERT INTO subscriptions VALUES (?,?,?,?,?,0,?) ON CONFLICT(member) DO UPDATE SET '
                       'destination=excluded.destination,sports=excluded.sports,consent_at=excluded.consent_at,'
                       'expires_at=excluded.expires_at,status=excluded.status',
                       (member,destination,json.dumps(list(sports)),now,now+30*86400,'enabled'))
        r=db.execute('SELECT expires_at,last_sent,status FROM subscriptions WHERE member=?',(member,)).fetchone()
        sent=db.execute('SELECT count(*) FROM deliveries WHERE member=? AND at>?',(member,now-86400)).fetchone()[0]
        return {'configured':bool(configured()),'enabled':bool(r and r['expires_at']>now),
                'expires_at':r['expires_at'] if r else None,'last_sent':r['last_sent'] if r else None,
                'status':r['status'] if r else 'off','sent_24h':sent,'daily_cap':daily_cap(),'cooldown_s':cooldown_s()}


# ------------------------------------------------------------------------------------------------ unsubscribe link

def _secret():
    s=os.getenv('SCOUT_ALERT_SECRET') or ''
    if not s and os.getenv('WHOP_API_KEY'):
        s=hashlib.sha256(('scout-alert-unsubscribe|'+os.environ['WHOP_API_KEY']).encode()).hexdigest()
    return s.encode()


def unsub_token(member):
    key=_secret()
    return hmac.new(key,('unsub|'+member).encode(),hashlib.sha256).hexdigest()[:32] if key else None


def unsub_ok(member,token):
    good=unsub_token(member) if isinstance(member,str) and member else None
    return bool(good and isinstance(token,str) and hmac.compare_digest(good,token))


def unsub_url(member,base=None):
    t=unsub_token(member)
    if not t:return None
    if base is None:
        import whop_auth
        base=whop_auth.public_url()
    from urllib.parse import quote
    return f"{base.rstrip('/')}{UNSUB_PATH}?m={quote(member,safe='')}&t={t}"


# ------------------------------------------------------------------------------------------------------ matching

def _market_key(r):
    return (r['sport'],r['event']['id'],r['player']['key'],json.dumps(r['market'],sort_keys=True))


def _different_lines(rows):
    """Index once per worker tick, rather than scan the board for every member/row."""
    groups={}
    for r in rows:
        try: groups.setdefault(_market_key(r),{}).setdefault(r['offer']['platform'],set()).add(r['offer']['line'])
        except (KeyError,TypeError,ValueError): continue
    out=set()
    for key,books in groups.items():
        if (key[3] and json.loads(key[3]).get('line_type')) in ('goblin','demon','alternate','alt'):continue
        books={b:v for b,v in books.items() if len(v)==1}      # differ-1224: an app with a ladder of lines disagrees with nobody (upgrade-hub.js different())
        for book,lines in books.items():
            other=set().union(*(v for b,v in books.items() if b!=book))
            for line in lines:
                if other-{line}: out.add((key,book,line))
    return out


def actionable(r):
    """False when the record has no pick members can take on its side: the server's os-3 fact says so (offer_sides.py), or the
    offer states that side is not offered. A record without per-side offer facts keeps today's reading (offered)."""
    sc=r.get('scout') or {}
    if sc.get('reliability') and sc.get('chance_withheld'):return False
    if (sc.get('offer_fact') or {}).get('actionable') is False:return False
    side=sc.get('side')
    return not (side in ('over','under') and ((r.get('offer') or {}).get(side) or {}).get('offered') is False)


GA_ALERT_FLAG='SCOUT_GA_ALERT_GUARD'      # ga-guards-1221 rollback: "0" = a ga row is refused only under a minimum-grade rule, as before


def ga_alert_guard_on():
    return os.environ.get(GA_ALERT_FLAG,'1').strip().lower() not in ('0','false','off','no')


def ga_row(r):
    """ga-guards-1221: a row that is never a member alert in ANY mode (minimum grade, side, 'all', watched, moved, soon, diff):
    a ga-1 opened letter (scout.ga), a grade-only 0U letter (scout.no_stake 'grade_only'), or a research-only row that is not a
    slip pick (research_only and slip_ok not True; a new-sport letter the policy staked keeps slip_ok True and still alerts)."""
    sc=r.get('scout') or {}
    return bool(sc.get('ga') or sc.get('no_stake')=='grade_only' or (r.get('research_only') and r.get('slip_ok') is not True))


def _target_match(r, f):
    """A target follows one player's standard line across reprices, never an alternate or a lookalike."""
    from math import isfinite
    target=f['lineTarget']
    if not isinstance(target,dict) or type(target.get('v')) is not int or target['v']!=1:return False
    m,o,s=r['market'],r['offer'],r['scout']
    if (m.get('line_type')!='standard' or m.get('promo') or r.get('comparison_only') or r.get('inventory_only')
            or r.get('extra') or r.get('view_only') or s.get('hold') or s.get('chance_withheld') or ga_row(r) or not actionable(r)):return False
    side=f.get('side')
    if side not in ('over','under') or s.get('side')!=side or (o.get(side) or {}).get('offered') is not True:return False
    if not all(isinstance(v,str) and v.strip() for v in
               (r['sport'],o['platform'],r['event']['id'],r['player']['key'],m['stat'],m['period'])):return False
    if (f.get('sport')!=r['sport'] or f.get('book')!=o['platform'] or f.get('game')!=r['sport']+'|'+r['event']['id']
            or f.get('stat')!=r['sport']+'|'+m['stat'] or target.get('player')!=r['player']['key']
            or target.get('period')!=m['period']):return False
    line,limit=o['line'],target['limit']
    try:
        if not all(type(n) in (int,float) and isfinite(n) for n in (line,limit)):return False
    except OverflowError:return False
    return line<=limit if side=='over' else line>=limit


def match(r,f,watch,rows,now,differences=None):
    try:
        from datetime import datetime
        # Skip other sports and apps before parsing timestamps or resolving target conditions.
        if f.get('sport','all') not in ('all',r['sport']) or f.get('book','all') not in ('all',r['offer']['platform']):return False
        for k,v in (('side',r['scout']['side']),('stat',r['sport']+'|'+r['market']['stat']),('game',r['sport']+'|'+r['event']['id'])):
            if f.get(k,'all') not in ('all',v):return False
        if ga_alert_guard_on() and ga_row(r):return False
        # Same non-actionable rows as gaBlocked() in web/upgrade.js, even if letters are displayed.
        if (r.get('scout') or {}).get('no_stake') in ('missing_history','pair_research','unmatched_forecast','model_zero'):return False
        if (r['event'].get('started') or r['event'].get('locked')
                or r['event'].get('status') not in (None,'scheduled','upcoming','pregame')):return False
        start=datetime.fromisoformat(r['event']['start_utc'].replace('Z','+00:00')).timestamp()
        if start<=now or r['state']['kind'] not in ('fresh','ok','ready','live'):return False
        league=f.get('league')
        if league and league!='all' and league!=r['sport']+'|'+(r['event'].get('competition') or ''):return False
        lock=r['event'].get('lock_utc')
        if lock and lock!=r['event']['start_utc'] and datetime.fromisoformat(lock.replace('Z','+00:00')).timestamp()<=now:return False
        offer=r['offer']
        expiry=offer.get('expires_at')
        if expiry is not None or offer['platform']=='dabble':
            seen=datetime.fromisoformat(offer['seen_at'].replace('Z','+00:00')).timestamp()
            if seen>now or (offer['platform']=='dabble' and now>=seen+900):return False
            if expiry is not None and datetime.fromisoformat(expiry.replace('Z','+00:00')).timestamp()<=now:return False
        if 'lineTarget' in f and not _target_match(r,f):return False
        minimum=f.get('minGrade','all')
        if (minimum!='all' or f.get('side','all')!='all') and not actionable(r):
            # Codex decision 4 (2026-12-03): a grade or side rule names a pick; a line whose Grader side the app does not offer
            # (or whose offered side the model does not favour, os-3 offer_fact) has none, so it never alerts as one
            return False
        if minimum!='all':
            order=('C-','C','C+','B-','B','B+','A-','A','A+')      # the board's own list (upgrade-hub.js gradeAll)
            grade=r['scout'].get('grade')
            if minimum not in order or grade not in order or r['scout'].get('hold') or order.index(grade)<order.index(minimum):return False
            if r['scout'].get('ga'):return False   # ga-1 (owner 2026-12-21, letters only): an opened letter never alerts as a pick
        if f.get('soonOnly') and start-now>3600:return False
        if f.get('movedOnly') and r['offer'].get('moved_from') is None:return False
        if f.get('watched') and r['sport']+'|'+r['player']['key'] not in watch:return False
        if f.get('onlyDiff'):
            differences=_different_lines(rows) if differences is None else differences
            if (_market_key(r),r['offer']['platform'],r['offer']['line']) not in differences:return False
        text=' '.join(str(x or '') for x in (r['player']['name'],r['player'].get('team'),r['event'].get('label'),r['market']['stat_label']))
        return str(f.get('q') or '').lower() in text.lower()
    except (KeyError,TypeError,ValueError,AttributeError):return False   # a row without a start time stopped every alert


ALERTS_PATH='/?#/alerts'
DEEPLINK_FLAG='SCOUT_ALERT_DEEPLINK'        # owner flag: off = every alert links to the alerts list, as before


def deeplink_on():
    return os.environ.get(DEEPLINK_FLAG)=='1'


def prop_path(r):
    """The deep link from an alert to the prop it names: the hub opens that sport's board with the row expanded
    (web/upgrade-hub.js openPending). The key is the hub's own row key, sport|platform|offer_id, percent-encoded.
    Anything missing -> the alerts list, never a guessed prop."""
    from urllib.parse import quote
    try:
        sport,book,offer=str(r['sport']),str(r['offer']['platform']),str(r['offer']['offer_id'])
    except (KeyError,TypeError):return ALERTS_PATH
    if not (sport and book and offer):return ALERTS_PATH
    return '/?#scout/board?sport='+quote(sport,safe='')+'&open='+quote(sport+'|'+book+'|'+offer,safe='')


def deliver(destination,title,content,session=None,rest_path=ALERTS_PATH):
    return post(destination,title,content,session,rest_path)[0]


def post(destination,title,content,session=None,rest_path=ALERTS_PATH):
    """-> (state, seconds): the seconds only after a 429, when it is certain that nothing was sent and how long Whop asks us to wait"""
    import requests
    sender=session or requests
    path=rest_path if isinstance(rest_path,str) and rest_path.startswith('/?#') and len(rest_path)<=400 else ALERTS_PATH
    response=sender.post('https://api.whop.com/api/v1/notifications',timeout=10,allow_redirects=False,
        headers={'Authorization':'Bearer '+os.environ['WHOP_API_KEY']},json={
            'experience_id':os.environ['WHOP_NOTIFICATION_EXPERIENCE_ID'],'user_ids':[destination],
            'title':title[:100],'content':content[:500],'rest_path':path})
    # Never log the response or token. An uncertain result is not blindly resent.
    # Whop's documented answer is 202 "notification queued" (docs of 2026-12); 200 {success: true} is the one of before.
    if response.status_code==202 or (response.status_code==200 and response.json().get('success') is True):return 'queued',0
    if response.status_code==429:
        try:wait=float(response.headers.get('Retry-After') or 0)
        except (AttributeError,TypeError,ValueError):wait=0
        return 'delivery_failed',max(5,min(wait or 60,3600))
    return ('delivery_refused' if response.status_code in (401,403,404) else 'delivery_failed'),0


def message(member,label,r,more,base=None,tail=None):
    """(title, content, rest_path) of one delivery. Content stays within Whop's 500 characters with the unsubscribe link kept whole.
    tail="": for a member's own device, which needs no link."""
    text=(f"{label}: {r['player']['name']} · {r['offer']['line']} {r['market']['stat_label']} · {r['offer']['platform']}"
          +(f", plus {more} more matching line{'s' if more>1 else ''}" if more else '')+". Recheck the current line in Prop Grader.")
    stop=unsub_url(member,base) if tail is None else None
    if tail is None:tail=f" Stop these alerts: {stop}" if stop else " Turn alerts off in Prop Grader > Alerts."
    content=text[:max(0,500-len(tail))]+tail
    return 'Prop Grader · '+str(label),content,(prop_path(r) if deeplink_on() else ALERTS_PATH)


def _scan(db,root,sub,state_for,rows,now,differences,write):
    """-> (notices, cap_hit). All matching for one subscriber; writes seen / baseline rows only when write is True."""
    m=sub['member']
    prefs=(state_for(m).get('prefs') or {}).get('researchHub') or {}
    allowed=set(json.loads(sub['sports']))
    available=[r for r in rows if r['sport'] in allowed]
    notices=[]
    cool=now-sub['last_sent']<cooldown_s()
    for rule in (prefs.get('alerts') or [])[:12]:
        if not isinstance(rule,dict) or not isinstance(rule.get('filters'),dict):continue
        # A changed rule establishes a fresh baseline, never a flood.
        rid=hashlib.sha256(json.dumps(rule,sort_keys=True).encode()).hexdigest()
        baseline=db.execute('SELECT 1 FROM baselines WHERE member=? AND rule=?',(m,rid)).fetchone()
        found=[r for r in available if match(r,rule['filters'],prefs.get('watch') or [],available,now,differences)]
        for r in found:
            rev=hashlib.sha256(json.dumps([r['sport'],r['offer']['platform'],r['offer']['offer_id'],r['offer']['revision']]).encode()).hexdigest()
            seen=db.execute('SELECT 1 FROM seen WHERE member=? AND rule=? AND revision=?',(m,rid,rev)).fetchone()
            if not seen and baseline and cool:
                # Leave the current revision eligible for the next tick.
                # Re-evaluating it then also drops withdrawn/started props.
                continue
            if not seen and baseline:
                notices.append((rule.get('name','Saved filter'),r))
            if write:db.execute('INSERT OR IGNORE INTO seen VALUES(?,?,?,?)',(m,rid,rev,now))
        if write:db.execute('INSERT OR IGNORE INTO baselines VALUES(?,?)',(m,rid))
    sent=db.execute('SELECT count(*) FROM deliveries WHERE member=? AND at>?',(m,now-86400)).fetchone()[0]
    return notices,sent>=daily_cap()


def tick(root,state_for,rows,access,send=deliver,now=None,after='',sports=None):
    """sports: the sports `rows` were read for (None = all). Somebody who subscribed to another one since then waits for the next tick:
    a baseline written without that board would make its every line a new match a minute later."""
    now=time.time() if now is None else now
    differences=_different_lines(rows)
    stats={'scanned':0,'queued':0,'capped':0,'cursor':''}
    with connect(root) as db:
        expired=[r[0] for r in db.execute('SELECT member FROM subscriptions WHERE expires_at<=?',(now,))]
        for m in expired:_forget(db,m)
        subs=db.execute('SELECT * FROM subscriptions WHERE member>? ORDER BY member LIMIT 100',(after,)).fetchall()
        db.commit()
        for sub in subs:
            m=sub['member']; stats['scanned']+=1; stats['cursor']=m
            if sports is not None and not set(json.loads(sub['sports']))<=sports:continue
            if not sub['destination'] or not access(sub['destination']):continue      # notify-1227: "" = a member whose way is a device
            notices,capped=_scan(db,root,sub,state_for,rows,now,differences,True)
            db.commit()
            if notices and capped:
                stats['capped']+=1                   # marked seen above: nothing piles up behind the cap
                db.execute('UPDATE subscriptions SET status=? WHERE member=?',('daily_cap',m));db.commit()
                continue
            if notices:
                # Persist dedup before sending. Ambiguous network failures must
                # not repeat a message after restart.
                db.execute('UPDATE subscriptions SET last_sent=?,status=? WHERE member=?',(now,'sending',m))
                db.execute('INSERT INTO deliveries VALUES(?,?)',(m,now));db.commit()
                latest=db.execute('SELECT 1 FROM subscriptions WHERE member=?',(m,)).fetchone()
                if not latest:continue
                label,r=notices[0]
                title,text,path=message(m,label,r,len(notices)-1)   # every new match is marked seen, so the message names them all
                try:status=(send(sub['destination'],title,text,rest_path=path) if deeplink_on()
                            else send(sub['destination'],title,text))
                except Exception:status='delivery_unknown'
                db.execute('UPDATE subscriptions SET status=? WHERE member=?',(status,m))
                db.commit()
                stats['queued']+=status=='queued'
        db.execute('DELETE FROM seen WHERE at<?',(now-7*86400,))
        db.execute('DELETE FROM deliveries WHERE at<?',(now-2*86400,))
    return stats


def _mask(dest):
    d=str(dest or '')
    return d[:5]+'…'+d[-2:] if len(d)>8 else '…'


def preview(root,state_for,rows,access=lambda d:True,now=None,limit=100,base=None):
    """Dry run: what the next tick would send to each subscriber, computed read-only. Nothing is written, nothing is sent.
    Destinations are masked; members appear as their hashed ids only."""
    now=time.time() if now is None else now
    differences=_different_lines(rows)
    out={'at':now,'configured':bool(configured()),'deeplink':deeplink_on(),'cooldown_s':cooldown_s(),'daily_cap':daily_cap(),
         'subscribers':0,'payloads':[],'example':None}
    path=Path(root)/'workspace_alerts.db'
    if path.exists():
        import sqlite_ro                 # escaped read-only file URI (finding E)
        db=sqlite_ro.ro_connect(path,timeout=3)
        db.row_factory=sqlite3.Row
        try:
            subs=db.execute('SELECT * FROM subscriptions WHERE expires_at>? ORDER BY member LIMIT ?',(now,limit)).fetchall()
            out['subscribers']=len(subs)
            for sub in subs:
                row={'member':sub['member'][:12]+'…','destination':_mask(sub['destination']),'status':sub['status']}
                if not access(sub['destination']):
                    out['payloads'].append(dict(row,would_send=False,why='Whop access check fails'));continue
                notices,capped=_scan(db,root,sub,state_for,rows,now,differences,False)
                if not notices:
                    why='cooldown' if now-sub['last_sent']<cooldown_s() else 'no new match since the last check'
                    out['payloads'].append(dict(row,would_send=False,why=why));continue
                if capped:
                    out['payloads'].append(dict(row,would_send=False,why='daily cap reached'));continue
                label,r=notices[0]
                title,text,rest=message(sub['member'],label,r,len(notices)-1,base)
                out['payloads'].append(dict(row,would_send=True,payload={'experience_id':'(WHOP_NOTIFICATION_EXPERIENCE_ID)',
                                       'user_ids':[_mask(sub['destination'])],'title':title[:100],'content':text[:500],'rest_path':rest}))
        finally:db.close()
    sample=next((r for r in rows if r.get('state',{}).get('kind') in ('fresh','ok','ready','live')),None)
    if sample:
        title,text,rest=message('wm-example',"Example filter",sample,2,base)
        out['example']={'experience_id':'(WHOP_NOTIFICATION_EXPERIENCE_ID)','user_ids':['user_…'],'title':title[:100],
                        'content':text[:500],'rest_path':rest,'note':'Built from the current board; the unsubscribe link here is for a dummy member.'}
    return out


# mem-1223: what the matching, the message and the link read of a row. Everything else of a board row (factors, history, book tables)
# was held for every sport at once each minute. SCOUT_ALERT_SLIM=0 = whole rows of every sport, as before.
_FIELDS={'event':('id','start_utc','label','lock_utc','competition','status','started','locked'),'player':('key','name','team'),'state':('kind',),
         'offer':('platform','line','offer_id','revision','moved_from','expires_at'),
         'scout':('side','grade','hold','ga','no_stake','reliability','chance_withheld')}


def slim_on():
    return os.environ.get('SCOUT_ALERT_SLIM','1')!='0'


def _keep(d,names):
    return {k:d[k] for k in names if k in d} if isinstance(d,dict) else d


def slim_row(r,shared=None):
    """The same answers from match / actionable / message / prop_path as the whole row gives; a missing field stays missing."""
    shared={} if shared is None else shared

    def once(v):                                     # one player's twenty lines hold one player, one event and one market
        try:return shared.setdefault(json.dumps(v),v)
        except (TypeError,ValueError):return v
    out={k:r[k] for k in ('sport','research_only','slip_ok') if k in r}
    for k in ('extra','comparison_only','inventory_only','view_only'):
        if r.get(k):out[k]=True
    if isinstance(r.get('scout'),dict) and r['scout'].get('std'):out['side_line']=True      # std-1: beside the app's standard line (notify.Stars)
    for name,fields in _FIELDS.items():
        if name in r:out[name]=_keep(r[name],fields)
    if 'market' in r:out['market']=once(r['market'])
    for name in ('event','player','state'):
        if name in out:out[name]=once(out[name])
    offer,scout=r.get('offer'),out.get('scout')
    if isinstance(offer,dict):
        if offer.get('expires_at') is not None or offer.get('platform')=='dabble':
            out['offer']['seen_at']=offer.get('seen_at')
        for side in ('over','under'):
            if isinstance(offer.get(side),dict):out['offer'][side]=once(_keep(offer[side],('offered',)))
    if isinstance(scout,dict):
        for k in ('hold','reliability'):             # read as yes / no only
            if k in scout:scout[k]=bool(scout[k])
        fact=r['scout'].get('offer_fact')
        if isinstance(fact,dict):scout['offer_fact']=_keep(fact,('actionable',))
        out['scout']=once(scout)
    return out


def wanted_sports(root,now=None):
    """The sports any subscriber gets alerts for: a board nobody has a rule on is not read at all."""
    now=time.time() if now is None else now
    out=set()
    with connect(root) as db:
        for r in db.execute('SELECT sports FROM subscriptions WHERE expires_at>?',(now,)):out.update(json.loads(r[0]))
    return out


class _Deferred(Exception):
    """No partial alert pass. Keep the cursor and try at the next ordinary tick."""


def live_rows(srv,sports=None,optional=False,seen=None):
    """The rows the job reads: every sport's shared snapshot (or only `sports`), fresh feeds only, one parsed board at a time.
    seen: a dict that gets what is left out here (notify.Stars): 'feeds' {(sport, app): its feed is ok}, 'held' the rows the self-audit holds."""
    import workspace_api as api
    import membudget
    records=[]
    for sport in api.SPORTS:
        if sports is not None and sport not in sports:continue
        if sport=='lol' and not srv.lol_public():continue
        if sport in ('nba','nfl') and os.getenv('SPORTS_UI','0') not in ('1','true','on'):continue
        if optional and not membudget.optional_room():raise _Deferred()
        snap=api.snapshot(srv) if sport=='cs2' else api._adapter(sport).snapshot(srv,*(() if sport=='lol' else (sport,)))
        if snap:
            if optional and not membudget.optional_room():raise _Deferred()
            doc=json.loads(snap['body'])
            feeds=doc.get('feeds') or {}
            import self_audit  # sa-1221: a line the self-audit holds is never alerted (no hold = no change)
            import grade_every  # std-1: a rule matches the letters members read, never one on a side line or before its payout
            slim,shared=slim_on(),{}
            if seen is not None:
                seen.setdefault('feeds',{}).update({(sport,b):(f or {}).get('state')=='ok' for b,f in feeds.items()})
                seen.setdefault('held',[]).extend(slim_row(r,shared) for r in doc.get('records',[]) if self_audit.held_record(sport,r))
            records.extend(slim_row(r,shared) if slim else r for r in grade_every.for_slips(sport,doc.get('records',[]))
                           if (feeds.get(r['offer']['platform']) or {}).get('state')=='ok' and not self_audit.held_record(sport,r))
            del doc,feeds,shared                      # before the next board is parsed
        del snap
    return records


def _notify():
    """notify.py while SCOUT_NOTIFY is on and some way out is set up, else None: this job then works exactly as before."""
    import notify
    return notify if notify.possible() else None


_BOARDS={'at':None}


def board_gap_s():
    """The boards are read at most this often for messages: parsing the big ones (20 MB each) every minute would hold up page requests."""
    try:return max(0.0,min(240.0,float(os.getenv('SCOUT_NOTIFY_BOARD_S','180'))))       # notify.STAR_STALE_S is 360: two looks must fit
    except ValueError:return 180.0


def _round(srv,api,notify,cursor):
    """One round with notify.py: what needs no board, then (every board_gap_s, or while members are still to be looked at) the boards in one
    turn, then the messages, when the boards are gone."""
    import membudget
    import whop_auth
    root,store=api.data_dir(),api.store()
    result,state={'scanned':0,'cursor':cursor},'running'
    notify.before(root,store)
    sports,stars=notify.wanted(root,store)
    began=time.monotonic()
    if sports and (cursor or _BOARDS['at'] is None or began-_BOARDS['at']>=board_gap_s()-5):
        with membudget.optional_turn() as allowed:
            seen={}
            try:
                if not allowed:raise _Deferred()
                rows=live_rows(srv,sports,optional=True,seen=seen)
                try:
                    if not membudget.optional_room():raise _Deferred()
                    result=notify.look(root,store,rows,seen,stars,whop_auth.has_access,after=cursor,sports=sports)
                    _BOARDS['at']=began
                finally:del rows
            except _Deferred:state='deferred'
            except Exception as exc:                     # a board that cannot be read keeps nobody's results waiting
                state='error';_STATUS['error']=type(exc).__name__
            finally:del seen
    out=notify.flush(root,store,whop_auth.has_access)
    return state,dict(result,queued=out['sent'],left=out['left'])


def start(srv):
    global _THREAD
    if not configured() and not _notify():return
    with _LOCK:
        if _THREAD and _THREAD.is_alive():return
        def run():
            import workspace_api as api
            import whop_auth
            import membudget
            cursor=''
            while configured() or _notify():
                notify,began=_notify(),time.monotonic()
                if notify:
                    try:
                        state,result=_round(srv,api,notify,cursor)
                        cursor=result['cursor'] if result['scanned']==100 or state!='running' else ''
                        _STATUS.update(state=state,**({'checked_at':time.time(),**result} if state=='running' else {}))
                    except Exception as exc:_STATUS.update(state='error',error=type(exc).__name__)
                    time.sleep(max(15,60-(time.monotonic()-began)))
                    continue
                try:
                    sports=wanted_sports(api.data_dir()) if slim_on() else None
                    with membudget.optional_turn() as allowed:
                        if not allowed:raise _Deferred()
                        rows=live_rows(srv,sports,optional=True)
                        try:
                            if not membudget.optional_room():raise _Deferred()
                            result=tick(api.data_dir(),api.store().get_state,rows,whop_auth.has_access,after=cursor,sports=sports)
                        finally:del rows                 # release even if tick raised
                    cursor=result['cursor'] if result['scanned']==100 else ''
                    _STATUS.update(state='running',checked_at=time.time(),**result)
                except _Deferred:_STATUS.update(state='deferred')
                except Exception as exc:_STATUS.update(state='error',error=type(exc).__name__)
                time.sleep(60)
        _THREAD=threading.Thread(target=run,name='saved-filter-alerts',daemon=True);_THREAD.start()
