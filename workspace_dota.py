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
    import requests
    response = requests.get(prizepicks.DIRECT_URL, params={'league_id':174,'per_page':1000,
                            'single_stat':'true','game_mode':'pickem'},
                            headers=prizepicks.DIRECT_HEADERS, timeout=15)
    response.raise_for_status()
    doc = response.json()
    if not isinstance(doc.get('data'), list) or prizepicks._more_pages(doc):
        raise ValueError('Incomplete Dota feed')
    now = time.time()
    rows = normalize(doc, now)
    import dota_history
    saved = dota_history.read(rows)
    histories = {r['offer']['offer_id']: dota_history.attach(r, saved) for r in rows}
    feeds = {'prizepicks':{'state':'ok','at':datetime.fromtimestamp(now,timezone.utc).isoformat(),'error':None}}
    body = json.dumps({'sport':'dota','records':rows,'feeds':feeds,
                      'platforms':{'prizepicks':{'label':'PrizePicks','kind':'pickem'}}}).encode()
    _SNAP = {'at':now,'body':body,'index':{('prizepicks',r['offer']['offer_id']):r for r in rows},'feeds':feeds,'histories':histories}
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
    return 200, {'record':rec,'forecast':None,'history':{'series':games,'tally':rec['history']['l10'],'avg':rec['history']['avg']},
                 'context':{'rows':[{'label':'Source','value':'PrizePicks','group':'Line'},
                                    {'label':'Period','value':rec['market']['period_label'],'group':'Line'}]},
                 'books':[{**rec['offer'],'row_id':rid,'key':rec['key'],'line_type':'standard',
                           'scout_side':None,'p_side':None,'grade':None}],
                 'market_books':{'same':[],'other':[]}, 'h2h':None,
                 'market':{'available':False,'reason':'No matched sportsbook price.'}}
