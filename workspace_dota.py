"""Dota PrizePicks and Underdog lines in the shared board contract, isolated from other feeds (Underdog: dota_underdog, SCOUT_DOTA_UD)."""
import hashlib
import json
import math
import os
import threading
import time
from datetime import datetime, timezone

import dota_funding
import prizepicks
from history_point import ud_esports, ud_prices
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
        _UD_HIST.update(key=None, at=0.0, saved={}, busy=0.0, failed=0.0, gen=_UD_HIST['gen'] + 1, alias_stamp=None)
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
        no_grade(rec)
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
    from dota_history import card_data_enabled, entry_for, norm_name, platform_key, alias_key
    if not card_data_enabled():
        return                      # flag off: no card data, so no entry outlives the build (origin/main's memory)
    for r in rows:
        entry = entry_for(r, saved)
        key = platform_key(r)
        row = r['offer']['platform'], r['offer']['offer_id']
        if key and alias_key(key) in (saved or {}):
            # Keep an explicit negative or in-flight verification separate from no alias.
            _psrc()[row] = {alias_key(key): entry}
        elif entry:
            _psrc()[row] = {norm_name(r['player']['name']): entry}
        if entry:
            # A unique nickname can supply history, never a cross-book portrait.
            photos = getattr(_TL, 'portrait_sources', None)
            if isinstance(photos, dict) and key and saved.get(alias_key(key)) is entry and entry.get('id'):
                photos.setdefault('verified', {})[r['player']['id']] = str(entry['id'])


# ------------------------------------------------------------------------------------- model estimates (SCOUT_DOTA_FORECAST_SHOW)

def _pest():
    if not hasattr(_TL, 'pest'):
        _TL.pest = {}
    return _TL.pest


def _udg():
    """record offer_id -> Underdog's own appearance_stat.graded_by of that line in the board this thread builds (never in the body)."""
    if not hasattr(_TL, 'udg'):
        _TL.udg = {}
    return _TL.udg


def _ud_graded_by(body, parsed, records):
    """Remember each Underdog record's graded_by from the feed it was read from (settlement: gradecore.dota_settlement grades only
    'high_score' as an ordinary Over / Under). ud_normalize keeps one record per parsed row, in order."""
    try:
        graded = {str(ln.get('id')): ((ln.get('over_under') or {}).get('appearance_stat') or {}).get('graded_by')
                  for ln in (body or {}).get('over_under_lines') or [] if isinstance(ln, dict)}
        for row, rec in zip(parsed, records):
            _udg()[rec['offer']['offer_id']] = graded.get(str(row.get('line_id')))
    except (AttributeError, TypeError, KeyError):
        pass


def _alias_bound(rec, est, source):
    """True for a proven pinned account, False for a blocked one, None for ordinary lines."""
    import dota_history
    from dota_identity import ROSTER_ACCOUNTS
    key = dota_history.platform_key(rec)
    if not key or not dota_history.card_data_enabled():
        return None
    alias = dota_history.alias_key(key)
    if alias in source and not source[alias]:
        return False
    proof = ROSTER_ACCOUNTS.get((*key, dota_history.norm_name(rec["player"].get("name"))))
    if not proof:
        return None
    expected = str(proof[1])
    return (str((source.get(alias) or {}).get("id")) == expected
            and str(rec["player"].get("source_id")) == expected
            and str((est.get("identity") or {}).get("dltv_player_id")) == expected)


def _history_conflict(rec, est, source):
    """The board tally and the card's player entry must both agree with a known receipt ID."""
    import dota_estimates
    import dota_history
    entry = dota_history.entry_for(rec, source) or {}
    board_id, card_id = rec["player"].get("source_id"), entry.get("id")
    if board_id and card_id and str(board_id) != str(card_id):
        return True
    return dota_estimates.identity_conflict(est, board_id or card_id)


def _clear_player_history(rec):
    """Leave the quote in place. Never mutate a shared player, tally or DLTV entry."""
    rec["player"] = dict(rec["player"], role="")
    rec["player"].pop("source_id", None)
    rec["history"] = dict.fromkeys(("l5", "l10", "l20", "avg", "recent"))
    rec.pop("point_estimate", None)


def _apply_estimates(rows):
    """SCOUT_DOTA_FORECAST_SHOW=1 only (off: nothing here runs, the board is today's). Each row gets the latest frozen forecast of
    its exact offer revision from the in-memory index (dota_estimates; no SQLite read, no fit here) as a separate
    'dota_estimate' block, labelled by the gradecore Dota policy. A row without one stays exactly main's row (no status label:
    owner rule, hide rather than label). A forecast made for another DLTV player than the row's own history entry is not shown.
    scout.side / p_side / p_over / p_under / grade / units stay None and slip_ok stays False: nothing becomes a pick, a Lean, a
    stake or a slip leg. -> True if this publication needs the shorter cache window."""
    import dota_estimates
    _TL.cold = False
    _TL.trace_conflicts = set()
    if not dota_estimates.show_enabled():
        return False
    published, _ = dota_estimates.publication_clock()
    index, loading = dota_estimates.current()
    missed = False
    # dota-coldstart-1211: no forecast load has completed since boot (the first one running, or it failed): an empty index is
    # not an answer about any line. Hold actions until the first lookup completes.
    _TL.cold = not dota_estimates.ready() and (loading or not index)
    current = None
    for r in rows:
        est = dota_estimates.estimate_for(r, index)
        if est is None:
            if not missed and not r.get("stale") and dota_estimates.stat_key((r.get("market") or {}).get("stat")):
                missed = True
            continue
        key = r['offer']['platform'], r['offer']['offer_id']
        source = _psrc().get(key, {})
        bound = _alias_bound(r, est, source)
        if bound is False or _history_conflict(r, est, source):
            # Dropping just the estimate would let _history_points publish a projection
            # from the other player's series immediately after this loop.
            if bound is not False or r["player"].get("source_id"):
                dota_estimates.count_conflict()
                _TL.trace_conflicts.add(key)
                _clear_player_history(r)
            continue
        if bound:
            # A withdrawal can arrive while the cached index still contains the old forecast.
            if current is None:
                current = dota_estimates.journal_current(index)
            if not current:
                loading = True
                continue
        r['dota_estimate'] = dota_estimates.board_block(est)
        if est.get('letter'):
            st = est.get('settle') or {}
            if r['offer']['platform'] == 'underdog' and not st.get('graded_by'):
                # the forecast body froze no graded_by (cohorts before c2): the line's own graded_by as Underdog lists it now
                est = {**est, 'settle': {**st, 'graded_by': _udg().get(r['offer']['offer_id'])}}
            _graded(r, est)
        else:
            r['scout']['hold'] = {'short': est['label'], 'reason': est['explanation']}
            r['scout']['validation'] = dict(r['scout']['validation'], label=est['label'])   # dw-1211: the estimate's own label
        _pest()[(r['offer']['platform'], r['offer']['offer_id'])] = est
    if missed and published is not None and not loading:
        # A warm read can start a background swap and still return the
        # preceding index. Give a missing market one short cache window.
        # A slow or failed reload must not keep rebuilding the whole board.
        finished, started = dota_estimates.publication_clock()
        if finished != published or (started and 0 <= time.time() - started < SHORT_KEEP):
            return True
    return loading


def remote_labels_on():
    import workspace_sports
    return workspace_sports.no_status_labels_on()


def _hold_cold(rows, feeds, histories=None):
    """Hold recommendations during startup, keep checked prices and history.
    Cold lines live only in a separate read-only card index. Slip rechecks
    still retry. Never invent a missing model verdict from an empty cache.
    """
    if not getattr(_TL, 'cold', False):
        return rows, frozenset()
    import dota_estimates
    shown, held = [], set()
    for r in rows:
        if (dota_estimates.stat_key(r['market']['stat']) is not None and not r.get('stale') and 'dota_estimate' not in r
                and r['scout'].get('grade') is None):
            held.add((r['offer']['platform'], r['offer']['offer_id']))
            if os.environ.get('SCOUT_DOTA_COLD_LINES', '1') != '0':
                r = dict(r, research_only=True, slip_ok=False, forecast_pending=True)
                if remote_labels_on():
                    # fix-labels-1220 (NS-1 / ST-1): a definite fact, never the status label 'Updating' (nor "No forecast")
                    # review: "past results" only when the card has a series for this line (snap histories, line_doc)
                    has = histories is None or (bool(histories.get(r['offer']['offer_id'])) and history_supported(r))
                    short, reason = (('Research', 'The current line and past results.') if has else
                                     ('Line only', 'The app lists this line.'))
                else:
                    short, reason = 'Updating', 'The current line and history are available while Grader checks the saved forecast.'
                r['scout'] = dict(r['scout'], hold={'short':short, 'reason':reason},
                                  validation={'kind':'history','label':short,'detail':reason},
                                  side=None, grade=None, units=None, projection=None, p_over=None, p_under=None,
                                  p_push=None, p_side=None, range80=None, model_version=None, stake_reason=None)
                r.pop('point_estimate', None)
                shown.append(r)
        else:
            shown.append(r)
    for p in {k[0] for k in held}:
        if (feeds.get(p) or {}).get('state') == 'ok':
            feeds[p] = {**feeds[p], 'state': 'loading'}
    return shown, frozenset(held)


# ------------------------------------------------------------------------------- letters (dota-grades-on-1211, owner override)
# Owner 2026-12-11 "Turn on grades" + "Wire into it": a forecast the gradecore Dota policy letters (the owner override
# SCOUT_DOTA_GRADES_OWNER_ON=<model_version>, or a passing look + promotion) fills the row's scout block the way the other esports
# boards do (side, chances, letter or Lean, stake, projection), passes the same os-3 side facts (offer_sides) and 4.16 parity numbers
# (board_parity), and is a slip leg when its result can be settled (settleable). Unset override: nothing here runs.
UD_GRADED_BY = 'high_score'     # gradecore.dota_settlement.UD_GRADED_BY_BASELINE: the only Underdog grading settled as Over/Under


def settleable(rec, est):
    """True when Grader can settle this leg from stored DLTV results the way the release check does (dota_release_export
    .result_rows + gradecore.dota_settlement): the DLTV series and player the forecast was made from, a settled stat and scope, and
    on Underdog the captured graded_by the settlement rules grade as an ordinary Over / Under. Otherwise the leg would pend for ever."""
    st = est.get('settle') or {}
    if not st.get('series_id') or not st.get('dltv_player_id') or not st.get('stat') or not st.get('scope'):
        return False
    if st['stat'] not in ('kills', 'assists', 'deaths', 'kills_assists'):
        return False
    if rec['offer']['platform'] == 'underdog' and st.get('graded_by') != UD_GRADED_BY:
        return False
    return rec['offer']['platform'] in ('prizepicks', 'underdog')


GA_MARK = 'ga-1'                                  # = gradecore.open_grades.MARK / dota_policy.GA_OVERRIDE
GA_STAKE_TEXT = 'No stake on this grade.'         # = workspace_sports.GA_STAKE_TEXT


def _graded(r, est):
    import board_parity
    import offer_sides
    import units_all
    letter, side = est['letter'], est['chosen_side']
    dec = est.get('decided') or {}
    stake = float(est.get('stake_units') or 0.0)
    sc = r['scout']
    sc.update(side=side, read_rev=est.get('forecast_id'), p_side=est['chosen_p'], p_over=dec.get('over'), p_under=dec.get('under'),
              p_push=est.get('p_push'), projection=est.get('projection'), range80=est.get('range80'), grade=letter,
              units=stake, stake_reason=None, model_version=est.get('model_version'), forecast_at=est.get('made_at'), hold=None,
              validation={'kind': 'live'})
    units_all.dota_apply(sc)        # ua-1 (owner 2026-11-30 "Every prop, Leans 0.5U"), routed as CS2 / LoL
    ga = est.get('override') == GA_MARK
    if ga:
        # ga-1 (gradecore.dota_policy.ga_open, owner 2026-12-21, LETTERS ONLY): a letter no owner override / release artifact
        # authorises - shown with its chance at 0U, never a slip leg, POTD or alert pick
        sc.update(units=0.0, units_model=0.0, stake_reason=GA_STAKE_TEXT, ga=GA_MARK)
    r['research_only'] = False
    r['slip_ok'] = bool(est.get('slip_ok')) and settleable(r, est) and not ga
    offer_sides.apply(r)            # os-3: Grader's side not offered / the model favours the side the app leaves out: no stake, no add
    if (sc.get('offer_fact') or {}).get('actionable') is False:
        r['slip_ok'] = False
    board_parity.attach(r)          # the Edge column's break-even numbers, only while a SCOUT_PARITY_* row flag is on
    if dota_funding.missing(r):
        r.update(dota_funding.held(r))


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
    import img_esports
    _TL.portrait_sources = img_esports.dota_sources(doc)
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


def _recent_trends(rows, histories):
    """Display-only, on this app's own matched period. Never attach to a saved forecast."""
    import research_trends
    for row in rows:
        h = row.get("history")
        if not (h and h.get("l10") and row["player"].get("source_id") and history_supported(row)):
            continue
        series = histories.get(row["offer"]["offer_id"]) or []
        h.update(research_trends.fields(series, row["offer"]["line"], h["l10"]))


def _history_points(rows, feeds, histories):
    import history_point
    import workspace_points
    import dota_history
    import dota_estimates
    if not dota_history.card_data_enabled() or not dota_estimates.show_enabled():
        return
    for row in rows:
        book = row["offer"]["platform"]
        if (not row["player"].get("source_id") or row.get("dota_estimate") or
                (feeds.get(book) or {}).get("state") != "ok"):
            continue
        if "fantasy" in row["market"]["stat"].casefold() and not dota_history.is_ud_fantasy(row):
            continue
        games = histories.get(row["offer"]["offer_id"]) or []
        samples = ((g.get("id"),g.get("date"),g.get("value")) for g in games)
        workspace_points.attach(row, history_point.estimate(samples, row["event"]["id"], before=row["event"]["start_utc"]))


def _build():
    global _SNAP
    _TL.portrait_sources = {}
    _psrc().clear()
    _pest().clear()
    _udg().clear()
    import dota_underdog
    if dota_underdog.enabled():
        return _build_both()
    import dota_pp_direct
    rows, histories, feed, lanes, now = _pp_part()
    loading = _apply_estimates(rows)
    _SHORT[0] = dota_pp_direct.enabled() and dota_pp_direct.reading()   # a direct read is running: rebuild in SHORT_KEEP s
    _SHORT[0] = _SHORT[0] or loading                                     # the first estimate load is running: the same
    feeds = {'prizepicks':feed}
    rows, held = _hold_cold(rows, feeds, histories)
    _history_points(rows, feeds, histories)
    body = json.dumps({'sport':'dota','records':rows,'feeds':feeds,
                      'platforms':{'prizepicks':{'label':'PrizePicks','kind':'pickem'}}}).encode()
    snap = {'at':now,'body':body,'index':{('prizepicks',r['offer']['offer_id']):r for r in rows},'feeds':feeds,'histories':histories,
            'lane_contexts':lanes,'player_src':dict(_psrc())}
    snap['portrait_sources'] = getattr(_TL, 'portrait_sources', {})
    if held:
        snap['held'] = held
        snap['warming'] = {k: snap['index'].pop(k) for k in held if k in snap['index']}
    if _pest():
        snap['estimates'] = dict(_pest())      # complete before it is published: a card never sees a record without its estimate
    if getattr(_TL, 'trace_conflicts', None):
        snap['conflicts'] = frozenset(_TL.trace_conflicts)
    import publication_watch
    snap['publication_watch'] = publication_watch.advance(_SNAP, rows, now)
    _SNAP = snap
    return 200, body


# ------------------------------------------------------------------------------------------------ Underdog (SCOUT_DOTA_UD)

# dw-1211 (Dota letters live under the owner override): a row with no letter names why in main's own sports words
# (workspace_sports.no_forecast, pinned equal by tests/test_workspace_dota_ud.py), never "not published" / a status label.
# A row that later gets an estimate or a letter (_apply_estimates / _graded) replaces this hold, so graded rows are untouched.
HOLD = {'short':'No forecast','reason':'Grader has no forecast for this line.'}
NO_STAT_SHORT = 'Stat not graded'


def no_grade(rec):
    """The hold and validation label of a Dota row with no Grader forecast. A stat the model does not cover (fantasy points:
    dota_estimates.stat_key None) reads "Stat not graded"; any other row "No forecast" (a definite fact, no guessed reason).
    validation keeps its kind and its history note (the card's historical research view); its label is the same fact."""
    import dota_estimates
    if dota_estimates.stat_key(rec['market']['stat']) is None:
        hold = {'short': NO_STAT_SHORT, 'reason': f"Grader's model does not cover {rec['market']['stat_label']}."}
    else:
        hold = dict(HOLD)
    rec['scout']['hold'] = hold
    rec['scout']['validation'] = dict(rec['scout']['validation'], label=hold['short'])
SOURCE = {'prizepicks':'PrizePicks','underdog':'Underdog'}
PLATFORMS = {'prizepicks':{'label':'PrizePicks','kind':'pickem'},'underdog':{'label':'Underdog','kind':'pickem'}}
SAME_START_S = 30 * 60          # a PrizePicks and an Underdog line are one prop only with starts this close (and the rest of same_prop)
_UD_HIST = {'key':None,'at':0.0,'saved':{},'busy':0.0,'failed':0.0,'gen':0,'alias_stamp':None}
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
        no_grade(rec)
        rec['history'] = {k: None for k in ('l5','l10','l20','avg','recent')}
        rec['slip_ok'] = False
        records.append(rec)
    return records


def _ud_hist_read(names, key, gen, stamp, check_alias, due, preflight=False):
    """Background: one DLTV history read for the Underdog kills rows. Success replaces the saved history; a failure keeps the last
    good one and holds the next try for dota_underdog.REFRESH (a database outage is not retried on every build)."""
    import dota_history
    try:
        # (name, platform player id): the id lets a verified stable-id alias (dota_history.verified_aliases) win over the name
        records = [{'player':{'name':n,'id':i}} for n, i in names]
        if check_alias:
            # An identity proof can land just after the first DLTV read. Only
            # refresh DLTV if a current player's own proof actually changed.
            keys = {k for k in map(dota_history.platform_key, records) if k}
            verified = dota_history.verified_aliases(keys) if stamp is not None else {}
            with _UD_LOCK:
                if gen != _UD_HIST['gen']:
                    return
                old = _UD_HIST['saved']
                changed = [dota_history.alias_key(k) for k in keys
                           if (dota_history.alias_key(k) in old) != (k in verified) or
                           (old.get(dota_history.alias_key(k)) or {}).get('id') != verified.get(k)]
                if not changed and not due:
                    _UD_HIST['alias_stamp'] = stamp
                    return
                # Keep only the unaffected aliases while DLTV is running.
                # A changed verification is masked even if that read fails.
                _UD_HIST.update(saved={**old, **dict.fromkeys(changed)}, alias_stamp=stamp)
                if preflight:
                    # Do the full lookup only against the new board's player list.
                    _UD_HIST["key"] = None
                    return
        saved = dota_history.read(records)
        with _UD_LOCK:
            if gen == _UD_HIST['gen']:
                if stamp is not None:
                    # A disappearing identity table is not evidence that a
                    # previously bound or revoked player can be matched by name.
                    aliases = {dota_history.alias_key(k) for k in map(dota_history.platform_key, records) if k}
                    lost = aliases.intersection(_UD_HIST['saved']).difference(saved)
                    if lost:
                        saved = {**saved, **dict.fromkeys(lost)}
                _UD_HIST.update(key=key, at=time.time(), saved=saved, failed=0.0, alias_stamp=stamp)
    except Exception:
        with _UD_LOCK:
            if gen == _UD_HIST['gen']:
                _UD_HIST['failed'] = time.time()
    finally:
        with _UD_LOCK:
            if gen == _UD_HIST['gen']:
                _UD_HIST['busy'] = 0.0


def _ud_preflight():
    """Recheck changed identity metadata during the independent PrizePicks read.

    The existing single worker compares the current roster to its last
    successful bindings. It never loads remote player data in this pass.
    A racing update still fails closed in _ud_saved.
    """
    import dota_history
    import dota_underdog
    now = time.time()
    stamp = dota_history.alias_stamp()
    with _UD_LOCK:
        key = _UD_HIST["key"]
        if (not key or not _UD_HIST["saved"] or _UD_HIST["alias_stamp"] == stamp
                or _UD_HIST["busy"] or now - _UD_HIST["failed"] < dota_underdog.REFRESH):
            return
        names = tuple(key[1])
        gen = _UD_HIST["gen"] + 1
        _UD_HIST.update(gen=gen, busy=now)
    try:
        threading.Thread(target=_ud_hist_read, args=(names, key, gen, stamp, True, False, True),
                         name="dota-underdog-history", daemon=True).start()
    except RuntimeError:
        with _UD_LOCK:
            if gen == _UD_HIST["gen"]:
                _UD_HIST["busy"] = 0.


def _ud_saved(records, board_at, now):
    """(saved history, read running) for the Underdog kills rows, from memory only: the board build never waits on the database
    for them. A new read starts in the background (one at a time) when the board, player IDs or verified identities changed or the saved one
    is dota_underdog.REFRESH old; a failed read keeps the last good history (keyed by nickname, so it stays right for every player
    still listed) and is not tried again before REFRESH. A read still running after dota_underdog.BUSY_MAX no longer blocks."""
    import dota_history
    import dota_underdog
    names = sorted({(r['player']['name'], r['player'].get('id')) for r in records}, key=lambda x: (x[0], str(x[1])))
    key = (board_at, frozenset((dota_history.norm_name(n), i) for n, i in names))
    stamp = dota_history.alias_stamp()
    with _UD_LOCK:
        busy = bool(_UD_HIST['busy']) and now - _UD_HIST['busy'] < dota_underdog.BUSY_MAX
        previous = _UD_HIST['key']
        due = previous != key or now - _UD_HIST['at'] >= dota_underdog.REFRESH
        changed = _UD_HIST.get('alias_stamp') != stamp
        start = (due or changed) and not busy and now - _UD_HIST['failed'] >= dota_underdog.REFRESH
        if start:
            _UD_HIST['gen'] += 1
            _UD_HIST['busy'] = now
            gen = _UD_HIST['gen']
        saved = _UD_HIST['saved']
    if previous and saved and previous[1] != key[1]:
        # An in-memory receipt can change while PrizePicks is loading. A
        # replacement player must not inherit an old nickname's DLTV entry.
        missing = {dota_history.alias_key(k) for r in records
                   if (dota_history.norm_name(r['player']['name']), r['player'].get('id')) not in previous[1]
                   and (k := dota_history.platform_key(r))}
        if missing:
            saved = {**saved, **dict.fromkeys(missing)}
    if changed and saved:
        # A revoked ID may be the reason the journal changed. Keep the
        # previous snapshot immutable for the worker's comparison, but do
        # not serve unconfirmed aliases during its asynchronous recheck.
        pending = {dota_history.alias_key(k) for k in map(dota_history.platform_key, records) if k}
        pending.intersection_update(saved)
        if pending:
            saved = {**saved, **dict.fromkeys(pending)}
    if start:
        threading.Thread(target=_ud_hist_read, args=(names, key, gen, stamp, changed and bool(saved), due), daemon=True,
                         name='dota-underdog-history').start()
    return saved, busy or start


def _ud_first_history():
    """Give the existing history worker the duration of the first PrizePicks read.

    Use the restored receipt only to queue identities. _ud_part reads current
    prices and checks deadlines, identities and the alias journal again.
    """
    import dota_underdog
    with _UD_LOCK:
        if _UD_HIST['key'] or _UD_HIST['busy'] or _UD_HIST['saved'] or _UD_HIST['failed']:
            return
    now = time.time()
    b = dota_underdog.board(now, refresh=False)
    feed, usable = dota_underdog.feed(b, now)
    if not usable or feed['state'] != 'ok' or feed.get('error') or not b['body']:
        return
    fantasy = card_data_enabled()
    players = [{'player': {'name': r['player'], 'id': 'ud-' + r['player_id']}}
               for r in dota_underdog.parse(b['body'], now)
               if r['stat'] in dota_underdog.HISTORY_STATS or (fantasy and ud_esports.dota_scope(r['stat'], r['period']))]
    if players:
        _ud_saved(players, b['at'], now)


def _ud_link_ids(body, rows):
    """bc-1212: Underdog's link ids (underdog.ids_of's rule) of the board's own Underdog rows, by row id. Kept beside the board,
    never in its rows (the board body, cards and receipts are unchanged)."""
    import underdog
    want = {r['offer']['offer_id'] for r in rows}
    rid = lambda line_id: 'e-' + hashlib.sha256(str(line_id).encode()).hexdigest()[:24]    # = _record's row id of a line id
    try:
        return {rid(k): v for k, v in underdog.ids_of(body).items() if rid(k) in want}
    except Exception:          # noqa: BLE001 - no link is better than a failed board
        return {}


def _ud_price_key(record):
    offer, event, market = record["offer"], record["event"], record["market"]
    return (offer["offer_id"], offer["revision"], offer["line"], event["id"], event["start_utc"],
            record["player"]["id"], market["period"], market["stat"])


def _ud_part(now, *, loading=False):
    """(records, histories, feed) of the Underdog lines. Never raises and never waits on Underdog: the board in memory now."""
    import dota_history
    import dota_underdog
    try:
        b = dota_underdog.board(now, refresh=False) if loading else dota_underdog.board(now)
        feed, usable = dota_underdog.feed(b, now)
        if not usable or not b['body']:
            return [], {}, feed
        parsed = dota_underdog.parse(b['body'], now)
        rows = ud_normalize(parsed, b['seen'])
        if feed['state'] == 'ok' and not feed.get('error'):
            ladders = ud_prices.ladders(b['body'], 'DOTA', (x['line_id'] for x in parsed),
                                        b['seen'], dota_underdog.STALE_MIN * 60)
            _TL.ud_ladders = {_ud_price_key(row): ladders[x['line_id']] for x, row in zip(parsed, rows)
                              if x['line_id'] in ladders}
        _TL.ud_ids = _ud_link_ids(b['body'], rows)
        _ud_graded_by(b['body'], parsed, rows)
        # Kills rows; with SCOUT_DOTA_CARD_DATA on also the fantasy-point rows (owner-confirmed Underdog scoring,
        # dota_history.UD_FANTASY). Off: kills only, exactly as before (fantasy: the line and HISTORY_UNAVAILABLE).
        fantasy = card_data_enabled()
        kills = [r for r in rows if r['market']['stat'] in dota_underdog.HISTORY_STATS or (fantasy and dota_history.is_ud_fantasy(r))]
        saved, reading = _ud_saved(kills, b['at'], now) if kills else ({}, False)
        _SHORT[0] = reading
        histories = {r['offer']['offer_id']: dota_history.attach(r, saved) for r in kills}
        _player_src(rows, saved)
        import workspace_h2h
        if reading and workspace_h2h.board_enabled() and card_data_enabled() and any(not r['player'].get('source_id') for r in kills):
            # Trigger the hub's bounded warmup without marking usable prices stale.
            feed = dict(feed, history_pending=True)
        if feed['state'] != 'ok':
            for r in rows:
                r['stale'] = True
        return rows, histories, feed
    except Exception:
        return [], {}, {'state':'failed','at':None,'error':dota_underdog.FAILED}


def _kills_scope(record):
    market = record["market"]
    book = record["offer"]["platform"]
    for scope, (_, label) in ud_esports.DOTA_SCOPES.items():
        period = label.upper() if book == "prizepicks" else label
        if market.get("stat") == label.upper() + " Kills" and market.get("period") == period:
            return scope
    return None


def _independent_fantasy_ids(rows, estimates, missing):
    """An Underdog fantasy player may have no Underdog kills line. Require
    independent event AND player aliases on both books, plus a native receipt
    for that exact DLTV pair and start. Never use a price or projected total.
    """
    import dota_history

    def ids(r):
        event, player = r["event"], r["player"]
        book = r["offer"]["platform"]
        key = dota_history.platform_key(r)
        prefix = "pp-" if book == "prizepicks" else "ud-"
        eid = event.get("id") or ""
        teams = event.get("teams") or ()
        if (not key or key[0] != book or event.get("id_kind") != book or event.get("status") != "scheduled"
                or not isinstance(teams, (list, tuple)) or len(teams) != 2 or not all(teams) or teams[0] == teams[1]
                or player.get("team") not in teams or player.get("opponent") not in teams
                or player.get("team") == player.get("opponent")
                or not isinstance(eid, str) or not eid.startswith(prefix) or len(eid) <= len(prefix)
                or not player.get("source_id") or not event.get("start_utc")):
            return None
        return book, eid[len(prefix):], key[1]

    candidates = {}
    for r in rows:
        market, offer = r["market"], r["offer"]
        if (r.get("sport") != "dota" or offer.get("platform") != "prizepicks" or r.get("stale")
                or not (scope := _kills_scope(r))
                or market.get("line_type") != "standard" or not (pp := ids(r))):
            continue
        est = estimates.get(("prizepicks", offer["offer_id"])) or {}
        st = est.get("settle") or {}
        pid = str(r["player"]["source_id"])
        start = r["event"]["start_utc"]
        if (est.get("forecast_id") and st.get("stat") == "kills" and st.get("scope") == scope
                and st.get("series_id") and str(st.get("dltv_player_id")) == pid and st.get("start_utc") == start):
            candidates.setdefault((pid, scope, start), set()).add((pp, str(st["series_id"])))

    pairs = {}
    for identity, r in missing.items():
        hits = candidates.get((identity[2], identity[-2], identity[-1]), set())
        if len(hits) == 1 and (ud := ids(r)):
            pp, series = next(iter(hits))
            pairs[identity] = ud, pp, series
    verified = dota_history.verified_fixture_ids({key for ud, pp, _ in pairs.values() for key in (ud, pp)})
    return {identity: {series} for identity, (ud, pp, series) in pairs.items()
            if verified.get(ud) == verified.get(pp) == (series, identity[2])}


def _fantasy_sources(rows, estimates, grading):
    """A verified same-game offer supplies only DLTV IDs, never a fantasy score."""
    import dota_history

    def key(r, scope):
        player, event = r["player"], r["event"]
        if (r.get("sport") != "dota" or r["offer"]["platform"] != "underdog"
                or not scope or r.get("stale")
                or not player.get("source_id") or not player.get("id") or not event.get("id")):
            return None
        return (event["id"], player["id"], str(player["source_id"]), player.get("team"),
                player.get("opponent"), scope, event.get("start_utc"))

    links, listed = {}, set()
    for r in rows:
        if r["offer"]["platform"] == "underdog" and r["market"]["stat"] in ("MAPS 1-2 Kills", "MAPS 1-3 Kills"):
            listed.add((r["event"].get("id"), r["player"].get("id")))
        if not (scope := _kills_scope(r)) or not (identity := key(r, scope)):
            continue
        est = estimates.get(("underdog", r["offer"]["offer_id"])) or {}
        st = est.get("settle") or {}
        if (st.get("stat") == "kills" and st.get("scope") == scope
                and (scope != "maps_1_2_3" or (est.get("forecast_id") and st.get("start_utc") == identity[-1]
                                             and st.get("graded_by") == UD_GRADED_BY))
                and str(st.get("dltv_player_id")) == identity[2] and st.get("series_id")):
            links.setdefault(identity, set()).add(str(st["series_id"]))
    eligible, missing = [], {}
    for r in rows:
        rid = r["offer"]["offer_id"]
        if (not dota_history.is_ud_fantasy(r) or grading.get(rid) != UD_GRADED_BY
                or not (r.get("history") or {}).get("l10")
                or not (identity := key(r, ud_esports.dota_scope(r["market"]["stat"], r["market"]["period"])))):
            continue
        eligible.append((r, rid, identity))
        if identity[:2] not in listed:
            missing[identity] = r
    if missing:
        links.update(_independent_fantasy_ids(rows, estimates, missing))
    out = {}
    for r, rid, identity in eligible:
        series = links.get(identity, set())
        if len(series) == 1:
            ref = ud_esports.source("dota", next(iter(series)), identity[2], identity[-1], scope=identity[-2])
            ref = ud_esports.bind_offer(r, ref)
            if ud_esports.binds(r, ref):
                out["underdog", rid] = ref
    return out


def _build_both():
    """PrizePicks and Underdog side by side, each feed on its own: a PrizePicks failure keeps the Underdog rows and an Underdog
    failure keeps the PrizePicks rows. No board at all only when neither feed has anything to show."""
    global _SNAP
    import dota_underdog
    cold = False
    try:
        import dota_restart
        if dota_restart.enabled():
            cold = dota_underdog.begin_cold()
            _ud_first_history()
    except Exception:
        pass  # Never suppress PrizePicks or its independent history read.
    try:
        _ud_preflight()
    except Exception:
        # The ordinary Underdog pass rechecks on a cold or broken store.
        # Its failure must never disable the other provider.
        pass
    try:
        pp_rows, histories, pp_feed, lanes, now = _pp_part()
    except NoPPBoard as e:
        pp_rows, histories, lanes, now = [], {}, [], time.time()
        pp_feed = e.feed
    except Exception:
        pp_rows, histories, lanes, now = [], {}, [], time.time()
        pp_feed = {'state':'failed','at':None,'error':dota_underdog.FAILED}
    _SHORT[0] = False
    _TL.ud_ids = {}
    _TL.ud_ladders = {}
    ud_rows, ud_hist, ud_feed = _ud_part(time.time(), loading=True) if cold else _ud_part(time.time())
    ud_ids, _TL.ud_ids = _TL.ud_ids, {}
    ud_ladders, _TL.ud_ladders = _TL.ud_ladders, {}
    if ud_rows and ud_ids:
        import pplink
        for row in ud_rows:
            ids = ud_ids.get(row['offer']['offer_id'])
            if ids and pplink.ud_link(*ids):
                row['offer']['has_entry_link'] = True
    import dota_pp_direct
    _SHORT[0] = (_SHORT[0] or ud_feed['state'] == 'loading' or pp_feed['state'] == 'loading'
                 or (dota_pp_direct.enabled() and dota_pp_direct.reading()))
    if pp_feed['state'] in ('failed', 'loading') and ud_feed['state'] in ('failed', 'loading') and not ud_rows:
        raise ValueError('No Dota feed')
    rows = pp_rows + ud_rows
    _SHORT[0] = _apply_estimates(rows) or _SHORT[0]
    feeds = {'prizepicks':pp_feed,'underdog':ud_feed}
    rows, held = _hold_cold(rows, feeds, {**histories, **ud_hist})
    _history_points(pp_rows, feeds, histories)
    _history_points(ud_rows, feeds, ud_hist)
    # Keep the Dota display rollback byte-identical, including its history.
    # The optional board summaries belong to the enabled presentation only.
    import dota_estimates
    if dota_estimates.show_enabled():
        _recent_trends(pp_rows, histories)
        _recent_trends(ud_rows, ud_hist)
    body = json.dumps({'sport':'dota','records':rows,'feeds':feeds,'platforms':PLATFORMS}).encode()
    snap = {'at':now,'body':body,'index':{(r['offer']['platform'],r['offer']['offer_id']):r for r in rows},'feeds':feeds,
            'ud_ids':ud_ids if ud_rows else {},
            'histories':{**histories, **ud_hist},'lane_contexts':lanes,'player_src':dict(_psrc())}
    snap['portrait_sources'] = getattr(_TL, 'portrait_sources', {})
    if held:
        snap['held'] = held
        snap['warming'] = {k: snap['index'].pop(k) for k in held if k in snap['index']}
    if ud_rows and ud_ladders:
        snap['ud_ladders'] = ud_ladders
    if _pest():
        snap['estimates'] = dict(_pest())      # complete before it is published: a card never sees a record without its estimate
        sources = _fantasy_sources(rows, _pest(), _udg())
        if sources:
            snap["fantasy_sources"] = sources
    if getattr(_TL, 'trace_conflicts', None):
        snap['conflicts'] = frozenset(_TL.trace_conflicts)
    import publication_watch
    snap['publication_watch'] = publication_watch.advance(_SNAP, rows, now)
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
        left, right = a["player"].get("source_id"), b["player"].get("source_id")
        if left and right and str(left) != str(right):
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


def _same_dltv_market(a, b, snap):
    """Bridge team tags vs full names only when both receipts prove the same kills market.
    Uses the existing current index. No fresh lookups, forecast changes or name-based fallback.
    """
    import dota_estimates
    try:
        pid = str(a["player"].get("source_id") or "")
        if not pid or str(b["player"].get("source_id")) != pid:
            return False
        if {a["offer"]["platform"], b["offer"]["platform"]} != {"prizepicks", "underdog"}:
            return False
        start = a["event"]["start_utc"]
        if not start or start != b["event"]["start_utc"] or not dota_estimates.show_enabled():
            return False
        scope = _kills_scope(a)
        if not scope or scope != _kills_scope(b):
            return False
        series, checks = set(), []
        for r in (a, b):
            o, m, e = r["offer"], r["market"], r["event"]
            book, rid = key = (o["platform"], o["offer_id"])
            if (r.get("sport") != "dota" or r.get("stale") or e.get("id_kind") != book
                    or e.get("status") != "scheduled" or snap["feeds"][book]["state"] != "ok"
                    or m.get("line_type") != "standard" or key in (snap.get("conflicts") or ())):
                return False
            est = snap["estimates"][key]
            ident, st = est["identity"], est["settle"]
            source = snap.get("player_src", {}).get(key) or {}
            if (not est.get("forecast_id") or est["forecast_id"] != r["scout"].get("read_rev")
                    or (ident["platform"], ident["offer_key"], ident["revision"]) != (book, rid, o["revision"])
                    or str(ident["dltv_player_id"]) != pid or str(st["dltv_player_id"]) != pid
                    or st["start_utc"] != start or st["stat"] != "kills" or st["scope"] != scope
                    or not settleable(r, est) or _alias_bound(r, est, source) is False
                    or _history_conflict(r, est, source)):
                return False
            series.add(str(st["series_id"]))
            checks.append((r, est))
        return len(series) == 1 and all(dota_estimates.bound_current(*check) for check in checks)
    except (KeyError, TypeError, ValueError, AttributeError, OSError):
        return False


def _publish_for_coverage(out):
    """Finish the member view on the existing Dota read, even between visitors.

    The auditor reads the published response and its matching index. Dota
    doesn't participate in league_ready's background pass, so a raw refresh
    alone can otherwise leave the last graded document for another fixture.
    No new source reads. Keep the normal raw response for all existing callers.
    """
    snap = _SNAP
    if (os.getenv("SCOUT_MEMBER_COVERAGE") == "0" or os.getenv("SCOUT_DOTA_MEMBER_WARM") == "0"
            or not snap or out[0] != 200 or snap.get("body") is not out[1]):
        return
    try:
        import grade_every
        import self_audit
        if grade_every.enabled():
            held = self_audit.board_body("dota", out[1], snap)
            if _SNAP is snap:
                grade_every.board_body("dota", held, wait=True)
    except Exception as exc:
        # Keep the valid source document. A mismatched or missing graded
        # generation remains visible to the monitor and retriable by readers.
        import logging
        logging.getLogger(__name__).warning("Dota member refresh failed (%s)", type(exc).__name__)


def _build_shared():
    """_build for srv.shared: the same answer, kept SHORT_KEEP s instead of the 60 s TTL while Underdog is loading or its history
    read is running (so its rows and numbers show soon after a restart). Never shortened on a failure (each build reads the
    database). Also kept SHORT_KEEP s while the grader's own PrizePicks read (dota_pp_direct) is running, so its new
    board shows within seconds instead of after the 60 s cache."""
    _SHORT[0] = False
    out = _build()
    _publish_for_coverage(out)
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
# points over every game in the offered period). PrizePicks fantasy lines keep these words.
HISTORY_UNAVAILABLE = 'History unavailable for this scoring format'


def history_supported(rec):
    """False only for a fantasy-point line without a confirmed scoring table: PrizePicks always; Underdog when
    SCOUT_DOTA_CARD_DATA=0 (exactly the card before this release)."""
    if 'fantasy' not in str(rec['market']['stat']).casefold():
        return True
    return (rec['offer'].get('platform') == 'underdog' and card_data_enabled()
            and ud_esports.dota_scope(rec["market"].get("stat"), rec["market"].get("period")) is not None)


# dota-cards-1203: the card's DLTV player data (dota_history.card) on the member card, SCOUT_DOTA_CARD_DATA (default on; '0' = the
# line doc exactly as before this release: no 'player_data' key, dota_history.card never called). Binding decisions (main session):
#  1 an Underdog fantasy-point line gets its history from the owner-confirmed formula (dota_history.UD_FANTASY: per-game rows
#    with K/D/A, last hits and fantasy points; L5/L10/L20 and averages for the exact period); a PrizePicks fantasy-point line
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
    sc = rec.get('scout') or {}
    return {**rec['offer'],'row_id':rid,'key':rec['key'],'line_type':'standard','scout_side':sc.get('side'),'p_side':sc.get('p_side'),
            'grade':sc.get('grade')}


def companions(snap, book, rec):
    """[(key, row)] of the other app's lines this row's card prints, only when same_prop proves it (never by name alone)."""
    conflicts = snap.get("conflicts") or ()
    return [(k, x) for k, x in snap['index'].items()
            if k[0] != book and k not in conflicts and (same_prop(rec, x) or _same_dltv_market(rec, x, snap))]


def bridged(snap, book, rec):
    """last-1231: the companions only the DLTV receipts prove. That proof can end between two boards (_same_dltv_market reads clocks)."""
    return [k for k, x in companions(snap, book, rec) if not same_prop(rec, x)]


def still_bridged(snap, rec, keys):
    return all(k in snap['index'] and _same_dltv_market(rec, snap['index'][k], snap) for k in keys)


def _estimate(snap, book, rid, rec):
    """(this row's estimate, its history is in dispute, the card may print the estimate now)."""
    import dota_estimates
    est = (snap.get('estimates') or {}).get((book, rid))
    source = snap.get('player_src', {}).get((book, rid)) or {}
    bound = _alias_bound(rec, est or {}, source)
    disputed = (book, rid) in (snap.get("conflicts") or ()) or bound is False or _history_conflict(rec, est, source)
    return est, disputed, not (not est or disputed or rec.get('stale') or (bound and not dota_estimates.bound_current(rec, est)))


def estimate_shown(snap, book, rid, rec):
    """last-1231: line_doc made now would print this row's estimate (an account forecast can be withdrawn between two boards)."""
    import dota_estimates
    return bool(dota_estimates.show_enabled() and (snap.get('estimates') or {}).get((book, rid))
                and _estimate(snap, book, rid, rec)[2])


def line_doc(srv, sport, book, rid, snap=None):
    snap = _SNAP if snap is None else snap
    rec = (snap or {}).get('index', {}).get((book,rid))
    if rec is None:
        rec = (snap or {}).get('warming', {}).get((book,rid))
    if not rec or time.time()-snap['at'] > 120:
        return 404, {'error':'offer_unavailable'}
    games = snap.get('histories',{}).get(rid,[])
    history = {'series':games,'tally':rec['history']['l10'],'avg':rec['history']['avg']}
    if not history_supported(rec):
        history = {'series':[],'tally':None,'avg':None,'unavailable':HISTORY_UNAVAILABLE}
    from dota_projection_public import context
    conflicts = snap.get("conflicts") or ()
    traced = (book, rid) in conflicts
    lane_rows = [] if traced else context(rec)
    for item in (() if traced else snap.get('lane_contexts', [])):
        identity=item.get('identity',{})
        if (identity.get('offer_id')==rid and identity.get('revision')==rec['offer']['revision']
                and identity.get('event_id')==rec['event']['id'] and identity.get('player_id')==rec['player']['id']
                and identity.get('scope')==rec['market']['period'] and identity.get('stat')==rec['market']['stat']):
            lane_rows=item['rows']
            break
    others = [_book_row(x, k[1]) for k, x in companions(snap, book, rec)]
    doc = {'record':rec,'forecast':None}
    if book == 'underdog' and snap.get('ud_ladders') and not rec.get('stale'):
        ladder = ud_prices.fresh(snap['ud_ladders'].get(_ud_price_key(rec)), rec['event'].get('lock_utc'))
        if ladder:
            doc['price_ladder'] = ladder
    meetings = None
    if card_data_enabled():
        try:
            import dota_history
            source = None if traced else snap.get('player_src', {}).get((book, rid))
            if rec['history'].get('h2h') and source:
                import workspace_h2h
                meetings = workspace_h2h.h2h(dota_history.scoped_series(rec, source),
                                              rec['player']['opponent'], rec['offer']['line'])
            doc['player_data'] = card_player_data(rec, dota_history.card(rec, source))
        except Exception:
            doc['player_data'] = None
    doc.update({'history':history,
                'context':{'rows':[{'label':'Source','value':SOURCE.get(book, book),'group':'Line'},
                                   {'label':'Period','value':rec['market']['period_label'],'group':'Line'}] + lane_rows},
                'books':[_book_row(rec, rid)] + others,
                'market_books':{'same':[],'other':[]}, 'h2h':meetings,
                'market':{'available':False,'reason':'No matched sportsbook price.'}})
    import dota_estimates
    if not dota_estimates.show_enabled():
        return 200, doc                 # SCOUT_DOTA_FORECAST_SHOW off: main's card, byte for byte (no estimate block)
    est = (snap.get('estimates') or {}).get((book, rid))
    if est is None and not rec.get('dota_estimate') and not traced:
        return 200, doc
    est, disputed, shown = _estimate(snap, book, rid, rec)
    if not shown:
        if not traced:  # already counted on the board
            dota_estimates.count_conflict()
        if 'player_data' in doc:
            doc['player_data'] = None
        # Both the record and its book summary can also carry the retired forecast.
        scout = dict.fromkeys(('side','p_side','p_over','p_under','p_push','projection','range80','grade',
                               'units','stake_reason','model_version','forecast_at'))
        scout.update(read_rev='history-only', validation={'kind':'history'})
        clean = dict(rec, scout=scout, research_only=True, slip_ok=False)
        for field in ('dota_estimate','parity','point_estimate'):
            clean.pop(field, None)
        if disputed:
            _clear_player_history(clean)
            doc.update(history={"series": [], "tally": None, "avg": None}, h2h=None)
            doc["context"]["rows"] = doc["context"]["rows"][:2]  # source and period only
            doc["books"] = doc["books"][:1]
        no_grade(clean)
        doc['record'] = clean
        doc['books'][0] = _book_row(clean, rid)
        return 200, doc
    doc['dota'] = {'estimate': {k: v for k, v in est.items() if k not in ('identity', 'model_version', 'policy') + dota_estimates._LETTER_KEYS}}
    if dota_funding.missing(rec):
        doc['record'] = dota_funding.held(rec)
        doc['dota']['estimate'].update(stake_units=0., slip_ok=False)
    return 200, doc


# ------------------------------------------------------------------------------- slips (dota-grades-on-1211, owner "Wire into it")
# A lettered / Lean Dota row with slip_ok (settleable, Grader's side offered) is a slip leg like a CS2 / LoL row: recheck, track and
# settle below. Ungraded, fantasy and withheld rows are never legs (slip_ok False).
SNAP_MAX_AGE_S = 120            # line_doc's own rule: an older snapshot is not a current board


def check_leg(srv, leg, sport, now):
    """One Dota leg against the current snapshot. -> {ok, problems, current} plus what the entry needs (workspace_api.run_check)."""
    from workspace_api import DISPLAY_MAX_GAP, SIDE_WORD, _n, _pr
    snap = snapshot(srv, 'dota')
    book, side = leg['book'], leg['side']
    if snap is None:
        return {'ok': False, 'problems': [_pr(1, 'retry', 'Grader could not check this line just now.', retry=True)], 'current': None}
    r = (snap.get('index') or {}).get((book, leg['row_id']))
    if r is None and (book, leg['row_id']) in snap.get('held', ()):     # dota-coldstart-1211: held until the first forecast load
        return {'ok': False, 'problems': [_pr(1, 'retry', 'Grader could not check this line just now.', retry=True)], 'current': None}
    if r is None:
        return {'ok': False, 'problems': [_pr(1, 'gone', 'This line is no longer on the board.')], 'current': None}
    if book not in ('prizepicks', 'underdog'):
        return {'ok': False, 'problems': [_pr(1, 'gone', 'Slips cover PrizePicks and Underdog.')], 'current': None}
    est = (snap.get('estimates') or {}).get((book, leg['row_id'])) or {}
    o, sc, label = r['offer'], r['scout'], SOURCE.get(book, book)
    problems = []
    if (snap['feeds'].get(book) or {}).get('state') != 'ok' or r.get('stale') or now.timestamp() - snap['at'] > SNAP_MAX_AGE_S:
        problems.append(_pr(1, 'board_failed', 'Grader could not read the Dota board just now.', retry=True))
    import dota_estimates
    import esports_stale
    if est.get('letter'):
        # Either clock can expire after the snapshot. A new pass may have seen only the other platform.
        checked_at = esports_stale.clock()
        source = snap.get('player_src', {}).get((book, leg['row_id'])) or {}
        bound = _alias_bound(r, est, source)
        if (book, leg['row_id']) in (snap.get("conflicts") or ()) or _history_conflict(r, est, source):
            return {"ok": False, "problems": [_pr(1, "retry", "Player identity could not be verified.", retry=True)],
                    "current": None}
        if (bound is False or (bound and not dota_estimates.bound_current(r, est))
                or not dota_estimates.forecasts_fresh(checked_at) or not dota_estimates.platform_fresh(book, checked_at)):
            problems.append(_pr(1, 'forecast_old', "Grader's forecast for this line has not been re-checked recently.", retry=True))
    try:
        lock = datetime.fromisoformat(str(r['event'].get('lock_utc') or r['event'].get('start_utc')).replace('Z', '+00:00'))
    except ValueError:
        lock = None
    if lock is None:
        problems.append(_pr(0, 'start_unknown', 'No start time on the feed for this line.'))
    elif lock <= now:
        problems.append(_pr(0, 'locked', 'Match started.'))
    if o['revision'] != leg.get('rev') or float(leg['line']) != float(o['line']):
        moved = float(leg['line']) != float(o['line'])
        problems.append(_pr(1, 'moved', f"Line moved from {_n(leg['line'])} to {_n(o['line'])}." if moved else f'This offer changed on {label}.', swap=True))
    if not (o.get(side) or {}).get('offered'):
        problems.append(_pr(1, 'side', f'{SIDE_WORD[side]} is not offered on {label}.'))
    now_p = sc.get('p_over') if side == 'over' else sc.get('p_under')
    if not est.get('letter') or sc.get('read_rev') in (None, 'history-only') or now_p is None:
        problems.append(_pr(2, 'no_forecast', 'No graded forecast for this line, so it cannot be tracked.'))
    elif not r.get('slip_ok') or dota_funding.missing(r):
        problems.append(_pr(1, 'not_gradable', 'Grader cannot settle this line on slips.'))
    elif side != sc.get('side'):            # a Dota leg is Grader's side only: the other side is under 50% by the model
        problems.append(_pr(1, 'side', f"Grader's side on this line is {SIDE_WORD.get(sc.get('side'), sc.get('side'))}."))
    else:
        shown_p = leg.get('shown_p')
        if leg.get('read_rev') != sc['read_rev'] or shown_p is None or abs(shown_p - now_p) > DISPLAY_MAX_GAP:
            problems.append(_pr(2, 'display_mismatch', f"Grader's read changed: now {SIDE_WORD[side]} {now_p * 100:.1f}%.", swap=True))
    team = r['player'].get('team') or ''
    return {'ok': not problems, 'problems': problems,
            'current': {'row_id': o['offer_id'], 'line': o['line'], 'rev': o['revision'], 'read_rev': sc.get('read_rev'), 'scout_side': sc.get('side'),
                        'p_side': now_p, 'forecast_id': est.get('forecast_id'), 'forecast_at': sc.get('forecast_at'),
                        'model_version': sc.get('model_version'), 'start_utc': r['event'].get('start_utc'), 'lock_utc': r['event'].get('lock_utc')},
            '_x': {'rec': r, 'est': est, 'fantasy_result': (snap.get("fantasy_sources") or {}).get((book, leg["row_id"]))},
            '_ident': {'nick': r['player']['key'], 'prop': r['market']['stat'], 'scope': r['market']['period'], 'match_slug': r['event']['id'],
                       'match_key': r['event']['id'], 'platform': book, 'line': o['line'], 'side': side},
            '_rule': {'sport': 'dota', 'book': book, 'team': f'dota:{team}' if team else '', 'nick': r['player']['name'], 'side': side,
                      'event': f"dota|{r['event']['id']}"},
            '_ev': {'name': r['player']['name'], 'sport': 'dota', 'match': r['event']['id'], 'line': o['line'],
                    'multiplier': (o.get(side) or {}).get('payout'), 'on_side': side == sc.get('side'), 'p': now_p,
                    'tag': sc.get('model_version'), 'prop': r['market']['stat'], 'scope': r['market']['period'],
                    'line_type': r['market'].get('line_type') or 'standard'}}


def payload(x, leg, e):
    """What the member saw, frozen: the letter and stake on Grader's side only."""
    r = x['rec']
    sc, side = r['scout'], leg['side']
    on = side == sc.get('side')
    grade = sc.get('grade') if on else None
    p = sc.get('p_over') if side == 'over' else sc.get('p_under')
    return {'player': r['player']['name'], 'team': r['player']['team'], 'opponent': r['player']['opponent'], 'matchup': r['event']['label'],
            'competition': r['event'].get('competition_label') or r['event']['competition'], 'stat_label': r['market']['stat_label'],
            'period_label': r['market']['period_label'], 'platform_label': r['offer']['platform_label'], 'scout_side': sc.get('side'), 'on_side': on,
            'displayed_p': p, 'grade': grade, 'units': sc.get('units') if on else None, 'stake_reason': None,
            **({'units_model': sc['units_model']} if on and 'units_model' in sc else {}),
            'projection': sc.get('projection'), 'forecast_p': p, 'forecast_at': sc.get('forecast_at'), 'forecast_grade': grade,
            'forecast_units': (sc.get('units_model', sc.get('units')) if on else None), 'l10': (r.get('history') or {}).get('l10'),
            'feed_at': r['offer']['seen_at'], 'rules_version': e.get('rules_version'), 'entry_type': e.get('entry_type')}


def receipt_fields(x, leg, sport, res, e):
    r, est = x['rec'], x['est']
    o, side, st = r['offer'], leg['side'], est.get('settle') or {}
    fid = est['forecast_id']
    return {'sport': 'dota', 'row_id': o['offer_id'], 'offer_rev': o['revision'], 'side': side, 'line': o['line'],
            'line_type': r['market'].get('line_type') or 'standard', 'pick_id': None, 'forecast_id': fid, 'match_slug': r['event']['id'],
            'match_id': r['event']['id'], 'match_key': r['event']['id'], 'nick': r['player']['key'], 'prop': r['market']['stat'],
            'scope': r['market']['period'], 'start_utc': r['event'].get('lock_utc') or r['event'].get('start_utc'),
            'model_version': r['scout'].get('model_version'), 'payload': payload(x, leg, e),
            'settle_key': f"dota|{fid}|{o['platform']}|{side}|{o['line']}",
            'settle_ref': settle_ref(r, est, side)}


def settle_ref(r, est, side):
    """What settlement reads for one leg: the forecast's DLTV series and player, stat / scope keys, the line, the side, the
    platform, Underdog's captured graded_by and the listed start (the reschedule rules)."""
    st = est.get('settle') or {}
    return {'sport': 'dota', 'forecast_id': est.get('forecast_id'), 'platform': r['offer']['platform'], 'side': side,
            'line': r['offer']['line'], 'series_id': st.get('series_id'), 'dltv_player_id': st.get('dltv_player_id'),
            'stat': st.get('stat'), 'scope': st.get('scope'), 'scoped_maps': st.get('scoped_maps'), 'graded_by': st.get('graded_by'),
            'start_utc': r['event'].get('start_utc') or st.get('start_utc')}


def entry_link(x, side):
    """bc-1212: Underdog's link to this Dota line's market screen (pplink.ud_link) from the ids read with the snapshot that
    checked it. Before, always None, so every Dota "Open in Underdog" answered 409. None when the ids are missing (never invented)."""
    r = (x or {}).get('rec') or {}
    o = r.get('offer') or {}
    if o.get('platform') != 'underdog':
        return None
    t = ((_SNAP or {}).get('ud_ids') or {}).get(str(o.get('offer_id')))
    if not t:
        return None
    import pplink
    return pplink.ud_link(*t)


def entry_projection(x, side):
    return None                     # the PrizePicks projection id is not kept on a Dota row: no pre-filled link


RESULT = {'win': 'hit', 'loss': 'miss', 'void': 'void'}


def leg_result(platform, row, ref, series_start=None):
    """(result or None, actual) of one leg from one result_rows row, by gradecore.dota_settlement (the release check's rules),
    reached through dota_estimates.settlement_status (workspace_dota never imports gradecore).
    A scoped map never played voids the leg on both apps (owner order 2026-12-11; Underdog's own rule, PrizePicks unpublished).
    Every other unknown_rule / unknown / pending answer settles nothing: the leg stays pending."""
    import dota_estimates                 # the Dota member boundary to gradecore (dota_policy -> dota_settlement)

    def ts(v):
        try:
            return datetime.fromisoformat(str(v).replace('Z', '+00:00')) if v else None
        except ValueError:
            return None
    status, event, _ = dota_estimates.settlement_status(platform, state=row.get('state'), actual=row.get('actual'), line=ref.get('line'), side=ref.get('side'),
                                 scheduled_start=ts(ref.get('start_utc')), actual_start=ts(series_start),
                                 absent_maps=row.get('absent_maps'), scoped_maps=row.get('scoped_maps'), graded_by=ref.get('graded_by'))
    if status == 'unknown_rule' and event == 'scoped_map_not_played':
        return 'void', None
    res = RESULT.get(status)
    return res, (row.get('actual') if res in ('hit', 'miss') else None)


def _source():
    import dota_release_export
    return dota_release_export.DbSource()


def settle(rows, now=None, source=None):
    """Each due leg's result from stored DLTV results (dota_release_export.result_rows, read-only Postgres), by the release check's
    settlement rules (leg_result). Runs on the settler thread only (the engine module it imports never loads on a member request).
    A read failure raises: every result stays as it was."""
    now = now or datetime.now(timezone.utc)
    due = []
    for w in rows:
        ref = w.get('ref') or {}
        if ref.get("kind") == "box":
            import every_track
            if (not ud_esports.valid(ref, "dota") or ref.get("side") not in ("over", "under")
                    or w.get("settle_key") != every_track.box_key(ref)):
                continue
            sid, pid = ud_esports.ids(ref)
            ref = dict(ref, series_id=sid, dltv_player_id=pid)
            w = dict(w, ref=ref)
        elif ref.get("stat") in (ud_esports.DOTA, ud_esports.DOTA3):
            continue
        try:
            t = datetime.fromisoformat(str(w.get('start_utc')).replace('Z', '+00:00'))
        except ValueError:
            continue
        if t <= now and ref.get('series_id') and ref.get('dltv_player_id') and ref.get('stat') and ref.get('scope') \
                and ref.get('side') in ('over', 'under'):
            due.append(w)
    if not due:
        return {}
    import dota_release_export
    legs = [{'series_id': str(w['ref']['series_id']), 'dltv_player_id': str(w['ref']['dltv_player_id']), 'stat': w['ref']['stat'],
             'scope': w['ref']['scope']} for w in due]
    own = source is None
    src = _source() if own else source
    try:
        results, starts = dota_release_export.result_rows(src, legs)
    finally:
        if own:
            src.close()
    by = {(r['series_id'], r['dltv_player_id'], r['stat'], r['scope']): r for r in results}
    out = {}
    for w in due:
        ref = w['ref']
        row = by.get((str(ref['series_id']), str(ref['dltv_player_id']), ref['stat'], ref['scope']))
        if row is None:
            continue
        res, actual = leg_result(ref.get('platform'), row, ref, starts.get(str(ref['series_id'])))
        if res is None:
            continue
        mark = hashlib.sha256(json.dumps([res, actual, row.get('state')], default=str).encode()).hexdigest()[:16]
        out[w['settle_key']] = {'result': res, 'actual': actual, 'source': 'dota-dltv', 'settled_at': now.isoformat(timespec='seconds'),
                                'final': True, 'mark': mark}
    return out
