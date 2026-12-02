"""Dota PrizePicks lines in the shared board contract, isolated from other feeds."""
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


def _build():
    global _SNAP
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
    feeds = {'prizepicks':{'state':state,'at':observed,'error':None}}
    body = json.dumps({'sport':'dota','records':rows,'feeds':feeds,
                      'platforms':{'prizepicks':{'label':'PrizePicks','kind':'pickem'}}}).encode()
    _SNAP = {'at':now,'body':body,'index':{('prizepicks',r['offer']['offer_id']):r for r in rows},'feeds':feeds,'histories':histories,
             'lane_contexts':saved.get('_lane_contexts',[])}
    return 200, body


def snapshot(srv, sport):
    if sport != 'dota':
        return None
    try:
        srv.shared(('ws_dota',), _build, ttl=60)
        return _SNAP
    except Exception:
        return None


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
    return 200, {'record':rec,'forecast':None,'history':{'series':games,'tally':rec['history']['l10'],'avg':rec['history']['avg']},
                 'context':{'rows':[{'label':'Source','value':'PrizePicks','group':'Line'},
                                    {'label':'Period','value':rec['market']['period_label'],'group':'Line'}] + lane_rows},
                 'books':[{**rec['offer'],'row_id':rid,'key':rec['key'],'line_type':'standard',
                           'scout_side':None,'p_side':None,'grade':None}],
                 'market_books':{'same':[],'other':[]}, 'h2h':None,
                 'market':{'available':False,'reason':'No matched sportsbook price.'}}
