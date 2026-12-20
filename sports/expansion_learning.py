"""Isolated prospective soccer/tennis projection experiment, never live grades.

Freeze a 20-game mean baseline and a residual-adjusted challenger before start.
Review each saved forecast against final exact-stat/period observations. Every
correction appends a new review. Future challengers use prior reviews; published
forecasts, probabilities, stakes and model artifacts are never changed here.

This is a diagnostic baseline, not a fully specified sport model. No automatic
promotion: independent chronological and prospective evidence remains required.
"""
from contextlib import closing
from bisect import bisect_right
import hashlib
import json
import lzma
import math
import os
import sqlite3
import time
import zlib

from gradecore.projection_review import review
from . import expansion_board as boards, store
from .contracts import now_utc, parse_utc
from .expansion_history import atomic_json

VERSION = 'expansion-history-mean20-residual-v1'
MIN_HISTORY = 5
# Keep archive/reclaim and alerts on the old 100 MiB schedule. A verified
# archive still leaves a live settlement index per prediction, which grows.
TARGET_BYTES = 100 * 1024 * 1024
MAX_BYTES = 2 * TARGET_BYTES  # hard limit per sport, separate from cleanup


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def connect(sport):
    if sport not in boards.SPORTS:
        raise ValueError('unsupported learning sport')
    directory = boards.root(sport)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / 'learning.db'
    c = sqlite3.connect(path, timeout=5)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL')
    c.execute('CREATE TABLE IF NOT EXISTS owner(sport TEXT PRIMARY KEY)')
    owners = [r[0] for r in c.execute('SELECT sport FROM owner')]
    if owners and owners != [sport]:
        c.close()
        raise ValueError('learning database belongs to another sport')
    c.execute('INSERT OR IGNORE INTO owner VALUES (?)', (sport,))
    c.execute('''CREATE TABLE IF NOT EXISTS predictions (
        id TEXT PRIMARY KEY, competition TEXT, event_id TEXT, player_id TEXT,
        stat TEXT, scope TEXT, start_at TEXT, made_at TEXT, payload TEXT)''')
    c.execute('CREATE INDEX IF NOT EXISTS prediction_event ON predictions(competition,event_id)')
    c.execute('CREATE INDEX IF NOT EXISTS prediction_cohort ON predictions(competition,stat,scope,start_at)')
    c.execute('''CREATE TABLE IF NOT EXISTS reviews (
        id INTEGER PRIMARY KEY, prediction_id TEXT, result_id TEXT, observed_at TEXT,
        payload TEXT, UNIQUE(prediction_id,result_id))''')
    c.execute('CREATE INDEX IF NOT EXISTS review_prediction ON reviews(prediction_id,id DESC)')
    c.execute('CREATE TABLE IF NOT EXISTS capture_progress (name TEXT PRIMARY KEY, anchor TEXT NOT NULL)')
    c.execute('CREATE TABLE IF NOT EXISTS progress(event_key TEXT PRIMARY KEY, signature TEXT, checked_at TEXT)')
    c.commit()
    return c


def history(c, identity, stat, scope, before):
    rows = store._latest_rows(c, 'stat', 'player_id=? AND stat=?',
                             [identity['player_id'], stat], before, 2000)
    from .expansion_history import _seek_event
    source_cache = {}
    events = {}
    for row in rows:
        obs = store._rec(row)
        if obs.scope != scope or obs.event_id == identity['event_id']:
            continue
        event = _seek_event(c, source_cache, obs.event_id, before)
        if not event or not event.start_utc or event.start_utc >= before:
            continue
        value = {'record_id': row['record_id'], 'event_id': obs.event_id, 'start_at': event.start_utc,
                 'value': obs.value, 'known_at': obs.known_at, 'source': obs.source,
                 'valid': obs.final and obs.participation == 'played' and
                          obs.value is not None and math.isfinite(obs.value)}
        events.setdefault(obs.event_id, []).append(value)
    # Two sources are not two games. Conflicting source values need reconciliation.
    good = [sorted(rs, key=lambda r:r['record_id'])[0] for rs in events.values()
            if all(r['valid'] for r in rs) and len({r['value'] for r in rs}) == 1]
    return sorted(good, key=lambda r:(r['start_at'],r['event_id']), reverse=True)[:20]


def residual_fit(c, identity, stat, scope, before, baseline):
    """One original pre-match forecast per player/event; no book/revision inflation.

    Last 200 reviewed player-events in the same competition, stat and period.
    Fixed 20-observation shrinkage and 20% correction cap are experimental rules,
    not claimed optimal settings. No held-out result is used in its own forecast.
    """
    selected = _review_sample(c, identity['competition'], identity['event_id'], stat, scope, before)
    return _adjustment(selected, baseline)


def _review_sample(c, comp, eid, stat, scope, before):
    rows = c.execute('''SELECT p.id,p.event_id,p.player_id,p.made_at,p.start_at,p.payload,
        r.id AS review_id,r.observed_at,r.payload AS result FROM predictions p JOIN reviews r
        ON r.id=(SELECT r2.id FROM reviews r2 WHERE r2.prediction_id=p.id AND r2.observed_at<=?
                 ORDER BY r2.id DESC LIMIT 1)
        WHERE p.competition=? AND p.stat=? AND p.scope=? AND p.start_at<? AND p.made_at<?
        ORDER BY p.start_at DESC,p.event_id,p.player_id,p.made_at,p.id LIMIT 4000''',
        (before,comp,stat,scope,before,before))
    unique = {}
    for row in rows:
        if row['event_id'] == eid:
            continue
        key = (row['event_id'],row['player_id'])
        pred, result = json.loads(row['payload']), json.loads(row['result'])
        if pred['model_version'] != VERSION or result.get('actual') is None:
            continue
        if key not in unique:
            unique[key] = (result['actual']-pred['baseline'],row['review_id'],row['observed_at'])
            if len(unique) == 200:
                break
    return tuple(unique.values())


def _adjustment(selected, baseline):
    shift = sum(x[0] for x in selected) / (len(selected)+20)
    shift = max(-baseline*.2,min(baseline*.2,shift))
    return {'shift':shift,'player_events':len(selected),
            'review_ids':[x[1] for x in selected], 'known_at':max((x[2] for x in selected),default=None)}


def storage(sport):
    """learning.db live pages + WAL against MAX_BYTES (sg-stability: slimmed rows free pages that new rows reuse)."""
    from . import expansion_archive as xa
    live = xa.live_bytes(boards.root(sport)/'learning.db')
    return {'live_mb': round(live/1048576, 1), 'cap_mb': TARGET_BYTES//1048576,
            'hard_mb': MAX_BYTES//1048576, 'full': live >= MAX_BYTES}


SLIM_AFTER_DAYS = 7
SLIM_KEEP_BYTES = 1024
SLIM_REQUIRED = ('model_version', 'baseline', 'candidate', 'line_for_review', 'identity', 'projection_scope',
                 'made_at', 'source_event_start', 'shadow_only', 'release_allowed')


def compact_archived(c, adir, deadline):
    """Keep runtime fields live; retain the full original in its verified archive.

    Older slimming kept every individual value below 1 KB, which can still leave
    several KB per row. Never trim such a row unless the original archive matches
    its manifest AND contains the identical original runtime fields and identity.
    A whole file is verified before its bounded batch is changed atomically.
    """
    from pathlib import Path
    adir = Path(adir)
    changed = 0
    from . import expansion_scan
    sweep = (expansion_scan.Scan(c, 'runtime', deadline)
             if expansion_scan.enabled() and time.monotonic() < deadline else None)
    while time.monotonic() < deadline:
        if sweep is not None:
            rows = sweep.take()
        else:
            rows = c.execute('''SELECT * FROM predictions WHERE
                json_extract(payload,'$.archived') IS NOT NULL AND
                coalesce(json_extract(payload,'$.storage_version'),0)<2
                ORDER BY start_at,id LIMIT 200''').fetchall()
        if not rows:
            if sweep is not None:
                sweep.accepted()
            break
        name = json.loads(rows[0]['payload'])['archived']
        if not isinstance(name, str) or Path(name).name != name:
            raise ValueError('invalid learning archive reference')
        path = (adir/name).resolve()
        if not path.is_relative_to(adir.resolve()):
            raise ValueError('learning archive outside archive directory')
        manifest = c.execute('SELECT rows,sha256 FROM exp_archive WHERE file=? AND tbl=?',
                             (name,'predictions')).fetchone()
        if manifest is None:
            raise ValueError('learning archive manifest missing')
        selected = {r['id']:r for r in rows if json.loads(r['payload'])['archived']==name}
        changes = {}
        checksum = hashlib.sha256()
        count = 0
        with lzma.open(path,'rb') as stream:
            for raw in stream:
                if time.monotonic() >= deadline:
                    if sweep is not None:
                        sweep.finish()
                    return changed  # no edits from a partially verified file
                if not raw.strip():
                    continue
                if not raw.endswith(b'\n'):
                    raw += b'\n'
                checksum.update(raw)
                count += 1
                original = json.loads(raw)
                current = selected.get(original['id'])
                if current is None:
                    continue
                if original['id'] in changes:
                    raise ValueError('duplicate learning archive identity')
                if any(original[k] != current[k] for k in current.keys() if k != 'payload'):
                    raise ValueError('learning archive identity mismatch')
                full, live = json.loads(original['payload']), json.loads(current['payload'])
                if any(full.get(k) != live.get(k) for k in SLIM_REQUIRED):
                    raise ValueError('learning archive runtime fields mismatch')
                compacted = {k:v for k,v in live.items() if k in SLIM_REQUIRED}
                compacted.update(archived=name,storage_version=2)
                changes[original['id']] = (encode(compacted),original['id'],current['payload'])
        if count != manifest['rows'] or checksum.hexdigest() != manifest['sha256']:
            raise ValueError('learning archive checksum mismatch')
        if set(changes) != set(selected):
            raise ValueError('learning archive does not contain every selected row')
        with c:
            before = c.total_changes
            c.executemany('UPDATE predictions SET payload=? WHERE id=? AND payload=?', changes.values())
            changed += c.total_changes-before
        if sweep is not None and len(changes) == len(rows):
            sweep.accepted()
    if sweep is not None:
        sweep.finish()
    return changed


def compact(sport, now=None, budget_s=4, days=SLIM_AFTER_DAYS):
    """Slim reviewed predictions of events that started more than `days` ago: the full row goes to a verified archive
    file (<sport>/archive/learning/), the store keeps every key residual_fit / settle_reviews read (model_version,
    baseline, candidate, line_for_review) and every small key. Lossless; the shadow's numbers are unchanged."""
    from datetime import timedelta
    from . import expansion_archive as xa
    now = now or now_utc()
    t0 = time.monotonic()
    live_mb = storage(sport)['live_mb']
    # Live recovery showed archive cleanup consuming all five seconds, leaving
    # no time to repack the newly freed pages. Reserve part of the SAME budget;
    # otherwise capture remains full until every old archive has been processed.
    reclaim_reserve = min(3.0, max(0, budget_s)*.6) if live_mb >= .8*TARGET_BYTES/1048576 else 0
    work_deadline = t0 + max(0, budget_s-reclaim_reserve)
    if live_mb >= 0.5 * TARGET_BYTES / 1048576:
        days = min(days, 1)             # past half the cap: reviewed predictions slim after a day
    cutoff = (parse_utc(now) - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')
    adir = boards.root(sport)/'archive'/'learning'
    cols = ('id', 'competition', 'event_id', 'player_id', 'stat', 'scope', 'start_at', 'made_at', 'payload')
    out = {'rows': 0, 'parts': 0}
    with closing(connect(sport)) as c:
        xa.ensure(c)
        c.commit()
        out['leftovers_removed'] = xa.remove_leftovers(c, adir, 'learning')
        from . import expansion_scan
        sweep = (expansion_scan.Scan(c, 'learning', work_deadline, cutoff)
                 if expansion_scan.enabled() and time.monotonic() < work_deadline else None)
        while time.monotonic() < work_deadline:
            if sweep is not None:
                rows = sweep.take()
            else:
                rows = c.execute('''SELECT id,competition,event_id,player_id,stat,scope,start_at,made_at,payload
                    FROM predictions p WHERE start_at<? AND json_extract(payload,'$.archived') IS NULL
                    AND EXISTS (SELECT 1 FROM reviews r WHERE r.prediction_id=p.id) ORDER BY start_at,id LIMIT 2000''',
                                 (cutoff,)).fetchall()
            if not rows:
                if sweep is not None:
                    sweep.accepted()
                break
            rows = [tuple(r) for r in rows]
            name = xa.next_name(c, adir, 'learning')

            def slim(payload):
                kept = {k: v for k, v in payload.items() if k in SLIM_REQUIRED or len(encode(v)) <= SLIM_KEEP_BYTES}
                kept['archived'] = name
                return kept
            res = xa.archive_part(c, adir, 'learning', 'predictions', cols, rows,
                                  'UPDATE predictions SET payload=? WHERE id=? AND payload=?',
                                  [(encode(slim(json.loads(r[8]))), r[0], r[8]) for r in rows], key_col='start_at')
            out['rows'] += res['rows']
            out['parts'] += 1
            if sweep is not None:
                sweep.accepted()
        if sweep is not None:
            out['scan'] = sweep.finish()
        out['archived'] = xa.stats(c)
        out['runtime_rows_compacted'] = compact_archived(c, adir, work_deadline)
    out['reclaim'] = xa.reclaim_space(boards.root(sport)/'learning.db', TARGET_BYTES,
                                    budget_s=max(0, budget_s-(time.monotonic()-t0)))
    out['seconds'] = round(time.monotonic()-t0, 2)
    return out


def capture(c, sport, now, deadline):
    directory = boards.root(sport)
    if storage(sport)['full']:
        return {'saved': 0, 'reason': 'storage_full'}
    paths = [directory/'board.json',directory/'current-matches.json']
    if any(not p.exists() or p.stat().st_size > limit for p, limit in zip(paths, (boards.board_limit(sport), 3_000_000))):
        return {'saved':0,'reason':'board_or_identity_unavailable'}
    board = boards.read_board(paths[0])
    matches = json.loads(paths[1].read_text(encoding='utf-8'))
    from . import expansion_history as events
    from .expansion_research import _checked_paths, _resolver
    from functools import lru_cache
    # One local pass, a fixed as-of time and only future predictions
    # inserted. An earlier review cannot change within this pass. The
    # player baseline and its adjustment are still calculated separately.
    checked = _checked_paths(directory.parent, events)
    lookup = _resolver(events, sport, matches, None)

    @lru_cache(maxsize=32)
    def sample(comp, eid, stat, scope):
        return _review_sample(c, comp, eid, stat, scope, now)

    @lru_cache(maxsize=64)
    def inputs(path, signature, eid, pid, stat, scope):
        # Sibling lines may reuse a complete read within this pass at the exact
        # same cutoff. A file/WAL change invalidates it. No handles survive a read.
        with closing(store.connect(path,read_only=True)) as source:
            event = events._seek_event(source, {}, eid, now)
            if not event or event.status!='scheduled' or not event.start_utc or event.start_utc<=now:
                return None, (), ()
            games = history(source,{'event_id':eid,'player_id':pid},stat,scope,now)
            if len(games)<MIN_HISTORY:
                return event, games, ()
            # Canonical payloads use store._pack (also accept legacy text via
            # store._unpack). Filter by subject BEFORE the limit: a team's two
            # XIs can have more than 32 role and starter rows. Event conditions
            # belong to both players, someone else's lineup status never does.
            facts = []
            for r in store._latest_rows(source, 'context', 'event_id=? AND +player_id IN (?,?)',
                                        [eid, pid, eid], now, 32):
                doc = store._unpack(r['payload'])
                if (not isinstance(doc, dict) or doc.get('kind') != 'context' or not doc.get('context_kind')
                        or doc.get('event_id') != eid
                        or doc.get('subject_id') not in (pid, eid)
                        or not r['known_at'] or r['known_at'] > now
                        or any(doc.get(t) and parse_utc(doc[t]) > parse_utc(now)
                               for t in ('observed_at','known_at','source_updated_at'))):
                    raise ValueError('inconsistent pregame context')
                facts.append({'record_id': r['record_id'], 'known_at': r['known_at'], 'payload': doc})
            return event, games, facts

    # A large slate with a slow/unlinked prefix repeatedly starved later games.
    # Keep one key, not an index or an old quote. Every pass opens the current
    # board, checks the current time and re-resolves identity. No receipt is updated.
    name = VERSION + ':scan'
    cursor = c.execute('SELECT anchor FROM capture_progress WHERE name=?',(name,)).fetchone()
    def position(r):
        return tuple(str(r.get(k) or '') for k in
                     ('start','platform','offer_id','stat','scope','revision'))
    rows = sorted(board.get('offers',[]),key=position)
    anchor = tuple(json.loads(cursor[0])) if cursor else ()
    offset = bisect_right([position(r) for r in rows],anchor) if anchor else 0
    counts = {'saved':0,'unlinked':0,'insufficient_history':0,'expired':0,
              'total':len(rows),'visited':0,'resumed':bool(anchor)}
    seen = set()
    for offer in rows[offset:]+rows[:offset]:
        if time.monotonic() >= deadline:
            counts['partial'] = True
            break
        counts['visited'] += 1
        anchor = position(offer)
        age = (parse_utc(now)-parse_utc(offer['observed_at'])).total_seconds()
        if offer['start']<=now or not 0<=age<=300:
            counts['expired'] += 1
            continue
        identity = lookup(offer)
        if not identity:
            counts['unlinked'] += 1
            continue
        # Research regulation totals for soccer, but never compare them with a
        # full-game book line until its extra-time/participation rules are verified.
        scope = offer['scope']
        line_for_review = offer['line']
        if sport == 'soccer' and scope == 'full_game':
            scope, line_for_review = 'regulation', None
        key = digest([VERSION,identity,offer['stat'],scope,offer['platform'],offer['offer_id'],offer['revision']])
        if key in seen or c.execute('SELECT 1 FROM predictions WHERE id=?',(key,)).fetchone():
            continue
        seen.add(key)
        path = checked(identity['competition'])
        if not path.exists():
            counts['insufficient_history'] += 1
            continue
        try:
            event,games,facts = inputs(path,events._file_signature(path),identity['event_id'],
                                       identity['player_id'],offer['stat'],scope)
        except (zlib.error, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            # One invalid input must not starve later offers. Do not create
            # a receipt for this revision. Retry it on the next traversal,
            # preserving an operational alert and the other players' progress.
            counts['invalid_inputs'] = counts.get('invalid_inputs', 0) + 1
            counts['error'] = 'invalid pregame input, affected offers deferred'
            continue
        if not event:
            counts['event_not_pregame'] = counts.get('event_not_pregame',0)+1
            continue
        if len(games)<MIN_HISTORY:
            counts['insufficient_history'] += 1
            continue
        baseline = sum(g['value'] for g in games)/len(games)
        fit = _adjustment(sample(identity['competition'], identity['event_id'], offer['stat'], scope), baseline)
        payload = {'model_version':VERSION,'shadow_only':True,'identity':identity,'offer':offer,
                   'history':games,'context_records':facts,
                   'baseline':baseline,'candidate':max(0,baseline+fit['shift']),'fit':fit,
                   'projection_scope':scope,'line_for_review':line_for_review,
                   'source_event_start':event.start_utc,'source_event_known_at':event.known_at,
                   'book_scope_verified':line_for_review is not None,
                   'inputs_used':['same_stat_period_history','prior_baseline_residuals'],
                   'context_used_in_model':False,'made_at':now,'release_allowed':False}
        c.execute('INSERT INTO predictions VALUES (?,?,?,?,?,?,?,?,?)',
                  (key,identity['competition'],identity['event_id'],identity['player_id'],offer['stat'],
                   scope,min(offer['start'],event.start_utc),now,encode(payload)))
        counts['saved'] += 1
    # Cursor and append-only predictions become durable together. No time
    # available means no progress, not a reset. A complete pass restarts cleanly.
    if not counts.get('partial'):
        c.execute('DELETE FROM capture_progress WHERE name=?',(name,))
    elif counts['visited']:
        c.execute('INSERT OR REPLACE INTO capture_progress VALUES (?,?)',(name,encode(anchor)))
    counts['remaining'] = len(rows)-counts['visited']
    counts['reused_reads'] = inputs.cache_info().hits
    c.commit()
    return counts


def settle_reviews(c,sport,now,deadline):
    from . import expansion_review_worker as worker
    read = worker.stat_reader(sport)
    counts = {'added':0,'events_checked':0,'unread':0}
    # Least recently checked first prevents a missing result starving later games.
    from . import expansion_queue
    if expansion_queue.enabled():
        events = c.execute(expansion_queue.REVIEWS, (now,)).fetchall()
    else:
        events = c.execute('''SELECT DISTINCT p.competition,p.event_id,coalesce(g.checked_at,'') AS last_check
            FROM predictions p LEFT JOIN progress g ON g.event_key=p.competition||'|'||p.event_id
            WHERE p.start_at<? ORDER BY last_check,p.event_id LIMIT 100''',(now,)).fetchall()
    for item in events:
        if time.monotonic()>=deadline:
            counts['partial']=True
            break
        comp,eid=item['competition'],item['event_id']
        eventkey=comp+'|'+eid
        previous=c.execute('SELECT signature FROM progress WHERE event_key=?',(eventkey,)).fetchone()
        try:
            signature,by_key=read(comp,eid,now,(previous[0] if previous else None) or '')
        except worker.READ_ERRORS:
            # Rotate unreadable events without consuming a result signature.
            c.execute('''INSERT INTO progress(event_key,checked_at) VALUES (?,?)
                ON CONFLICT(event_key) DO UPDATE SET checked_at=excluded.checked_at''',(eventkey,now))
            c.commit()
            counts['unread']+=1
            continue
        if by_key is not None:
            for pred in c.execute('SELECT * FROM predictions WHERE competition=? AND event_id=?',(comp,eid)):
                candidates=by_key.get((pred['player_id'],pred['stat'],pred['scope']),[])
                if not candidates:continue
                result_id=digest(sorted(r['record_id'] for r,_ in candidates))
                if c.execute('SELECT 1 FROM reviews WHERE prediction_id=? AND result_id=?',
                             (pred['id'],result_id)).fetchone():continue
                valid=all(o.final and o.participation=='played' and o.value is not None for _,o in candidates)
                values={o.value for _,o in candidates}
                actual=next(iter(values)) if valid and len(values)==1 else None
                payload=json.loads(pred['payload'])
                report={'actual':actual,'result_records':[r['record_id'] for r,_ in candidates],
                        'known_at':max(o.known_at for _,o in candidates),'reviewed_at':now,
                        'reason':None if actual is not None else 'unresolved_or_nonparticipation',
                        'settlement_status':None,'release_allowed':False}
                if actual is not None:
                    report['baseline']=review(payload['baseline'],actual,payload['line_for_review'])
                    report['candidate']=review(payload['candidate'],actual,payload['line_for_review'])
                c.execute('INSERT INTO reviews(prediction_id,result_id,observed_at,payload) VALUES (?,?,?,?)',
                          (pred['id'],result_id,now,encode(report)))
                counts['added']+=1
        c.execute('INSERT OR REPLACE INTO progress VALUES (?,?,?)',(eventkey,signature,now))
        c.commit()
        counts['events_checked']+=1
    return counts


def _step(fn, *a, **k):
    """sg-stability: one step's failure (a full store, a locked file) is recorded and never stops the next step -
    above all never the publication of the grades."""
    try:
        return fn(*a, **k)
    except (sqlite3.Error, OSError, ValueError, RuntimeError, KeyError, TypeError, lzma.LZMAError, EOFError) as e:
        return {'error': f'{type(e).__name__}: {str(e)[:200]}'}


def cycle(sport,now=None,budget_s=20):
    now=now or now_utc();deadline=time.monotonic()+budget_s
    from . import expansion_forecasts as fc
    stages={}
    previous={}
    status_path=boards.root(sport)/'learning-status.json'
    try:
        if status_path.stat().st_size<=131072:
            previous=json.loads(status_path.read_text(encoding='utf-8')).get('cycle_budget',{}).get('deferred_total',{})
        if not isinstance(previous,dict):previous={}
    except (OSError,ValueError,AttributeError):
        pass
    deferred={}
    def timed(name,fn,*args,**kwargs):
        started=time.monotonic()
        out=_step(fn,*args,**kwargs)
        stages[name]={'seconds':round(time.monotonic()-started,3)}
        return out
    def defer(name):
        prior=previous.get(name,0)
        deferred[name]=(prior if type(prior) is int and prior>=0 else 0)+1
        stages[name]={'seconds':0,'deferred':True}
        return {'state':'deferred_cycle_budget'}
    # The old per-step allowances added up to 120% of the cycle on tennis:
    # a busy store repeatedly reached capture after its deadline. Reserve 15%
    # for prospective records without extending the job or changing forecasts.
    capture_reserve=max(0, budget_s*.15)
    def stage(name, fn, fraction, **options):
        allowance=max(0, min(budget_s*fraction, deadline-time.monotonic()-capture_reserve))
        if allowance<=0:
            return defer(name)
        out=timed(name,fn,sport,now,budget_s=allowance,**options)
        stages[name]['allowance_s']=round(allowance,3)
        return out
    published=(stage('publish',fc.publish, .30) if os.environ.get('SPORTS_FORECAST')=='1'
               else {'state':'forecast_disabled'})
    # Index only an already committed publication. This optional price refresh
    # never writes the forecast store or borrows the prospective capture reserve.
    anchored = None
    if isinstance(published,dict) and published.get('published'):
        from . import price_projection
        if price_projection.enabled():
            available = min(1.0, deadline - time.monotonic() - capture_reserve - budget_s*.4)
            if available > 0:
                anchored = timed('projection_index', price_projection.build, sport, now, budget_s=available)
    from . import expansion_queue
    early = expansion_queue.capture_first()
    def collect_current(c):
        opened=time.monotonic()
        # A small share of unused publication time may be used by a large
        # slate. Even on a busy cycle, reserve time for both review queues.
        end=deadline
        if early:
            spare=min(budget_s*.30, deadline-opened-budget_s*.50)
            end=min(deadline, opened+max(capture_reserve, spare))
        captured=timed('capture',capture,c,sport,now,end)
        stages['capture']['available_s']=round(max(0,end-opened),3)
        return captured
    def early_capture():
        with closing(connect(sport)) as c:
            return collect_current(c)
    if early:
        current = _step(early_capture)
        stages.setdefault('capture', {'seconds':0, 'available_s':0, 'open_failed':True})
        capture_reserve=0
    from . import expansion_review_worker
    from . import expansion_scan
    paged = early and expansion_scan.enabled()
    # The reviewed-event index alone can take two seconds on a cold volume.
    # Borrow up to one more tenth from housekeeping only when the pregame
    # receipt and its existing margin still fit after settlement.
    settle_limit = deadline - max(.85 + budget_s * .10, budget_s * .20)
    options = dict(queue_limit=settle_limit) if paged else {}
    settled=stage('settle',expansion_review_worker.settle, .10, **options)
    if isinstance(settled,dict) and settled.get('queue_extension_s'):
        stages['settle']['queue_extension_s'] = settled['queue_extension_s']
    # Calibration receipts expire. Take them after the primary captures and
    # settlement, before slow compaction and supplementary feedback. The
    # recorder still enforces its own .85s limit and the original cycle end.
    published_cycle=isinstance(published,dict) and 'published' in published
    def record_forward():
        started=time.monotonic()
        try:
            from . import pregame_calibration
            return pregame_calibration.capture(sport, now, deadline)
        except Exception as exc:
            return {'state':'error','reason':type(exc).__name__}
        finally:
            stages['pg04_forward']={'seconds':round(time.monotonic()-started,3)}
    before_upkeep=(published_cycle and early and os.getenv('SPORTS_EARLY_FORWARD_1216','1')=='1'
                   and deadline-time.monotonic() >= .85+budget_s*.10)
    if before_upkeep:
        forward=record_forward()
    def learning_steps():
        with closing(connect(sport)) as c:
            review_deadline=min(deadline-capture_reserve,time.monotonic()+budget_s*.10)
            reviewed=(timed('reviews',settle_reviews,c,sport,now,review_deadline)
                      if review_deadline>time.monotonic() else defer('reviews'))
            captured=current if early else collect_current(c)
            totals={name:c.execute('SELECT COUNT(*) FROM '+name).fetchone()[0] for name in ('predictions','reviews')}
        return reviewed, captured, totals
    upkeep={'forecasts': stage('forecast_compact',expansion_scan.compact_forecasts, .05)}
    # Save current predictions and settle both queues before repacking
    # historical learning pages. The legacy ordering remains available.
    if paged:
        steps=_step(learning_steps)
    upkeep['learning'] = stage('learning_compact',compact, .25)
    if anchored is not None:
        upkeep['projection_index'] = anchored
    if sport == 'tennis':
        # Codex F (2026-12-03): appended record corrections (relinked offers, two-store identity links), read by
        # expansion_settle.record only - never a forecast input. At most one run per RUN_EVERY_S.
        from . import expansion_record_links as record_links
        upkeep['record_corrections'] = stage('record_corrections',record_links.append_corrections, .05)

    if not paged:
        steps=_step(learning_steps)
    reviewed, captured, totals = steps if isinstance(steps, tuple) else (steps, steps, {})
    from . import expansion_feedback
    if early:
        # Do not lose the committed capture count if the separate review
        # connection fails. Slot accounting remains visible on failed opens.
        captured = current
    upkeep['settled_feedback'] = _step(expansion_feedback.run, boards.root(sport), sport)
    upkeep['quality']={'state':'deferred_cycle_budget'}
    if deadline-time.monotonic()>=2:
        try:
            from forecast_feedback.quality import after_traces
            upkeep['quality']=after_traces(boards.root(sport), sport, now=now)
        except Exception as exc:
            upkeep['quality']={'state':'error','reason':type(exc).__name__}
    if published_cycle:
        upkeep['pg04_forward'] = forward if before_upkeep else record_forward()
    result={'sport':sport,'at':now,'reviews':reviewed,'forecasts':captured,'totals':totals,
            'mode':'shadow','release_allowed':False, 'published_model':published, 'published_reviews':settled,
            'upkeep':upkeep,'storage':{'learning':_step(storage,sport),'forecasts':_step(fc.storage,sport)}}
    names=('publish','settle','forecast_compact','learning_compact','record_corrections','reviews')
    result['cycle_budget']={'budget_s':budget_s,'stages':stages,'capture_first':early,
        'capture_starved':stages.get('capture',{}).get('available_s',0)<=0,
        'deferred_total':{name:deferred.get(name,previous.get(name,0)) for name in names
                          if name in deferred or type(previous.get(name)) is int}}
    atomic_json(boards.root(sport)/'learning-status.json',result)
    return result


def main():
    import argparse
    started=time.monotonic()
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('sport',choices=boards.SPORTS)
    args=p.parse_args()
    if not boards.enabled(args.sport):raise SystemExit('sport disabled')
    from .expansion_compact import bound_cache
    bound_cache()                   # drain-1119: archived results are read through a smaller file cache
    from . import storage_room
    storage_room.apply(boards.root(args.sport).parent, args.sport)   # the stores' write stops (SPORTS_EXPANSION_ROOM=0 = the old ones)
    # storage-1220 review: the scheduler runs `python -m sports.expansion_learning`, so THIS file is __main__, a second
    # copy of the module. storage_room sets the limit on the imported sports.expansion_learning; carry it to the copy
    # whose capture() / storage() run here, else the soccer learning raise never reaches capture (stays 200 MiB) while the
    # repack's status refresh (imported copy) reports 512 / not full. Imported normally (tests): the same module, no-op.
    global MAX_BYTES
    from . import expansion_learning as imported
    MAX_BYTES=imported.MAX_BYTES
    result=cycle(args.sport)
    # storage-1220: lossless rowid-preserving repack of the archived rows, AFTER the cycle and in its own window (the
    # scheduler kills this job at 45 s); SPORTS_REPACK_1220=0 = no repack and the cycle's own status file unchanged.
    from . import expansion_repack
    if expansion_repack.enabled():
        window=min(expansion_repack.budget_s(), max(0.0, expansion_repack.JOB_END_S-(time.monotonic()-started)))
        try:
            result=expansion_repack.after_cycle(args.sport, result, budget=window)
        except Exception as e:      # the cycle already published and saved its status: the repack never fails the job
            if isinstance(result, dict) and isinstance(result.get('upkeep'), dict):
                result['upkeep']['repack']={'error': f'{type(e).__name__}: {str(e)[:160]}'}
    print(encode(result))


if __name__=='__main__':main()
