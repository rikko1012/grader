"""Dota-only, pre-match feature engine. No hand-authored probability boosts.

Observed lanes override position-based expected lanes. Match outcomes enter state
only after their availability time. Roles describe farm priority, not proof of lane.
"""
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math

VERSION = 'dota-lane-2'
STATS = ('kills', 'assists', 'deaths')
LANES = {1: 'safe', 5: 'safe', 2: 'mid', 3: 'off', 4: 'off'}
OPPOSITE = {'safe': 'off', 'mid': 'mid', 'off': 'safe'}
ROLE_NAMES = {1: 'Carry', 2: 'Mid', 3: 'Offlane', 4: 'Soft support', 5: 'Hard support'}


def timestamp(value):
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError('timezone required')
    return dt.astimezone(timezone.utc)


def number(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value)


def lane_matchup(player, roster, opponents):
    """Actual confirmed lanes, otherwise explicit expected 2v2 / mid-vs-mid.

    A roaming support is not forced into a lane. Same-role comparison is returned
    separately; opposing position 1 is NOT the normal lane opponent of position 1.
    """
    lane = player.get('lane') or LANES.get(player.get('role'))
    target = OPPOSITE.get(lane)
    allies = [p for p in roster if (p.get('lane') or LANES.get(p.get('role'))) == lane]
    enemies = [p for p in opponents if target and (p.get('lane') or LANES.get(p.get('role'))) == target]
    def describe(p):
        return {k: p.get(k) for k in ('player_id', 'nickname', 'role', 'hero_id')}
    participants = allies + enemies
    return {'lane': lane, 'opposing_lane': target,
            'basis': 'confirmed' if participants and all(p.get('lane_confirmed') and p.get('lane') for p in participants) else 'expected_from_roles',
            'allies': [describe(p) for p in allies], 'opponents': [describe(p) for p in enemies],
            'same_role_opponents': [describe(p) for p in opponents if p.get('role') == player.get('role')]}


def _mean(rows, key):
    vals = [r[key] for r in rows if number(r.get(key))]
    return sum(vals) / len(vals) if vals else None


def _std(rows, key):
    vals = [r[key] for r in rows if number(r.get(key))]
    if len(vals) < 2:
        return None
    m = sum(vals)/len(vals)
    return math.sqrt(sum((v-m)**2 for v in vals)/(len(vals)-1))


def won(game, team_id):
    """1/0 only when the map winner is known and is one of the two teams; otherwise None.

    An unknown winner must not be counted as a loss for both teams (it would bias
    every win-rate mean downwards)."""
    winner = game.get('winner_team_id')
    teams = {p.get('team_id') for p in game.get('players', ())}
    if winner is None or winner not in teams:
        return None
    return int(team_id == winner)


# Ratio-of-totals definitions: (numerator(row), denominator(row)). A mean of per-map
# ratios over-weights low-kill maps (1/1 = 100% on a 1-kill map counts as much as
# 10/50 on a 50-kill map), so shares are always computed from window totals.
RATIOS = {
    'kill_share': (lambda r: r['kills'], lambda r: r['team_kills']),
    'assist_share': (lambda r: r['assists'], lambda r: r['team_kills']-r['kills']),
    'kill_participation': (lambda r: r['kills']+r['assists'], lambda r: r['team_kills']),
    'death_share': (lambda r: r['deaths'], lambda r: r['opponent_kills']),
}
RATIO_NEEDS = {'kill_share': ('kills', 'team_kills'), 'assist_share': ('kills', 'assists', 'team_kills'),
               'kill_participation': ('kills', 'assists', 'team_kills'), 'death_share': ('deaths', 'opponent_kills')}


def ratio_totals(rows, key):
    """Sum of numerators / sum of denominators over the window; None when the denominator is 0."""
    num = den = 0
    for r in rows:
        if all(number(r.get(k)) for k in RATIO_NEEDS[key]):
            num += RATIOS[key][0](r)
            den += RATIOS[key][1](r)
    return (num/den, den) if den > 0 else (None, 0)


def shrink(value, n, prior, k):
    """Empirical-Bayes style shrinkage of a sample mean toward a prior with pseudo-count k."""
    if value is None or not n:
        return prior
    if prior is None:
        return value
    return (n*value + k*prior)/(n + k)


# OpenDota lane_role: 1 safe, 2 mid, 3 off, 4 jungle. Observed after the game only.
LANE_ROLES = {1: 'safe', 2: 'mid', 3: 'off', 4: 'jungle'}
LANE_STRENGTH_K = 10     # pseudo-games shrinking a player's lane deviation toward 0 (= lane mean)
LANE_H2H_K = 20          # head-to-head games are few and noisy: shrink very hard
HERO_K = 10              # pseudo-games shrinking hero comfort toward the player's own baseline
EXPECTED_LANE_K = 10     # pseudo-games shrinking the player's expected-lane rate toward the role rate


def actual_lane(lane):
    """Observed lane name from a game_player_lanes record, or None."""
    if not lane:
        return None
    if lane.get('is_roaming'):
        return 'roam'
    return LANE_ROLES.get(lane.get('lane_role'))


def _lane_outcomes(game, p, own, enemies):
    """Observed 10-minute lane result of player p in a PAST game, versus the opposite lane.

    Safe lane is compared with the opposing offlane, mid with mid, offlane with the
    opposing safe lane. The lane result is core versus core (in each lane the player
    with the most lh_10, as in the collector's reference query): a per-laner mean over
    lanes of different sizes measures which roles stayed in lane (a roaming or jungling
    support raises its lane's mean), not who won it.
    """
    # JSON round trips turn integer player-id keys into strings: index by str(id).
    lanes = {str(k): v for k, v in (game.get('lanes') or {}).items()}
    mine = lanes.get(str(p['player_id']))
    lane = actual_lane(mine)
    available = max(timestamp(game['ended_at']), timestamp(game['observed_at']))
    if game.get('lanes_available'):
        available = max(available, timestamp(game['lanes_available']))
    out = {'actual_lane': lane, 'lane_observed': mine is not None, 'lane_available': available}
    expected = LANES.get(p.get('role'))
    if lane is not None:
        out['lane_as_expected'] = int(lane == expected)
    for k in ('lh_10', 'kills_10', 'deaths_10', 'gold_10', 'xp_10'):
        out[k] = mine.get(k) if mine and number(mine.get(k)) else None
    target = OPPOSITE.get(lane)
    if not target:
        return out
    allies = [q for q in own if actual_lane(lanes.get(str(q['player_id']))) == lane]
    opp = [q for q in enemies if actual_lane(lanes.get(str(q['player_id']))) == target]
    out['lane_allies'] = [q['player_id'] for q in allies if q['player_id'] != p['player_id']]
    out['lane_opponents'] = [q['player_id'] for q in opp]
    out['lane_opponent_names'] = [q.get('nickname') or str(q['player_id']) for q in opp]
    a, b = _lane_core(allies, lanes), _lane_core(opp, lanes)
    for k in ('gold_10', 'xp_10'):
        if a is not None and b is not None and number(a.get(k)) and number(b.get(k)):
            out['lane_'+k.split('_')[0]+'_diff'] = a[k] - b[k]
    return out


def _lane_core(players, lanes):
    """The lane's core: most lh_10, then most gold_10 (lh_10 missing counts as lowest).

    None when the lane is empty or the top two cannot be separated."""
    rows = [lanes[str(q['player_id'])] for q in players]
    rank = [((r['lh_10'] if number(r.get('lh_10')) else -1), r.get('gold_10')) for r in rows]
    if not rows or not all(number(g) for _, g in rank):
        return None
    order = sorted(range(len(rows)), key=lambda i: rank[i], reverse=True)
    if len(order) > 1 and rank[order[0]] == rank[order[1]]:
        return None
    return rows[order[0]]


class History:
    """Bounded six-month histories; all feature reads enforce first availability."""
    def __init__(self, maps=()):
        self.players = defaultdict(list)
        self.teams = defaultdict(list)
        self.roles = defaultdict(list)
        self.lanes = defaultdict(list)       # actual lane name -> rows with an observed lane result
        self.series = {}
        self.seen = set()
        self._memo = {}      # pooled (role / lane / league) windows per (as_of, excluded series)
        for game in maps:
            self.add(game)

    def _track_series(self, game):
        """Series-level facts for map-played (void) probabilities; uses no player data."""
        try:
            available = max(timestamp(game['ended_at']), timestamp(game['observed_at']))
            played_at = timestamp(game['ended_at'])
        except (KeyError, TypeError, ValueError, AttributeError):
            return
        s = self.series.setdefault(game['series_id'], {'teams': set(), 'numbers': set(), 'best_of': None,
                                                       'maps_played': None, 'available': available,
                                                       'played': played_at})
        s['teams'] |= {p.get('team_id') for p in game.get('players', ()) if p.get('team_id') is not None}
        if number(game.get('number')):
            s['numbers'].add(game['number'])
        for k in ('best_of', 'maps_played'):
            if number(game.get(k)):
                s[k] = game[k]
        s['available'] = max(s['available'], available)

    def add(self, game):
        if game['map_id'] in self.seen:
            return
        self.seen.add(game['map_id'])
        self._memo.clear()
        self._track_series(game)
        ids=[p.get('player_id') for p in game['players']]
        if len(ids)!=10 or None in ids or len(set(ids))!=10:
            return
        available = max(timestamp(game['ended_at']), timestamp(game['observed_at']))
        for p in game['players']:
            if p.get('role') not in ROLE_NAMES or not p.get('player_id'):
                continue
            own = [q for q in game['players'] if q['team_id'] == p['team_id']]
            enemies = [q for q in game['players'] if q['team_id'] != p['team_id']]
            # A partial scoreboard cannot establish shares or opponent allowances.
            if len(own) != 5 or len(enemies) != 5:
                continue
            row = {**p, 'available': available, 'played': timestamp(game['ended_at']),
                   'series_id': game['series_id'], 'map_id': game['map_id'], 'patch': game.get('patch'),
                   'duration': game.get('duration_seconds'), 'won': won(game, p['team_id'])}
            tk = sum(q['kills'] for q in own) if all(number(q.get('kills')) for q in own) else None
            ok = sum(q['kills'] for q in enemies) if all(number(q.get('kills')) for q in enemies) else None
            row.update(team_kills=tk, opponent_kills=ok)
            for stat in STATS:
                if not number(row.get(stat)) or row[stat] < 0:
                    row[stat] = None
            # Per-map ratios kept for inspection only; features use ratio_totals().
            row['kill_share'] = row['kills'] / tk if tk and row['kills'] is not None else None
            denom = tk-row['kills'] if tk is not None and row['kills'] is not None else None
            row['assist_share'] = row['assists']/denom if denom and row['assists'] is not None else None
            row['kill_participation'] = (row['kills']+row['assists'])/tk if tk and row['kills'] is not None and row['assists'] is not None else None
            for stat in STATS:
                row[stat+'_per_min'] = row[stat]*60/row['duration'] if row[stat] is not None and row['duration'] and row['duration'] > 0 else None
            row['opponent_team_id'] = enemies[0]['team_id']
            row.update(_lane_outcomes(game, p, own, enemies))
            self.players[p['player_id']].append(row)
            self.roles[p['role']].append(row)
            self.teams[p['team_id']].append(row)
            if row.get('lane_gold_diff') is not None or row.get('lane_xp_diff') is not None:
                self.lanes[row['actual_lane']].append(row)

    def before(self, rows, as_of, limit=40, exclude_series=None):
        at = timestamp(as_of)
        return sorted((r for r in rows if r['available'] < at and
                       0 <= (at-r['played']).total_seconds() <= 183*86400 and
                       r['series_id'] != exclude_series), key=lambda r:r['played'], reverse=True)[:limit]

    def pooled(self, kind, key, as_of, limit, exclude_series=None):
        """Memoised before() over a pooled list (roles / lanes); identical for all ten players of a game."""
        memo_key = (kind, key, timestamp(as_of), limit, exclude_series)
        if memo_key not in self._memo:
            self._memo[memo_key] = self.before(getattr(self, kind)[key], as_of, limit, exclude_series)
        return self._memo[memo_key]

    # ---- map-played (void) probability -------------------------------------------------
    def map_played_probability(self, team_ids, best_of, maps, as_of, exclude_series=None, k=8):
        """P(every scoped map is played) from finished series of the same format.

        Format rate from all series with this best_of; shrunk team rate from series that
        involved either team. Only series fully available before as_of are used."""
        if not maps:
            return {'p_played': None, 'basis': 'no scope'}
        need = max(maps)
        if not number(best_of):
            return {'p_played': None, 'basis': 'series format unknown'}
        if need > best_of:
            return {'p_played': 0.0, 'basis': 'map number exceeds series format'}
        at = timestamp(as_of)
        done = []
        for sid, s in self.series.items():
            if sid == exclude_series or s['best_of'] != best_of or s['available'] >= at:
                continue
            if not 0 <= (at-s['played']).total_seconds() <= 366*86400:
                continue
            played = s['maps_played'] if number(s['maps_played']) else max(s['numbers'], default=0)
            done.append((s, played >= need))
        if not done:
            return {'p_played': None, 'basis': 'no finished series of this format'}
        fmt = sum(x for _, x in done)/len(done)
        team = [x for s, x in done if s['teams'] & set(team_ids)]
        p = shrink(sum(team)/len(team) if team else None, len(team), fmt, k)
        return {'p_played': p, 'format_rate': fmt, 'format_series': len(done),
                'team_series': len(team), 'basis': f'best-of-{best_of} history'}

    # ---- lane phase ---------------------------------------------------------------------
    def _lane_dev(self, pid, lane, lane_mean, as_of, exclude_series, key):
        """Shrunk deviation of a player's lane result from the lane-wide mean, in that lane."""
        at = timestamp(as_of)
        rows = [r for r in self.before(self.players[pid], as_of, 80, exclude_series)
                if r.get('actual_lane') == lane and number(r.get(key)) and r['lane_available'] < at]
        if not rows or lane_mean is None:
            return 0.0, len(rows)
        dev = sum(r[key] for r in rows)/len(rows) - lane_mean
        return dev*len(rows)/(len(rows)+LANE_STRENGTH_K), len(rows)

    def lane_features(self, player, lane, as_of, exclude_series=None):
        """Predicted 10-minute lane gold/xp difference for the player's EXPECTED lane.

        Built only from past games' observed lanes (strictly before as_of); the forecast
        game's own lane rows can never enter. lane: output of lane_matchup()."""
        values = {}
        role = player['role']
        expected = lane['lane']
        at = timestamp(as_of)
        # Lane facts become known when fetched (OpenDota parse), possibly after the result.
        def known(rows):
            return [r for r in rows if r.get('actual_lane') is not None and r['lane_available'] < at]
        own_rows = known(self.before(self.players[player['player_id']], as_of, 80, exclude_series))
        observed = own_rows
        role_obs = known(self.pooled('roles', role, as_of, 2000, exclude_series))
        role_rate = _mean(role_obs, 'lane_as_expected')
        values['player_lane_observed_maps'] = len(observed)
        values['player_expected_lane_rate'] = shrink(_mean(observed, 'lane_as_expected'), len(observed), role_rate, EXPECTED_LANE_K)
        for k in ('lh_10', 'kills_10', 'deaths_10'):
            values['player_'+k] = _mean([r for r in observed if r.get('actual_lane') == expected], k)
        detail = {'lane': expected, 'past': [], 'h2h_games': 0}
        if expected not in OPPOSITE:
            return values, detail
        lane_rows = known(self.pooled('lanes', expected, as_of, 5000, exclude_series))
        opp_lane = OPPOSITE[expected]
        opp_rows = known(self.pooled('lanes', opp_lane, as_of, 5000, exclude_series))
        allies = [p['player_id'] for p in lane['allies']] or [player['player_id']]
        opponents = [p['player_id'] for p in lane['opponents']]
        for key, label in (('lane_gold_diff', 'gold'), ('lane_xp_diff', 'xp')):
            lane_mean = _mean(lane_rows, key)
            if lane_mean is None:
                continue
            opp_mean = _mean(opp_rows, key)
            own = [self._lane_dev(pid, expected, lane_mean, as_of, exclude_series, key) for pid in allies]
            them = [self._lane_dev(pid, opp_lane, opp_mean, as_of, exclude_series, key) for pid in opponents] if opp_mean is not None else []
            own_dev = sum(d for d, _ in own)/len(own)
            opp_dev = sum(d for d, _ in them)/len(them) if them else 0.0
            pred = lane_mean + own_dev - opp_dev
            h2h = [r for r in own_rows if r.get('actual_lane') == expected and number(r.get(key))
                   and set(r.get('lane_opponents') or ()) & set(opponents)]
            if h2h:
                pred += (sum(r[key] for r in h2h)/len(h2h) - pred)*len(h2h)/(len(h2h)+LANE_H2H_K)
            values[f'player_lane_strength_{label}'] = own_dev
            values[f'opponent_lane_strength_{label}'] = opp_dev
            values[f'pred_lane_{label}_diff10'] = pred
            detail[f'pred_{label}_diff10'] = pred
            detail[f'sd_{label}_diff10'] = _std(lane_rows, key)
            detail[f'own_{label}_samples'] = sum(n for _, n in own)
            detail[f'opponent_{label}_samples'] = sum(n for _, n in them)
            detail['h2h_games'] = max(detail['h2h_games'], len(h2h))
        values['lane_h2h_games'] = detail['h2h_games']
        detail['past'] = [{'date': r['played'].date().isoformat(), 'lane': r['actual_lane'],
                           'gold_diff10': r.get('lane_gold_diff'), 'xp_diff10': r.get('lane_xp_diff'),
                           'opponents': r.get('lane_opponent_names') or []}
                          for r in own_rows if r.get('lane_gold_diff') is not None][:5]
        return values, detail

    # ---- hero comfort -------------------------------------------------------------------
    def hero_comfort(self, rows, hero_id):
        """Shrunk (hero rate - own baseline). Pre-draft: expectation over recent heroes."""
        out = {}
        for stat in ('kills', 'assists'):
            base = _mean(rows, stat)
            if base is None:
                out['hero_comfort_'+stat] = None
                continue
            def comfort(h):
                hr = [r[stat] for r in rows if r.get('hero_id') == h and number(r.get(stat))]
                return (sum(hr)/len(hr) - base)*len(hr)/(len(hr)+HERO_K) if hr else 0.0
            if hero_id is not None:
                out['hero_comfort_'+stat] = comfort(hero_id)
            else:
                recent = [r.get('hero_id') for r in rows[:20] if r.get('hero_id') is not None]
                out['hero_comfort_'+stat] = sum(comfort(h) for h in recent)/len(recent) if recent else None
        return out

    def features(self, player, roster, opponents, as_of, exclude_series=None):
        if player.get('role') not in ROLE_NAMES or not player.get('player_id'):
            raise ValueError('player identity and role required')
        rows = self.before(self.players[player['player_id']], as_of, exclude_series=exclude_series)
        role = self.pooled('roles', player['role'], as_of, 1000, exclude_series)
        lane = lane_matchup(player, roster, opponents)
        values = {'sample_maps': len(rows), 'role': player['role']}
        metrics = (*STATS, 'duration', 'team_kills', 'opponent_kills', 'kills_per_min', 'assists_per_min',
                   'deaths_per_min', 'gpm', 'xpm', 'damage', 'won')
        for key in metrics:
            values['player_'+key] = _mean(rows, key)
            values['role_'+key] = _mean(role, key)
        for key in RATIOS:
            values['player_'+key] = ratio_totals(rows, key)[0]
            values['role_'+key] = ratio_totals(role, key)[0]
        for stat in STATS:
            values['recent_'+stat] = _mean(rows[:10], stat)
        hero = [r for r in rows if player.get('hero_id') is not None and r.get('hero_id') == player['hero_id']]
        values['hero_sample'] = len(hero)
        for stat in STATS:
            values['hero_'+stat] = _mean(hero, stat)
        # Pre-draft (no hero_id) this is an expectation over recent heroes, never the actual draft.
        values.update(self.hero_comfort(rows, player.get('hero_id')))
        # All directly opposing laners, not the opposing player with the same role.
        for group, members in [('lane_opponent', lane['opponents']), ('lane_partner', [p for p in lane['allies'] if p['player_id'] != player['player_id']]),
                               ('same_role_opponent', lane['same_role_opponents'])]:
            histories = [self.before(self.players[p['player_id']], as_of, exclude_series=exclude_series) for p in members]
            for key in ('kills_per_min', 'assists_per_min', 'deaths_per_min', 'gpm', 'xpm', 'won'):
                means = [_mean(h, key) for h in histories]
                means = [x for x in means if x is not None]
                values[group+'_'+key] = sum(means)/len(means) if means else None
            values[group+'_coverage'] = sum(bool(h) for h in histories)
        lane_values, lane_detail = self.lane_features(player, lane, as_of, exclude_series)
        values.update(lane_values)
        # Opponent allowance TO THIS ROLE, distinct from the enemy role's own output.
        enemy_ids = {p['team_id'] for p in opponents}
        allowed = [r for r in role if r['opponent_team_id'] in enemy_ids]
        values['opponent_role_sample'] = len(allowed)
        for stat in STATS:
            values['opponent_allowed_'+stat] = _mean(allowed, stat)
        # Date-stamped team pace is deduplicated by map (five players share a map).
        for label, ids in [('team', {player['team_id']}), ('opponent', enemy_ids)]:
            histories = [r for tid in ids for r in self.before(self.teams[tid], as_of, 500, exclude_series)]
            unique = list({r['map_id']: r for r in histories}.values())
            for key in ('duration', 'team_kills', 'opponent_kills', 'won'):
                values[label+'_'+key] = _mean(unique, key)
        return {'values': values, 'lane_matchup': lane, 'lane_forecast': lane_detail, 'sample_maps': len(rows),
                'hero_comfort_basis': 'confirmed_draft' if player.get('hero_id') is not None else 'pre_draft_expectation',
                'input_map_ids': [r['map_id'] for r in rows], 'as_of': timestamp(as_of).isoformat()}


def digest(value):
    # Preserve the exact canonical byte stream without allocating the full
    # training set twice (JSON text plus UTF-8) beside the fit matrices.
    encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), allow_nan=False)
    if not isinstance(value, list):
        return hashlib.sha256(encoder.encode(value).encode()).hexdigest()
    h = hashlib.sha256(b'[')
    for index, row in enumerate(value):
        if index:
            h.update(b',')
        h.update(encoder.encode(row).encode())
    h.update(b']')
    return h.hexdigest()


def _median(vals):
    vals = sorted(v for v in vals if number(v))
    if not vals:
        return None
    mid = len(vals)//2
    return vals[mid] if len(vals) % 2 else (vals[mid-1]+vals[mid])/2


def training_examples(maps):
    """Targets never enter features; the entire current series is excluded."""
    import dota_projection_team as team_layer
    history = History(maps)
    examples = []
    shared_keys = {}
    pre = lambda q: {k:v for k,v in q.items() if k not in ('hero_id','hero','lane','lane_confirmed')}
    for game in sorted(maps, key=lambda g:timestamp(g['started_at'])):
        if len(game['players'])!=10 or len({p.get('player_id') for p in game['players']})!=10:
            continue
        layers = {}
        for p in game['players']:
            if p.get('role') not in ROLE_NAMES or not p.get('player_id') or not all(number(p.get(s)) and p[s] >= 0 for s in STATS):
                continue
            own = [q for q in game['players'] if q['team_id'] == p['team_id']]
            opp = [q for q in game['players'] if q['team_id'] != p['team_id']]
            if len(own) != 5 or len(opp) != 5:
                continue
            # Historical match drafts are post-start observations, NOT pre-series inputs.
            facts = history.features(pre(p), list(map(pre,own)), list(map(pre,opp)), game['started_at'], game['series_id'])
            if facts['sample_maps'] < 5:
                continue
            # Dynamic feature names repeat across tens of thousands of rows.
            # Share their strings only for the lifetime of this training run.
            facts['values'] = {shared_keys.setdefault(k, k): v for k, v in facts['values'].items()}
            if p['team_id'] not in layers:
                try:
                    layers[p['team_id']] = team_layer.roster_layer(history, list(map(pre,own)), list(map(pre,opp)),
                                                                   game['started_at'], game['series_id'])
                except (ValueError, ZeroDivisionError, TypeError, KeyError):
                    layers[p['team_id']] = None
            tl = layers[p['team_id']]
            past = history.before(history.players[p['player_id']], game['started_at'], exclude_series=game['series_id'])
            examples.append({'series_id':game['series_id'], 'map_id':game['map_id'], 'number':game['number'],
                             'player_id':p['player_id'], 'nickname':p.get('nickname'), 'started_at':game['started_at'],
                             'available_at':max(timestamp(game['ended_at']),timestamp(game['observed_at'])).isoformat(),
                             'facts':facts, 'target':[p[s] for s in STATS],
                             'medians':[_median([r[s] for r in past]) for s in STATS],
                             'team_layer':None if tl is None else {'means':[tl['players'][p['player_id']]['means'][s] for s in STATS],
                                                                   'size':tl['size']}})
    return examples
