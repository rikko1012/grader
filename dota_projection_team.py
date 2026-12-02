"""Team-kill layer: an additional, research-only Dota candidate (does not replace the
Poisson regressions in dota_projection_fit).

Each team's kills per map are modelled as negative binomial (method of moments on the
league's team-map kill counts) with a mean from both teams' pace: shrunk kills-for of
the team times shrunk kills-conceded of the opponent, over the league mean. Players
receive a ratio-of-totals kill share (shrunk to the role share) normalised across the
five players, so their expected kills sum to the team expectation. Assists are the
expected TEAMMATE kills times the player's assist participation (a player cannot assist
their own kill). Deaths are the opponent's expected kills times the player's death share.

Binomial thinning of a negative binomial is negative binomial with the same size, so
each player stat is NB(mean, size); a sum over m maps is NB(m*mean, m*size).
Pre-draft only: no hero or lane observation of the forecast game is used.
"""
import math
from dota_projection import ROLE_NAMES, number, ratio_totals, shrink, timestamp

TEAM_K = 10          # pseudo-maps shrinking team pace toward the league mean
SHARE_K = 40         # pseudo team-kills shrinking a player's share toward the role share
VERSION = 'dota-teamkill-1'


def _team_maps(history, team_id, as_of, exclude_series):
    rows = history.before(history.teams[team_id], as_of, 500, exclude_series)
    return list({r['map_id']: r for r in rows}.values())


def league(history, as_of, exclude_series=None):
    """League team-map kills mean and NB size (None = Poisson, no overdispersion)."""
    rows = [r for role in ROLE_NAMES for r in history.pooled('roles', role, as_of, 5000, exclude_series)]
    per_team_map = {(r['map_id'], r['team_id']): r['team_kills'] for r in rows if number(r.get('team_kills'))}
    vals = list(per_team_map.values())
    if len(vals) < 10:
        return None, None, len(vals)
    mean = sum(vals)/len(vals)
    var = sum((v-mean)**2 for v in vals)/(len(vals)-1)
    size = mean*mean/(var-mean) if var > mean else None
    return mean, size, len(vals)


def team_expectation(history, team_id, opponent_id, as_of, exclude_series=None, mean=None):
    own = _team_maps(history, team_id, as_of, exclude_series)
    opp = _team_maps(history, opponent_id, as_of, exclude_series)
    def avg(rows, key):
        vals = [r[key] for r in rows if number(r.get(key))]
        return (sum(vals)/len(vals) if vals else None), len(vals)
    f, nf = avg(own, 'team_kills')
    c, nc = avg(opp, 'opponent_kills')
    attack = shrink(f, nf, mean, TEAM_K)
    defence = shrink(c, nc, mean, TEAM_K)
    return attack*defence/mean, {'team_maps': nf, 'opponent_maps': nc}


def player_rates(history, player, as_of, exclude_series=None):
    rows = history.before(history.players[player['player_id']], as_of, 40, exclude_series)
    role = history.pooled('roles', player['role'], as_of, 1000, exclude_series)
    out = {}
    for key in ('kill_share', 'assist_share', 'death_share'):
        own, den = ratio_totals(rows, key)
        prior, _ = ratio_totals(role, key)
        if prior is None:
            prior = {'kill_share': .2, 'assist_share': .5, 'death_share': .2}[key]
        out[key] = shrink(own, den, prior, SHARE_K)
    return out


def roster_layer(history, roster, opponents, as_of, exclude_series=None):
    """Per-map NB means for all five players of `roster`; their kills sum to the team mean."""
    mean, size, n = league(history, as_of, exclude_series)
    if mean is None:
        raise ValueError('too little league history for the team-kill layer')
    team, opp = roster[0]['team_id'], opponents[0]['team_id']
    lam_team, cover_t = team_expectation(history, team, opp, as_of, exclude_series, mean)
    lam_opp, cover_o = team_expectation(history, opp, team, as_of, exclude_series, mean)
    rates = {p['player_id']: player_rates(history, p, as_of, exclude_series) for p in roster}
    ks = sum(r['kill_share'] for r in rates.values())
    players = {}
    for pid, r in rates.items():
        share = r['kill_share']/ks
        kills = lam_team*share
        assists = (lam_team-kills)*min(r['assist_share'], 1.0)
        # Deaths are not renormalised: deaths/opponent kills keeps denies, neutrals and
        # Roshan deaths that are not opponent hero kills.
        players[pid] = {'kill_share': share, 'assist_participation': r['assist_share'], 'death_share': r['death_share'],
                        'means': {'kills': kills, 'assists': assists, 'deaths': lam_opp*r['death_share'],
                                  'kills_assists': kills+assists}}
    return {'version': VERSION, 'team_kills': lam_team, 'opponent_kills': lam_opp, 'size': size,
            'league_team_kills': mean, 'league_team_maps': n, 'players': players,
            'coverage': {**cover_t, 'opponent_team_maps': cover_o['team_maps']}}


def layer(history, player, roster, opponents, as_of, exclude_series=None):
    """The forecast player's view of roster_layer(), plus the roster's expected kills."""
    full = roster_layer(history, roster, opponents, as_of, exclude_series)
    mine = full['players'][player['player_id']]
    return {**{k: v for k, v in full.items() if k != 'players'}, **mine,
            'roster_kills': {str(pid): p['means']['kills'] for pid, p in full['players'].items()},
            'release_allowed': False}


def nb_pmf(k, mean, size):
    if mean <= 0:
        return 1.0 if k == 0 else 0.0
    if size is None:
        return math.exp(k*math.log(mean)-mean-math.lgamma(k+1))
    p = size/(size+mean)
    return math.exp(math.lgamma(k+size)-math.lgamma(size)-math.lgamma(k+1)+size*math.log(p)+k*math.log1p(-p))


def probabilities(mean, size, line, maps=1):
    """P(over/under/push) of an m-map total, conditional on every scoped map being played."""
    if not number(line) or line < 0:
        raise ValueError('invalid line')
    mu = mean*maps
    r = size*maps if size is not None else None
    below = 0.0; push = 0.0
    for k in range(int(math.floor(line))+1):
        p = nb_pmf(k, mu, r)
        if k < line: below += p
        else: push += p
    # Quantiles by direct summation (bounded: counts above 1000 are not Dota player stats).
    def quantile(q):
        total = 0.0
        for k in range(1001):
            total += nb_pmf(k, mu, r)
            if total >= q: return k
        return 1000
    return {'p_over': max(0.0, 1-below-push), 'p_under': below, 'p_push': push, 'projection': mu,
            'median': quantile(.5), 'range80': [quantile(.1), quantile(.9)], 'conditional_on_played': True,
            'model_version': VERSION, 'release_allowed': False}
