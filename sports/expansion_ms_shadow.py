"""ms-shadow-1: pregame input capture for the soccer minutes / start-probability candidate (ms-1). SHADOW ONLY.

Off by default. SOCCER_MS_SHADOW=1 turns on the input logger. SOCCER_LINEUP_POLL=1 also turns on the pregame ESPN lineup
poll, and only works while SOCCER_MS_SHADOW=1.

What it does (soccer only, from expansion_learning.cycle after publish):
  For every published soccer forecast on a count stat the candidate models, on a priced line (letter_basis is not
  'chance_payout_unknown'), whose match has not started, it appends one JSON line to <expansion>/soccer/ms-shadow/:
  - the forecast id, offer id / revision, platform, line, side and chances
  - the player's same-competition per-game minutes and stat values with each game's known_at (for a uefa.* prop also
    the domestic-league games from the first store that holds the player's minutes)
  - each past game's ESPN start flag where the history store has one
  - the target match's lineup state (none / starter / sub / not_listed) with its source and observed_at
  It writes a new line only when a forecast id is new or its lineup state changes; never once per run.
  The poll (flag 2) reads the ESPN summary of offered matches starting within 75 min, so a confirmed lineup is seen
  before kickoff. Limits: at most 3 requests a run and 10 per match, 8 min apart per match, never after kickoff (checked
  on the wall clock at request time). The poll runs first under its own hard wall-clock budget (POLL_BUDGET_S, each
  request in a daemon thread joined with the remaining budget), so a slow or held ESPN answer can never use the
  logger's time; the first error or timeout ends polling for the run and backs polling off for POLL_BACKOFF_S
  (the failure is cached in state.json).
  Every timestamp (lead check, polled_at, confirmed_at, logged_at) is the wall clock at that moment, rounded UP to the
  second, never the learning cycle's start time.

What it never does:
  - writes no forecast, grade, chance, stake, slip, board, research or history-store row
  - changes no file outside ms-shadow/; touches no summary_checked_at / summary_status
  - its lineup reads are not shown on any member surface
  - every error is caught and counted; it can never stop publish or settle
  - never deletes a capture file (the holdout needs every row): over a cap a line is skipped and counted

Storage (measured on a realistic record): about 5.8 KB a line with 20 games, about 10.7 KB for a uefa.* line with
its domestic games. A typical day is about 360 new forecasts plus lineup re-logs, about 3-4 MB plain and about 1 MB after
the finished day is gzipped (lossless: written to a temp file, renamed, then the plain day removed); a peak day (Nov 28:
667 lines starting) is about 10-12 MB plain. Caps: 24 MB a day (the rest of that day is counted as dropped_day_cap,
never written) and 250 MB in total (further lines counted as dropped_total_cap, never written). Nothing is ever deleted
by age or size. state.json is pruned to matches that started less than 2 days ago (state, not capture rows).
Rollback: unset the flags. Nothing reads the folder but the offline scorer; keep it until the holdout is scored."""
import gzip
import json
import os
import shutil
import threading
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone

from . import expansion_board as boards
from .contracts import parse_utc

VERSION = 'ms-shadow-1'
FLAG, POLL_FLAG = 'SOCCER_MS_SHADOW', 'SOCCER_LINEUP_POLL'
DIR_NAME = 'ms-shadow'
STATS = frozenset({'passes_attempted', 'tackles', 'clearances', 'crosses', 'attempted_dribbles', 'shots',
                   'shots_on_target', 'saves'})
DAY_CAP_BYTES = 24_000_000
TOTAL_CAP_BYTES = 250_000_000          # hard cap: past it lines are skipped and counted, files are never deleted
FORECASTS_MAX_BYTES = 4_000_000         # production forecasts.json is ~0.4 MB (ops 2026-12-03); larger -> counted, skipped
STATE_KEEP_S = 2 * 86400
POLL_WINDOW_S = 75 * 60
POLL_EVERY_S = 8 * 60
POLL_MAX_PER_RUN = 3
POLL_MAX_PER_MATCH = 10
POLL_TIMEOUT_S = 8
POLL_BUDGET_S = 2.5                     # hard wall-clock budget of the whole poll (never more than 40% of the run's)
POLL_MIN_LEFT_S = 1.0                   # a request starts only with at least this much poll budget left
POLL_BACKOFF_S = 15 * 60                # after a poll error / timeout no poll for this long (failure cached in state)
SUMMARY_MAX_BYTES = 4_000_000
# live-model switches that can change a soccer count forecast without changing model_version; logged per line so the
# scorer can pin the comparator per row (values are '0' / '1' style flags; nothing else from the environment is read)
LIVE_ENV_KEYS = ('SOCCER_FM_ZERO_FILL', 'SOCCER_FM_ZERO_SETTLE', 'SOCCER_SA_INPUTS', 'SOCCER_HALF_THIN_GUARD',
                 'SOCCER_GA_PRIOR', 'SOCCER_DNP_VOID', 'SOCCER_SUMMARY_FINAL_REREAD', 'SPORTS_FORECAST')
ESPN_SUMMARY = 'https://site.api.espn.com/apis/site/v2/sports/soccer/{comp}/summary'


def on():
    return os.environ.get(FLAG) == '1'


def poll_on():
    return on() and os.environ.get(POLL_FLAG) == '1'


def _iso(dt):
    """UTC second, rounded UP: a stamp is never earlier than the moment it records (conservative for 'pregame')."""
    dt = dt.astimezone(timezone.utc)
    if dt.microsecond:
        dt = dt.replace(microsecond=0) + timedelta(seconds=1)
    return dt.isoformat().replace('+00:00', 'Z')


def _clock(now):
    """Wall clock for every stamp. With an explicit `now` (tests, replays) it runs forward from it; in production the
    cycle passes None and this is the real time at each call - never the cycle's start time (review finding 9)."""
    if not now:
        return lambda: datetime.now(timezone.utc)
    base, t0 = parse_utc(now), time.monotonic()
    return lambda: base + timedelta(seconds=time.monotonic() - t0)


def run(sport, now=None, budget_s=4.0, get=None, read_history=None, clock=None):
    """None when off or not soccer (the caller then adds nothing anywhere). Else a small count dict, or {'error': ...}.
    budget_s is ONE hard total for the whole shadow (poll + logging)."""
    if sport != 'soccer' or not on():
        return None
    try:
        _reset_run_cache()
        return _run(sport, clock or _clock(now), budget_s, get, read_history)
    except Exception as e:                       # shadow only: never raise into the learning cycle
        return {'version': VERSION, 'error': f'{type(e).__name__}: {str(e)[:160]}'}
    finally:
        _reset_run_cache()


def _load_json(path, default, limit=8_000_000, counts=None, key=None):
    try:
        if path.stat().st_size > limit:
            if counts is not None:
                counts[key] += 1
            return default
        doc = json.loads(path.read_text(encoding='utf-8'))
        return doc if isinstance(doc, type(default)) else default
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        if counts is not None:
            counts[key] += 1
        return default


def _atomic(path, doc):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(doc, separators=(',', ':')), encoding='utf-8')
    os.replace(tmp, path)


def eligible(f, now):
    """A published forecast the candidate can score: soccer count stat, priced line, match not started."""
    try:
        return (f.get('stat') in STATS and f.get('letter_basis') != 'chance_payout_unknown'
                and parse_utc(f['start']) > now and bool((f.get('identity') or {}).get('player_id')))
    except (KeyError, TypeError, ValueError):
        return False


def _run(sport, clock, budget_s, get, read_history):
    t_start = time.monotonic()
    deadline = t_start + budget_s
    _RUN['deadline'] = deadline
    now = clock()
    root = boards.root(sport)
    d = root / DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    counts = {'version': VERSION, 'logged': 0, 'unchanged': 0, 'dropped_day_cap': 0, 'dropped_total_cap': 0,
              'write_errors': 0, 'forecasts_unreadable': 0, 'history_errors': 0, 'polls': 0, 'poll_errors': 0,
              'poll_timeouts': 0, 'poll_skipped_backoff': 0, 'started_before_log': 0, 'budget_left': 0}
    published = _load_json(root / 'forecasts.json', {}, FORECASTS_MAX_BYTES, counts, 'forecasts_unreadable')
    published = published.get('forecasts') or {}
    state = _load_json(d / 'state.json', {})
    logged = state.get('logged') if isinstance(state.get('logged'), dict) else {}
    lineups = state.get('lineups') if isinstance(state.get('lineups'), dict) else {}
    backoff = state.get('poll_backoff_until')
    # prune: forecasts / matches that started more than STATE_KEEP_S ago
    keep_after = now - timedelta(seconds=STATE_KEEP_S)
    logged = {k: v for k, v in logged.items() if isinstance(v, dict) and _after(v.get('start'), keep_after)}
    lineups = {k: v for k, v in lineups.items() if isinstance(v, dict) and _after(v.get('start'), keep_after)}
    todo = sorted((f for f in published.values() if isinstance(f, dict) and eligible(f, now)),
                  key=lambda f: (f['start'], f.get('id') or ''))
    if poll_on():
        if backoff and _after(backoff, now + timedelta(seconds=1)):
            counts['poll_skipped_backoff'] += 1
        else:
            backoff = None
            poll_deadline = min(deadline, t_start + min(POLL_BUDGET_S, 0.4 * budget_s))
            if _poll(todo, lineups, clock, get, counts, poll_deadline):
                backoff = _iso(clock() + timedelta(seconds=POLL_BACKOFF_S))
    reader = read_history or _read_history
    env = {k: os.environ.get(k) for k in LIVE_ENV_KEYS}
    commit = os.environ.get('RENDER_GIT_COMMIT')
    total = _folder_bytes(d)
    for f in todo:
        if time.monotonic() >= deadline:
            counts['budget_left'] += 1
            continue
        if parse_utc(f['start']) <= clock():
            counts['started_before_log'] += 1
            continue
        ident = f['identity']
        lineup = _lineup_state(lineups, ident, None)
        prev = logged.get(f.get('id') or '')
        hist = None
        in_window = (parse_utc(f['start']) - clock()).total_seconds() <= POLL_WINDOW_S
        if prev and lineup['state'] == 'none' and in_window:
            # inside the lineup window the history store may hold an ESPN starter row for this match (the existing
            # summary pass); outside it no lineup exists, so an already-logged forecast costs no store read
            hist = _safe_read(reader, ident, f, now, counts)
            if hist is not None and hist.get('target'):
                lineup = hist['target']
        if prev and prev.get('lineup') == lineup['state']:
            counts['unchanged'] += 1
            continue
        if hist is None:
            hist = _safe_read(reader, ident, f, now, counts)
            if lineup['state'] == 'none' and hist is not None and hist.get('target'):
                lineup = hist['target']
        at = clock()                                     # the write time: every input above was read before it
        if parse_utc(f['start']) <= at:
            counts['started_before_log'] += 1
            continue
        rec = {'v': VERSION, 'logged_at': _iso(at), 'forecast_id': f.get('id'), 'model_version': f.get('model_version'),
               'live_env': env, 'git_commit': commit,
               'made_at': f.get('made_at'), 'start': f.get('start'), 'platform': f.get('platform'),
               'offer_id': f.get('offer_id'), 'offer_revision': f.get('offer_revision'), 'stat': f.get('stat'),
               'scope': f.get('scope'), 'line': f.get('line'), 'letter_basis': f.get('letter_basis'),
               'side': f.get('side'), 'p_side': f.get('p_side'), 'p_over': f.get('p_over'), 'p_under': f.get('p_under'),
               'p_push': f.get('p_push'), 'projection': f.get('projection'), 'sample': f.get('sample'),
               'thin_group': (f.get('thin_model') or {}).get('group'),
               'identity': {k: ident.get(k) for k in ('competition', 'event_id', 'player_id')},
               'role': (hist or {}).get('role'), 'history': (hist or {}).get('games'),
               'history_domestic': (hist or {}).get('domestic'),
               'history_error': None if hist is not None else 'read_failed', 'lineup': lineup}
        wrote = _append(d, at, rec, counts, total)
        if not wrote:
            continue
        total += wrote
        logged[f.get('id') or ''] = {'lineup': lineup['state'], 'start': f.get('start')}
        counts['logged'] += 1
    end = clock()
    try:
        _atomic(d / 'state.json', {'v': VERSION, 'at': _iso(end), 'logged': logged, 'lineups': lineups,
                                   'poll_backoff_until': backoff})
    except OSError:
        counts['write_errors'] += 1
    try:
        _housekeep(d, end)
    except OSError:
        counts['write_errors'] += 1
    return counts


def _folder_bytes(d):
    total = 0
    for p in d.glob('inputs-*'):
        try:
            total += p.stat().st_size
        except OSError:
            pass
    return total


def _after(ts, cut):
    try:
        return parse_utc(ts) >= cut
    except (TypeError, ValueError, AttributeError):
        return False


def _safe_read(reader, ident, f, now, counts):
    try:
        return reader(ident['competition'], ident['player_id'], ident['event_id'], f['stat'],
                      _iso(min(now, parse_utc(f['start']))))
    except Exception:
        counts['history_errors'] += 1
        return None


UEFA_PREFIX = 'uefa.'
# a UEFA prop's own store holds only UEFA games; the player's domestic league is read too (first store with minutes)
DOMESTIC = ('eng.1', 'esp.1', 'ger.1', 'ita.1', 'fra.1', 'ned.1', 'por.1', 'sco.1', 'bel.1', 'tur.1')


# Per-run read cache (the learning job is one single-threaded process; _run resets it at start and closes at end):
# one read-only connection and one resolved path per store, and event rows memoised per (store, event, before). Every
# read of one run uses the same `before` (the run's start, rounded up), so teammates share their match lookups.
_RUN = {'cons': {}, 'paths': {}, 'events': {}, 'deadline': None}


def _reset_run_cache():
    for con in _RUN['cons'].values():
        try:
            con.close()
        except Exception:
            pass
    _RUN['cons'], _RUN['paths'], _RUN['events'], _RUN['deadline'] = {}, {}, {}, None


def _store_path(base, competition):
    from .expansion import isolated_database
    key = (str(base), competition)
    if key not in _RUN['paths']:
        path = isolated_database(base, competition)
        _RUN['paths'][key] = path if path.exists() else None
    return _RUN['paths'][key]


def _con(path):
    from . import store
    key = str(path)
    if key not in _RUN['cons']:
        con = store.connect(path, read_only=True)
        con.execute('PRAGMA cache_size=-2048')
        _RUN['cons'][key] = con
    return _RUN['cons'][key]


def _event_row(con, path, event_id, before):
    """store._any_event (kind='event' AND source_key=?) answered through the records_event index: an event's source_key
    IS its event_id (Event.identity), so adding event_id=? selects the very same rows. _any_event alone scans every event
    of the store (measured locally: ~60 ms a lookup on 12k events, 2-3 s a forecast)."""
    from . import store
    key = (str(path), event_id, before)
    if key not in _RUN['events']:
        row = con.execute("SELECT * FROM records WHERE kind='event' AND event_id=? AND source_key=? AND known_at <= ? AND "
                          f"{store.CURRENT_SQL} ORDER BY revision DESC LIMIT 1", (event_id, event_id, before)).fetchone()
        _RUN['events'][key] = store._rec(row)
    return _RUN['events'][key]


def _player_stat_games(con, path, player_id, stat, scope, before, limit=20):
    """expansion_history._history (the live model's own history rule), rows for rows: the player's current stat rows
    known at `before`, one game per event that started before `before`, only when every provider row is final, played
    and agrees on the value (lowest source name kept), newest first. Parity with history_games is tested."""
    from . import store
    rows = store._latest_rows(con, 'stat', 'player_id=? AND stat=?', [player_id, stat], before, 2000)
    by_event = {}
    for row in rows:
        obs = store._rec(row)
        if obs.scope != scope:
            continue
        event = _event_row(con, path, obs.event_id, before)
        if event and event.start_utc and event.start_utc < before:
            by_event.setdefault(obs.event_id, []).append((obs, event))
    result = []
    for observations in by_event.values():
        if not all(o.final and o.participation == 'played' and o.value is not None
                   for o, _ in observations) or len({o.value for o, _ in observations}) != 1:
            continue
        obs, event = sorted(observations, key=lambda item: item[0].source)[0]
        result.append({'event_id': obs.event_id, 'date': event.start_utc, 'value': obs.value,
                       'source': obs.source, 'known_at': obs.known_at})
    return sorted(result, key=lambda r: r['date'], reverse=True)[:limit]


def _store_games(path, player_id, stat, before):
    """{event_id: game} of one competition store: minutes + stat value with known_at (no extra fields)."""
    con = _con(path)
    games = {}
    for key, rows in (('min', _player_stat_games(con, path, player_id, 'minutes', 'regulation', before)),
                      ('x', _player_stat_games(con, path, player_id, stat, 'regulation', before))):
        for g in rows:
            e = games.setdefault(g['event_id'], {'event_id': g['event_id'], 'date': g.get('date')})
            e[key] = g.get('value')
            e[key + '_known_at'] = g.get('known_at')
            if key == 'x':
                e['src'] = g.get('source')
    return games


def _read_history(competition, player_id, event_id, stat, before):
    """Same-competition history (the live model's own store): per game minutes + stat value + known_at, ESPN start
    flags of past matches, the target match's ESPN starter row if one is stored, and the latest listed role. For a
    uefa.* prop also the player's domestic-league games ('domestic'), from the first DOMESTIC store holding minutes."""
    from . import store
    base = boards.root('soccer').parent
    path = _store_path(base, competition)
    if path is None:
        return {'games': [], 'role': None, 'target': None, 'domestic': None}
    games = _store_games(path, player_id, stat, before)
    target, role = None, None
    for row in store._latest_rows(_con(path), 'context', 'player_id=?', [player_id], before, 400):
        fact = store._rec(row)
        if fact.kind == 'starter' and fact.present in ('yes', 'no'):
            if fact.event_id == event_id:
                target = {'state': 'starter' if fact.present == 'yes' else 'sub', 'source': 'espn_context',
                          'observed_at': fact.known_at}
            elif fact.event_id in games:
                games[fact.event_id]['start'] = fact.present == 'yes'
                games[fact.event_id]['start_known_at'] = fact.known_at
        elif fact.kind == 'role' and fact.detail and role is None:
            role = fact.detail
    domestic = None
    if competition.startswith(UEFA_PREFIX):
        for comp in DOMESTIC:
            if _RUN['deadline'] is not None and time.monotonic() >= _RUN['deadline']:
                # never past the shadow's budget: the line says so and the scorer excludes it (no silent gap)
                domestic = {'competition': None, 'games': [], 'incomplete': 'budget'}
                break
            dpath = _store_path(base, comp)
            if dpath is None:
                continue
            dgames = _store_games(dpath, player_id, stat, before)
            if any(g.get('min') is not None for g in dgames.values()):
                domestic = {'competition': comp, 'games': sorted(dgames.values(), key=lambda g: g.get('date') or '',
                                                                 reverse=True)[:20]}
                break
    ordered = sorted(games.values(), key=lambda g: g.get('date') or '', reverse=True)[:20]
    return {'games': ordered, 'role': role, 'target': target, 'domestic': domestic}


def _lineup_state(lineups, ident, default):
    ev = lineups.get(ident.get('event_id')) or {}
    players = ev.get('players') or {}
    pid = ident.get('player_id')
    if pid in players:
        return {'state': 'starter' if players[pid] == 'yes' else 'sub', 'source': 'espn_poll',
                'observed_at': ev.get('confirmed_at')}
    if ev.get('teams_confirmed', 0) >= 2:
        return {'state': 'not_listed', 'source': 'espn_poll', 'observed_at': ev.get('confirmed_at')}
    return default or {'state': 'none', 'source': None, 'observed_at': None}


def parse_lineup(body, competition, source_event_id):
    """ESPN summary -> ({player_id: 'yes'|'no'}, teams_confirmed). A team counts only with exactly 11 explicit
    starters (the parse_context rule); a generic squad is never a lineup."""
    header = body.get('header') or {}
    if str(header.get('id')) != str(source_event_id) or (header.get('league') or {}).get('slug') != competition:
        return {}, 0
    players, teams = {}, 0
    for roster in body.get('rosters') or []:
        rows = roster.get('roster') or []
        starters = [str((p.get('athlete') or {}).get('id')) for p in rows if p.get('starter') is True]
        if len(starters) != 11 or len(set(starters)) != 11 or 'None' in starters:
            continue
        teams += 1
        for p in rows:
            aid = (p.get('athlete') or {}).get('id')
            if aid and isinstance(p.get('starter'), bool):
                players[f'soccer:player:espn:{aid}'] = 'yes' if p['starter'] else 'no'
    return players, teams


def _bounded(fn, timeout):
    """fn() with a hard wall-clock bound: it runs in a daemon thread joined for `timeout` s. A request that is still
    waiting (a slow answer, net pacing or a source hold) is abandoned; the job process exits soon after anyway."""
    box = {}

    def target():
        try:
            box['v'] = fn()
        except BaseException as e:                  # noqa: B902 - handed back to the caller, never lost
            box['e'] = e
    t = threading.Thread(target=target, name='ms-shadow-poll', daemon=True)
    t.start()
    t.join(max(0.0, timeout))
    if t.is_alive():
        raise TimeoutError('poll request over its budget')
    if 'e' in box:
        raise box['e']
    return box.get('v')


def _poll(todo, lineups, clock, get, counts, deadline):
    """-> True when a request failed or timed out (the caller backs polling off; nothing is retried in this run)."""
    events = {}
    for f in todo:
        ident = f['identity']
        events.setdefault(ident['event_id'], (ident['competition'], f['start']))
    due = []
    now = clock()
    for eid, (comp, start) in events.items():
        lead = (parse_utc(start) - now).total_seconds()
        ev = lineups.get(eid) or {}
        if not 0 < lead <= POLL_WINDOW_S or ev.get('teams_confirmed', 0) >= 2:
            continue
        if int(ev.get('polls') or 0) >= POLL_MAX_PER_MATCH:
            continue
        last = ev.get('polled_at')
        if last and (now - parse_utc(last)).total_seconds() < POLL_EVERY_S:
            continue
        due.append((start, eid, comp))
    for start, eid, comp in sorted(due)[:POLL_MAX_PER_RUN]:
        left = deadline - time.monotonic()
        if left < POLL_MIN_LEFT_S:
            break
        at = clock()
        if parse_utc(start) <= at:                  # never after kickoff, on the clock at request time
            continue
        ev = lineups.setdefault(eid, {'start': start})
        ev['start'] = start
        ev['polled_at'] = _iso(at)
        ev['polls'] = int(ev.get('polls') or 0) + 1
        counts['polls'] += 1
        url, params, timeout = ESPN_SUMMARY.format(comp=comp), {'event': eid.split(':')[-2]}, min(POLL_TIMEOUT_S, left)
        if get is None:
            from . import net

            def fetch():
                return net.get(url, params, timeout=timeout, tries=1, max_bytes=SUMMARY_MAX_BYTES).json()
        else:
            def fetch():
                return get(url, params)
        try:
            body = _bounded(fetch, left)
            players, teams = parse_lineup(body if isinstance(body, dict) else {}, comp, eid.split(':')[-2])
        except TimeoutError:
            counts['poll_timeouts'] += 1
            return True
        except Exception:
            counts['poll_errors'] += 1
            return True
        if teams > int(ev.get('teams_confirmed') or 0):
            ev['players'] = {**(ev.get('players') or {}), **players}
            ev['teams_confirmed'] = teams
            ev['confirmed_at'] = _iso(clock())       # when the answer arrived (first observation of this state)
    return False


def _append(d, at, rec, counts, total):
    """-> bytes written, or 0 when the line was skipped (cap) or could not be written (counted either way)."""
    path = d / f"inputs-{at.strftime('%Y%m%d')}.jsonl"
    line = (json.dumps(rec, separators=(',', ':'), default=str) + '\n').encode('utf-8')
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    if size + len(line) > DAY_CAP_BYTES:
        counts['dropped_day_cap'] += 1
        return 0
    if total + len(line) > TOTAL_CAP_BYTES:
        counts['dropped_total_cap'] += 1
        return 0
    try:
        with open(path, 'ab') as fh:
            fh.write(line)
    except OSError:
        counts['write_errors'] += 1
        return 0
    return len(line)


def _housekeep(d, now):
    """gzip at most one finished day a run (lossless: temp file, rename, then the plain day goes). Never deletes a
    capture row: there is no retention and no size eviction (the total cap skips new lines instead)."""
    today = f"inputs-{now.strftime('%Y%m%d')}.jsonl"
    plain = sorted(p for p in d.glob('inputs-*.jsonl') if p.name != today)
    if plain:
        src = plain[0]
        gz = src.with_name(src.name + '.gz')
        tmp = src.with_name(src.name + '.gz.tmp')
        with open(src, 'rb') as a, gzip.open(str(tmp), 'wb') as b:
            shutil.copyfileobj(a, b)
        same = True
        with gzip.open(str(tmp), 'rb') as chk, open(src, 'rb') as a:      # streamed check, never a whole day in memory
            while same:
                x, y = a.read(1 << 20), chk.read(1 << 20)
                same = x == y
                if not x:
                    break
        if same:
            os.replace(tmp, gz)
            src.unlink()
        else:
            tmp.unlink()
