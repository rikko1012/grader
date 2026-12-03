"""dota_identity.py - platform offer -> DLTV series / team / player, by exact evidence only (FACTS 2026-12-03 section C).

Used by the Dota forecast worker (never on a member request). The grader-owned alias store (SQLite, DATA_DIR/dota/forecast/
aliases.db) is append-only events: 'proven' (an exact proof chain matched), 'conflict' (a stored alias disagreed with the
lineup or with another alias), 'revoked' / 'owner_confirmed' (owner / ops entries). Schema `dota` is only read.

Proof chain for one platform offer (all names compared after dota_history.norm_name: NFKC + casefold + trim):
  1. Event -> DLTV series: an upcoming DLTV series starting within SERIES_WINDOW_S of the platform start whose two teams
     both resolve (step 2) to different sides. Exactly one such series, else ambiguous / none.
  2. Team -> DLTV side: an exact team name (series team name, teams.name or teams.tag) for exactly one side, else the roster
     core: at least ROSTER_CORE of the platform team's listed player names equal nicknames in exactly one side's lineup.
  3. Player -> DLTV player: a stored, non-revoked, non-conflicted alias for the platform's stable player id is used first and
     re-checked against that side's lineup in that series. Without an alias: exactly one lineup player of that side whose
     current nickname equals the platform name ('current_nickname'); else exactly one whose past DLTV nicknames include it
     ('dltv_name_history'). Name similarity never matches.
Ambiguous at any step = unmatched, counted, never guessed. A name chain that proves a DIFFERENT DLTV player than the stored alias, or two platform players mapping to one DLTV player = unmatched + a 'conflict' event. An aliased player who is
simply absent from this lineup (benched, stand-in) is unmatched for that offer only; the alias is kept.
"""
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone

SERIES_WINDOW_S = 30 * 60
ROSTER_CORE = 3

ALIAS_SCHEMA = '''
CREATE TABLE IF NOT EXISTS alias_events(id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT NOT NULL, kind TEXT NOT NULL,
    platform_id TEXT NOT NULL, dltv_id TEXT, event TEXT NOT NULL, evidence TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS alias_key ON alias_events(platform, kind, platform_id);
CREATE TRIGGER IF NOT EXISTS alias_events_no_update BEFORE UPDATE ON alias_events BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER IF NOT EXISTS alias_events_no_delete BEFORE DELETE ON alias_events BEGIN SELECT RAISE(ABORT, 'append-only'); END;
'''


def norm(name):
    from dota_history import norm_name
    return norm_name(name)


def ts(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    return datetime.fromisoformat(str(value).replace('Z', '+00:00')).astimezone(timezone.utc)


# ------------------------------------------------------------------------------------------------------------ DLTV reads

def _has(cur, table, column=None):
    if column is None:
        cur.execute("SELECT to_regclass(%s) IS NOT NULL", ('dota.' + table,))
        return bool(cur.fetchone()[0])
    cur.execute("SELECT 1 FROM information_schema.columns WHERE table_schema='dota' AND table_name=%s AND column_name=%s",
                (table, column))
    return cur.fetchone() is not None


def load_fixtures(con, horizon_days=7, limit=4000):
    """Upcoming DLTV series (start after now, within horizon) with both team names, the lineup (series_players, roles,
    stand-in flag when the column exists), current players.nickname, teams.name / tag, every past DLTV nickname of each
    lineup player (game_players), and the latest lineup snapshot (series_lineup_snapshots, when the table exists).
    Read-only; optional tables and columns are detected and skipped cleanly."""
    with con.cursor() as cur:
        stand = _has(cur, 'series_players', 'stand_in')
        snaps = _has(cur, 'series_lineup_snapshots')
        listed = _has(cur, 'listed_matches')
        start = 'COALESCE(l.scheduled_at,s.started_at)' if listed else 's.started_at'
        join = ' LEFT JOIN dota.listed_matches l USING(series_id)' if listed else ''
        fmt = 'l.format' if listed else 'NULL'
        cur.execute(f'''SELECT s.series_id,{start},s.started_at,s.scraped_at,s.best_of,{fmt},s.team1_id,s.team1_name,s.team2_id,
            s.team2_name,p.player_id,p.nickname,p.team_id,p.role,{'p.stand_in' if stand else 'NULL'},pl.nickname
            FROM dota.series s JOIN dota.series_players p USING(series_id){join}
            LEFT JOIN dota.players pl ON pl.player_id=p.player_id
            WHERE s.status='upcoming' AND {start}>now() AND {start}<now()+interval '{int(horizon_days)} days'
            ORDER BY {start},p.slot LIMIT %s''', (limit + 1,))
        rows = cur.fetchall()
        if len(rows) > limit:
            raise ValueError('fixture budget exceeded')
        read_at = datetime.now(timezone.utc).isoformat()
        fixtures = {}
        for (sid, start_at, s_start, scraped, best_of, fmt_, t1, t1n, t2, t2n, pid, nick, tid, role, stand_in, cur_nick) in rows:
            f = fixtures.setdefault(sid, {'series_id': sid, 'started_at': ts(start_at).isoformat(),
                                          'series_started_at': ts(s_start).isoformat() if s_start else None,
                                          'observed_at': ts(scraped).isoformat() if scraped else None,
                                          'best_of': best_of or _parse_format(fmt_), 'teams': {1: t1, 2: t2},
                                          'team_names': {1: t1n, 2: t2n}, 'players': [], 'read_at': read_at,
                                          'roster_source': 'series_players', 'roster_basis': 'series.scraped_at (mutable upper bound)'})
            f['players'].append({'player_id': pid, 'nickname': nick, 'current_nickname': cur_nick, 'team_id': tid,
                                 'role': role, 'stand_in': stand_in})
        team_ids = {t for f in fixtures.values() for t in f['teams'].values() if t is not None}
        teams = {}
        if team_ids and _has(cur, 'teams'):
            cur.execute('SELECT team_id,name,tag FROM dota.teams WHERE team_id = ANY(%s)', (list(team_ids),))
            teams = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
        player_ids = sorted({p['player_id'] for f in fixtures.values() for p in f['players'] if p['player_id'] is not None})
        history = defaultdict(set)
        if player_ids:
            cur.execute('SELECT DISTINCT player_id,nickname FROM dota.game_players WHERE player_id = ANY(%s) AND nickname IS NOT NULL',
                        (player_ids,))
            for pid, nick in cur.fetchall():
                history[pid].add(norm(nick))
        if snaps and fixtures:
            cur.execute('''SELECT series_id,observed_at,lineup FROM dota.series_lineup_snapshots
                WHERE series_id = ANY(%s) AND observed_at<=now() ORDER BY observed_at''', (list(fixtures),))
            for sid, observed, lineup in cur.fetchall():
                f = fixtures.get(sid)
                if f is not None:
                    f.setdefault('snapshots', []).append({'observed_at': ts(observed).isoformat(),
                                                         'lineup': lineup if isinstance(lineup, list) else json.loads(lineup)})
    for f in fixtures.values():
        for side in (1, 2):
            name, tag = teams.get(f['teams'][side], (None, None))
            f.setdefault('team_aliases', {})[side] = sorted({norm(x) for x in (f['team_names'][side], name, tag) if x} - {''})
        for p in f['players']:
            p['past_nicknames'] = sorted(history.get(p['player_id'], ()))
        apply_snapshot(f)
    return list(fixtures.values())


def _parse_format(text):
    import re
    m = re.search(r'bo\s*([1-5])', text or '', re.I)
    return int(m[1]) if m else None


def apply_snapshot(f):
    """Roster time: the first lineup snapshot whose players equal the current lineup is the verified availability of that
    lineup (append-only, first observation). Without one, series.scraped_at stays, labelled a mutable upper bound."""
    current = sorted((p['player_id'], p['team_id']) for p in f['players'])
    for snap in f.get('snapshots') or []:
        lineup = sorted((p.get('player_id'), p.get('team_id')) for p in snap['lineup'] if isinstance(p, dict))
        if lineup == current:
            f['observed_at'] = snap['observed_at']
            f['roster_source'] = 'series_lineup_snapshots'
            f['roster_basis'] = 'first observation of this exact lineup'
            break
    f.pop('snapshots', None)


# ------------------------------------------------------------------------------------------------------------ alias store

def aliases_db():
    from dota_capture import connect
    return connect('aliases.db', ALIAS_SCHEMA)


def current_aliases(con, platform, kind='player'):
    """platform_id -> {'dltv_id', 'event', 'evidence'} of the latest event per key; 'conflict' / 'revoked' keys map to None."""
    out = {}
    for pid, dltv, event, evidence in con.execute(
            'SELECT platform_id,dltv_id,event,evidence FROM alias_events WHERE platform=? AND kind=? ORDER BY id',
            (platform, kind)):
        out[pid] = None if event in ('conflict', 'revoked') else {'dltv_id': dltv, 'event': event, 'evidence': json.loads(evidence)}
    return out


def add_event(con, platform, kind, platform_id, dltv_id, event, evidence):
    with con:
        con.execute('INSERT INTO alias_events(platform,kind,platform_id,dltv_id,event,evidence,at) VALUES(?,?,?,?,?,?,?)',
                    (platform, kind, str(platform_id), None if dltv_id is None else str(dltv_id), event,
                     json.dumps(evidence, sort_keys=True, default=str), datetime.now(timezone.utc).isoformat()))


# ------------------------------------------------------------------------------------------------------------ resolution

def platform_player_key(state):
    """The platform's stable player id: Underdog player uuid, PrizePicks new_player id."""
    ids = state.get('ids') or {}
    return str(ids.get('ud_player_id') or ids.get('pp_player_id') or state['player_id'])


def _side_of_team(name, listed, f):
    """(side, basis) for one platform team inside fixture f, or (None, reason)."""
    n = norm(name)
    exact = [s for s in (1, 2) if n and n in f['team_aliases'][s]]
    if len(exact) == 1:
        return exact[0], 'exact_name'
    hits = []
    for s in (1, 2):
        lineup = set()
        for p in f['players']:
            if p['team_id'] == f['teams'][s]:
                lineup |= {norm(p['nickname']), norm(p.get('current_nickname'))} - {''}
        hits.append((s, len(listed & lineup)))
    ok = [s for s, k in hits if k >= ROSTER_CORE]
    if len(ok) == 1:
        return ok[0], f'roster_core_{dict(hits)[ok[0]]}'
    return None, 'ambiguous_team' if len(ok) > 1 else 'team_unresolved'


def resolve_events(states, fixtures):
    """Platform event -> (fixture, {team name: (side, basis)}) or a reason. states: the listed offer states."""
    by_event = defaultdict(list)
    for s in states:
        by_event[(s['platform'], s['event_id'])].append(s)
    out = {}
    for key, rows in by_event.items():
        start = ts(rows[0]['start_utc'])
        names = sorted({x for r in rows for x in (r['team'], r['opponent']) if x})
        listed = defaultdict(set)
        for r in rows:
            listed[norm(r['team'])].add(norm(r['player']))
        if len(names) != 2:
            out[key] = (None, 'teams_unknown')
            continue
        cands = []
        for f in fixtures:
            if abs((ts(f['started_at']) - start).total_seconds()) > SERIES_WINDOW_S:
                continue
            sides = {n: _side_of_team(n, listed[norm(n)], f) for n in names}
            if {v[0] for v in sides.values()} == {1, 2}:
                cands.append((f, sides))
        if len(cands) == 1:
            out[key] = cands[0]
        else:
            out[key] = (None, 'ambiguous_series' if cands else 'no_dltv_series')
    return out


def resolve(states, fixtures, con=None):
    """-> {state_id: result}. result: {'status': 'matched'|'unmatched'|'ambiguous'|'conflict', 'reason', 'fixture',
    'dltv_player_id', 'dltv_team_id', 'tier', 'team_basis'}. Writes 'proven' / 'conflict' alias events when con is given."""
    events = resolve_events(states, fixtures)
    aliases = {}
    out = {}
    pending = []
    for s in states:
        sid = s.get('state_id') or s['offer_id']
        f, sides = events.get((s['platform'], s['event_id']), (None, 'no_event'))
        if f is None:
            out[sid] = {'status': 'ambiguous' if sides in ('ambiguous_series',) else 'unmatched', 'reason': sides}
            continue
        side, basis = sides[s['team']]
        team_id = f['teams'][side]
        lineup = [p for p in f['players'] if p['team_id'] == team_id]
        n = norm(s['player'])
        current = [p for p in lineup if n and n in {norm(p['nickname']), norm(p.get('current_nickname'))}]
        past = [p for p in lineup if n and n in set(p.get('past_nicknames') or ())]
        if len(current) == 1:
            by_name, tier = current[0], 'current_nickname'
        elif len(current) > 1:
            by_name, tier = None, 'two_lineup_players_same_name'
        elif len(past) == 1:
            by_name, tier = past[0], 'dltv_name_history'
        else:
            by_name, tier = None, 'ambiguous_name_history' if len(past) > 1 else 'name_not_in_lineup'
        key = platform_player_key(s)
        if con is not None and s['platform'] not in aliases:
            aliases[s['platform']] = current_aliases(con, s['platform'])
        alias = (aliases.get(s['platform']) or {}).get(key, False)
        base = {'fixture': f, 'dltv_team_id': team_id, 'team_basis': basis, 'platform_player_key': key,
                'series_id': f['series_id']}
        if alias is None:                                   # a conflicted / revoked alias: never guessed again by name
            out[sid] = {**base, 'status': 'conflict', 'reason': 'alias_conflicted_or_revoked'}
            continue
        if alias:
            hit = [p for p in lineup if str(p['player_id']) == str(alias['dltv_id'])]
            if by_name is not None and str(by_name['player_id']) != str(alias['dltv_id']):
                # positive contradiction: the name chain proves a DIFFERENT DLTV player for this stable id
                out[sid] = {**base, 'status': 'conflict', 'reason': 'alias_disagrees_with_name_chain'}
                pending.append(('conflict', s, key, alias['dltv_id'], {'series_id': f['series_id'], 'reason': 'alias_disagrees_with_name_chain',
                                                                        'name_match': by_name['player_id']}))
                continue
            if len(hit) != 1:
                # the aliased player is simply not in this lineup (benched, stand-in day): unmatched this time, alias kept
                out[sid] = {**base, 'status': 'unmatched', 'reason': 'alias_player_not_in_lineup'}
                continue
            out[sid] = {**base, 'status': 'matched', 'reason': 'stable_id_alias', 'tier': 'alias:' + alias['event'],
                        'dltv_player_id': hit[0]['player_id'], 'stand_in': hit[0].get('stand_in')}
            continue
        if by_name is None:
            out[sid] = {**base, 'status': 'ambiguous' if tier.startswith(('two_', 'ambiguous')) else 'unmatched', 'reason': tier}
            continue
        out[sid] = {**base, 'status': 'matched', 'reason': 'proof_chain', 'tier': tier,
                    'dltv_player_id': by_name['player_id'], 'stand_in': by_name.get('stand_in')}
        pending.append(('proven', s, key, by_name['player_id'], {'series_id': f['series_id'], 'tier': tier, 'team_basis': basis,
                                                                 'platform_event_id': s['event_id'], 'name': s['player']}))
    # Two platform players of one event resolved to one DLTV player: both unmatched, conflict recorded.
    seen = defaultdict(set)
    for s in states:
        r = out.get(s.get('state_id') or s['offer_id'])
        if r and r['status'] == 'matched':
            seen[(s['platform'], s['event_id'], r['dltv_player_id'])].add(r['platform_player_key'])
    clash = {k for k, v in seen.items() if len(v) > 1}
    for s in states:
        sid = s.get('state_id') or s['offer_id']
        r = out.get(sid)
        if r and r['status'] == 'matched' and (s['platform'], s['event_id'], r['dltv_player_id']) in clash:
            out[sid] = {**r, 'status': 'conflict', 'reason': 'two_platform_players_one_dltv_player'}
            pending.append(('conflict', s, r['platform_player_key'], r['dltv_player_id'],
                            {'series_id': r['series_id'], 'reason': 'two_platform_players_one_dltv_player'}))
    if con is not None:
        known = {p: current_aliases(con, p) for p in {s['platform'] for s in states}}
        done = set()
        for event, s, key, dltv, evidence in pending:
            prior = known.get(s['platform'], {}).get(key, False)
            k = (event, s['platform'], key)
            if k in done:
                continue
            if event == 'proven' and prior and str(prior['dltv_id']) == str(dltv):
                continue                                    # already proven: nothing new to append
            if event == 'proven' and any(x[0] == 'conflict' and x[2] == key and x[1]['platform'] == s['platform'] for x in pending):
                continue
            if event == 'conflict' and prior is None:
                continue                                    # already marked
            add_event(con, s['platform'], 'player', key, dltv, event, evidence)
            done.add(k)
    return out


def summary(results):
    c = Counter()
    for r in results.values():
        c[(r['status'], r.get('reason'))] += 1
    return {f'{a}:{b}': n for (a, b), n in sorted(c.items(), key=lambda x: str(x[0]))}
