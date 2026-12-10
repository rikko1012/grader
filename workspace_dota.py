"""Dota PrizePicks and Underdog lines in the shared board contract, isolated from other feeds (Underdog: dota_underdog, SCOUT_DOTA_UD)."""
import hashlib
import json
import math
import threading
import time
from datetime import datetime, timezone

import prizepicks
from workspace_expansion import _record

_SNAP = None


def stat_word(stat, period):
    """qa-boards-1210 (boards-11): the member label of a Dota stat without the period the feed folds into it ('MAPS 1-2 Kills' on
    'Maps 1-2' reads 'Kills'; the period prints beside it once). Display only: market.stat (the dota_history join key) unchanged."""
    s, p = str(stat or ''), str(period or '').strip()
    if p and s.lower().startswith(p.lower() + ' ') and s[len(p) + 1:].strip():
        return s[len(p) + 1:].strip()
    return s


def period_word(label):
    """qa-boards-1210 (boards-11): 'MAPS 1-2' (29 PrizePicks rows) reads 'Maps 1-2' as the Underdog rows do. Display only."""
    t = str(label or '')
    return t[:1].upper() + t[1:].lower() if t.isupper() and t.split(' ', 1)[0] in ('MAP', 'MAPS', 'GAME', 'GAMES') else t


def reset():
    global _SNAP
    _SNAP = None
    with _UD_LOCK:
        _UD_HIST.update(key=None, at=0.0, saved={}, busy=0.0, failed=0.0, gen=_UD_HIST['gen'] + 1)
    _SHORT[0] = False
    import sys
    ud = sys.modules.get('dota_underdog')
    if ud is not None:
        ud.reset()
    ppd = sys.modules.get('dota_pp_direct')
    if ppd is not None:
        ppd.reset()
    est = sys.modules.get('dota_estimates')
    if est is not None:
        est.reset()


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
                     player_id='pp-'+str(player['id']), stat=row['stat'], label=stat_word(row['stat'], period),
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
        rec['market']['period_label'] = period_word(rec['market']['period_label'])
        rec['event']['id_kind'] = 'prizepicks'
        rec['scout']['hold'] = {'short':'Line available','reason':'Dota projections are not published yet.'}
        rec['history'] = {k: None for k in ('l5','l10','l20','avg','recent')}
        rec['slip_ok'] = False
        records.append(rec)
    return records


_TL = threading.local()   # .psrc: (platform, offer_id) -> {name: shared per-player DLTV entry} for the board this thread builds


def _psrc():
    if not hasattr(_TL, 'psrc'):
        _TL.psrc = {}
    return _TL.psrc


def _player_src(rows, saved):
    """Remember which shared per-player DLTV entry each row's card reads (no copy: one entry per player per refresh)."""
    from dota_history import card_data_enabled, entry_for, norm_name
    if not card_data_enabled():
        return                      # flag off: no card data, so no entry outlives the build (origin/main's memory)
    for r in rows:
        entry = entry_for(r, saved)
        if entry:
            _psrc()[(r['offer']['platform'], r['offer']['offer_id'])] = {norm_name(r['player']['name']): entry}


# ------------------------------------------------------------------------------------- model estimates (SCOUT_DOTA_FORECAST_SHOW)

def _pest():
    if not hasattr(_TL, 'pest'):
        _TL.pest = {}
    return _TL.pest


def _apply_estimates(rows):
    """SCOUT_DOTA_FORECAST_SHOW=1 only (off: nothing here runs, the board is today's). Each row gets the latest frozen forecast of
    its exact offer revision from the in-memory index (dota_estimates; no SQLite read, no fit here) as a separate
    'dota_estimate' block, labelled by the gradecore Dota policy. A row without one stays exactly main's row (no status label:
    owner rule, hide rather than label). A forecast made for another DLTV player than the row's own history entry is not shown.
    scout.side / p_side / p_over / p_under / grade / units stay None and slip_ok stays False: nothing becomes a pick, a Lean, a
    stake or a slip leg. -> True while the first load runs."""
    import dota_estimates
    if not dota_estimates.show_enabled():
        return False
    index, loading = dota_estimates.current()
    for r in rows:
        est = dota_estimates.estimate_for(r, index)
        if est is None:
            continue
        if dota_estimates.identity_conflict(est, r['player'].get('source_id')):
            dota_estimates.count_conflict()
            continue
        r['dota_estimate'] = dota_estimates.board_block(est)
        r['scout']['hold'] = {'short': est['label'], 'reason': est['explanation']}
        _pest()[(r['offer']['platform'], r['offer']['offer_id'])] = est
    return loading


class NoPPBoard(ValueError):
    """No usable PrizePicks Dota board right now; .feed says why (loading / failed)."""
    def __init__(self, feed):
        super().__init__('Dota PrizePicks board unavailable')
        self.feed = feed


def _pp_part():
    """The PrizePicks rows: (rows, histories, feed, lane contexts, now). Source: the grader's own partner-API read
    (dota_pp_direct; owner 2026-12-03 'get rid of the scrapers version'), or the collector snapshot only when
    SCOUT_DOTA_PP_DIRECT=0. Raises when there is no usable board (the PrizePicks-only board then has no board at all)."""
    import dota_history
    import dota_pp_direct
    if dota_pp_direct.enabled():
        b = dota_pp_direct.board()
        feed, usable = dota_pp_direct.feed(b, time.time())
        if not usable:
            raise NoPPBoard(feed)
        doc, observed, state = b['body'], b['seen'], feed['state']
    else:
        # Rollback path: the collector snapshot, kept as the last snapshot like the CS2 PrizePicks board (stale up to
        # prizepicks.STALE_MIN). Started matches are still dropped by normalize().
        doc, observed = dota_history.board(max_age=prizepicks.STALE_MIN * 60)
        if not isinstance(doc.get('data'), list) or prizepicks._more_pages(doc):
            raise ValueError('Incomplete Dota feed')
        feed, state = None, dota_history.feed_state(observed, datetime.now(timezone.utc))
    now = time.time()
    rows = normalize(doc, now)
    saved = dota_history.read(rows)
    histories = {r['offer']['offer_id']: dota_history.attach(r, saved) for r in rows}
    _player_src(rows, saved)
    # Keep the provider observation time; reading the database is not a new quote.
    for r in rows:
        r['offer']['seen_at'] = observed
    if state != 'ok':
        for r in rows:
            r['stale'] = True
    if feed is not None:
        return rows, histories, feed, saved.get('_lane_contexts',[]), now
    return rows, histories, {'state':state,'at':observed,'error':None}, saved.get('_lane_contexts',[]), now


def _build():
    global _SNAP
    _psrc().clear()
    _pest().clear()
    import dota_underdog
    if dota_underdog.enabled():
        return _build_both()
    import dota_pp_direct
    rows, histories, feed, lanes, now = _pp_part()
    loading = _apply_estimates(rows)
    _SHORT[0] = dota_pp_direct.enabled() and dota_pp_direct.reading()   # a direct read is running: rebuild in SHORT_KEEP s
    _SHORT[0] = _SHORT[0] or loading                                     # the first estimate load is running: the same
    feeds = {'prizepicks':feed}
    body = json.dumps({'sport':'dota','records':rows,'feeds':feeds,
                      'platforms':{'prizepicks':{'label':'PrizePicks','kind':'pickem'}}}).encode()
    snap = {'at':now,'body':body,'index':{('prizepicks',r['offer']['offer_id']):r for r in rows},'feeds':feeds,'histories':histories,
            'lane_contexts':lanes,'player_src':dict(_psrc())}
    if _pest():
        snap['estimates'] = dict(_pest())      # complete before it is published: a card never sees a record without its estimate
    _SNAP = snap
    return 200, body


# ------------------------------------------------------------------------------------------------ Underdog (SCOUT_DOTA_UD)

HOLD = {'short':'Line available','reason':'Dota projections are not published yet.'}
SOURCE = {'prizepicks':'PrizePicks','underdog':'Underdog'}
PLATFORMS = {'prizepicks':{'label':'PrizePicks','kind':'pickem'},'underdog':{'label':'Underdog','kind':'pickem'}}
SAME_START_S = 30 * 60          # a PrizePicks and an Underdog line are one prop only with starts this close (and the rest of same_prop)
_UD_HIST = {'key':None,'at':0.0,'saved':{},'busy':0.0,'failed':0.0,'gen':0}
_UD_LOCK = threading.Lock()
SHORT_KEEP = 5                  # s: a board built while Underdog is loading or its history read is running is rebuilt this soon
_SHORT = [False]                # set by the last Underdog build: ask srv.shared for SHORT_KEEP instead of the 60 s TTL


def ud_normalize(rows, observed):
    """dota_underdog.parse rows -> board records in the shared contract (the PrizePicks rows' shape and hold)."""
    records = []
    for row in rows:
        offer = dict(sport='dota', platform='underdog', event_id='ud-'+row['match_id'], player_id='ud-'+row['player_id'],
                     stat=row['stat'], label=stat_word(row['stat'], row['period']), scope=row['period'], variant='balanced', line=row['line'],
                     offer_id=row['line_id'], start=row['start'].isoformat(), observed_at=observed, player=row['player'],
                     team=row['team'], opponent=row['opponent'], match=row.get('match') or row['team']+' vs '+row['opponent'],
                     sides=row['sides'])
        offer['revision'] = hashlib.sha256(json.dumps([offer['offer_id'],offer['line'],row['period'],sorted(offer['sides'])]).encode()).hexdigest()
        research = {'identity':dict(event_id=offer['event_id'],player_id=offer['player_id'],competition='dota'),
                    'games':[], 'scope':row['period']}
        rec = _record(offer, research)
        rec['market']['period_label'] = period_word(rec['market']['period_label'])
        rec['event']['id_kind'] = 'underdog'
        rec['scout']['hold'] = dict(HOLD)
        rec['history'] = {k: None for k in ('l5','l10','l20','avg','recent')}
        rec['slip_ok'] = False
        records.append(rec)
    return records


def _ud_hist_read(names, key, gen):
    """Background: one DLTV history read for the Underdog kills rows. Success replaces the saved history; a failure keeps the last
    good one and holds the next try for dota_underdog.REFRESH (a database outage is not retried on every build)."""
    import dota_history
    try:
        # (name, platform player id): the id lets a verified stable-id alias (dota_history.verified_aliases) win over the name
        saved = dota_history.read([{'player':{'name':n,'id':i}} for n, i in names])
        with _UD_LOCK:
            if gen == _UD_HIST['gen']:
                _UD_HIST.update(key=key, at=time.time(), saved=saved, failed=0.0)
    except Exception:
        with _UD_LOCK:
            if gen == _UD_HIST['gen']:
                _UD_HIST['failed'] = time.time()
    finally:
        with _UD_LOCK:
            if gen == _UD_HIST['gen']:
                _UD_HIST['busy'] = 0.0


def _ud_saved(records, board_at, now):
    """(saved history, read running) for the Underdog kills rows, from memory only: the board build never waits on the database
    for them. A new read starts in the background (one at a time) when the Underdog board or its names changed or the saved one
    is dota_underdog.REFRESH old; a failed read keeps the last good history (keyed by nickname, so it stays right for every player
    still listed) and is not tried again before REFRESH. A read still running after dota_underdog.BUSY_MAX no longer blocks."""
    import dota_history
    import dota_underdog
    names = sorted({(r['player']['name'], r['player'].get('id')) for r in records}, key=lambda x: (x[0], str(x[1])))
    key = (board_at, frozenset((dota_history.norm_name(n), i) for n, i in names))
    with _UD_LOCK:
        busy = bool(_UD_HIST['busy']) and now - _UD_HIST['busy'] < dota_underdog.BUSY_MAX
        due = _UD_HIST['key'] != key or now - _UD_HIST['at'] >= dota_underdog.REFRESH
        start = due and not busy and now - _UD_HIST['failed'] >= dota_underdog.REFRESH
        if start:
            _UD_HIST['gen'] += 1
            _UD_HIST['busy'] = now
            gen = _UD_HIST['gen']
        saved = _UD_HIST['saved']
    if start:
        threading.Thread(target=_ud_hist_read, args=(names, key, gen), daemon=True, name='dota-underdog-history').start()
    return saved, busy or start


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
        # Kills rows; with SCOUT_DOTA_CARD_DATA on also the fantasy-point rows (owner-confirmed Underdog scoring,
        # dota_history.UD_FANTASY). Off: kills only, exactly as before (fantasy: the line and HISTORY_UNAVAILABLE).
        fantasy = card_data_enabled()
        kills = [r for r in rows if r['market']['stat'] in dota_underdog.HISTORY_STATS or (fantasy and dota_history.is_ud_fantasy(r))]
        saved, reading = _ud_saved(kills, b['at'], now) if kills else ({}, False)
        _SHORT[0] = reading
        histories = {r['offer']['offer_id']: dota_history.attach(r, saved) for r in kills}
        _player_src(rows, saved)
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
    except NoPPBoard as e:
        pp_rows, histories, lanes, now = [], {}, [], time.time()
        pp_feed = e.feed
    except Exception:
        pp_rows, histories, lanes, now = [], {}, [], time.time()
        pp_feed = {'state':'failed','at':None,'error':dota_underdog.FAILED}
    _SHORT[0] = False
    ud_rows, ud_hist, ud_feed = _ud_part(time.time())
    import dota_pp_direct
    _SHORT[0] = (_SHORT[0] or ud_feed['state'] == 'loading' or pp_feed['state'] == 'loading'
                 or (dota_pp_direct.enabled() and dota_pp_direct.reading()))
    if pp_feed['state'] in ('failed', 'loading') and ud_feed['state'] in ('failed', 'loading') and not ud_rows:
        raise ValueError('No Dota feed')
    rows = pp_rows + ud_rows
    _SHORT[0] = _apply_estimates(rows) or _SHORT[0]
    feeds = {'prizepicks':pp_feed,'underdog':ud_feed}
    body = json.dumps({'sport':'dota','records':rows,'feeds':feeds,'platforms':PLATFORMS}).encode()
    snap = {'at':now,'body':body,'index':{(r['offer']['platform'],r['offer']['offer_id']):r for r in rows},'feeds':feeds,
            'histories':{**histories, **ud_hist},'lane_contexts':lanes,'player_src':dict(_psrc())}
    if _pest():
        snap['estimates'] = dict(_pest())      # complete before it is published: a card never sees a record without its estimate
    _SNAP = snap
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


def _build_shared():
    """_build for srv.shared: the same answer, kept SHORT_KEEP s instead of the 60 s TTL while Underdog is loading or its history
    read is running (so its rows and numbers show soon after a restart). Never shortened on a failure (each build reads the
    database). Also kept SHORT_KEEP s while the grader's own PrizePicks read (dota_pp_direct) is running, so its new
    board shows within seconds instead of after the 60 s cache."""
    _SHORT[0] = False
    out = _build()
    return (out[0], out[1], SHORT_KEEP) if _SHORT[0] else out


def snapshot(srv, sport):
    if sport != 'dota':
        return None
    try:
        srv.shared(('ws_dota',), _build_shared, ttl=60)
        return _SNAP
    except Exception:
        return None


# Codex 2026-12-03 decision 2: a fantasy-point line whose app's Dota scoring table is not confirmed has no history Scout can
# compute (ops logs codex_1203d/dota-small/FANTASY_SCORING.md); its card says so in these words instead of the saved-summary
# sentence, and no number is guessed or zero-filled. dota-cards-1203: Underdog's table IS confirmed by the owner (2026-12-03,
# dota_history.UD_FANTASY), so with SCOUT_DOTA_CARD_DATA on an Underdog fantasy line gets a real history (series totals of fantasy
# points over Maps 1+2, like the kills rule). PrizePicks fantasy lines keep these words. Every other line's card is unchanged.
HISTORY_UNAVAILABLE = 'History unavailable for this scoring format'


def history_supported(rec):
    """False only for a fantasy-point line without a confirmed scoring table: PrizePicks always; Underdog when
    SCOUT_DOTA_CARD_DATA=0 (exactly the card before this release)."""
    if 'fantasy' not in str(rec['market']['stat']).casefold():
        return True
    return rec['offer'].get('platform') == 'underdog' and card_data_enabled()


# dota-cards-1203: the card's DLTV player data (dota_history.card) on the member card, SCOUT_DOTA_CARD_DATA (default on; '0' = the
# line doc exactly as before this release: no 'player_data' key, dota_history.card never called). Binding decisions (main session):
#  1 an Underdog fantasy-point line gets its history from the owner-confirmed formula (dota_history.UD_FANTASY: per-game rows
#    with K/D/A, last hits and fantasy points; L5/L10/L20 and averages of Maps 1+2 series totals); a PrizePicks fantasy-point line
#    (scoring not confirmed) keeps HISTORY_UNAVAILABLE as its only history: no per-game rows, no L5/L10/L20, no averages and no
#    shares; its lane results and team early game (facts about the player / team, not fantasy points) may still show;
#  2 team early game only when its newest game is within EARLY_FRESH_DAYS of now, otherwise the block is left out (no label);
#  4 the per-game list is capped at the newest CARD_GAMES rows with the full count in games_total (the card shows 10 + Show all).
CARD_GAMES = 100
EARLY_FRESH_DAYS = 45


def card_data_enabled():
    import dota_history
    return dota_history.card_data_enabled()      # the one flag check (dota_history's read / attach use it too)


def _early_fresh(early, now):
    if not isinstance(early, dict) or early.get('status') != 'ok' or not early.get('newest'):
        return False
    try:
        newest = datetime.fromisoformat(str(early['newest'])).date()
    except ValueError:
        return False
    return (now.astimezone(timezone.utc).date() - newest).days <= EARLY_FRESH_DAYS     # calendar days (newest is a UTC date)


def card_player_data(rec, pd, now=None):
    """dota_history.card's block shaped for the member card (decisions 1, 2 and 4 above); None stays None."""
    if not isinstance(pd, dict):
        return None
    now = now or datetime.now(timezone.utc)
    out = dict(pd)
    games = list(pd.get('games') or [])
    if history_supported(rec):
        out['games'], out['games_total'] = games[:CARD_GAMES], len(games)
    else:
        out.update(games=[], games_total=0, tallies=None, averages=None, shares=None)
    if not _early_fresh(pd.get('early'), now):
        out['early'] = None
    return out


def _book_row(rec, rid):
    return {**rec['offer'],'row_id':rid,'key':rec['key'],'line_type':'standard','scout_side':None,'p_side':None,'grade':None}


def line_doc(srv, sport, book, rid):
    snap = _SNAP                        # one snapshot for the whole card (a rebuild in between never mixes two)
    rec = (snap or {}).get('index', {}).get((book,rid))
    if not rec or time.time()-snap['at'] > 120:
        return 404, {'error':'offer_unavailable'}
    games = snap.get('histories',{}).get(rid,[])
    history = {'series':games,'tally':rec['history']['l10'],'avg':rec['history']['avg']}
    if not history_supported(rec):
        history = {'series':[],'tally':None,'avg':None,'unavailable':HISTORY_UNAVAILABLE}
    from dota_projection_public import context
    lane_rows = context(rec)
    for item in snap.get('lane_contexts',[]):
        identity=item.get('identity',{})
        if (identity.get('offer_id')==rid and identity.get('revision')==rec['offer']['revision']
                and identity.get('event_id')==rec['event']['id'] and identity.get('player_id')==rec['player']['id']
                and identity.get('scope')==rec['market']['period'] and identity.get('stat')==rec['market']['stat']):
            lane_rows=item['rows']
            break
    # The other app's line for this prop, only when same_prop proves it (never by name alone); otherwise nothing extra.
    others = [_book_row(x, k[1]) for k, x in snap['index'].items() if k[0] != book and same_prop(rec, x)]
    doc = {'record':rec,'forecast':None}
    if card_data_enabled():
        try:
            import dota_history
            doc['player_data'] = card_player_data(rec, dota_history.card(rec, snap.get('player_src', {}).get((book, rid))))
        except Exception:
            doc['player_data'] = None
    doc.update({'history':history,
                'context':{'rows':[{'label':'Source','value':SOURCE.get(book, book),'group':'Line'},
                                   {'label':'Period','value':rec['market']['period_label'],'group':'Line'}] + lane_rows},
                'books':[_book_row(rec, rid)] + others,
                'market_books':{'same':[],'other':[]}, 'h2h':None,
                'market':{'available':False,'reason':'No matched sportsbook price.'}})
    import dota_estimates
    if not dota_estimates.show_enabled():
        return 200, doc                 # SCOUT_DOTA_FORECAST_SHOW off: main's card, byte for byte (no estimate block)
    est = (snap.get('estimates') or {}).get((book, rid))
    if est is None:
        return 200, doc                 # no estimate: main's card (no status label; owner rule: hide, don't label)
    import dota_history
    entry = dota_history.entry_for(rec, snap.get('player_src', {}).get((book, rid)))
    if dota_estimates.identity_conflict(est, entry.get('id') if entry else rec['player'].get('source_id')):
        # the card's history player is not the player the forecast was made for: neither is shown for this player
        dota_estimates.count_conflict()
        if 'player_data' in doc:
            doc['player_data'] = None
        return 200, doc
    doc['dota'] = {'estimate': {k: v for k, v in est.items() if k not in ('identity', 'model_version', 'policy')}}
    return 200, doc
