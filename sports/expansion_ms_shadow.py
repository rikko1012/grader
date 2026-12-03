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
  before kickoff. Limits: at most 3 requests a run, 8 min apart per match, never after kickoff, and an 8 s timeout.

What it never does:
  - writes no forecast, grade, chance, stake, slip, board, research or history-store row
  - changes no file outside ms-shadow/; touches no summary_checked_at / summary_status
  - its lineup reads are not shown on any member surface
  - every error is caught; it can never stop publish or settle

Storage (measured on a realistic record): about 5.8 KB a line with 20 games, about 10.7 KB for a uefa.* line with
its domestic games. A typical day is about 360 new forecasts plus lineup re-logs, about 3-4 MB plain and about 1 MB after
the finished day is gzipped; a peak day (Nov 28: 667 lines starting) is about 10-12 MB plain. Caps: 24 MB a day (the
rest of that day is counted as dropped_day_cap, never written), 250 MB in total (oldest files removed first), and 45 days
retention. state.json is pruned to matches that started less than 2 days ago.
Rollback: unset the flags. The folder can be deleted at any time; nothing reads it but the offline scorer."""
import gzip
import json
import os
import shutil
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
TOTAL_CAP_BYTES = 250_000_000
RETENTION_DAYS = 45
STATE_KEEP_S = 2 * 86400
POLL_WINDOW_S = 75 * 60
POLL_EVERY_S = 8 * 60
POLL_MAX_PER_RUN = 3
POLL_TIMEOUT_S = 8
SUMMARY_MAX_BYTES = 4_000_000
ESPN_SUMMARY = 'https://site.api.espn.com/apis/site/v2/sports/soccer/{comp}/summary'


def on():
    return os.environ.get(FLAG) == '1'


def poll_on():
    return on() and os.environ.get(POLL_FLAG) == '1'


def _iso(dt):
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def _now(now):
    return parse_utc(now) if now else datetime.now(timezone.utc)


def run(sport, now=None, budget_s=4.0, get=None, read_history=None):
    """None when off or not soccer (the caller then adds nothing anywhere). Else a small count dict, or {'error': ...}."""
    if sport != 'soccer' or not on():
        return None
    try:
        return _run(sport, _now(now), budget_s, get, read_history)
    except Exception as e:                       # shadow only: never raise into the learning cycle
        return {'version': VERSION, 'error': f'{type(e).__name__}: {str(e)[:160]}'}


def _load_json(path, default, limit=8_000_000):
    try:
        if path.stat().st_size > limit:
            return default
        doc = json.loads(path.read_text(encoding='utf-8'))
        return doc if isinstance(doc, type(default)) else default
    except (OSError, ValueError):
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


def _run(sport, now, budget_s, get, read_history):
    deadline = time.monotonic() + budget_s
    root = boards.root(sport)
    d = root / DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    counts = {'version': VERSION, 'logged': 0, 'unchanged': 0, 'dropped_day_cap': 0, 'history_errors': 0, 'polls': 0,
              'poll_errors': 0, 'budget_left': 0}
    published = _load_json(root / 'forecasts.json', {}, 4_000_000).get('forecasts') or {}
    state = _load_json(d / 'state.json', {})
    logged = state.get('logged') if isinstance(state.get('logged'), dict) else {}
    lineups = state.get('lineups') if isinstance(state.get('lineups'), dict) else {}
    # prune: forecasts / matches that started more than STATE_KEEP_S ago
    keep_after = now - timedelta(seconds=STATE_KEEP_S)
    logged = {k: v for k, v in logged.items() if isinstance(v, dict) and _after(v.get('start'), keep_after)}
    lineups = {k: v for k, v in lineups.items() if isinstance(v, dict) and _after(v.get('start'), keep_after)}
    todo = sorted((f for f in published.values() if isinstance(f, dict) and eligible(f, now)),
                  key=lambda f: (f['start'], f.get('id') or ''))
    if poll_on():
        _poll(todo, lineups, now, get, counts, deadline)
    reader = read_history or _read_history
    for f in todo:
        if time.monotonic() >= deadline:
            counts['budget_left'] += 1
            continue
        ident = f['identity']
        lineup = _lineup_state(lineups, ident, None)
        prev = logged.get(f.get('id') or '')
        hist = None
        in_window = (parse_utc(f['start']) - now).total_seconds() <= POLL_WINDOW_S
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
        rec = {'v': VERSION, 'logged_at': _iso(now), 'forecast_id': f.get('id'), 'model_version': f.get('model_version'),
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
        if not _append(d, now, rec, counts):
            continue
        logged[f.get('id') or ''] = {'lineup': lineup['state'], 'start': f.get('start')}
        counts['logged'] += 1
    _atomic(d / 'state.json', {'v': VERSION, 'at': _iso(now), 'logged': logged, 'lineups': lineups})
    _housekeep(d, now)
    return counts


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


def _store_games(path, player_id, stat, before):
    """{event_id: game} of one competition store: minutes + stat value with known_at (no extra fields)."""
    from . import expansion_history as history
    sig = history._file_signature(path)
    games = {}
    for key, rows in (('min', history.history_games(str(path), sig, player_id, 'minutes', 'regulation', before)),
                      ('x', history.history_games(str(path), sig, player_id, stat, 'regulation', before))):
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
    from .expansion import isolated_database
    base = boards.root('soccer').parent
    path = isolated_database(base, competition)
    if not path.exists():
        return {'games': [], 'role': None, 'target': None, 'domestic': None}
    games = _store_games(path, player_id, stat, before)
    target, role = None, None
    with closing(store.connect(path, read_only=True)) as con:
        for row in store._latest_rows(con, 'context', 'player_id=?', [player_id], before, 400):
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
            dpath = isolated_database(base, comp)
            if not dpath.exists():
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


def _poll(todo, lineups, now, get, counts, deadline):
    events = {}
    for f in todo:
        ident = f['identity']
        events.setdefault(ident['event_id'], (ident['competition'], f['start']))
    due = []
    for eid, (comp, start) in events.items():
        lead = (parse_utc(start) - now).total_seconds()
        ev = lineups.get(eid) or {}
        if not 0 < lead <= POLL_WINDOW_S or ev.get('teams_confirmed', 0) >= 2:
            continue
        last = ev.get('polled_at')
        if last and (now - parse_utc(last)).total_seconds() < POLL_EVERY_S:
            continue
        due.append((start, eid, comp))
    if get is None:
        from . import net

        def get(url, params):
            return net.get(url, params, timeout=POLL_TIMEOUT_S, tries=1, max_bytes=SUMMARY_MAX_BYTES).json()
    for start, eid, comp in sorted(due)[:POLL_MAX_PER_RUN]:
        if time.monotonic() >= deadline:
            break
        ev = lineups.setdefault(eid, {'start': start})
        ev['start'] = start
        ev['polled_at'] = _iso(now)
        ev['polls'] = int(ev.get('polls') or 0) + 1
        counts['polls'] += 1
        try:
            body = get(ESPN_SUMMARY.format(comp=comp), {'event': eid.split(':')[-2]})
            players, teams = parse_lineup(body if isinstance(body, dict) else {}, comp, eid.split(':')[-2])
        except Exception:
            counts['poll_errors'] += 1
            continue
        if teams > int(ev.get('teams_confirmed') or 0):
            ev['players'] = {**(ev.get('players') or {}), **players}
            ev['teams_confirmed'] = teams
            ev['confirmed_at'] = _iso(now)          # first observation of this lineup state (pregame by construction)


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
    files = sorted(d.glob('inputs-*.jsonl*'))
    for p in files:
        if p.name[7:15] < cut:
            p.unlink()
    files = sorted(d.glob('inputs-*.jsonl*'))
    total = sum(p.stat().st_size for p in files)
    for p in files:
        if total <= TOTAL_CAP_BYTES or p.name == today:
            break
        total -= p.stat().st_size
        p.unlink()
