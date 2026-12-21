"""sg-stats (2026-11-20): models for the soccer/tennis stat types the count model does not cover.

Every model here is built from component stats the history workers already store - nothing new is collected:

- Sums of counts (Goal + Assist, Cards, Shots Assisted): the per-game total is itself a count, so it gets the same
  overdispersed count predictive as every other count stat (expansion_forecasts.fit), on the summed series.
- First-half goals: regulation goals predictive, each goal falling in the first half with the league-wide share
  measured on past ESPN goal events (binomial thinning). No first-half box score is stored, so no first-half history.
- Fantasy scores (PrizePicks outfield / goalie, PrizePicks tennis): the book's scoring formula applied to each past
  game's components, then a predictive for a continuous score fitted on that per-game series (never a convolution
  of independent components: shots, shots on target and goals move together).
- Tennis 2nd-set total games: both players' second-set games from the stored set scores (finite score support).

Absent FotMob fields: FotMob's playerStats lists a player's stat only when it is non-zero (total_shots, crosses,
dribbles appear for 11-14 of 32 players in a probed EPL match while minutes / clearances / tackles appear for all).
A FotMob component is therefore 0 when FotMob reported that player's match (a stored 'minutes' row) and the field is
absent; without a minutes row the game is not used.

Grade leak guard: every component row used must be in expansion_forecasts.FORECAST_INPUTS (same frozen list).
Stakes: the soccer/tennis count model assigns no stakes; these models carry 0 units and a definite stake reason by
walk-forward tier (STAKE_TIERS, from C:/Users/tikic/cs2_scout_ops/logs/soccer_grades_1120/stats/). Forecasts of the
stats the count model already handles are untouched (their payloads and ids stay byte-identical).
"""
import math
from .contracts import parse_utc

VERSION = 'expansion-components-v1'

# PrizePicks soccer fantasy scoring (PrizePicks playbook, read 2026-11-20).
PP_OUTFIELD = {'goals': 10.0, 'assists': 5.0, 'shots': 1.0, 'shots_on_target': 1.0, 'passes_attempted': 0.05,
               'chances_created': 0.5, 'clearances': 1.0, 'tackles': 1.0, 'attempted_dribbles': 1.0, 'crosses': 0.5,
               'yellow_cards': -1.0, 'red_cards': -2.0, 'fouls': -0.5}
PP_GOALIE = {'start': 5.0, 'saves': 2.0, 'goals_conceded': -2.0, 'clean_sheet': 5.0}
# PrizePicks tennis fantasy scoring (Rotowire DFS Tennis 101 / PrizePicks): match played 10, game won 1, game lost -1,
# set won 3, set lost -3, ace 0.5, double fault -0.5.
PP_TENNIS = {'played': 10.0, 'games_won': 1.0, 'games_lost': -1.0, 'sets_won': 3.0, 'sets_lost': -3.0,
             'aces': 0.5, 'double_faults': -0.5}
FOTMOB_PARTS = frozenset({'passes_attempted', 'chances_created', 'clearances', 'tackles', 'attempted_dribbles',
                          'crosses', 'minutes'})

# stat -> (sport, kind, components)
MODELS = {
    'goals_assists': ('soccer', 'count_sum', {'goals': 1, 'assists': 1}),
    'cards': ('soccer', 'count_sum', {'yellow_cards': 1, 'red_cards': 1}),
    'shots_assisted': ('soccer', 'count_sum', {'chances_created': 1}),
    'fantasy_outfield': ('soccer', 'score', PP_OUTFIELD),
    'fantasy_goalie': ('soccer', 'score', PP_GOALIE),
    'fantasy_tennis': ('tennis', 'score', PP_TENNIS),
}
# (sport, stat, scope) handled here although the stat name is an ordinary one.
SCOPED = {('soccer', 'goals', 'first_half'): 'first_half_goals', ('tennis', 'games_played', 'set2'): 'set2_games'}
# Share of regulation goals scored in the first half (incl. first-half stoppage time), measured on ESPN goal events
# in the walk-forward tune window (stats/first_half_share.json). Set only from that measurement.
FIRST_HALF_GOAL_SHARE = 0.4420     # 2,393 of 5,414 scorer-credited goals, TUNE window
# Cards: the summed count settles 'any card' identically for a 0.5 line whatever a red card counts for; above it the
# Underdog rule (red = 1 or 2) is unverified, so those lines are not graded.
CARDS_MAX_LINE = 1.0

# Walk-forward tier per model, holdout Sep 1 - Nov 19 2026 (stats/wf_final/walkforward_summary.json):
# 'passed' = Brier beats the line base rate and every printed-chance band's 95% interval covers its mean chance;
# 'close' = Brier beats the base rate and every band is within 3 points (the live count model, scored the same way on
# fouls suffered, is within 2.5); 'failed' = neither. Tennis fantasy: scored on its games/sets part (no past
# aces / double faults in the test data) and failed. Every tier shows its letter and chance; all stake 0 units.
STAKE_TIERS = {'first_half_goals': 'passed', 'cards': 'close', 'shots_assisted': 'close', 'fantasy_outfield': 'close',
               'goals_assists': 'failed', 'fantasy_goalie': 'failed', 'set2_games': 'failed', 'fantasy_tennis': 'failed'}
STAKE_REASONS = {
    'passed': '0U: new model - passed its walk-forward calibration test; stakes wait for settled real lines.',
    'close': '0U: new model - walk-forward chances within 3 points of results; stakes wait for settled real lines.',
    'failed': '0U: new model - missed its walk-forward calibration test.',
    'untested': '0U: new model - no walk-forward test on this stat.',
}
# thin-2 components (soccer-grades-1120 gaps): players with 0-4 exact past games. Population prior per position group
# from the walk-forward TUNE window (before 2026-09-01), K by tune log loss / log density; holdout 2026-09-01..11-19
# scored once on the frozen definition (cs2_scout_ops/logs/soccer_grades_1120/gaps_1120/wf_thin2.py,
# thin2_walkforward.json). count: Gamma-Poisson (m0, alpha0); score: Normal (m0, sd), sd x sqrt(1 + 1/(n + K)).
# first_half_goals: thin-1's regulation-goals prior, then the measured first-half share (combination not tested).
THIN_COMPONENT = {
    'shots_assisted': {'kind': 'count', 'k': 3, 'tier': 'failed', 'source': 'fotmob chances_created',
                       'prior': {'G': (0.0302, 3.1616), 'D': (0.4203, 1.0663), 'M': (0.8185, 0.6342),
                                 'F': (0.7102, 0.5969), 'U': (0.6158, 0.9038)}},
    'goals_assists': {'kind': 'count', 'k': 20, 'tier': 'passed', 'source': 'espn goals + assists',
                      'prior': {'G': (0.0051, 0.02), 'D': (0.0863, 0.3546), 'M': (0.2136, 0.3953), 'F': (0.3974, 0.1409),
                                'U': (0.1531, 0.8942)}},
    'cards': {'kind': 'count', 'k': 20, 'tier': 'failed', 'source': 'espn yellow + red cards',
              'prior': {'G': (0.0651, 0.02), 'D': (0.1278, 0.02), 'M': (0.1611, 0.02), 'F': (0.1113, 0.02),
                        'U': (0.1308, 0.02)}},
    'first_half_goals': {'kind': 'count', 'k': 12, 'tier': 'untested', 'source': 'thin-1 goals prior, thinned',
                         'prior': {'D': (0.0352, 0.508), 'F': (0.222, 0.4282), 'G': (0.001, 0.02), 'M': (0.0943, 0.9243),
                                   'U': (0.0913, 1.4503)}},
    'fantasy_outfield': {'kind': 'score', 'k': 5, 'tier': 'failed', 'source': 'fotmob, PP outfield formula',
                         'prior': {'D': (8.613, 5.3313), 'M': (7.704, 6.173), 'F': (7.8585, 7.5829),
                                   'U': (8.0463, 6.3783)}},
    # thin-t2: PrizePicks tennis fantasy (full formula) per 'tour|best_of', theScore singles details (wf_thin_t2.py)
    'fantasy_tennis': {'kind': 'score', 'k': 20, 'tier': 'failed', 'source': 'thescore, PP tennis formula',
                       'group': 'tour_best_of', 'prior': {"atp|3": [11.2663, 10.4257], "atp|5": [12.8411, 15.1733], "wta|3": [9.4125, 11.3342]}},
    'fantasy_goalie': {'kind': 'score', 'k': 20, 'tier': 'failed', 'source': 'espn starting keepers',
                       'prior': {'G': (9.3569, 5.4284), 'U': (9.3569, 5.4284)}},
}


def _nb(mu, alpha):
    shape = 1 / alpha
    prob = shape / (shape + mu)
    support, mass, cumulative = [], [], 0.0
    for x in range(4096):
        px = math.exp(math.lgamma(x + shape) - math.lgamma(shape) - math.lgamma(x + 1)
                      + shape * math.log(prob) + x * math.log1p(-prob))
        support.append(x)
        mass.append(px)
        cumulative += px
        if x > mu and cumulative > 1 - 1e-10:
            break
    t = sum(mass)
    return support, [p / t for p in mass]


def _normal_quantile(p, mean, sd):
    lo, hi = -12.0, 12.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if _phi(mid) < p:
            lo = mid
        else:
            hi = mid
    return mean + sd * (lo + hi) / 2


def model_of(offer):
    """The sg-stats model name for an offer, or None when the count model handles it."""
    sport, stat, scope = offer.get('sport'), offer.get('stat'), offer.get('scope')
    if (sport, stat, scope) in SCOPED:
        return SCOPED[(sport, stat, scope)]
    spec = MODELS.get(stat)
    return stat if spec and spec[0] == sport else None


def history_scope(offer):
    """The stored scope a model's per-game series is built from."""
    m = model_of(offer)
    if m == 'set2_games':
        return 'set2'
    if offer['sport'] == 'soccer':
        return 'regulation'
    return 'full_game'


# ---------------------------------------------------------------- per-game series (worker side, research.publish)

def _rows(con, store, player, stat, scope, before):
    """{event_id: (value, source, known_at, start)} - the same validity rules as expansion_history._history: final,
    played, a value, every source agreeing, event started before `before`."""
    by_event = {}
    for row in store._latest_rows(con, 'stat', 'player_id=? AND stat=?', [player, stat], before, 2000):
        obs = store._rec(row)
        if obs.scope != scope:
            continue
        event = store._any_event(con, obs.event_id, before)
        if event and event.start_utc and parse_utc(event.start_utc) < parse_utc(before):
            by_event.setdefault(obs.event_id, []).append((obs, event))
    out = {}
    for eid, observations in by_event.items():
        if not all(o.final and o.participation == 'played' and o.value is not None for o, _ in observations) or \
                len({o.value for o, _ in observations}) != 1:
            continue
        obs, event = sorted(observations, key=lambda item: item[0].source)[0]
        out[eid] = (obs.value, obs.source, max((o.known_at for o, _ in observations), key=parse_utc), event.start_utc)
    return out


def pack_sources(pairs):
    """[[source, stat], ...] -> 'espn:assists+goals;fotmob:minutes' (compact: research.json has a size budget)."""
    by = {}
    for src, stat in pairs:
        by.setdefault(src, set()).add(stat)
    return ';'.join(f"{src}:{'+'.join(sorted(stats))}" for src, stats in sorted(by.items()))


def unpack_sources(text):
    if not isinstance(text, str) or not text:
        return []
    out = []
    for part in text.split(';'):
        src, _, stats = part.partition(':')
        out += [[src, s] for s in stats.split('+') if s]
    return out


def _opponent_sets(catalog, eid, player):
    past = (catalog or {}).get(eid) or {}
    sets = past.get('set_scores') or {}
    if player not in sets or len(sets) != 2:
        return None, None
    other = next(k for k in sets if k != player)
    return sets[player], sets[other]


def _conceded(catalog, eid, player):
    past = (catalog or {}).get(eid) or {}
    team = next((p.get('team_id') for p in past.get('players', []) if p.get('id') == player), None)
    scores = past.get('scores') or {}
    if not team or team not in scores or len(scores) != 2:
        return None
    return next(v for k, v in scores.items() if k != team)


def games(con, store, offer, player, before, catalog=None, limit=20):
    """Per-game values of the offer's model, newest first, each with the component sources it read."""
    model = model_of(offer)
    if model is None:
        return []
    scope = history_scope(offer)
    out = []
    if model == 'first_half_goals':
        for eid, (v, src, known, start) in _rows(con, store, player, 'goals', scope, before).items():
            out.append({'event_id': eid, 'date': start, 'value': v, 'source': src, 'known_at': known,
                        'sources': pack_sources([[src, 'goals']])})
    elif model == 'set2_games':
        for eid, (v, src, known, start) in _rows(con, store, player, 'games_won', 'set2', before).items():
            mine, theirs = _opponent_sets(catalog, eid, player)
            if not mine or len(mine) < 2 or mine[1] != v:
                continue
            out.append({'event_id': eid, 'date': start, 'value': v + theirs[1], 'source': src, 'known_at': known,
                        'sources': pack_sources([[src, 'games_won']])})
    else:
        _, kind, parts = MODELS[model]
        need = [p for p in parts if p not in ('start', 'goals_conceded', 'clean_sheet', 'played', 'games_lost',
                                              'sets_lost')]
        if model == 'fantasy_tennis':
            need = ['games_won', 'sets_won', 'aces', 'double_faults']
        fotmob = [p for p in need if p in FOTMOB_PARTS]
        espn = [p for p in need if p not in FOTMOB_PARTS]
        series = {p: _rows(con, store, player, p, scope, before) for p in espn}
        minutes = _rows(con, store, player, 'minutes', scope, before) if fotmob else {}
        fm = {p: _rows(con, store, player, p, scope, before) for p in fotmob}
        anchor = series[espn[0]] if espn else minutes
        for eid in anchor:
            if any(eid not in series[p] for p in espn) or (fotmob and eid not in minutes):
                continue
            vals, srcs, known = {}, [], []
            for p in espn:
                v, src, k, start = series[p][eid]
                vals[p] = v
                srcs.append([src, p])
                known.append(k)
            if fotmob:
                v, src, k, start = minutes[eid]
                srcs.append([src, 'minutes'])
                known.append(k)
                for p in fotmob:
                    hit = fm[p].get(eid)
                    vals[p] = hit[0] if hit else 0.0          # FotMob lists non-zero fields only (module doc)
                    if hit:
                        srcs.append([hit[1], p])
                        known.append(hit[2])
            start = anchor[eid][3]
            if model == 'fantasy_goalie':
                conceded = _conceded(catalog, eid, player)
                if conceded is None:
                    continue
                value = PP_GOALIE['start'] + PP_GOALIE['saves'] * vals['saves'] + \
                    PP_GOALIE['goals_conceded'] * conceded + (PP_GOALIE['clean_sheet'] if conceded == 0 else 0.0)
                srcs.append(['catalog', 'score'])
            elif model == 'fantasy_tennis':
                mine, theirs = _opponent_sets(catalog, eid, player)
                if not mine or sum(mine) != vals['games_won']:
                    continue
                lost_games = sum(theirs)
                won_sets = vals['sets_won']
                lost_sets = sum(b > a for a, b in zip(mine, theirs))
                value = (PP_TENNIS['played'] + vals['games_won'] - lost_games + 3 * won_sets - 3 * lost_sets +
                         0.5 * vals['aces'] - 0.5 * vals['double_faults'])
            else:
                value = sum(w * vals[p] for p, w in parts.items())
            value = round(value, 4)
            out.append({'event_id': eid, 'date': start, 'value': value, 'source': srcs[0][0],
                        'known_at': max(known, key=parse_utc), 'sources': pack_sources(srcs)})
    return sorted(out, key=lambda r: (parse_utc(r['date']), r['event_id']), reverse=True)[:limit]


# ---------------------------------------------------------------- predictive distributions (pure)

def count_predictive(values):
    """The count model's Poisson-Gamma posterior predictive (expansion_forecasts.fit, same formulas) -> support, mass."""
    n = len(values)
    avg = sum(values) / n
    mu = (sum(values) + .5) / n
    variance = sum((v - avg) ** 2 for v in values) / (n - 1)
    alpha = max(1 / (sum(values) + .5), (variance - mu) / (mu * mu))
    shape = 1 / alpha
    prob = shape / (shape + mu)
    support, mass, cumulative = [], [], 0.0
    for k in range(4096):
        pk = math.exp(math.lgamma(k + shape) - math.lgamma(shape) - math.lgamma(k + 1)
                      + shape * math.log(prob) + k * math.log1p(-prob))
        support.append(k)
        mass.append(pk)
        cumulative += pk
        if k > mu and cumulative > 1 - 1e-10:
            break
    if sum(mass) < 1 - 1e-6:
        return None, None
    total = sum(mass)
    return support, [p / total for p in mass]


# Population prior for the component count models: (prior mean per game, strength in pseudo-games). The count model's
# fixed half-count prior over-states rare events (walk-forward: Goal + Assist printed 12.4% Over vs 7.7% observed),
# so these models shrink each player's rate toward the population mean instead. Both numbers per model come from the
# walk-forward TUNE window only (stats/count_prior_tuning.json); k = None keeps the count model's own formula.
COUNT_PRIOR = {'goals_assists': (0.1531, 8), 'cards': (0.1308, 16), 'shots_assisted': (0.6568, 4),
               'first_half_goals': (0.0897, 8)}   # first_half_goals: the prior is on regulation goals, then thinned


def prior_count_predictive(values, model):
    """Gamma-Poisson predictive with a population prior: rate mean (sum + k*m0) / (n + k); dispersion as the count
    model (observed over-dispersion only widens it). Falls back to count_predictive when no prior is set."""
    m0, k = COUNT_PRIOR.get(model, (None, None))
    if not k:
        return count_predictive(values)
    n = len(values)
    total = sum(values)
    mu = (total + k * m0) / (n + k)
    avg = total / n
    variance = sum((v - avg) ** 2 for v in values) / (n - 1)
    alpha = max(1 / (total + k * m0), (variance - mu) / (mu * mu))
    shape = 1 / alpha
    prob = shape / (shape + mu)
    support, mass, cumulative = [], [], 0.0
    for x in range(4096):
        px = math.exp(math.lgamma(x + shape) - math.lgamma(shape) - math.lgamma(x + 1)
                      + shape * math.log(prob) + x * math.log1p(-prob))
        support.append(x)
        mass.append(px)
        cumulative += px
        if x > mu and cumulative > 1 - 1e-10:
            break
    if sum(mass) < 1 - 1e-6:
        return None, None
    t = sum(mass)
    return support, [p / t for p in mass]


def thin(support, mass, share):
    """Binomial thinning: each counted event lands in the sub-period with probability `share`."""
    out = [0.0] * len(support)
    for n, pn in zip(support, mass):
        if pn < 1e-15:
            continue
        for k in range(n + 1):
            out[k] += pn * math.comb(n, k) * share ** k * (1 - share) ** (n - k)
    total = sum(out)
    return support, [p / total for p in out]


def _t_cdf(x, df):
    """Student-t CDF via the regularized incomplete beta function (continued fraction)."""
    if df <= 0:
        raise ValueError('df')
    t = df / (df + x * x)
    ib = _betainc(df / 2, .5, t)
    return 1 - .5 * ib if x > 0 else .5 * ib


def _betainc(a, b, x):
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    if x < (a + 1) / (a + b + 2):
        return math.exp(lbeta) * _cf(a, b, x) / a
    return 1 - math.exp(lbeta) * _cf(b, a, 1 - x) / b


def _cf(a, b, x):
    tiny = 1e-300
    c, d = 1.0, 1 - (a + b) * x / (a + 1)
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((a + m2 - 1) * (a + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + aa / c if abs(1 + aa / c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (a + b + m) * x / ((a + m2) * (a + m2 + 1))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + aa / c if abs(1 + aa / c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-12:
            break
    return h


# Fantasy-score predictive: Student-t on the per-game series. SCORE_SD_FLOOR keeps a short run of near-identical
# games from looking certain; SCORE_WIDEN is the walk-forward-tuned scale on the sample spread (tune window only).
SCORE_SD_FLOOR = {'fantasy_outfield': 2.0, 'fantasy_goalie': 3.0, 'fantasy_tennis': 4.0}
SCORE_WIDEN = {'fantasy_outfield': 1.0, 'fantasy_goalie': 1.0, 'fantasy_tennis': 1.0}


def score_predictive(values, model):
    """-> (mean, scale, df): location-scale Student-t predictive for a new game's score."""
    n = len(values)
    mean = sum(values) / n
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1))
    sd = max(sd, SCORE_SD_FLOOR[model]) * SCORE_WIDEN[model]
    return mean, sd * math.sqrt(1 + 1 / n), n - 1


# Per-model predictive family, chosen on the walk-forward TUNE window by log loss (stats/fantasy_widen_tuning.json):
# 'kde' = Gaussian-kernel mixture on the past games (keeps the right skew a goal adds), 't' = Student-t.
SCORE_METHOD = {'fantasy_outfield': 'kde', 'fantasy_goalie': 't', 'fantasy_tennis': 'kde'}
# Regression to the population: past scores move toward m0 by share lam before the predictive is fitted (TUNE window,
# stats/fantasy_widen_tuning.json). lam 0 = no shrinkage.
SCORE_SHRINK = {'fantasy_outfield': (8.0463, 0.2), 'fantasy_goalie': (9.3569, 0.4), 'fantasy_tennis': (0.0, 0.0)}


def shrunk(values, model):
    m0, lam = SCORE_SHRINK.get(model, (0.0, 0.0))
    if not lam:
        return list(values)
    mean = sum(values) / len(values)
    return [v + lam * (m0 - mean) for v in values]


def _phi(z):
    return .5 * math.erfc(-z / math.sqrt(2))


def kde_bandwidth(values, model):
    n = len(values)
    mean = sum(values) / n
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1))
    return max(sd, SCORE_SD_FLOOR[model]) * 1.06 * n ** -.2 * SCORE_WIDEN[model]


def score_probs(values, model, line, method=None):
    """-> (mean, scale, df, p_over) for a new game's score; df None for the kernel mixture."""
    method = method or SCORE_METHOD[model]
    values = shrunk(values, model)
    if method == 'kde':
        h = kde_bandwidth(values, model)
        over = sum(1 - _phi((line - v) / h) for v in values) / len(values)
        return sum(values) / len(values), h, None, over
    mean, scale, df = score_predictive(values, model)
    over = 1 - _t_cdf((line - mean) / scale, df)
    return mean, scale, df, over


def score_quantile(p, values, model, method=None):
    method = method or SCORE_METHOD[model]
    if method != 'kde':
        mean, scale, df = score_predictive(shrunk(values, model), model)
        return t_quantile(p, mean, scale, df)
    lo, hi = min(values) - 60.0, max(values) + 60.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if 1 - score_probs(values, model, mid, 'kde')[3] < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def t_quantile(p, mean, scale, df):
    lo, hi = -60.0, 60.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if _t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return mean + scale * (lo + hi) / 2


# ---------------------------------------------------------------- the forecast fit

def fit(offer, facts, now, inputs, parse_utc, min_games):
    """Same contract as expansion_forecasts.fit for the sg-stats models: (fitted, None) or (None, reason).
    Called after fit()'s identity / event / competition / future-context checks."""
    model = model_of(offer)
    ident = facts.get('identity') or {}
    sport, scope = offer['sport'], offer['scope']
    context = facts.get('context') or {}
    if model == 'cards' and offer['line'] >= CARDS_MAX_LINE:
        return None, 'cards_rule_unverified'
    if sport == 'soccer' and scope not in ('full_game', 'regulation', 'first_half'):
        return None, 'period_not_modelled'
    scope_rule = settle_as = tennis_rule = None
    if sport == 'soccer' and scope == 'full_game' and model != 'first_half_goals':
        from .expansion_forecasts import REGULATION_LEAGUES
        if ident['competition'] not in REGULATION_LEAGUES:
            # soccer-grades-1120: the sg-scope rule, exactly as the count path (expansion_forecasts.fit): no extra time
            # possible -> regulation total; possible -> the platform rule. ET_SHARE = 0 (the walk-forward rejected the
            # extra-time mixture), so both settle paths use the regulation predictive; only the review scope differs.
            from . import expansion_scope
            scope_rule = facts.get('scope_rule') or {}
            settle_as = expansion_scope.settlement(offer['platform'], scope_rule.get('extra_time'), offer)
            if settle_as is None:
                return None, 'extra_time_scope_unverified'
            p_et = scope_rule.get('p_extra_time')
            if settle_as == 'regulation_plus_extra_time' and (not isinstance(p_et, (int, float)) or isinstance(p_et, bool)
                                                              or not 0 <= p_et < 1):
                return None, 'extra_time_scope_unverified'   # same gate as the count path
    if sport == 'soccer' and model != 'first_half_goals' and scope == 'first_half':
        return None, 'period_not_modelled'
    if model == 'fantasy_tennis' and context.get('best_of') is None and (facts.get('format_rule') or {}).get('best_of') in (3, 5):
        tennis_rule = facts['format_rule']              # sg-scope tour rule (ESPN Grand Slam flag), full-match lines
        context = {**context, 'best_of': tennis_rule['best_of']}
    if model == 'fantasy_tennis' and context.get('best_of') not in (3, 5):
        return None, 'match_format_missing'
    expected = history_scope(offer)
    if facts.get('scope') != expected:
        return None, 'history_period_mismatch'
    support = list(range(6, 14)) if model == 'set2_games' else None
    # First-half goals read regulation goals: kept under 'model_games' so no member view counts them as 1H results.
    pool = facts.get('model_games') or facts.get('games') or []
    # xc-1 (expansion_forecasts.xcomp_applies): another competition's games only when the fixture's own leave < min_games
    foreign = [g for g in pool if g.get('competition')]
    if foreign:
        pool = [g for g in pool if not g.get('competition')]

    def pick(candidates):
        picked, seen = [], set()
        for g in sorted(candidates, key=lambda x: (parse_utc(x['date']),
                         parse_utc(x.get('known_at') or x['date'])), reverse=True):
            value = g.get('value')
            srcs = unpack_sources(g.get('sources'))
            comp = g.get('competition') or ident.get('competition')
            if not srcs or any((comp, s, p) not in inputs for s, p in srcs if s != 'catalog'):
                continue   # weight 0: a component outside FORECAST_INPUTS (grade leak guard; xc-1: the game's own)
            if (g['event_id'] == ident['event_id'] or g['event_id'] in seen or
                    not g.get('known_at') or parse_utc(g['known_at']) > parse_utc(now) or
                    parse_utc(g['date']) >= parse_utc(now) or isinstance(value, bool) or
                    not isinstance(value, (int, float)) or not math.isfinite(value)):
                continue
            if MODELS.get(model, (None, 'count_sum'))[1] == 'count_sum' or model in ('first_half_goals', 'set2_games'):
                if value < 0 or int(value) != value:
                    continue
            if sport == 'tennis' and model == 'fantasy_tennis' and g.get('best_of') != context.get('best_of'):
                continue
            if sport == 'tennis' and context.get('surface') and g.get('surface') != context['surface']:
                continue
            if support is not None and value not in support:
                continue
            seen.add(g['event_id'])
            picked.append(g)
            if len(picked) == 20:
                break
        return picked
    picked = pick(pool)
    if len(picked) < min_games and foreign and sport == 'soccer':
        from .expansion_forecasts import xcomp_applies
        if xcomp_applies(ident.get('competition')):
            picked = pick(pool + foreign)
    thin_spec = None
    if len(picked) < min_games:
        spec = THIN_COMPONENT.get(model)
        if spec is None:
            return None, 'more_exact_history_needed'
        from .expansion_forecasts import position_group
        if spec.get('group') == 'tour_best_of':
            group = f"{'wta' if ident.get('competition') in ('wta', 'wta125') else 'atp'}|{context.get('best_of')}"
            if group not in spec['prior']:
                return None, 'more_exact_history_needed'
        else:
            group = position_group(facts.get('role') or offer.get('role'))
            group = group if group in spec['prior'] else 'U'
        m0, second = spec['prior'][group]
        thin_spec = {'version': 'thin-t2' if spec.get('group') == 'tour_best_of' else 'thin-2', 'group': group,
                     'k': spec['k'], 'm0': m0,
                     ('sd' if spec['kind'] == 'score' else 'alpha0'): second, 'games': len(picked),
                     'tier': spec['tier'], 'prior': spec['source']}
    values = [g['value'] for g in picked]
    n, line = len(values), offer['line']
    if thin_spec is not None:
        return _thin_fit(model, thin_spec, values, line, picked, expected, scope_rule, settle_as, tennis_rule), None
    if model in ('fantasy_outfield', 'fantasy_goalie', 'fantasy_tennis'):
        mean, scale, df, p_over = score_probs(values, model, line)
        probs = {'over': p_over, 'under': 1 - p_over, 'push': 0.0}
        projection = mean
        distribution = 'score-kernel-mixture' if SCORE_METHOD[model] == 'kde' else 'score-student-t'
        quantiles = [round(score_quantile(.1, values, model), 2), round(score_quantile(.9, values, model), 2)]
    else:
        if support is not None:
            mass = [(values.count(k) + 1 / len(support)) / (n + 1) for k in support]
            distribution = 'finite-score-dirichlet'
        else:
            support, mass = prior_count_predictive(values, model)
            if support is None:
                return None, 'distribution_tail_unresolved'
            distribution = 'overdispersed-count-predictive'
            if model == 'first_half_goals':
                support, mass = thin(support, mass, FIRST_HALF_GOAL_SHARE)
                distribution = 'regulation-count-thinned-first-half'
        probs = {name: sum(p for k, p in zip(support, mass) if rule(k)) for name, rule in
                 [('over', lambda k: k > line), ('under', lambda k: k < line), ('push', lambda k: k == line)]}
        projection = sum(k * p for k, p in zip(support, mass))
        cumulative, quantiles = 0, []
        for k, p in zip(support, mass):
            cumulative += p
            if not quantiles and cumulative >= .1:
                quantiles.append(k)
            if len(quantiles) == 1 and cumulative >= .9:
                quantiles.append(k)
                break
    tier = STAKE_TIERS.get(model, 'failed')
    return {'model_version': VERSION, 'component_model': model, 'distribution': distribution, 'sample': n,
            'projection': projection, 'range80': quantiles,
            'p_over': probs['over'], 'p_under': probs['under'], 'p_push': probs['push'],
            'inputs': picked, 'history_scope': expected,
            'context_used': {k: context[k] for k in ('best_of', 'surface') if k in context} if sport == 'tennis' else {},
            'calibrated': False, 'stake_tier': tier, **_scope_fields(scope_rule, settle_as, tennis_rule)}, None


def _thin_fit(model, spec, values, line, picked, expected, scope_rule, settle_as, tennis_rule):
    n = len(values)
    mu = (sum(values) + spec['k'] * spec['m0']) / (n + spec['k'])
    if 'sd' in spec:
        sd = spec['sd'] * math.sqrt(1 + 1 / (n + spec['k']))
        p_over = 1 - _phi((line - mu) / sd)
        probs = {'over': p_over, 'under': 1 - p_over, 'push': 0.0}
        projection, distribution = mu, 'thin-population-normal'
        quantiles = [round(_normal_quantile(.1, mu, sd), 2), round(_normal_quantile(.9, mu, sd), 2)]
    else:
        support, mass = _nb(mu, spec['alpha0'])
        distribution = 'thin-population-count'
        if model == 'first_half_goals':
            support, mass = thin(support, mass, FIRST_HALF_GOAL_SHARE)
            distribution = 'thin-population-count-thinned-first-half'
        probs = {name: sum(p for k, p in zip(support, mass) if rule(k)) for name, rule in
                 [('over', lambda k: k > line), ('under', lambda k: k < line), ('push', lambda k: k == line)]}
        projection = sum(k * p for k, p in zip(support, mass))
        cumulative, quantiles = 0, []
        for k, p in zip(support, mass):
            cumulative += p
            if not quantiles and cumulative >= .1:
                quantiles.append(k)
            if len(quantiles) == 1 and cumulative >= .9:
                quantiles.append(k)
                break
    return {'model_version': VERSION, 'component_model': model, 'distribution': distribution, 'sample': n,
            'projection': projection, 'range80': quantiles,
            'p_over': probs['over'], 'p_under': probs['under'], 'p_push': probs['push'],
            'inputs': picked, 'history_scope': expected, 'context_used': {}, 'calibrated': False,
            'stake_tier': spec['tier'], 'thin_model': spec, **_scope_fields(scope_rule, settle_as, tennis_rule)}


def _scope_fields(scope_rule, settle_as, tennis_rule):
    """The sg-scope fields the count path writes (expansion_forecasts.fit), only on lines that rule unlocked."""
    out = {}
    if scope_rule is not None:
        out['scope_rule'] = {k: scope_rule[k] for k in ('version', 'extra_time', 'basis', 'stage', 'stage_type',
                             'p_extra_time', 'p_basis') if scope_rule.get(k) is not None}
        out['settlement_scope'] = settle_as
        if settle_as == 'regulation_plus_extra_time':
            out['settle_scopes'] = ['full_game', 'regulation']   # extra-time box totals first, else the 90 minutes
    if tennis_rule is not None:
        out['format_rule'] = {k: tennis_rule[k] for k in ('best_of', 'basis') if k in tennis_rule}
    return out


# ---------------------------------------------------------------- settlement of a component forecast (model review)

def actual(forecast, by_key):
    """Component total for a settled soccer forecast from the event's stored observations, or None (missing,
    conflicting or non-participation never becomes 0). by_key: {(player, stat, scope): [(row, obs), ...]}."""
    for scope in forecast.get('settle_scopes') or [forecast['history_scope']]:
        got = _actual_at(forecast, by_key, scope)     # sg-scope: extra-time box totals first when the line counts them
        if got[1]:
            return got
    return None, []


# audit_1128 expsettle: the component models settlement can review from an event's stored rows. The rest have no stored
# result that matches the book's rule: no first-half box score (first_half_goals); the goalie score needs the start, the
# goals conceded while on the pitch and the clean-sheet rule (fantasy_goalie); the tennis score's PrizePicks formula is
# not read from PrizePicks itself (fantasy_tennis). Their forecasts never get a review, so workspace_expansion keeps
# them off slips (UNSETTLED_COMPONENTS there must equal UNSETTLED here - pinned by a test).
# 2nd Set Total Games (set2_games) settles from both players' set-2 games only with TENNIS_SET2_SETTLE=1: PrizePicks
# publishes no tennis settlement rule (does a set-2 tiebreak count as 13 games? a retirement mid-set?) - owner decision.
# DEFAULT OFF: no review (the origin/main rule) and the line stays off slips; unsettled() is the call-time set.
SET2_MODEL = 'set2_games'
SETTLED = frozenset({'goals_assists', 'cards', 'shots_assisted', 'fantasy_outfield'})
UNSETTLED = frozenset(set(MODELS) | set(SCOPED.values())) - SETTLED      # with set2_games (TENNIS_SET2_SETTLE off)


def set2_settle_on():
    """TENNIS_SET2_SETTLE=1 enables 2nd-set total games settlement; unset / anything else = off. workspace_expansion
    reads the same variable (it never imports this module): set it on both services together."""
    import os
    return os.environ.get('TENNIS_SET2_SETTLE', '0') == '1'


def unsettled():
    return UNSETTLED - {SET2_MODEL} if set2_settle_on() else UNSETTLED


def _set2_actual(forecast, by_key):
    """2nd-set total games: both players' stored set-2 games won in this event (one value per player, every row final,
    played and agreeing). Not exactly two players with set-2 rows (set 2 not played, a source gap) -> no answer."""
    players = {}
    for (player, stat, scope), cands in by_key.items():
        if stat == 'games_won' and scope == 'set2':
            players[player] = cands
    if forecast['identity']['player_id'] not in players or len(players) != 2:
        return None, []
    total, used = 0.0, []
    for cands in players.values():
        values = {o.value for _, o in cands}
        if not (all(o.final and o.participation == 'played' and o.value is not None and math.isfinite(o.value)
                    for _, o in cands) and len(values) == 1):
            return None, [c for cs in players.values() for c in cs]
        total += next(iter(values))
        used += cands
    return round(total, 4), used


def _actual_at(forecast, by_key, scope):
    model = forecast.get('component_model')
    if model == SET2_MODEL:
        return _set2_actual(forecast, by_key) if set2_settle_on() else (None, [])
    if model not in SETTLED:
        return None, []
    _, _, parts = MODELS[model]
    pid = forecast['identity']['player_id']
    total, used = 0.0, []

    def one(stat):
        cands = by_key.get((pid, stat, scope), [])
        if not cands:
            return None, []
        values = {o.value for _, o in cands}
        ok = all(o.final and o.participation == 'played' and o.value is not None and math.isfinite(o.value)
                 for _, o in cands) and len(values) == 1
        return (next(iter(values)) if ok else False), cands

    fotmob_seen = None
    for stat, w in parts.items():
        v, cands = one(stat)
        if v is None and stat in FOTMOB_PARTS:
            if fotmob_seen is None:
                fotmob_seen, mc = one('minutes')
                used += mc
            if fotmob_seen in (None, False):
                return None, []
            v = 0.0
        if v is None or v is False:
            return None, []
        used += cands
        total += w * v
    return round(total, 4), used
