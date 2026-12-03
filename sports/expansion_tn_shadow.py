"""tn-shadow-1: pregame input capture for the tennis model track (tn-1 candidate, F1 store-choice test). SHADOW ONLY.

Off by default. TENNIS_TN_SHADOW=1 turns it on. Tennis only; called from expansion_learning.cycle after every grade,
settle and learning step, with its own small time budget.

Why: the admin export of published forecasts carries no price, no opponent and no inputs, and production saves neither
the Underdog multipliers nor any opponent information per forecast (INVENTORY.md, model_1203/tennis). A holdout scored
later can only use inputs that were written down before the match, with the time they were known.

What it writes (append-only JSON lines in <expansion>/tennis/tn-shadow/inputs-YYYYMMDD.jsonl, finished days gzipped):
  kind 'f' - once per NEW published forecast id on a match that has not started, whose offer revision is on the board
      now (a carried publication without its offer is retried every run until the start, never logged without a price):
      the forecast id / offer key / offer id + revision, platform, stat, scope, line, side, chances, projection,
      range80, sample, letter, model version, context_used / format_rule / thin tier, identity; the offer as graded
      (variant, sides offered, BOTH Underdog multipliers, book player / opponent labels, observed_at); and the exact
      history values the live model fitted on (forecasts.db payload.inputs, each game with its known_at).
  kind 'm' - per offered match, when its content changes (at most every 30 min): both participants (ids + names),
      match context (surface, best-of, with their known_at), the theScore pre-match row (rank / points / seed /
      h2h / last-10, ATP / WTA only, with known_at), and for BOTH players their last <= 20 matches in the same store
      for sets_won / games_won / games_played (full match) with each game's known_at (opponent strength input).
      When the same match is also listed by the other store (365Scores Challenger / WTA 125 vs the ESPN tour store,
      exact player pair, starts <= 30 min apart) the 'twin' block adds the other store's event and, for each player,
      the same three histories plus every offered (stat, scope) history there (F1 store-choice test).
  kind 'x' - an exchange match-win price (Kalshi / Polymarket midpoints from market-prices.json, with checked_at)
      for an offered match whose price changed (at most every 15 min per match and venue).
  All history reads use the store's own guard: rows known before min(now, start).

What it never does: writes no forecast, grade, chance, stake, slip, board, research, quote or history row; changes
no file outside tn-shadow/; opens forecasts.db read-only; is not read by any member surface; catches every error.

Storage (measured in sports/tests/test_expansion_tn_shadow.py on full-size records with real-length store ids: 20-game
inputs, 2 players x 3 stats x 20-game strength histories): 'f' ~3.5 KB, 'm' ~11.6 KB (~29.5 KB with a twin block),
'x' ~0.4 KB. Nov 17-28 averaged ~1,280 new tennis forecast ids a day (peak ~3,200) and ~60 offered matches: ~4.5 MB
'f' + ~1.5-2 MB 'm' + <=1 MB 'x' = ~6-7 MB a day plain (peak ~14 MB), ~1-1.5 MB gzipped. Caps: 24 MB a day (the rest
of that day is counted as dropped_day_cap, never written), 300 MB in total (oldest files removed first), 75 days
retention (the December off-season stretches the holdout). state.json is pruned to matches that started less than 2
days ago. Rollback: unset the flag. The folder can be deleted any time; only the offline scorer
(cs2_scout_ops/logs/model_1203/tennis/score_holdout.py) reads it. Reading it offline needs a copy of the folder (Render
shell) or a paged admin read route - neither exists yet."""
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import time
from datetime import datetime, timedelta, timezone

from . import expansion_board as boards
from .contracts import parse_utc

VERSION = 'tn-shadow-1'
FLAG = 'TENNIS_TN_SHADOW'
DIR_NAME = 'tn-shadow'
DAY_CAP_BYTES = 24_000_000
TOTAL_CAP_BYTES = 300_000_000
RETENTION_DAYS = 75
STATE_KEEP_S = 2 * 86400
MATCH_EVERY_S = 30 * 60
PRICE_EVERY_S = 15 * 60
TWIN_MAX_APART_S = 30 * 60
STRENGTH = (('sets_won', 'full_game'), ('games_won', 'full_game'), ('games_played', 'full_game'))
TWINS = {'atp': 'atp_challenger', 'atp_challenger': 'atp', 'wta': 'wta125', 'wta125': 'wta'}
READ_LIMITS = {'forecasts.json': 4_000_000, 'board.json': 3_000_000, 'current-matches.json': 3_000_000,
               'market-prices.json': 600_000, 'match-context.json': 2_000_000}


def on():
    return os.environ.get(FLAG) == '1'


def _iso(dt):
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def run(sport, now=None, budget_s=4.0, read_history=None):
    """None when off or not tennis (the caller then adds nothing anywhere). Else a small count dict, or {'error': ...}."""
    if sport != 'tennis' or not on():
        return None
    try:
        return _run(parse_utc(now) if now else datetime.now(timezone.utc), budget_s, read_history)
    except Exception as e:                       # shadow only: never raise into the learning cycle
        return {'version': VERSION, 'error': f'{type(e).__name__}: {str(e)[:160]}'}


def _load(root, name, default):
    path = root / name
    try:
        if path.stat().st_size > READ_LIMITS.get(name, 2_000_000):
            return default
        doc = json.loads(path.read_text(encoding='utf-8'))
        return doc if isinstance(doc, type(default)) else default
    except (OSError, ValueError):
        return default


def _atomic(path, doc):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(doc, separators=(',', ':')), encoding='utf-8')
    os.replace(tmp, path)


def _after(ts, cut):
    try:
        return parse_utc(ts) >= cut
    except (TypeError, ValueError, AttributeError):
        return False


def eligible(f, now):
    """A published singles tennis forecast on a match that has not started, with a player identity."""
    try:
        ident = f.get('identity') or {}
        return (parse_utc(f['start']) > now and bool(ident.get('player_id')) and bool(ident.get('event_id'))
                and not f.get('doubles_model'))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def _offer_key(o):
    from .expansion_forecasts import offer_key
    try:
        return offer_key(o)
    except (KeyError, TypeError, ValueError):
        return None


def _inputs(root, forecast_id):
    """payload.inputs of one forecast (read-only; never creates or migrates the store) -> list or None."""
    path = root / 'forecasts.db'
    if not forecast_id or not path.exists():
        return None
    con = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)
    try:
        got = con.execute('SELECT payload FROM forecasts WHERE id=?', (forecast_id,)).fetchone()
    finally:
        con.close()
    if not got:
        return None
    games = json.loads(got[0]).get('inputs')
    if not isinstance(games, list):
        return None
    keep = ('event_id', 'date', 'value', 'known_at', 'best_of', 'surface', 'opponent', 'source')
    return [[g.get(k) for k in keep] for g in games if isinstance(g, dict)]


def _make_reader():
    """The live store's own history reader (same guard: rows known before `before`) -> [[event_id, date, value, known_at]].
    Each competition's store path is resolved (and guard-checked) once per run. The UNCACHED _history is used so these
    reads never evict the research job's lru_cache entries."""
    from . import expansion_history as history
    from .expansion import isolated_database
    paths = {}

    def read(competition, player_id, stat, scope, before):
        if competition not in paths:
            path = isolated_database(boards.root('tennis').parent, competition)
            paths[competition] = (path, history._file_signature(path)) if path.exists() else None
        if paths[competition] is None:
            return []
        path, sig = paths[competition]
        games = history._history.__wrapped__(str(path), sig, player_id, stat, scope, before)
        return [[g.get('event_id'), g.get('date'), g.get('value'), g.get('known_at')] for g in games]
    return read


def _read_history(competition, player_id, stat, scope, before):
    return _make_reader()(competition, player_id, stat, scope, before)


def _twin(match, by_comp):
    """The same match in the other store: exact normalised pair, starts <= 30 min apart, unique. -> (match, {pid: twin_pid})."""
    from .expansion_history import normalized
    other = TWINS.get(match.get('competition'))
    names = {normalized(p.get('name')): p.get('id') for p in match.get('participants') or []}
    if not other or len(names) != 2:
        return None
    found = []
    for m in by_comp.get(other, ()):
        ids = {normalized(p.get('name')): p.get('id') for p in m.get('participants') or []}
        try:
            apart = abs((parse_utc(m['start']) - parse_utc(match['start'])).total_seconds())
        except (KeyError, TypeError, ValueError):
            continue
        if set(ids) == set(names) and apart <= TWIN_MAX_APART_S:
            found.append((m, {names[n]: ids[n] for n in names}))
    return found[0] if len(found) == 1 else None


def _hash(doc):
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()[:24]


def _run(now, budget_s, read_history):
    deadline = time.monotonic() + budget_s
    root = boards.root('tennis')
    d = root / DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    counts = {'version': VERSION, 'f': 0, 'm': 0, 'x': 0, 'unchanged': 0, 'dropped_day_cap': 0, 'history_errors': 0,
              'input_errors': 0, 'offer_missing': 0, 'budget_left': 0}
    published = _load(root, 'forecasts.json', {}).get('forecasts') or {}
    offers = {}
    board = _load(root, 'board.json', {})
    for o in board.get('offers') or []:
        k = _offer_key(o) if isinstance(o, dict) else None
        if k:
            offers[k] = o
    matches = _load(root, 'current-matches.json', [])
    by_id, by_comp = {}, {}
    for m in matches if isinstance(matches, list) else []:
        if isinstance(m, dict) and m.get('event_id'):
            by_id[m['event_id']] = m
            by_comp.setdefault(m.get('competition'), []).append(m)
    prices = _load(root, 'market-prices.json', {})
    contexts = _load(root, 'match-context.json', {})
    state = _load(d, 'state.json', {})
    keep_after = now - timedelta(seconds=STATE_KEEP_S)
    logged = {k: v for k, v in (state.get('logged') or {}).items() if isinstance(v, dict) and _after(v.get('start'), keep_after)}
    mstate = {k: v for k, v in (state.get('matches') or {}).items() if isinstance(v, dict) and _after(v.get('start'), keep_after)}
    todo = sorted(((k, f) for k, f in published.items() if isinstance(f, dict) and eligible(f, now)),
                  key=lambda kf: (kf[1]['start'], kf[1].get('id') or ''))
    reader = read_history or _make_reader()
    events = {}
    for key, f in todo:
        events.setdefault(f['identity']['event_id'], {'start': f['start'], 'competition': f['identity'].get('competition'),
                                                     'props': set()})['props'].add((f.get('stat'), f.get('scope')))
        fid = f.get('id') or ''
        if fid in logged:
            counts['unchanged'] += 1
            continue
        if time.monotonic() >= deadline:
            counts['budget_left'] += 1
            continue
        o = offers.get(key) or {}
        if not o:
            counts['offer_missing'] += 1        # not on the board now (carried publication): retried until the start
            continue
        try:
            inputs = _inputs(root, fid)
        except (sqlite3.Error, OSError, ValueError):
            inputs, counts['input_errors'] = None, counts['input_errors'] + 1
        sides = o.get('sides') if isinstance(o.get('sides'), dict) else {}
        rec = {'v': VERSION, 'kind': 'f', 'logged_at': _iso(now), 'forecast_id': fid, 'offer_key': key,
               'made_at': f.get('made_at'), 'start': f.get('start'), 'platform': f.get('platform'),
               'offer_id': f.get('offer_id'), 'offer_revision': f.get('offer_revision'), 'stat': f.get('stat'),
               'scope': f.get('scope'), 'line': f.get('line'), 'side': f.get('side'), 'p_side': f.get('p_side'),
               'p_over': f.get('p_over'), 'p_under': f.get('p_under'), 'p_push': f.get('p_push'),
               'projection': f.get('projection'), 'range80': f.get('range80'), 'sample': f.get('sample'),
               'grade': f.get('grade'), 'letter_basis': f.get('letter_basis'), 'model_version': f.get('model_version'),
               'distribution': f.get('distribution'), 'context_used': f.get('context_used'),
               'format_rule': f.get('format_rule'), 'thin_tier': (f.get('thin_model') or {}).get('tier'),
               'lean_cap': bool(f.get('lean_cap')),
               'identity': {k: f['identity'].get(k) for k in ('competition', 'event_id', 'player_id')},
               'offer': {'found': True, 'variant': o.get('variant'), 'sides': sorted(sides),
                         'mult_over': (sides.get('over') or {}).get('multiplier'),
                         'mult_under': (sides.get('under') or {}).get('multiplier'),
                         'player': o.get('player'), 'opponent': o.get('opponent'), 'tour': o.get('tour'),
                         'observed_at': o.get('observed_at'), 'board_built_at': board.get('built_at')},
               'inputs_cols': ['event_id', 'date', 'value', 'known_at', 'best_of', 'surface', 'opponent', 'source'],
               'inputs': inputs}
        if _append(d, now, rec, counts):
            logged[fid] = {'start': f.get('start')}
            counts['f'] += 1
    for eid, ev in sorted(events.items(), key=lambda kv: (kv[1]['start'], kv[0])):
        if time.monotonic() >= deadline:
            counts['budget_left'] += 1
            continue
        st = mstate.setdefault(eid, {'start': ev['start']})
        _price(d, now, eid, ev, prices.get(eid) if isinstance(prices, dict) else None, st, counts)
        last = st.get('m_at')
        if last and (now - parse_utc(last)).total_seconds() < MATCH_EVERY_S:
            continue
        block = _match_block(eid, ev, by_id, by_comp, contexts, reader, now, counts, deadline)
        if block is None:                       # the time budget ran out mid-match: nothing partial is written
            counts['budget_left'] += 1
            continue
        h = _hash({k: v for k, v in block.items() if k != 'as_of'})    # same content read later is not new
        if h == st.get('m_hash'):
            st['m_at'] = _iso(now)
            counts['unchanged'] += 1
            continue
        rec = {'v': VERSION, 'kind': 'm', 'logged_at': _iso(now), **block}
        if _append(d, now, rec, counts):
            st.update(m_hash=h, m_at=_iso(now))
            counts['m'] += 1
    _atomic(d / 'state.json', {'v': VERSION, 'at': _iso(now), 'logged': logged, 'matches': mstate})
    _housekeep(d, now)
    return counts


class _OutOfTime(Exception):
    pass


def _histories(reader, comp, pid, wants, before, counts, deadline):
    out = {}
    for stat, scope in wants:
        if time.monotonic() >= deadline:
            raise _OutOfTime
        try:
            out[f'{stat}|{scope}'] = reader(comp, pid, stat, scope, before)
        except Exception:
            counts['history_errors'] += 1
            out[f'{stat}|{scope}'] = None
    return out


def _match_block(eid, ev, by_id, by_comp, contexts, reader, now, counts, deadline):
    try:
        return _match_block_inner(eid, ev, by_id, by_comp, contexts, reader, now, counts, deadline)
    except _OutOfTime:
        return None


def _match_block_inner(eid, ev, by_id, by_comp, contexts, reader, now, counts, deadline):
    match = by_id.get(eid) or {}
    comp = match.get('competition') or ev['competition']
    before = _iso(min(now, parse_utc(ev['start'])).replace(second=0))
    people = [{'id': p.get('id'), 'name': p.get('name')} for p in match.get('participants') or []]
    ctx = {k: match.get(k) for k in ('surface', 'surface_source', 'surface_known_at', 'best_of', 'major', 'status')
           if match.get(k) is not None}
    block = {'event_id': eid, 'competition': comp, 'start': ev['start'], 'catalog_start': match.get('start'),
             'participants': people, 'context': ctx, 'as_of': before,
             'strength_cols': ['event_id', 'date', 'value', 'known_at'],
             'strength': {p['id']: _histories(reader, comp, p['id'], STRENGTH, before, counts, deadline) for p in people if p['id']}}
    tc = contexts.get(eid) if isinstance(contexts, dict) else None
    if isinstance(tc, dict):
        block['thescore'] = {k: tc.get(k) for k in ('known_at', 'round', 'source_match_id', 'players')}
    twin = _twin(match, by_comp) if match else None
    if twin:
        tm, ids = twin
        wants = tuple(dict.fromkeys(STRENGTH + tuple(sorted(ev['props']))))
        block['twin'] = {'event_id': tm.get('event_id'), 'competition': tm.get('competition'), 'start': tm.get('start'),
                         'player_ids': ids,
                         'history': {ids[p]: _histories(reader, tm.get('competition'), ids[p], wants, before, counts, deadline)
                                     for p in ids if ids[p]}}
        # the own store's history at every offered stat / scope too (an Underdog-graded prop's inputs are in its 'f'
        # record; this keeps both stores side by side for the same as-of time)
        block['own_offered'] = {p['id']: _histories(reader, comp, p['id'], tuple(sorted(ev['props'])), before, counts, deadline)
                                for p in people if p['id']}
    return block


def _price(d, now, eid, ev, entry, st, counts):
    if not isinstance(entry, dict):
        return
    for venue, q in sorted(entry.items()):
        if not isinstance(q, dict):
            continue
        outs = [{k: o.get(k) for k in ('participant_id', 'label', 'bid', 'ask', 'mid')} for o in q.get('outcomes') or []
                if isinstance(o, dict)]
        mids = [[o.get('participant_id'), o.get('mid')] for o in outs]
        sk = f'x_{venue}'
        prev = st.get(sk) or {}
        if prev.get('mids') == mids:
            continue                                # same prices: nothing new
        if prev.get('at') and (now - parse_utc(prev['at'])).total_seconds() < PRICE_EVERY_S:
            continue
        rec = {'v': VERSION, 'kind': 'x', 'logged_at': _iso(now), 'event_id': eid, 'start': ev['start'], 'venue': venue,
               'checked_at': q.get('checked_at'), 'outcomes': outs}
        if _append(d, now, rec, counts):
            st[sk] = {'mids': mids, 'at': _iso(now)}
            counts['x'] += 1


def _append(d, now, rec, counts):
    path = d / f"inputs-{now.strftime('%Y%m%d')}.jsonl"
    line = (json.dumps(rec, separators=(',', ':'), default=str) + '\n').encode('utf-8')
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    if size + len(line) > DAY_CAP_BYTES:
        counts['dropped_day_cap'] += 1
        return False
    with open(path, 'ab') as fh:
        fh.write(line)
    return True


def _housekeep(d, now):
    """gzip at most one finished day a run; drop files past retention; keep the folder under TOTAL_CAP_BYTES."""
    today = f"inputs-{now.strftime('%Y%m%d')}.jsonl"
    plain = sorted(p for p in d.glob('inputs-*.jsonl') if p.name != today)
    if plain:
        src = plain[0]
        with open(src, 'rb') as a, gzip.open(str(src) + '.gz', 'wb') as b:
            shutil.copyfileobj(a, b)
        src.unlink()
    cut = (now - timedelta(days=RETENTION_DAYS)).strftime('%Y%m%d')
    for p in sorted(d.glob('inputs-*.jsonl*')):
        if p.name[7:15] < cut:
            p.unlink()
    files = sorted(d.glob('inputs-*.jsonl*'))
    total = sum(p.stat().st_size for p in files)
    for p in files:
        if total <= TOTAL_CAP_BYTES or p.name == today:
            break
        total -= p.stat().st_size
        p.unlink()
