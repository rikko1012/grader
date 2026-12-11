"""dota_map3.py - PrizePicks Dota "MAP 3 Kills" SHADOW forecasts (dota-map3-1). Research only: never a letter, a stake, a Lean
or a slip, never read by a member page (release_allowed is always False).

Why a separate cohort: the live engine cohort (dota-lane-2) forecasts every listed Dota kills line but never a MAP 3 line
(DOTA-REL-1 coverage, 2026-12-11: prizepicks|kills|maps_3 seen 654, selected 0). PrizePicks lists MAP 3 as its OWN game: a
separate PrizePicks game id whose start is the expected map-3 start (about 2 h after the series start, moved while the series
runs). The read-only join of 2026-12-11 (dota.prop_line_snapshots x dota.series / dota.games, 365 MAP 3 projections matched to
one DLTV series) found 10 first seen before the series started, 55 during map 1, 235 during map 2 and 65 after map 2 ended;
the series played a map 3 in 150 of the 360 finished ones. The worker's identity chain (900 s series window, upcoming series
only) therefore never matches a MAP 3 offer, and a "made before the series start" rule would select almost none.

What this cohort forecasts, and when:
- Information: ONLY what was available before the SERIES started (inputs_as_of = min(made_at, series start) - 1 s): the
  engine's History.before() on maps available before that instant, the own series excluded. Nothing about maps 1-2 of the
  same series (score, kills, draft, duration) is ever read. The PrizePicks line itself may have been set with that
  in-play knowledge; the forecast does not have it (registered limitation, MAP3_EVAL_PROTOCOL.md).
- Eligibility: made before the offer's listed start AND before map 3 of the series has started (DLTV has no map-3 game row
  yet). At settlement, a forecast made at or after map 3's own DLTV start is 'void_started_before_made_at' (never scored).
- Model: the live engine artifact's per-map kills rate (dota_projection_fit.predict_map: no map-number input, the same
  rate for every map), the engine's Poisson-PIT residual bootstrap over out-of-sample (series, player) groups COMPLETE ON MAP 3
  (so the spread comes from maps 3 that were actually played), tilted to that per-map mean (the engine's unbiased-mean rule).
  Probabilities are conditional on map 3 being played; p_void = 1 - the engine's map-played probability, reported apart.
- Identity (exact only, no fuzzy join, no alias write): the PrizePicks stable player id -> its stored, proven alias
  (aliases.db, opened READ-ONLY) or, without one, exactly one lineup player whose current or past DLTV nickname equals the
  offer name; the DLTV series must start between SERIES_LOOKBACK_S before and SERIES_AHEAD_S after the listed map-3 start,
  be upcoming or live, and the offer's team must be the player's side by an exact team name (or the opponent's exact name, or
  >= 3 of that team's listed players in the side's lineup). Anything else is unmatched / ambiguous / conflict and counted.
- Settlement: gradecore.dota_settlement.status, unchanged. An unplayed map 3 is state 'void_map_not_played'; PrizePicks'
  rule for it is UNKNOWN (no esports page on the web), so the leg is 'unknown_rule': counted, never a win or a loss.

Comparators frozen in each body (never a forecast, never shown): C0 = 0.5 (the line-anchored baseline: the line read as the
market median gives P(over | decided) = 0.5 at a half line) and C1 = Poisson(the player's mean kills over the last 10 maps
available before inputs_as_of) at the line.

The worker (dota_forecast_worker) imports this module only when SCOUT_DOTA_MAP3_SHADOW=1 (default off) and writes to its own
append-only journal map3.db. Off: never imported, nothing read or written.
"""
import hashlib
import json
import math
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

FLAG = 'SCOUT_DOTA_MAP3_SHADOW'
VERSION = 'dota-map3-1'
SCOPE = [3]
JOURNAL = 'map3.db'
SERIES_LOOKBACK_S = 8 * 3600       # the listed map-3 start lies at most this long after the series start (observed 0.9-4 h)
SERIES_AHEAD_S = 15 * 60           # ... and the series never starts more than this after it (the worker's fixture window)
ROSTER_CORE = 3
C1_MAPS = 10
MIN_SAMPLE_MAPS = 5
SETTINGS = {'rate': 'engine per-map kills rate (predict_map, no map-number input)',
            'residuals': 'engine Poisson-PIT bootstrap over out-of-sample groups complete on map 3, role pool when >= 10 series',
            'tilt': 'exponential tilt to the per-map rate', 'inputs_as_of': 'min(made_at, series start) - 1 s',
            'eligibility': 'made before the listed start and before map 3 started (DLTV game row)',
            'identity': 'stable player alias (read-only) or exact DLTV nickname; series start within [start - 8 h, start + 15 min]',
            'void': '1 - engine map-played probability for map 3', 'c1': 'Poisson(last 10 maps kills mean)', 'c0': 0.5}
BASE = Path(__file__).resolve().parent
# gradecore/dota_protocol/MAP3_EVAL_PROTOCOL.md (DOTA-M3-1), registered 2026-12-11 before any map-3 forecast existed.
PROTOCOL = 'DOTA-M3-1'
PROTOCOL_SHA256 = 'dc88f18df540946033bd781be0de866b96fd67f3fbc0718fc8f34b7050ad550e'


def enabled():
    return os.environ.get(FLAG) == '1'


def model_version(engine_version):
    """dota-map3-1 + sha256 of this module, the engine's model version and SETTINGS: any change starts a new map-3 cohort."""
    h = hashlib.sha256()
    h.update((BASE / 'dota_map3.py').read_bytes().replace(b'\r\n', b'\n'))
    h.update(str(engine_version).encode())
    h.update(json.dumps(SETTINGS, sort_keys=True).encode())
    return f'{VERSION}+{h.hexdigest()[:12]}'


def ts(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    t = datetime.fromisoformat(str(value).replace('Z', '+00:00').replace(' ', 'T'))
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def is_map3(state):
    from dota_history import scope_numbers
    return scope_numbers(str(state.get('scope') or state.get('stat') or '')) == SCOPE


def supported(state):
    """-> None when this cohort forecasts the offer state, else the exclusion reason."""
    from dota_projection_candidate import stat_key
    if not is_map3(state):
        return 'not_map3'
    if stat_key(str(state.get('stat') or '')) != 'kills':
        return 'map3_stat_not_kills'
    if state.get('variant', 'standard') != 'standard':
        return 'adjusted_line_not_forecast'
    sides = state.get('sides') or {}
    if not any((sides.get(s) or {}).get('offered') for s in ('over', 'under')):
        return 'no_side_offered'
    return None


# ------------------------------------------------------------------------------------------------------------ fixtures (read-only)

def read_fixtures(con, lookback_h=8, ahead_h=48, limit=4000):
    """Upcoming AND live DLTV series started at most lookback_h ago (dota_identity.load_fixtures reads upcoming ones only),
    with the lineup, current and past nicknames, team names / tags and how many maps DLTV has already recorded for the
    series ('maps_started'). Read-only (the caller passes a forced read-only session)."""
    import dota_identity as di
    with con.cursor() as cur:
        stand = di._has(cur, 'series_players', 'stand_in')
        cur.execute(f'''SELECT s.series_id,s.started_at,s.status,s.scraped_at,s.best_of,s.team1_id,s.team1_name,s.team2_id,
            s.team2_name,p.player_id,p.nickname,p.team_id,p.role,{'p.stand_in' if stand else 'NULL'},pl.nickname
            FROM dota.series s JOIN dota.series_players p USING(series_id)
            LEFT JOIN dota.players pl ON pl.player_id=p.player_id
            WHERE s.status IN ('upcoming','live') AND s.started_at IS NOT NULL
              AND s.started_at > now()-interval '{int(lookback_h)} hours' AND s.started_at < now()+interval '{int(ahead_h)} hours'
            ORDER BY s.started_at,p.slot LIMIT %s''', (limit + 1,))
        rows = cur.fetchall()
        if len(rows) > limit:
            raise ValueError('map-3 fixture budget exceeded')
        read_at = datetime.now(timezone.utc).isoformat()
        fixtures = {}
        for (sid, start, status, scraped, best_of, t1, t1n, t2, t2n, pid, nick, tid, role, stand_in, cur_nick) in rows:
            f = fixtures.setdefault(sid, {'series_id': sid, 'started_at': ts(start).isoformat(), 'series_started_at': ts(start).isoformat(),
                                          'status': status, 'observed_at': ts(scraped).isoformat() if scraped else read_at,
                                          'best_of': best_of, 'teams': {1: t1, 2: t2}, 'team_names': {1: t1n, 2: t2n},
                                          'players': [], 'read_at': read_at, 'roster_source': 'series_players',
                                          'roster_basis': 'series.scraped_at (mutable upper bound)'})
            f['players'].append({'player_id': pid, 'nickname': nick, 'current_nickname': cur_nick, 'team_id': tid,
                                 'role': role, 'stand_in': stand_in})
        if not fixtures:
            return []
        team_ids = sorted({t for f in fixtures.values() for t in f['teams'].values() if t is not None})
        teams = {}
        if team_ids:
            cur.execute('SELECT team_id,name,tag FROM dota.teams WHERE team_id = ANY(%s)', (team_ids,))
            teams = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
        pids = sorted({p['player_id'] for f in fixtures.values() for p in f['players'] if p['player_id'] is not None})
        past = {}
        if pids:
            cur.execute('SELECT DISTINCT player_id,nickname FROM dota.game_players WHERE player_id = ANY(%s) AND nickname IS NOT NULL',
                        (pids,))
            for pid, nick in cur.fetchall():
                past.setdefault(pid, set()).add(di.norm(nick))
        cur.execute('SELECT series_id,max(number) FROM dota.games WHERE series_id = ANY(%s) GROUP BY series_id', (list(fixtures),))
        started = dict(cur.fetchall())
    for f in fixtures.values():
        f['maps_started'] = int(started.get(f['series_id']) or 0)
        for side in (1, 2):
            name, tag = teams.get(f['teams'][side], (None, None))
            f.setdefault('team_aliases', {})[side] = sorted({di.norm(x) for x in (f['team_names'][side], name, tag) if x} - {''})
        for p in f['players']:
            p['past_nicknames'] = sorted(past.get(p['player_id'], ()))
    return list(fixtures.values())


def read_aliases(path):
    """{platform: {platform player key: alias or None}} from the worker's alias store, opened READ-ONLY (mode=ro): this cohort
    never appends an alias event. A missing store = no aliases."""
    import dota_identity as di
    p = Path(path)
    if not p.exists():
        return {}
    con = sqlite3.connect(f'file:{p.as_posix()}?mode=ro', uri=True, timeout=5)
    try:
        platforms = [r[0] for r in con.execute("SELECT DISTINCT platform FROM alias_events WHERE kind='player'")]
        return {pl: di.current_aliases(con, pl) for pl in platforms}
    finally:
        con.close()


# ------------------------------------------------------------------------------------------------------------ identity

def _series_start(f):
    return ts(f.get('series_started_at') or f['started_at'])


def _side(f, team_id):
    return 1 if team_id == f['teams'][1] else 2 if team_id == f['teams'][2] else None


def resolve(states, fixtures, aliases):
    """-> {state_id: result} (same keys as dota_identity.resolve). Exact evidence only; never writes."""
    import dota_identity as di
    from collections import defaultdict
    listed_names = defaultdict(set)
    for s in states:
        listed_names[(s['platform'], s['event_id'], di.norm(s.get('team')))].add(di.norm(s.get('player')))
    out = {}
    for s in states:
        sid = s.get('state_id') or s['offer_id']
        start = ts(s['start_utc'])
        cands = [f for f in fixtures if -SERIES_AHEAD_S <= (start - _series_start(f)).total_seconds() <= SERIES_LOOKBACK_S]
        key = di.platform_player_key(s)
        alias = (aliases.get(s['platform']) or {}).get(key, False)
        base = {'platform_player_key': key}
        if alias is None:
            out[sid] = {**base, 'status': 'conflict', 'reason': 'alias_conflicted_or_revoked'}
            continue
        if not cands:
            out[sid] = {**base, 'status': 'unmatched', 'reason': 'no_dltv_series'}
            continue
        n = di.norm(s.get('player'))
        hits = []
        for f in cands:
            if alias:
                ps, tier = [p for p in f['players'] if str(p['player_id']) == str(alias['dltv_id'])], 'alias:' + alias['event']
            else:
                ps = [p for p in f['players'] if n and n in {di.norm(p.get('nickname')), di.norm(p.get('current_nickname'))}]
                tier = 'current_nickname'
                if not ps:
                    ps, tier = [p for p in f['players'] if n and n in set(p.get('past_nicknames') or ())], 'dltv_name_history'
            if len(ps) > 1:
                hits.append((f, None, None, 'two_lineup_players_same_name', None))
                continue
            if len(ps) != 1:
                continue
            p = ps[0]
            side = _side(f, p['team_id'])
            if side is None:
                continue
            team, opp = di.norm(s.get('team')), di.norm(s.get('opponent'))
            if team and team in f['team_aliases'][side]:
                basis = 'exact_name'
            elif opp and opp in f['team_aliases'][3 - side]:
                basis = 'exact_opponent_name'
            else:
                lineup = {x for q in f['players'] if q['team_id'] == p['team_id']
                          for x in (di.norm(q.get('nickname')), di.norm(q.get('current_nickname'))) if x}
                core = len(listed_names[(s['platform'], s['event_id'], team)] & lineup)
                if core < ROSTER_CORE:
                    continue
                basis = 'roster_core'
            hits.append((f, p, side, tier, basis))
        good = [h for h in hits if h[1] is not None]
        if len(hits) == 1 and good:
            f, p, side, tier, basis = good[0]
            out[sid] = {**base, 'status': 'matched', 'reason': 'map3_chain', 'fixture': f, 'series_id': f['series_id'],
                        'dltv_player_id': p['player_id'], 'dltv_team_id': p['team_id'], 'tier': tier, 'team_basis': basis,
                        'stand_in': p.get('stand_in'), 'event_basis': 'map3_series_window'}
        elif hits:
            out[sid] = {**base, 'status': 'ambiguous', 'reason': hits[0][3] if len(hits) == 1 else 'ambiguous_series'}
        else:
            out[sid] = {**base, 'status': 'unmatched', 'reason': 'player_not_in_lineup'}
    # two platform players of one event resolved to one DLTV player: both conflict (as the worker's chain)
    seen = defaultdict(set)
    for s in states:
        r = out[s.get('state_id') or s['offer_id']]
        if r['status'] == 'matched':
            seen[(s['platform'], s['event_id'], r['dltv_player_id'])].add(r['platform_player_key'])
    for s in states:
        sid = s.get('state_id') or s['offer_id']
        r = out[sid]
        if r['status'] == 'matched' and len(seen[(s['platform'], s['event_id'], r['dltv_player_id'])]) > 1:
            out[sid] = {**r, 'status': 'conflict', 'reason': 'two_platform_players_one_dltv_player'}
    return out


# ------------------------------------------------------------------------------------------------------------ model

def pmf_for(bundle, facts, maps=SCOPE, column=0):
    """(pmf, base per-map rate, residual series, pool) - the arithmetic of dota_projection_fit.distribution for one scope
    and one stat column, kept as a PMF so several lines can be read from one bootstrap (walk-forward). Raises like it."""
    from dota_projection_fit import residual_groups, bootstrap, predict_map, MIN_RESIDUAL_SERIES
    from dota_projection import timestamp
    art = bundle['artifact']
    if timestamp(facts['as_of']) <= timestamp(art['trained_through']):
        raise ValueError('model trained after forecast')
    complete, pool = residual_groups(bundle['residuals'], facts['as_of'], maps, facts.get('values', {}).get('role'),
                                     art['training_series'])
    series_n = len({g[maps[0]]['series_id'] for g in complete})
    if series_n < MIN_RESIDUAL_SERIES:
        raise ValueError('too few complete out-of-sample series for uncertainty')
    base = predict_map(art, facts)
    pmf, series_n = bootstrap(base, complete, maps, (column,))
    return pmf, base[column], series_n, pool


def c1(rows, line, n=C1_MAPS):
    """C1 = Poisson(mean kills of the last n maps of rows) at the line (rows: History.before, most recent first)."""
    ks = [r['kills'] for r in rows if isinstance(r.get('kills'), (int, float))][:n]
    if not ks:
        return {'n': 0, 'mean': None, 'p_over': None, 'p_under': None, 'p_push': None}
    mu = max(sum(ks) / len(ks), 1e-6)
    cdf = lambda k: sum(math.exp(i * math.log(mu) - mu - math.lgamma(i + 1)) for i in range(int(k) + 1)) if k >= 0 else 0.0
    line = float(line)
    if line == int(line):
        under, push = cdf(line - 1), cdf(line) - cdf(line - 1)
    else:
        under, push = cdf(math.floor(line)), 0.0
    under, push = min(max(under, 0.0), 1.0), min(max(push, 0.0), 1.0)
    return {'n': len(ks), 'mean': mu, 'p_over': max(0.0, 1 - under - push), 'p_under': under, 'p_push': push}


def project(state, resolution, history, bundle, made_at):
    """One map-3 forecast: identity-checked fixture, inputs as of the series start, the engine bootstrap on map 3."""
    from dota_projection_fit import pmf_summary
    from dota_projection import digest
    f = resolution['fixture']
    made = ts(made_at)
    series_start = _series_start(f)
    if made >= ts(state['start_utc']):
        raise ValueError('offer started')
    if int(f.get('maps_started') or 0) >= 3:
        raise ValueError('map 3 started')
    if ts(f['observed_at']) > made:
        raise ValueError('future roster')
    as_of = min(made, series_start - timedelta(seconds=1))
    players = f['players']
    pid = resolution['dltv_player_id']
    found = [p for p in players if str(p['player_id']) == str(pid)]
    if len(found) != 1 or len(players) != 10 or len({p['player_id'] for p in players}) != 10:
        raise ValueError('complete unique roster required')
    p = found[0]
    own = [q for q in players if q['team_id'] == p['team_id']]
    opp = [q for q in players if q['team_id'] != p['team_id']]
    if len(own) != 5 or len(opp) != 5 or len({q['team_id'] for q in opp}) != 1:
        raise ValueError('invalid opposing team')
    if any(q.get('role') not in range(1, 6) for q in players):
        raise ValueError('roster roles unavailable')
    pre = lambda q: {k: v for k, v in q.items() if k not in ('hero_id', 'hero', 'lane', 'lane_confirmed')}
    facts = history.features(pre(p), list(map(pre, own)), list(map(pre, opp)), as_of.isoformat(), f['series_id'])
    if facts['sample_maps'] < MIN_SAMPLE_MAPS:
        raise ValueError('insufficient player history')
    line = float(state['line'])
    pmf, rate, series_n, pool = pmf_for(bundle, facts)
    s = pmf_summary(pmf, line)
    played = history.map_played_probability({q['team_id'] for q in players}, f.get('best_of'), SCOPE, as_of.isoformat(),
                                            f['series_id'])
    rows = history.before(history.players[p['player_id']], as_of.isoformat(), exclude_series=f['series_id'])
    out = {**s, 'base_projection': rate, 'residual_series': series_n, 'residual_pool': pool,
           'residual_kind': 'poisson_pit_map3_groups', 'p_void': None if played['p_played'] is None else 1 - played['p_played'],
           'void_basis': played, 'probabilities': 'conditional_on_map3_played', 'made_at': made.isoformat(),
           'inputs_as_of': as_of.isoformat(), 'in_play_listing': made >= series_start,
           'source_series_id': f['series_id'], 'source_player_id': p['player_id'], 'facts': facts,
           'c1': c1(rows, line), 'c0': {'p_over_decided': 0.5, 'rule': 'line-anchored: the line read as the market median'},
           'release_allowed': False}
    out['id'] = digest({k: v for k, v in out.items() if k != 'facts'})
    return out


def compact(fc, state, resolution, bundle, mversion, prov):
    """The frozen map-3 receipt: identity (platform, offer, quote revision, model version, artifact), probabilities for offered
    sides only (push and void apart), the inputs the artifact consumed, frozen comparators, provenance. Never a letter."""
    from dota_projection import digest
    f = resolution['fixture']
    keys = set(bundle['artifact']['keys'])
    sides = [x for x in ('over', 'under') if state['sides'][x]['offered']]
    decided = fc['p_over'] + fc['p_under']
    identity = {'platform': state['platform'], 'offer_id': state['offer_id'], 'offer_key': state['offer_key'],
                'revision': state['revision'], 'player_id': state['player_id'], 'platform_player_key': resolution['platform_player_key'],
                'event_id': state['event_id'], 'stat': state['stat'], 'scope': state['scope'], 'line': state['line'],
                'model_version': mversion, 'artifact_id': bundle['artifact']['id'], 'engine_model_version': bundle['model_version']}
    inputs = {'values': {k: v for k, v in fc['facts']['values'].items() if k in keys},
              'lineup': sorted([str(q['player_id']), str(q['team_id']), q.get('role')] for q in f['players']),
              'input_map_ids': fc['facts'].get('input_map_ids') or [], 'inputs_as_of': fc['inputs_as_of'],
              'void_basis': fc.get('void_basis')}
    doc = {'kind': 'dota_map3_forecast_v1', 'identity': identity, 'identity_key': digest(identity), 'made_at': fc['made_at'],
           'start_utc': state['start_utc'],
           'dltv': {'series_id': f['series_id'], 'series_start': f['started_at'], 'series_status': f.get('status'),
                    'maps_started': f.get('maps_started'), 'player_id': resolution['dltv_player_id'],
                    'team_id': resolution['dltv_team_id'], 'tier': resolution.get('tier'), 'team_basis': resolution.get('team_basis'),
                    'match': resolution.get('reason'), 'stand_in': resolution.get('stand_in')},
           'offered_sides': sides, 'graded_by': state.get('graded_by'),
           'p_over': fc['p_over'], 'p_under': fc['p_under'], 'p_push': fc['p_push'],
           'probabilities': 'conditional_on_map3_played', 'p_void': fc.get('p_void'),
           'side_chance': {x: (fc['p_' + x] / decided if decided > 0 else None) for x in sides},
           'projection': fc['projection'], 'median': fc['median'], 'range80': fc['range80'],
           'base_projection': fc['base_projection'], 'residual_series': fc['residual_series'],
           'residual_pool': fc['residual_pool'], 'residual_kind': fc['residual_kind'], 'in_play_listing': fc['in_play_listing'],
           'c0': fc['c0'], 'c1': fc['c1'], 'settings': SETTINGS, 'protocol': PROTOCOL,
           'inputs': inputs, 'inputs_digest': digest(inputs), 'provenance': prov, 'release_allowed': False}
    doc['id'] = digest(doc)
    return doc


def provenance(fc, state, resolution, maps_by_id, maps_read_at, fixtures_read_at, bundle):
    """Per-input availability: every history map available before inputs_as_of (the series start), the roster and the offer
    observed before made_at, the maps copy read before made_at."""
    ids = fc['facts'].get('input_map_ids') or []
    rows = [maps_by_id[m] for m in ids if m in maps_by_id]
    avail = [max(ts(g['ended_at']), ts(g['observed_at'])) for g in rows]
    f = resolution['fixture']
    made, as_of = ts(fc['made_at']), ts(fc['inputs_as_of'])
    return {'offer': {'state_id': state.get('state_id'), 'first_seen_at': state.get('first_seen_at'), 'listed_at': state.get('listed_at'),
                      'quote_revision': state['revision']},
            'player_history': {'maps': len(ids), 'latest_available_at': max(avail).isoformat() if avail else None,
                               'source_read_at': maps_read_at, 'rule': 'History.before(inputs_as_of): available before the series start'},
            'roster': {'source': f.get('roster_source'), 'available_at': f['observed_at'], 'source_read_at': fixtures_read_at},
            'model': {'artifact_id': bundle['artifact']['id'], 'trained_through': bundle['artifact']['trained_through'],
                      'engine_model_version': bundle['model_version']},
            'all_inputs_before_series_start': bool(all(a < as_of for a in avail)),
            'all_inputs_before_made_at': bool(all(a < as_of for a in avail) and ts(f['observed_at']) <= made
                                              and ts(maps_read_at) <= made
                                              and (state.get('listed_at') is None or ts(state['listed_at']) <= made))}


# ------------------------------------------------------------------------------------------------------------ outcome

def observed_result(forecast, games, series):
    """Outcome of a frozen map-3 forecast from stored DLTV results, settled by gradecore.dota_settlement (unchanged).

    games: the series' DLTV maps (engine shape: number, started_at, players[{player_id, kills}]). series: {'status', 'score1',
    'score2'} or None. -> {'state', 'status', 'event', 'actual', 'over': True/False/None}. 'status' is the platform's settlement
    of an OVER leg (win = over hit); for an Under, win and loss swap. 'not_scored_started' = made at or after map 3's own start."""
    from gradecore import dota_settlement
    ident = forecast['identity']
    platform, line = ident['platform'], float(ident['line'])
    made = ts(forecast['made_at'])
    if not series or series.get('status') != 'finished':
        return {'state': 'pending', 'status': 'pending', 'event': None, 'actual': None, 'over': None}
    g3 = [g for g in games if g.get('number') == 3]
    actual, state, start3 = None, None, None
    if not g3:
        numbers = {g.get('number') for g in games}
        score = [series.get('score1'), series.get('score2')]
        played = sum(score) if all(isinstance(x, int) for x in score) else None
        state = 'void_map_not_played' if played is not None and played <= 2 and {1, 2} <= numbers else 'unknown'
    else:
        g = g3[0]
        start3 = ts(g['started_at'])
        if start3 <= made:
            return {'state': 'void_started_before_made_at', 'status': 'not_scored_started', 'event': None, 'actual': None,
                    'over': None}
        me = [p for p in g['players'] if str(p.get('player_id')) == str(forecast['dltv']['player_id'])]
        if not me:
            state = 'dnp_or_standin' if len(g['players']) == 10 else 'unknown'
        elif isinstance(me[0].get('kills'), (int, float)) and me[0]['kills'] >= 0:
            state, actual = 'observed', me[0]['kills']
        else:
            state = 'unknown'
    status, event, _ = dota_settlement.status(platform, state=state, actual=actual, line=line, side='over',
                                              scheduled_start=ts(forecast['start_utc']), actual_start=start3,
                                              absent_maps=1, scoped_maps=1, graded_by=forecast.get('graded_by'))
    return {'state': state, 'status': status, 'event': event, 'actual': actual,
            'over': None if status not in ('win', 'loss') else status == 'win'}
