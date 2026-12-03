"""tn-shadow-1: pregame input capture for the tennis model track (tn-1 candidate, F1 store-choice test). SHADOW ONLY.

Off by default. TENNIS_TN_SHADOW=1 turns it on. Tennis only; called from expansion_learning.cycle AFTER the cycle's
learning-status.json is written (grades, settle and learning steps all done first), with its own small time budget.
It runs only inside the background tennis-learning job (sports/scheduler.py), never on a member request.

Why: the admin export of published forecasts carries no price, no opponent and no inputs, and production saves neither
the Underdog multipliers nor any opponent information per forecast (INVENTORY.md, model_1203/tennis). A holdout scored
later can only use inputs that were written down before the match, with the time they were known.

What it writes (append-only JSON lines in <expansion>/tennis/tn-shadow/inputs-YYYYMMDD.jsonl, finished days gzipped):
  kind 'f' - once per NEW published forecast id on a match that has not started, whose offer revision is on the board
      now (a carried publication without its offer is retried every run until the start, never logged without a price):
      the forecast id / offer key / offer id + revision, platform, stat, scope, line, side, chances, projection,
      range80, sample, letter, model version, context_used / format_rule / thin tier, identity; the offer as graded
      (variant, sides offered, BOTH Underdog multipliers, book player / opponent labels, observed_at); and the exact
      history values the live model fitted on (forecasts.db payload.inputs, each game with its known_at) with
      inputs_status ok / not_in_store / read_error (a read error is retried on the next runs, at most INPUT_TRIES runs,
      then logged with inputs None and read_error).
  kind 'm' - per offered match, when its content changes (at most every 30 min): both participants (ids + names),
      match context (surface, best-of, with their known_at), the theScore pre-match row (rank / points / seed /
      h2h / last-10, ATP / WTA only, with known_at), and for BOTH players their last <= 20 matches in the same store
      for sets_won / games_won / games_played (full match) with each game's known_at (opponent strength input).
      When the same match is also listed by the other store (365Scores Challenger / WTA 125 vs the ESPN tour store,
      exact player pair, starts <= 30 min apart) the 'twin' block adds the other store's event and, for each player,
      the same three histories plus every offered (stat, scope) history there (F1 store-choice test).
  kind 'x' - an exchange match-win price (Kalshi / Polymarket midpoints from market-prices.json, with checked_at)
      for an offered match whose price changed (at most every 15 min per match and venue).
  All history reads use the store's own guard (expansion_history._history: rows known before `before`, events that
  started before `before`, one agreed final 'played' value per event, newest 20) with before = min(now, start).

Cost bounds (review 2026-12-03): the history reads use ONE read-only connection per store per run, a per-run event
memo and batched event lookups (one statement per <= 400 events instead of one unindexed lookup per stored match per
stat), and check the deadline between batches. The 'f' pass may use at most F_SHARE of the budget; matches are tried
never-logged first, then least recently tried, so a match that does not fit cannot block the others. A store that
fails to open is not retried in the same run (counted once in store_errors).

What it never does: writes no forecast, grade, chance, stake, slip, board, research, quote or history row; changes
no file outside tn-shadow/; opens forecasts.db and the stores read-only; is not read by any member surface; catches
every error; NEVER deletes a capture file (no retention sweep, no oldest-first removal).

Storage (measured in sports/tests/test_expansion_tn_shadow.py on full-size records with real-length store ids: 20-game
inputs, 2 players x 3 stats x 20-game strength histories): 'f' ~3.5 KB, 'm' ~11.6 KB (~29.5 KB with a twin block),
'x' ~0.4 KB. Nov 17-28 averaged ~1,280 new tennis forecast ids a day (peak ~3,200) and ~60 offered matches: ~4.5 MB
'f' + ~1.5-2 MB 'm' + <=1 MB 'x' = ~6-7 MB a day plain (peak ~14 MB), ~1-1.5 MB gzipped. Hard caps, skip-and-count:
DAY_CAP_BYTES a day (dropped_day_cap) and TOTAL_CAP_BYTES for the folder (dropped_total_cap) - a record over a cap is
not written and is counted; nothing already written is ever removed. A finished day is gzipped (verified byte for
byte before the plain file is replaced). state.json is pruned to matches that started less than 2 days ago. Rollback:
unset the flag. Only the offline scorer (cs2_scout_ops/logs/model_1203/tennis/score_holdout.py) reads the folder;
reading it offline needs a copy of the folder (Render shell) - there is no read route."""
import gzip
import hashlib
import json
import os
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
STATE_KEEP_S = 2 * 86400
MATCH_EVERY_S = 30 * 60
PRICE_EVERY_S = 15 * 60
TWIN_MAX_APART_S = 30 * 60
F_SHARE = 0.5                     # the 'f' pass stops at this share of the budget; the rest is the 'm' pass's
INPUT_TRIES = 3                   # runs a forecasts.db read error is retried before the 'f' is logged without inputs
INPUT_TIMEOUT_S = 0.25            # forecasts.db read-only open / busy wait (WAL readers never block its writer)
EVENT_BATCH = 400
EVENT_MEMO_MAX = 50_000
STRENGTH = (('sets_won', 'full_game'), ('games_won', 'full_game'), ('games_played', 'full_game'))
TWINS = {'atp': 'atp_challenger', 'atp_challenger': 'atp', 'wta': 'wta125', 'wta125': 'wta'}
READ_LIMITS = {'forecasts.json': 4_000_000, 'board.json': 3_000_000, 'current-matches.json': 3_000_000,
               'market-prices.json': 600_000, 'match-context.json': 2_000_000}
INPUT_COLS = ['event_id', 'date', 'value', 'known_at', 'best_of', 'surface', 'opponent', 'source']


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


class _Inputs:
    """payload.inputs of published forecasts: ONE read-only connection per run (never creates or migrates the store),
    a short busy wait, and after the first error no further read this run (the caller retries those forecasts next run)."""

    def __init__(self, root):
        self.path, self.con, self.down = root / 'forecasts.db', None, False

    def get(self, forecast_id):
        """-> ('ok', rows) | ('not_in_store', None) | ('read_error', None) | ('deferred', None) after an error this run."""
        if self.down:
            return 'deferred', None
        if not forecast_id or not self.path.exists():
            return 'not_in_store', None
        try:
            if self.con is None:
                self.con = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=INPUT_TIMEOUT_S)
            got = self.con.execute('SELECT payload FROM forecasts WHERE id=?', (forecast_id,)).fetchone()
            games = json.loads(got[0]).get('inputs') if got else None
        except (sqlite3.Error, OSError, ValueError, TypeError):
            self.down = True
            return 'read_error', None
        if not isinstance(games, list):
            return 'not_in_store', None
        return 'ok', [[g.get(k) for k in INPUT_COLS] for g in games if isinstance(g, dict)]

    def close(self):
        if self.con is not None:
            self.con.close()
            self.con = None


class _OutOfTime(Exception):
    pass


class _StoreDown(Exception):
    pass


class StoreReader:
    """The live store's history rule (expansion_history._history: same guard, same result) read with one read-only
    connection per competition store per run, a per-run event memo and batched event lookups. -> [[event_id, date,
    value, known_at]] newest first, at most 20. A store that fails to open raises _StoreDown for the rest of the run.
    Reads go around the research job's lru_cache (never evict its entries) and never touch its module memo."""

    def __init__(self, deadline=None):
        self.deadline = deadline
        self.cons, self.failed, self.events = {}, set(), {}
        self.statements = 0

    def _con(self, competition):
        from . import store
        from .expansion import isolated_database
        if competition in self.failed:
            raise _StoreDown(competition)
        if competition not in self.cons:
            try:
                path = isolated_database(boards.root('tennis').parent, competition)
                self.cons[competition] = store.connect(path, read_only=True) if path.exists() else None
            except Exception:
                self.failed.add(competition)
                raise _StoreDown(competition)
        return self.cons[competition]

    def _starts(self, con, competition, event_ids, before):
        """{event_id: start_utc or None} as store._any_event(con, event_id, before) answers it, batched + memoised."""
        from . import store
        memo = self.events.setdefault((competition, before), {})
        need = [e for e in dict.fromkeys(event_ids) if e not in memo]
        for i in range(0, len(need), EVENT_BATCH):
            if self.deadline is not None and time.monotonic() >= self.deadline:
                raise _OutOfTime
            part = need[i:i + EVENT_BATCH]
            rows = con.execute(f"SELECT * FROM records WHERE kind='event' AND source_key IN ({','.join('?' * len(part))}) "
                               f"AND known_at <= ? AND {store.CURRENT_SQL} ORDER BY source_key, revision DESC",
                               part + [before]).fetchall()
            self.statements += 1
            got = {}
            for r in rows:                                   # the highest revision per source_key (= _any_event)
                if r['source_key'] not in got:
                    got[r['source_key']] = store._rec(r)
            if sum(len(m) for m in self.events.values()) + len(part) > EVENT_MEMO_MAX:
                self.events = {(competition, before): memo}
                if len(memo) + len(part) > EVENT_MEMO_MAX:
                    memo.clear()
            for e in part:
                ev = got.get(e)
                memo[e] = ev.start_utc if ev else None
        return {e: memo.get(e) for e in event_ids}

    def __call__(self, competition, player_id, stat, scope, before):
        from . import store
        con = self._con(competition)
        if con is None:
            return []
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise _OutOfTime
        rows = store._latest_rows(con, 'stat', 'player_id=? AND stat=?', [player_id, stat], before, 2000)
        self.statements += 1
        obs = [o for o in (store._rec(r) for r in rows) if o.scope == scope]
        starts = self._starts(con, competition, [o.event_id for o in obs], before)
        by_event = {}
        for o in obs:
            start = starts.get(o.event_id)
            if start and start < before:
                by_event.setdefault(o.event_id, []).append((o, start))
        result = []
        for observations in by_event.values():
            if not all(o.final and o.participation == 'played' and o.value is not None for o, _ in observations) \
                    or len({o.value for o, _ in observations}) != 1:
                continue
            o, start = sorted(observations, key=lambda item: item[0].source)[0]
            result.append({'event_id': o.event_id, 'date': start, 'value': o.value, 'known_at': o.known_at})
        result = sorted(result, key=lambda r: r['date'], reverse=True)[:20]
        return [[g['event_id'], g['date'], g['value'], g['known_at']] for g in result]

    def close(self):
        for con in self.cons.values():
            if con is not None:
                con.close()
        self.cons.clear()


def _read_history(competition, player_id, stat, scope, before):
    reader = StoreReader()
    try:
        return reader(competition, player_id, stat, scope, before)
    finally:
        reader.close()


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


class _Sink:
    """Append-only writer with two hard caps, skip-and-count: never removes anything already written."""

    def __init__(self, d, now, counts):
        self.d, self.counts = d, counts
        self.path = d / f"inputs-{now.strftime('%Y%m%d')}.jsonl"
        self.total = 0
        for p in d.glob('inputs-*.jsonl*'):
            try:
                self.total += p.stat().st_size
            except OSError:
                pass
        try:
            self.day = self.path.stat().st_size
        except OSError:
            self.day = 0

    def append(self, rec):
        line = (json.dumps(rec, separators=(',', ':'), default=str) + '\n').encode('utf-8')
        if self.day + len(line) > DAY_CAP_BYTES:
            self.counts['dropped_day_cap'] += 1
            return False
        if self.total + len(line) > TOTAL_CAP_BYTES:
            self.counts['dropped_total_cap'] += 1
            return False
        with open(self.path, 'ab') as fh:
            fh.write(line)
        self.day += len(line)
        self.total += len(line)
        return True


def _run(now, budget_s, read_history):
    t0 = time.monotonic()
    deadline = t0 + budget_s
    f_deadline = t0 + budget_s * F_SHARE
    root = boards.root('tennis')
    d = root / DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    counts = {'version': VERSION, 'f': 0, 'm': 0, 'x': 0, 'unchanged': 0, 'dropped_day_cap': 0,
              'dropped_total_cap': 0, 'history_errors': 0, 'store_errors': 0, 'input_errors': 0,
              'input_deferred': 0, 'offer_missing': 0, 'player_not_in_match': 0, 'm_timeouts': 0, 'budget_left': 0}
    state = _load(d, 'state.json', {})
    keep_after = now - timedelta(seconds=STATE_KEEP_S)
    logged = {k: v for k, v in (state.get('logged') or {}).items() if isinstance(v, dict) and _after(v.get('start'), keep_after)}
    tries = {k: v for k, v in (state.get('input_tries') or {}).items() if isinstance(v, dict) and _after(v.get('start'), keep_after)}
    mstate = {k: v for k, v in (state.get('matches') or {}).items() if isinstance(v, dict) and _after(v.get('start'), keep_after)}
    # one big document at a time (peak memory): keep only the eligible forecasts, then only the offers they need
    published = _load(root, 'forecasts.json', {}).get('forecasts') or {}
    todo = sorted(((k, f) for k, f in published.items() if isinstance(f, dict) and eligible(f, now)),
                  key=lambda kf: (kf[1]['start'], kf[1].get('id') or ''))
    del published
    wanted = {k for k, _ in todo}
    board = _load(root, 'board.json', {})
    built_at = board.get('built_at')
    offers = {}
    for o in board.get('offers') or []:
        k = _offer_key(o) if isinstance(o, dict) else None
        if k in wanted:
            offers[k] = o
    del board
    matches = _load(root, 'current-matches.json', [])
    by_id, by_comp = {}, {}
    for m in matches if isinstance(matches, list) else []:
        if isinstance(m, dict) and m.get('event_id'):
            by_id[m['event_id']] = m
            by_comp.setdefault(m.get('competition'), []).append(m)
    del matches
    sink = _Sink(d, now, counts)
    reader = read_history or StoreReader(deadline)
    inputs = _Inputs(root)
    events = {}
    try:
        for key, f in todo:
            eid = f['identity']['event_id']
            events.setdefault(eid, {'start': f['start'], 'competition': f['identity'].get('competition'),
                                    'props': set()})['props'].add((f.get('stat'), f.get('scope')))
            fid = f.get('id') or ''
            if fid in logged:
                counts['unchanged'] += 1
                continue
            if time.monotonic() >= f_deadline:
                counts['budget_left'] += 1
                continue
            o = offers.get(key) or {}
            if not o:
                counts['offer_missing'] += 1        # not on the board now (carried publication): retried until the start
                continue
            match = by_id.get(eid)
            if match and f['identity']['player_id'] not in {p.get('id') for p in match.get('participants') or []}:
                counts['player_not_in_match'] += 1
            status, rows = inputs.get(fid)
            if status in ('read_error', 'deferred'):
                counts['input_errors' if status == 'read_error' else 'input_deferred'] += 1
                n = (tries.get(fid) or {}).get('n', 0) + 1
                if n < INPUT_TRIES:
                    tries[fid] = {'start': f.get('start'), 'n': n}
                    continue                         # retried next run (bounded), never logged on a transient error
                status = 'read_error'                # INPUT_TRIES runs failed: logged with its price, inputs None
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
                             'observed_at': o.get('observed_at'), 'board_built_at': built_at},
                   'inputs_cols': INPUT_COLS, 'inputs_status': status, 'inputs': rows}
            if sink.append(rec):
                logged[fid] = {'start': f.get('start')}
                tries.pop(fid, None)
                counts['f'] += 1
        del offers
        prices = _load(root, 'market-prices.json', {})
        contexts = _load(root, 'match-context.json', {})
        # never-logged matches first, then the least recently tried: a match that never fits cannot block the rest
        order = sorted(events.items(), key=lambda kv: (1 if (mstate.get(kv[0]) or {}).get('m_hash') else 0,
                                                       (mstate.get(kv[0]) or {}).get('m_try_at') or '',
                                                       kv[1]['start'], kv[0]))
        for eid, ev in order:
            if time.monotonic() >= deadline:
                counts['budget_left'] += 1
                continue
            st = mstate.setdefault(eid, {'start': ev['start']})
            _price(sink, now, eid, ev, prices.get(eid) if isinstance(prices, dict) else None, st, counts)
            last = st.get('m_at')
            if last and (now - parse_utc(last)).total_seconds() < MATCH_EVERY_S:
                continue
            st['m_try_at'] = _iso(now)
            block = _match_block(eid, ev, by_id, by_comp, contexts, reader, now, counts, deadline)
            if block is None:                       # the time budget ran out mid-match: nothing partial is written
                counts['m_timeouts'] += 1
                counts['budget_left'] += 1
                continue
            h = _hash({k: v for k, v in block.items() if k != 'as_of'})    # same content read later is not new
            if h == st.get('m_hash'):
                st['m_at'] = _iso(now)
                counts['unchanged'] += 1
                continue
            rec = {'v': VERSION, 'kind': 'm', 'logged_at': _iso(now), **block}
            if sink.append(rec):
                st.update(m_hash=h, m_at=_iso(now))
                counts['m'] += 1
    finally:
        inputs.close()
        if hasattr(reader, 'close'):
            reader.close()
    if isinstance(reader, StoreReader):
        counts['store_errors'] += len(reader.failed)
        counts['store_statements'] = reader.statements
    _atomic(d / 'state.json', {'v': VERSION, 'at': _iso(now), 'logged': logged, 'input_tries': tries,
                               'matches': mstate})
    if time.monotonic() < deadline:
        _housekeep(d, now)
    counts['run_ms'] = round((time.monotonic() - t0) * 1000)
    return counts


def _histories(reader, comp, pid, wants, before, counts, deadline):
    out = {}
    for stat, scope in wants:
        if time.monotonic() >= deadline:
            raise _OutOfTime
        try:
            out[f'{stat}|{scope}'] = reader(comp, pid, stat, scope, before)
        except (_OutOfTime, KeyboardInterrupt, SystemExit):
            raise
        except _StoreDown:
            out[f'{stat}|{scope}'] = None              # counted once per store in store_errors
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


def _price(sink, now, eid, ev, entry, st, counts):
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
        if sink.append(rec):
            st[sk] = {'mids': mids, 'at': _iso(now)}
            counts['x'] += 1


def _sha_file(path, opener=open):
    h = hashlib.sha256()
    with opener(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b''):
            h.update(chunk)
    return h.hexdigest()


def _housekeep(d, now):
    """gzip at most one finished day a run, verified byte for byte before the plain file is replaced. Never removes a
    capture file otherwise (no retention, no size sweep: the caps are skip-and-count in _Sink)."""
    today = f"inputs-{now.strftime('%Y%m%d')}.jsonl"
    plain = sorted(p for p in d.glob('inputs-*.jsonl') if p.name != today)
    if not plain:
        return
    src = plain[0]
    gz = src.with_name(src.name + '.gz')
    want = _sha_file(src)
    if gz.exists():                                  # an earlier run stopped between the rename and the unlink
        if _sha_file(gz, gzip.open) == want:
            src.unlink()
        return                                        # a different .gz of the same day: leave both, never overwrite
    tmp = src.with_name(src.name + '.gz.tmp')
    with open(src, 'rb') as a, gzip.open(tmp, 'wb') as b:
        for chunk in iter(lambda: a.read(1 << 16), b''):
            b.write(chunk)
    if _sha_file(tmp, gzip.open) != want:
        tmp.unlink()
        return
    os.replace(tmp, gz)
    src.unlink()
