"""Dota PrizePicks and Underdog lines in the shared board contract, isolated from other feeds (Underdog: dota_underdog, SCOUT_DOTA_UD)."""
import hashlib
import json
import math
import time
from datetime import datetime, timezone

import prizepicks
from workspace_expansion import _record

_SNAP = None


def reset():
    global _SNAP
    _SNAP = None
    _UD_HIST.update(key=None, at=0.0, saved={})
    import sys
    ud = sys.modules.get('dota_underdog')
    if ud is not None:
        ud.reset()


def normalize(body, now):
    included = {(r['type'], str(r['id'])): r for r in body.get('included', [])}
    projections = {str(r['id']): r for r in body.get('data', [])}
    records = []
    for row in prizepicks.parse_direct(body, datetime.fromtimestamp(now, timezone.utc)):
        if row['odds_type'] != 'standard' or not math.isfinite(row['line']):
            continue
        if row['start_time'] is None or row['start_time'].timestamp() <= now:
            continue
        raw = projections[row['line_id']]
        refs = raw.get('relationships', {})
        player = refs.get('new_player', {}).get('data') or {}
        league = refs.get('league', {}).get('data') or {}
        game = refs.get('game', {}).get('data') or {}
        if str(league.get('id')) != '174' or not player.get('id') or not game.get('id'):
            continue
        duration = refs.get('duration', {}).get('data') or {}
        period = included.get((duration.get('type'), str(duration.get('id'))), {}).get('attributes', {}).get('name')
        if not period:
            continue
        at = datetime.fromtimestamp(now, timezone.utc).isoformat()
        offer = dict(sport='dota', platform='prizepicks', event_id='pp-'+str(game['id']),
                     player_id='pp-'+str(player['id']), stat=row['stat'], label=row['stat'],
                     scope=period, variant='standard', line=row['line'], offer_id=row['line_id'],
                     start=row['start_time'].isoformat(), observed_at=at, player=row['player'],
                     team=row['team'], opponent=row['opponent'], match=row['team']+' vs '+row['opponent'],
                     sides={s: {} for s, key in [('over','higher'),('under','lower')] if row.get(key)})
        if not offer['sides']:
            continue
        offer['revision'] = hashlib.sha256(json.dumps([offer['offer_id'],offer['line'],period,sorted(offer['sides'])]).encode()).hexdigest()
        research = {'identity':dict(event_id=offer['event_id'],player_id=offer['player_id'],competition='dota'),
                    'games':[], 'scope':period}
        rec = _record(offer, research)
        rec['event']['id_kind'] = 'prizepicks'
        rec['scout']['hold'] = {'short':'Line available','reason':'Dota projections are not published yet.'}
        rec['history'] = {k: None for k in ('l5','l10','l20','avg','recent')}
        rec['slip_ok'] = False
        records.append(rec)
    return records


def _pp_part():
    """The PrizePicks rows exactly as the PrizePicks-only board builds them: (rows, histories, feed, lane contexts, now).
    Raises when the snapshot is missing, expired or incomplete (the PrizePicks-only board then has no board at all)."""
    import dota_history
    # The member board keeps the last snapshot like the CS2 PrizePicks board does: a current read for 30
    # minutes, then shown as stale up to prizepicks.STALE_MIN (GitHub runs the collector's snapshot job
    # late or not at all now and then). Started matches are still dropped by normalize(). Research
    # forecasts keep the strict 30-minute limit (dota_projection_forward / _job call board() as before).
    doc, observed = dota_history.board(max_age=prizepicks.STALE_MIN * 60)
    if not isinstance(doc.get('data'), list) or prizepicks._more_pages(doc):
        raise ValueError('Incomplete Dota feed')
    now = time.time()
    rows = normalize(doc, now)
    saved = dota_history.read(rows)
    histories = {r['offer']['offer_id']: dota_history.attach(r, saved) for r in rows}
    # Keep the provider observation time; reading the database is not a new quote.
    for r in rows:
        r['offer']['seen_at'] = observed
    state = dota_history.feed_state(observed, datetime.now(timezone.utc))
    if state != 'ok':
        for r in rows:
            r['stale'] = True
    return rows, histories, {'state':state,'at':observed,'error':None}, saved.get('_lane_contexts',[]), now


def _build():
    global _SNAP
    import dota_underdog
    if dota_underdog.enabled():
        return _build_both()
    rows, histories, feed, lanes, now = _pp_part()
    feeds = {'prizepicks':feed}
    body = json.dumps({'sport':'dota','records':rows,'feeds':feeds,
                      'platforms':{'prizepicks':{'label':'PrizePicks','kind':'pickem'}}}).encode()
    _SNAP = {'at':now,'body':body,'index':{('prizepicks',r['offer']['offer_id']):r for r in rows},'feeds':feeds,'histories':histories,
             'lane_contexts':lanes}
    return 200, body


# ------------------------------------------------------------------------------------------------ Underdog (SCOUT_DOTA_UD)

HOLD = {'short':'Line available','reason':'Dota projections are not published yet.'}
SOURCE = {'prizepicks':'PrizePicks','underdog':'Underdog'}
PLATFORMS = {'prizepicks':{'label':'PrizePicks','kind':'pickem'},'underdog':{'label':'Underdog','kind':'pickem'}}
SAME_START_S = 30 * 60          # a PrizePicks and an Underdog line are one prop only with starts this close (and the rest of same_prop)
_UD_HIST = {'key':None,'at':0.0,'saved':{}}


def ud_normalize(rows, observed):
    """dota_underdog.parse rows -> board records in the shared contract (the PrizePicks rows' shape and hold)."""
    records = []
    for row in rows:
        offer = dict(sport='dota', platform='underdog', event_id='ud-'+row['match_id'], player_id='ud-'+row['player_id'],
                     stat=row['stat'], label=row['stat'], scope=row['period'], variant='balanced', line=row['line'],
                     offer_id=row['line_id'], start=row['start'].isoformat(), observed_at=observed, player=row['player'],
                     team=row['team'], opponent=row['opponent'], match=row['team']+' vs '+row['opponent'],
                     sides=row['sides'])
        offer['revision'] = hashlib.sha256(json.dumps([offer['offer_id'],offer['line'],row['period'],sorted(offer['sides'])]).encode()).hexdigest()
        research = {'identity':dict(event_id=offer['event_id'],player_id=offer['player_id'],competition='dota'),
                    'games':[], 'scope':row['period']}
        rec = _record(offer, research)
        rec['event']['id_kind'] = 'underdog'
        rec['scout']['hold'] = dict(HOLD)
        rec['history'] = {k: None for k in ('l5','l10','l20','avg','recent')}
        rec['slip_ok'] = False
        records.append(rec)
    return records


def _ud_saved(records, board_at, now):
    """DLTV history for the Underdog kills rows: read once per Underdog board (at most every dota_underdog.REFRESH s), and a
    failed read keeps the last good one (a database blip never blanks a card's history)."""
    import dota_history
    import dota_underdog
    key = (board_at, frozenset(dota_history.norm_name(r['player']['name']) for r in records))
    if _UD_HIST['key'] == key and now - _UD_HIST['at'] < dota_underdog.REFRESH:
        return _UD_HIST['saved']
    try:
        saved = dota_history.read(records)
    except Exception:
        return _UD_HIST['saved']
    _UD_HIST.update(key=key, at=now, saved=saved)
    return saved


def _ud_part(now):
    """(records, histories, feed) of the Underdog lines. Never raises and never waits on Underdog: the board in memory now."""
    import dota_history
    import dota_underdog
    try:
        b = dota_underdog.board(now)
        feed, usable = dota_underdog.feed(b, now)
        if not usable or not b['body']:
            return [], {}, feed
        rows = ud_normalize(dota_underdog.parse(b['body'], now), b['seen'])
        kills = [r for r in rows if r['market']['stat'] in dota_underdog.HISTORY_STATS]
        saved = _ud_saved(kills, b['at'], now) if kills else {}
        # Fantasy points: no history numbers (Underdog's Dota scoring is not computable from the stored DLTV fields)
        histories = {r['offer']['offer_id']: dota_history.attach(r, saved) for r in kills}
        if feed['state'] != 'ok':
            for r in rows:
                r['stale'] = True
        return rows, histories, feed
    except Exception:
        return [], {}, {'state':'failed','at':None,'error':dota_underdog.FAILED}


def _build_both():
    """PrizePicks and Underdog side by side, each feed on its own: a PrizePicks failure keeps the Underdog rows and an Underdog
    failure keeps the PrizePicks rows. No board at all only when neither feed has anything to show."""
    global _SNAP
    import dota_underdog
    try:
        pp_rows, histories, pp_feed, lanes, now = _pp_part()
    except Exception:
        pp_rows, histories, lanes, now = [], {}, [], time.time()
        pp_feed = {'state':'failed','at':None,'error':dota_underdog.FAILED}
    ud_rows, ud_hist, ud_feed = _ud_part(time.time())
    if pp_feed['state'] == 'failed' and ud_feed['state'] in ('failed', 'loading') and not ud_rows:
        raise ValueError('No Dota feed')
    rows = pp_rows + ud_rows
    feeds = {'prizepicks':pp_feed,'underdog':ud_feed}
    body = json.dumps({'sport':'dota','records':rows,'feeds':feeds,'platforms':PLATFORMS}).encode()
    _SNAP = {'at':now,'body':body,'index':{(r['offer']['platform'],r['offer']['offer_id']):r for r in rows},'feeds':feeds,
             'histories':{**histories, **ud_hist},'lane_contexts':lanes}
    return 200, body


def same_prop(a, b):
    """A PrizePicks and an Underdog row are the same prop only with exact evidence: the same normalised nickname and team, the same
    team pair, the same stat and period, and starts within SAME_START_S. A name alone never links two rows."""
    from dota_history import norm_name
    try:
        if a['offer']['platform'] == b['offer']['platform']:
            return False
        if (a['market']['stat'], a['market']['period']) != (b['market']['stat'], b['market']['period']):
            return False
        name = norm_name(a['player']['name'])
        if not name or name != norm_name(b['player']['name']):
            return False
        team = norm_name(a['player']['team'])
        if not team or team != norm_name(b['player']['team']):
            return False
        pair = [norm_name(t) for t in a['event']['teams']]
        if len(pair) != 2 or not all(pair) or len(set(pair)) != 2 or set(pair) != {norm_name(t) for t in b['event']['teams']}:
            return False
        at = [datetime.fromisoformat(x['event']['start_utc'].replace('Z', '+00:00')).timestamp() for x in (a, b)]
        return abs(at[0] - at[1]) <= SAME_START_S
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def snapshot(srv, sport):
    if sport != 'dota':
        return None
    try:
        srv.shared(('ws_dota',), _build, ttl=60)
        return _SNAP
    except Exception:
        return None


def _book_row(rec, rid):
    return {**rec['offer'],'row_id':rid,'key':rec['key'],'line_type':'standard','scout_side':None,'p_side':None,'grade':None}


def line_doc(srv, sport, book, rid):
    rec = (_SNAP or {}).get('index', {}).get((book,rid))
    if not rec or time.time()-_SNAP['at'] > 120:
        return 404, {'error':'offer_unavailable'}
    games = _SNAP.get('histories',{}).get(rid,[])
    from dota_projection_public import context
    lane_rows = context(rec)
    for item in _SNAP.get('lane_contexts',[]):
        identity=item.get('identity',{})
        if (identity.get('offer_id')==rid and identity.get('revision')==rec['offer']['revision']
                and identity.get('event_id')==rec['event']['id'] and identity.get('player_id')==rec['player']['id']
                and identity.get('scope')==rec['market']['period'] and identity.get('stat')==rec['market']['stat']):
            lane_rows=item['rows']
            break
    # The other app's line for this prop, only when same_prop proves it (never by name alone); otherwise nothing extra.
    others = [_book_row(x, k[1]) for k, x in _SNAP['index'].items() if k[0] != book and same_prop(rec, x)]
    return 200, {'record':rec,'forecast':None,'history':{'series':games,'tally':rec['history']['l10'],'avg':rec['history']['avg']},
                 'context':{'rows':[{'label':'Source','value':SOURCE.get(book, book),'group':'Line'},
                                    {'label':'Period','value':rec['market']['period_label'],'group':'Line'}] + lane_rows},
                 'books':[_book_row(rec, rid)] + others,
                 'market_books':{'same':[],'other':[]}, 'h2h':None,
                 'market':{'available':False,'reason':'No matched sportsbook price.'}}
