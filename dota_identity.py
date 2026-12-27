"""dota_identity.py - platform offer -> DLTV series / team / player, by exact evidence only (FACTS 2026-12-03 section C).

Used by the Dota forecast worker (never on a member request). The grader-owned alias store (SQLite, DATA_DIR/dota/forecast/
aliases.db) is append-only events: 'proven' (an exact proof chain matched), 'conflict' (a stored alias disagreed with the
lineup or with another alias), 'revoked' / 'owner_confirmed' (owner / ops entries). Schema `dota` is only read.

Proof chain for one platform offer (all names compared after dota_history.norm_name: NFKC + casefold + trim):
  1. Event -> DLTV series. A proven stable event id (Underdog match id, PrizePicks game id) names its series first; that series
     must still be listed within SERIES_WINDOW_S of the platform start and both teams must resolve (step 2) to different sides,
     else unmatched. Without one: the upcoming DLTV series starting within SERIES_WINDOW_S of the platform start whose two
     teams both resolve to different sides. Exactly one such series, else ambiguous / none. SERIES_WINDOW_S equals the
     engine's own fixture window (dota_projection_candidate.project, 900 s), so no alias is proven for an offer it refuses.
     Delays: a series already named by its proven event id may be up to MOVED_START_S away ('moved_start' on the fixture).
  2. Team -> DLTV side. A proven stable team id (Underdog team id; PrizePicks captures none) names its DLTV team first; that
     team must be one side of the series and must not contradict an exact name, else that series is no candidate (inside a
     series fixed by a proven event id, the contradiction is a 'conflict' event). Otherwise an exact team name (series team
     name, teams.name or teams.tag) for exactly one side, else the roster core: at least ROSTER_CORE of the platform team's
     listed player names equal nicknames in exactly one side's lineup. A row without a team is unmatched ('team_missing').
  3. Player -> DLTV player: a stored, non-revoked, non-conflicted alias for the platform's stable player id is used first and
     re-checked against that side's lineup in that series. Without an alias: exactly one lineup player of that side whose
     current nickname equals the platform name ('current_nickname'); else exactly one whose past DLTV nicknames include it
     ('dltv_name_history'); else an exact registered pro name or a documented in-game name checked against
     the platform id, team, DLTV id and Steam account on this fixture.
     Name similarity never matches.
Every uniquely resolved event appends 'proven' team / event aliases for its stable ids (kinds 'team', 'event'; players 'player').
Ambiguous at any step = unmatched, counted, never guessed. A name chain that proves a DIFFERENT DLTV player than the stored alias, or two platform players mapping to one DLTV player = unmatched + a 'conflict' event. An aliased player who is
simply absent from this lineup (benched, stand-in) is unmatched for that offer only; the alias is kept.
"""
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone

SERIES_WINDOW_S = 15 * 60      # = dota_projection_candidate.project()'s 900 s fixture window
MOVED_START_S = 3 * 3600      # a delayed match: a series named by a PROVEN event id may be this far from the app's start (never a new proof)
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
        steam = _has(cur, 'players', 'steam_id')
        snaps = _has(cur, 'series_lineup_snapshots')
        listed = _has(cur, 'listed_matches')
        start = 'COALESCE(l.scheduled_at,s.started_at)' if listed else 's.started_at'
        join = ' LEFT JOIN dota.listed_matches l USING(series_id)' if listed else ''
        fmt = 'l.format' if listed else 'NULL'
        cur.execute(f'''SELECT s.series_id,{start},s.started_at,s.scraped_at,s.best_of,{fmt},s.team1_id,s.team1_name,s.team2_id,
            s.team2_name,p.player_id,p.nickname,p.team_id,p.role,{'p.stand_in' if stand else 'NULL'},pl.nickname,{'pl.steam_id' if steam else 'NULL'}
            FROM dota.series s JOIN dota.series_players p USING(series_id){join}
            LEFT JOIN dota.players pl ON pl.player_id=p.player_id
            WHERE s.status='upcoming' AND {start}>now() AND {start}<now()+interval '{int(horizon_days)} days'
            ORDER BY {start},p.slot LIMIT %s''', (limit + 1,))
        rows = cur.fetchall()
        if len(rows) > limit:
            raise ValueError('fixture budget exceeded')
        read_at = datetime.now(timezone.utc).isoformat()
        fixtures = {}
        for (sid, start_at, s_start, scraped, best_of, fmt_, t1, t1n, t2, t2n, pid, nick, tid, role, stand_in, cur_nick, steam_id) in rows:
            f = fixtures.setdefault(sid, {'series_id': sid, 'started_at': ts(start_at).isoformat(),
                                          'series_started_at': ts(s_start).isoformat() if s_start else None,
                                          'observed_at': ts(scraped).isoformat() if scraped else None,
                                          'best_of': best_of or _parse_format(fmt_), 'teams': {1: t1, 2: t2},
                                          'team_names': {1: t1n, 2: t2n}, 'players': [], 'read_at': read_at,
                                          'roster_source': 'series_players', 'roster_basis': 'series.scraped_at (mutable upper bound)'})
            f['players'].append({'player_id': pid, 'nickname': nick, 'current_nickname': cur_nick, 'team_id': tid, 'steam_id': steam_id,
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


def _lineup_key(players):
    return sorted((str(p.get('player_id')), str(p.get('team_id')), p.get('role'), bool(p.get('stand_in')))
                  for p in players if isinstance(p, dict))


def apply_snapshot(f):
    """Roster time: when the LATEST lineup snapshot equals the current lineup (player, team, role, stand-in), the earliest
    snapshot of that latest unbroken run of equal lineups is the verified availability of this lineup (append-only
    observations). Otherwise (no snapshot, or the current lineup was never snapshotted) series.scraped_at stays, labelled a
    mutable upper bound."""
    current = _lineup_key(f['players'])
    snaps = sorted(f.get('snapshots') or [], key=lambda x: ts(x['observed_at']))
    first = None
    for snap in reversed(snaps):
        if _lineup_key(snap['lineup']) != current:
            break
        first = snap
    if first is not None:
        f['observed_at'] = first['observed_at']
        f['roster_source'] = 'series_lineup_snapshots'
        f['roster_basis'] = 'first observation of the latest unbroken run of this exact lineup (player, team, role, stand-in)'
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


def platform_event_key(state):
    """The platform's stable event id (Underdog match id, PrizePicks game id), or None."""
    ids = state.get('ids') or {}
    for k in ('ud_match_id', 'game_id'):
        if ids.get(k) not in (None, ''):
            return str(ids[k])
    return None


def platform_team_key(state):
    """The platform's stable team id (Underdog team id), or None. PrizePicks captures no team id; names are never a key."""
    ids = state.get('ids') or {}
    return str(ids['ud_team_id']) if ids.get('ud_team_id') not in (None, '') else None


# Profile.name (registered pro name, NEVER mutable personaname), verified 2026-12-23
# against https://api.opendota.com/api/players/{account_id} and the DLTV lineup.
# A platform id alone is insufficient. Recheck the exact name, DLTV id and account
# on the actual team at fixture resolution, then journal via the normal proof chain.
# No external calls in the worker or card path.
PRO_NAMES = {
    ('prizepicks', '375635', 'panto'): (12991, 108958769),
    ('underdog', '7ec83db8-07ba-4c90-a9a8-f1cdd56f4cf7', 'aidar'): (42573, 188351504),
}


# 2026-12-26. In-game IDs are a different source from OpenDota's registered
# names above. https://liquipedia.net/dota2/Module%3AIngameID/data maps
# Darklord^, xsvampire (Danial) and CodeX to these exact account numbers.
# https://liquipedia.net/dota2/Chod%CE%A3X lists CodeX as an alternate ID.
# Roster checks: https://api.opendota.com/api/matches/9167479078 and
# https://api.opendota.com/api/matches/9168808664 (2026-12-25).
# Each entry pins one observed board player to (DLTV team, player, Steam).
# This proof is only considered AFTER the fixture and both teams resolve.
ROSTER_ACCOUNTS = {
    ('prizepicks', '355127', 'darklord^'): (8324, 40098, 879017980),
    ('underdog', 'b6ce54f4-4ae2-417d-a1fb-813e1a92bf03', 'darklord^'): (8324, 40098, 879017980),
    ('prizepicks', '362107', 'xsvampire'): (8368, 877, 326327879),
    ('prizepicks', '376351', 'chodσx'): (8374, 40556, 332342615),
}


def _roster_account(proof, team_id, players):
    if not proof or team_id != proof[0]:
        return None
    _, pid, account = proof
    # Duplicate account or player on either side invalidates this evidence.
    hits = [p for p in players if p['player_id'] == pid or str(p.get('steam_id')) == str(account)]
    if (len(hits) == 1 and hits[0]['team_id'] == team_id and hits[0]['player_id'] == pid
            and str(hits[0].get('steam_id')) == str(account)):
        return hits[0]
    return None


def _pro_name(s, lineup):
    proof = PRO_NAMES.get((s['platform'], platform_player_key(s), norm(s['player'])))
    if not proof:
        return None
    pid, account = proof
    hits = [p for p in lineup if p['player_id'] == pid and str(p.get('steam_id')) == str(account)]
    return hits[0] if len(hits) == 1 else None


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


def _side_with_alias(name, listed, f, alias):
    """Step 2 with the stored team alias first: (side, basis, contradiction?)."""
    by_name = _side_of_team(name, listed, f)
    if alias is None:
        return None, 'team_alias_conflicted', False
    if not alias:
        return by_name[0], by_name[1], False
    hit = [s for s in (1, 2) if str(f['teams'][s]) == str(alias['dltv_id'])]
    if len(hit) != 1:
        return None, 'team_alias_not_in_series', False
    if by_name[1] == 'exact_name' and by_name[0] != hit[0]:
        return None, 'team_alias_disagrees', True
    return hit[0], 'stable_team_id_alias', False


def resolve_events(states, fixtures, aliases=None):
    """Platform event -> {'fixture', 'sides': {team name: (side, basis)}, 'basis', 'team_keys', 'event_key'} or
    {'fixture': None, 'reason'}. states: the listed offer states. aliases: {(platform, kind): current_aliases(...)}."""
    aliases = aliases or {}
    by_event = defaultdict(list)
    for s in states:
        by_event[(s['platform'], s['event_id'])].append(s)
    out = {}
    for key, rows in by_event.items():
        platform = key[0]
        start = ts(rows[0]['start_utc'])
        # A matchup label ("Rise") and the corresponding roster ("RISE")
        # can have different capitalization. Use precisely the same comparison
        # as _side_of_team. Keep the original quote and its revision intact.
        spellings = sorted({x for r in rows for x in (r['team'], r['opponent']) if x})
        canonical = {norm(x): x for x in spellings if norm(x)}
        names = sorted(canonical.values())
        if len(names) != 2 or any(norm(r['team']) and norm(r['team']) == norm(r['opponent']) for r in rows):
            out[key] = {'fixture': None, 'reason': 'teams_unknown'}
            continue
        if any(ts(r['start_utc']) != start for r in rows):
            out[key] = {'fixture': None, 'reason': 'event_start_inconsistent'}
            continue
        listed = defaultdict(set)
        team_keys = defaultdict(set)
        for r in rows:
            listed[norm(r['team'])].add(norm(r['player']))
            if norm(r.get('team')) and platform_team_key(r):
                team_keys[canonical[norm(r['team'])]].add(platform_team_key(r))
        event_keys = {platform_event_key(r) for r in rows} - {None}
        if len(event_keys) > 1 or any(len(v) > 1 for v in team_keys.values()) \
                or len({k for v in team_keys.values() for k in v}) < sum(len(v) for v in team_keys.values()):
            out[key] = {'fixture': None, 'reason': 'platform_ids_inconsistent'}
            continue
        tkey = {n: next(iter(team_keys[n])) if team_keys.get(n) else None for n in names}
        talias = aliases.get((platform, 'team'), {})
        ekey = next(iter(event_keys)) if event_keys else None
        ealias = aliases.get((platform, 'event'), {}).get(ekey, False) if ekey else False
        window = [f for f in fixtures if abs((ts(f['started_at']) - start).total_seconds()) <= SERIES_WINDOW_S]

        def sides_in(f):
            # Use a verified nickname in place of the platform spelling, never
            # in addition to it. One player cannot supply two roster-core hits.
            candidates = {n: listed[norm(n)].copy() for n in names}
            for r in rows:
                p = _pro_name(r, f['players'])
                team = canonical.get(norm(r['team']))
                if p and team in candidates and p.get('nickname'):
                    candidates[team].discard(norm(r['player']))
                    candidates[team].add(norm(p['nickname']))
            return {n: _side_with_alias(n, candidates[n], f, talias.get(tkey[n], False) if tkey[n] else False) for n in names}
        base = {'team_keys': tkey, 'event_key': ekey, 'canonical_teams': canonical}
        if ealias is None:
            out[key] = {'fixture': None, 'reason': 'event_alias_conflicted'}
            continue
        if ealias:
            fs = [f for f in window if str(f['series_id']) == str(ealias['dltv_id'])]
            if not fs:                  # the app moved the start before DLTV did (2026-12-17: 16:00 -> 16:30): still the same series
                fs = [{**f, 'moved_start': True} for f in fixtures if str(f['series_id']) == str(ealias['dltv_id'])
                      and abs((ts(f['started_at']) - start).total_seconds()) <= MOVED_START_S]
            if not fs:
                out[key] = {'fixture': None, 'reason': 'event_alias_series_not_listed'}
                continue
            sides = sides_in(fs[0])
            if {v[0] for v in sides.values()} != {1, 2}:
                bad = [n for n in names if sides[n][0] is None]
                out[key] = {'fixture': None, 'reason': sides[bad[0]][1] if bad else 'event_alias_teams_disagree',
                            'conflicts': [(tkey[n], talias[tkey[n]]['dltv_id'], fs[0]['series_id']) for n in bad if sides[n][2]]}
                continue
            out[key] = {**base, 'fixture': fs[0], 'sides': {n: v[:2] for n, v in sides.items()}, 'basis': 'stable_event_id_alias'}
            continue
        cands = []
        for f in window:
            sides = sides_in(f)
            if {v[0] for v in sides.values()} == {1, 2}:
                cands.append((f, {n: v[:2] for n, v in sides.items()}))
        if len(cands) == 1:
            out[key] = {**base, 'fixture': cands[0][0], 'sides': cands[0][1], 'basis': 'proof_chain'}
        else:
            out[key] = {'fixture': None, 'reason': 'ambiguous_series' if cands else 'no_dltv_series'}
    return out


def _load_aliases(con, platforms):
    return {(p, k): current_aliases(con, p, k) for p in platforms for k in ('team', 'event')}


def _record_events(con, events, aliases):
    """Append 'proven' team / event aliases for every uniquely resolved event (only when new), and a 'conflict' for a stored
    team alias that contradicted an exact name inside a series fixed by a proven event id."""
    for (platform, event_id), ev in events.items():
        for team_key, dltv, series in ev.get('conflicts') or ():
            if aliases.get((platform, 'team'), {}).get(team_key, False) is not None:
                add_event(con, platform, 'team', team_key, dltv, 'conflict',
                          {'series_id': series, 'reason': 'team_alias_disagrees', 'platform_event_id': event_id})
        f = ev.get('fixture')
        if f is None:
            continue
        evidence = {'series_id': f['series_id'], 'basis': ev['basis'], 'platform_event_id': event_id}
        todo = [('event', ev['event_key'], f['series_id'])] if ev['event_key'] else []
        todo += [('team', ev['team_keys'][n], f['teams'][side]) for n, (side, _) in ev['sides'].items() if ev['team_keys'].get(n)]
        for kind, pid, dltv in todo:
            prior = aliases.get((platform, kind), {}).get(pid, False)
            if prior is None or (prior and str(prior['dltv_id']) == str(dltv)):
                continue                                    # conflicted (never re-proven by itself) or already proven
            if prior:                                       # cannot happen through resolve_events (alias first); kept explicit
                add_event(con, platform, kind, pid, prior['dltv_id'], 'conflict', {**evidence, 'reason': 'alias_disagrees', 'new': dltv})
                continue
            add_event(con, platform, kind, pid, dltv, 'proven', evidence)


def resolve(states, fixtures, con=None):
    """-> {state_id: result}. result: {'status': 'matched'|'unmatched'|'ambiguous'|'conflict', 'reason', 'fixture',
    'dltv_player_id', 'dltv_team_id', 'tier', 'team_basis', 'event_basis'}. Writes 'proven' / 'conflict' alias events (player,
    team, event) when con is given."""
    platforms = {s['platform'] for s in states}
    ev_aliases = _load_aliases(con, platforms) if con is not None else {}
    events = resolve_events(states, fixtures, ev_aliases)
    aliases = {}
    out = {}
    pending = []
    for s in states:
        sid = s.get('state_id') or s['offer_id']
        ev = events.get((s['platform'], s['event_id'])) or {'fixture': None, 'reason': 'no_event'}
        f = ev['fixture']
        if f is None:
            out[sid] = {'status': 'ambiguous' if ev['reason'] == 'ambiguous_series' else 'unmatched', 'reason': ev['reason']}
            continue
        sides = ev['sides']
        team = ev['canonical_teams'].get(norm(s.get('team')))
        if not team or team not in sides or sides[team][0] is None:
            out[sid] = {'status': 'unmatched', 'reason': 'team_missing', 'series_id': f['series_id']}
            continue
        side, basis = sides[team]
        team_id = f['teams'][side]
        lineup = [p for p in f['players'] if p['team_id'] == team_id]
        n = norm(s['player'])
        current = [p for p in lineup if n and n in {norm(p['nickname']), norm(p.get('current_nickname'))}]
        past = [p for p in lineup if n and n in set(p.get('past_nicknames') or ())]
        pro = _pro_name(s, lineup)
        key = platform_player_key(s)
        proof = ROSTER_ACCOUNTS.get((s['platform'], key, n))
        roster = _roster_account(proof, team_id, f['players'])
        if len(current) == 1:
            by_name, tier = current[0], 'current_nickname'
        elif len(current) > 1:
            by_name, tier = None, 'two_lineup_players_same_name'
        elif len(past) == 1:
            by_name, tier = past[0], 'dltv_name_history'
        elif not past and pro:
            by_name, tier = pro, 'registered_pro_name'
        elif not past and roster:
            by_name, tier = roster, 'roster_account'
        else:
            by_name, tier = None, 'ambiguous_name_history' if len(past) > 1 else 'name_not_in_lineup'
        if con is not None and s['platform'] not in aliases:
            aliases[s['platform']] = current_aliases(con, s['platform'])
        alias = (aliases.get(s['platform']) or {}).get(key, False)
        base = {'fixture': f, 'dltv_team_id': team_id, 'team_basis': basis, 'platform_player_key': key,
                'series_id': f['series_id'], 'event_basis': ev['basis']}
        if pro and (by_name is None or by_name['player_id'] != pro['player_id']):
            out[sid] = {**base, 'status': 'conflict', 'reason': 'registered_name_disagrees'}
            continue
        if alias is None:                                   # a conflicted / revoked alias: never guessed again by name
            out[sid] = {**base, 'status': 'conflict', 'reason': 'alias_conflicted_or_revoked'}
            continue
        prior_roster = alias and alias['evidence'].get('tier') == 'roster_account'
        if (proof or prior_roster) and not roster:
            out[sid] = {**base, 'status': 'unmatched', 'reason': 'roster_account_unverified'}
            continue
        if roster and (by_name is None or by_name['player_id'] != roster['player_id']):
            out[sid] = {**base, 'status': 'conflict', 'reason': 'roster_account_disagrees'}
            # A positive contradiction must reach card readers as well. A
            # missing account or ambiguous lineup alone cannot revoke a proof.
            if prior_roster and tier == 'current_nickname':
                pending.append(('conflict', s, key, alias['dltv_id'],
                                {'series_id': f['series_id'], 'reason': 'roster_account_disagrees',
                                 'name_match': by_name['player_id']}))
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
        _record_events(con, events, ev_aliases)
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
