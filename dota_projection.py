"""Dota-only, pre-match feature engine. No hand-authored probability boosts.

Observed lanes override position-based expected lanes. Match outcomes enter state
only after their availability time. Roles describe farm priority, not proof of lane.
"""
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math

VERSION = 'dota-lane-1'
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


class History:
    """Bounded six-month histories; all feature reads enforce first availability."""
    def __init__(self, maps=()):
        self.players = defaultdict(list)
        self.teams = defaultdict(list)
        self.roles = defaultdict(list)
        self.seen = set()
        for game in maps:
            self.add(game)

    def add(self, game):
        if game['map_id'] in self.seen:
            return
        self.seen.add(game['map_id'])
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
                   'duration': game.get('duration_seconds'), 'won': int(p['team_id'] == game.get('winner_team_id'))}
            tk = sum(q['kills'] for q in own) if all(number(q.get('kills')) for q in own) else None
            ok = sum(q['kills'] for q in enemies) if all(number(q.get('kills')) for q in enemies) else None
            row.update(team_kills=tk, opponent_kills=ok)
            for stat in STATS:
                if not number(row.get(stat)) or row[stat] < 0:
                    row[stat] = None
            row['kill_share'] = row['kills'] / tk if tk and row['kills'] is not None else None
            denom = tk-row['kills'] if tk is not None and row['kills'] is not None else None
            row['assist_share'] = row['assists']/denom if denom and row['assists'] is not None else None
            row['kill_participation'] = (row['kills']+row['assists'])/tk if tk and row['kills'] is not None and row['assists'] is not None else None
            for stat in STATS:
                row[stat+'_per_min'] = row[stat]*60/row['duration'] if row[stat] is not None and row['duration'] and row['duration'] > 0 else None
            row['opponent_team_id'] = enemies[0]['team_id']
            self.players[p['player_id']].append(row)
            self.roles[p['role']].append(row)
            self.teams[p['team_id']].append(row)

    def before(self, rows, as_of, limit=40, exclude_series=None):
        at = timestamp(as_of)
        return sorted((r for r in rows if r['available'] < at and
                       0 <= (at-r['played']).total_seconds() <= 183*86400 and
                       r['series_id'] != exclude_series), key=lambda r:r['played'], reverse=True)[:limit]

    def features(self, player, roster, opponents, as_of, exclude_series=None):
        if player.get('role') not in ROLE_NAMES or not player.get('player_id'):
            raise ValueError('player identity and role required')
        rows = self.before(self.players[player['player_id']], as_of, exclude_series=exclude_series)
        role = self.before(self.roles[player['role']], as_of, 1000, exclude_series)
        lane = lane_matchup(player, roster, opponents)
        values = {'sample_maps': len(rows), 'role': player['role']}
        metrics = (*STATS, 'duration', 'team_kills', 'opponent_kills', 'kill_share', 'assist_share',
                   'kill_participation', 'kills_per_min', 'assists_per_min', 'deaths_per_min', 'gpm', 'xpm', 'damage', 'won')
        for key in metrics:
            values['player_'+key] = _mean(rows, key)
            values['role_'+key] = _mean(role, key)
        for stat in STATS:
            values['recent_'+stat] = _mean(rows[:10], stat)
        hero = [r for r in rows if player.get('hero_id') is not None and r.get('hero_id') == player['hero_id']]
        values['hero_sample'] = len(hero)
        for stat in STATS:
            values['hero_'+stat] = _mean(hero, stat)
        # All directly opposing laners, not the opposing player with the same role.
        for group, members in [('lane_opponent', lane['opponents']), ('lane_partner', [p for p in lane['allies'] if p['player_id'] != player['player_id']]),
                               ('same_role_opponent', lane['same_role_opponents'])]:
            histories = [self.before(self.players[p['player_id']], as_of, exclude_series=exclude_series) for p in members]
            for key in ('kills_per_min', 'assists_per_min', 'deaths_per_min', 'gpm', 'xpm', 'won'):
                means = [_mean(h, key) for h in histories]
                means = [x for x in means if x is not None]
                values[group+'_'+key] = sum(means)/len(means) if means else None
            values[group+'_coverage'] = sum(bool(h) for h in histories)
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
        return {'values': values, 'lane_matchup': lane, 'sample_maps': len(rows),
                'input_map_ids': [r['map_id'] for r in rows], 'as_of': timestamp(as_of).isoformat()}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def training_examples(maps):
    """Targets never enter features; the entire current series is excluded."""
    history = History(maps)
    examples = []
    for game in sorted(maps, key=lambda g:timestamp(g['started_at'])):
        if len(game['players'])!=10 or len({p.get('player_id') for p in game['players']})!=10:
            continue
        for p in game['players']:
            if p.get('role') not in ROLE_NAMES or not p.get('player_id') or not all(number(p.get(s)) and p[s] >= 0 for s in STATS):
                continue
            own = [q for q in game['players'] if q['team_id'] == p['team_id']]
            opp = [q for q in game['players'] if q['team_id'] != p['team_id']]
            if len(own) != 5 or len(opp) != 5:
                continue
            # Historical match drafts are post-start observations, NOT pre-series inputs.
            pre = lambda q: {k:v for k,v in q.items() if k not in ('hero_id','hero','lane','lane_confirmed')}
            facts = history.features(pre(p), list(map(pre,own)), list(map(pre,opp)), game['started_at'], game['series_id'])
            if facts['sample_maps'] < 5:
                continue
            examples.append({'series_id':game['series_id'], 'map_id':game['map_id'], 'number':game['number'],
                             'player_id':p['player_id'], 'started_at':game['started_at'],
                             'available_at':max(timestamp(game['ended_at']),timestamp(game['observed_at'])).isoformat(),
                             'facts':facts, 'target':[p[s] for s in STATS]})
    return examples
