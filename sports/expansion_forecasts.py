"""Bounded, immutable forecasts for the two expansion sports.

Version one is an explicitly uncalibrated historical count model, not a claim
of improved accuracy. It models game-to-game dispersion and uncertainty in the
mean; recent hit rates are never substituted for predicted probabilities.
Only the worker fits it. Member requests read the materialized publication.
"""
from contextlib import closing
import hashlib
import json
import math
import sqlite3
import time
from functools import lru_cache

from gradecore import policy
from . import expansion_board as boards, expansion_research as research, expansion_scope, expansion_stats as stats, store
from . import expansion_thin_tennis as thin_tennis
from .contracts import now_utc, parse_utc
from .expansion import COMPETITIONS, isolated_database
from .expansion_history import atomic_json, FM_ZERO_STATS, fm_zero_fill_on, fm_zero_settle_on, tennis_history_depth_on, HISTORY_DEPTH_VERSION
from .expansion_soccer_detail import GATED_PLAYERS, drop_gated_fotmob

VERSION = 'expansion-count-predictive-v1.1'
MIN_GAMES = 5
MAX_BYTES = 128 * 1024 * 1024
# These competitions do not use extra time in league fixtures. Knockout,
# playoff and international schedules are deliberately not inferred from names.
REGULATION_LEAGUES = {'eng.1', 'esp.1', 'ger.1', 'ita.1', 'fra.1', 'bra.1', 'por.1', 'sco.1', 'tur.1'}
SOCCER_COUNTS = {'shots', 'shots_on_target', 'passes_attempted', 'tackles', 'saves',
                 'goals', 'assists', 'crosses', 'clearances', 'fouls', 'attempted_dribbles', 'shots_assisted'}


def _inputs():
    """The (competition, source, stat) history rows the forecast may read: exactly what 53dad0b's collectors wrote,
    written out here (NOT derived from the collectors' tables, which grow). A new competition, a new source or a new
    stat name gets no forecast input until a walk-forward test promotes it (factor rule). Research shows everything."""
    base_soccer = ('eng.1', 'esp.1', 'ger.1', 'ita.1', 'fra.1', 'usa.1', 'bra.1', 'arg.1', 'mex.1', 'ned.1', 'por.1',
                   'sco.1', 'bel.1', 'tur.1', 'uefa.champions', 'fifa.friendly', 'uefa.nations', 'fifa.worldq.uefa',
                   'fifa.worldq.conmebol', 'fifa.worldq.concacaf', 'fifa.worldq.afc', 'fifa.worldq.caf', 'fifa.world',
                   'concacaf.nations.league')
    espn_soccer = ('shots', 'shots_on_target', 'goals', 'assists', 'saves', 'fouls', 'fouls_suffered', 'yellow_cards',
                   'red_cards')
    fotmob = ('minutes', 'passes_attempted', 'tackles', 'crosses', 'clearances', 'attempted_dribbles', 'chances_created',
              'xg', 'xa', 'touches', 'touches_opposition_box', 'interceptions', 'corners_taken')
    sets = ('games_won', 'games_played', 'sets_won', 'sets_played', 'tie_breakers_played')
    rows = {(c, 'espn', s) for c in base_soccer for s in espn_soccer}
    rows |= {(c, 'fotmob', s) for c in ('bra.1', 'eng.1', 'esp.1', 'ger.1', 'ita.1', 'fra.1') for s in fotmob}
    rows |= {(c, 'espn', s) for c in ('atp', 'wta') for s in sets}
    rows |= {(c, 'thescore', s) for c in ('atp', 'wta')
             for s in ('aces', 'double_faults', 'breakpoints_won', 'points_won', 'tiebreaks_won')}
    rows |= {(c, '365scores', s) for c in ('atp_challenger', 'wta125') for s in sets + (
        'aces', 'double_faults', 'breakpoints_won', 'service_games_won', 'points_won', 'service_points_won',
        'first_serve_points_won', 'second_serve_points_won')}
    return frozenset(rows)


def _promoted():
    """sg-scope (2026-11-20): rows promoted by the pre-registered walk-forward (cs2_scout_ops/logs/soccer_grades_1120/
    scope/walkforward_report.json + walkforward_fotmob.json; criterion: upper 95% bound of ECE minus the graded
    eng.1/ita.1 control <= 0.03 and |mean chance - over rate| <= 0.03, chronological, inputs known before each fixture).
    aus.1 ESPN: 40,598 line tests on 321 matches, ECE 0.0117 vs control 0.0114 (diff CI -0.0041 .. 0.0047), bias
    +0.0096 -> PASS; promoted only for the stats tested one by one and inside the same bias bound: shots, shots on
    target, goals, assists, fouls. aus.1 saves (548 tests, bias -0.054, ECE 0.050) is NOT promoted; fouls suffered /
    cards were not tested. FotMob (the five modelled count stats; control eng.1 FotMob, ECE 0.0153): mex.1 26,245
    tests ECE 0.0159 (diff CI -0.0078 .. 0.0096), aus.1 14,796 / 0.0197 (-0.0068 .. 0.0153), usa.1 43,135 / 0.0176
    (-0.0048 .. 0.0095), uefa.champions 10,371 / 0.0104 (-0.0100 .. 0.0075), |bias| <= 0.0081 -> PASS.
    Written out, never derived from the collectors' growing tables."""
    espn_tested = ('shots', 'shots_on_target', 'goals', 'assists', 'fouls')
    fotmob_counts = ('passes_attempted', 'tackles', 'crosses', 'clearances', 'attempted_dribbles')
    rows = {('aus.1', 'espn', s) for s in espn_tested}
    rows |= {(c, 'fotmob', s) for c in ('mex.1', 'aus.1', 'usa.1', 'uefa.champions') for s in fotmob_counts}
    return frozenset(rows)


PROMOTED_INPUTS = _promoted()
# thin-1 (soccer-grades-1120): count lines of players with 0-4 earlier exact games in the competition - the count
# model below refuses them (more_exact_history_needed). Gamma-Poisson predictive with a population prior per
# (position group, stat): rate mean (sum + K*m0) / (n + K), dispersion alpha0 of the population. m0 / alpha0 / K from
# the walk-forward TUNE window (ESPN boxes before 2026-09-01, eng.1 ita.1 aus.1 mex.1 usa.1 UCL); holdout
# 2026-09-01..11-19 scored once against the pre-registered sg-stats tier rule
# (cs2_scout_ops/logs/soccer_grades_1120/integrate/wf/thin1_walkforward.json): shots / shots on target / goals /
# fouls passed, assists passed (Brier equal to the base rate to 4 decimals), saves failed. Synthetic lines.
# Every thin-1 line is 0U with its tier reason. Never used when the count model has its 5 games.
THIN_VERSION = 'thin-1'
THIN_PRIOR = {
    'assists': {'D': (0.0423, 1.1872), 'F': (0.0938, 0.8672), 'G': (0.005, 0.02), 'M': (0.0841, 0.6976), 'U': (0.065, 1.1845)},
    'fouls': {'D': (0.8094, 0.1924), 'F': (0.7924, 0.3571), 'G': (0.0187, 0.02), 'M': (0.8407, 0.2753), 'U': (0.7449, 0.3732)},
    'goals': {'D': (0.0352, 0.508), 'F': (0.222, 0.4282), 'G': (0.001, 0.02), 'M': (0.0943, 0.9243), 'U': (0.0913, 1.4503)},
    'saves': {'G': (3.006, 0.1097), 'U': (3.006, 0.1097)},
    'shots': {'D': (0.4653, 0.5669), 'F': (1.5816, 0.3923), 'G': (0.0025, 0.02), 'M': (0.9667, 0.5759), 'U': (0.8374, 0.9157)},
    'shots_on_target': {'D': (0.1292, 0.5659), 'F': (0.6178, 0.4358), 'G': (0.0011, 0.02), 'M': (0.3173, 0.7475), 'U': (0.2867, 1.2043)},
}
THIN_K = {'shots': 3, 'shots_on_target': 5, 'goals': 12, 'assists': 20, 'saves': 20, 'fouls': 5}
THIN_TIERS = {'shots': 'passed', 'shots_on_target': 'passed', 'goals': 'passed', 'assists': 'passed', 'fouls': 'passed',
              'saves': 'failed'}
THIN_REASONS = {
    'passed': '0U: fewer than 5 past games - population-prior model passed its walk-forward test; stakes wait for settled real lines.',
    'close': '0U: fewer than 5 past games - population-prior model within 3 points in its walk-forward test.',
    'failed': '0U: fewer than 5 past games - population-prior model missed its walk-forward test.',
    'untested': '0U: fewer than 5 past games - population-prior model, no walk-forward test on this stat.',
}
# thin-2 (soccer-grades-1120 gaps): the FotMob count stats thin-1 does not cover, same Gamma-Poisson population-prior
# form, (m0, alpha0) per position group from the walk-forward TUNE window (FotMob top-5 league matches before
# 2026-09-01, usualPosition groups), K by tune log loss; holdout 2026-09-01..11-19 scored once against the frozen
# definition (cs2_scout_ops/logs/soccer_grades_1120/gaps_1120/wf_thin2.py, thin2_walkforward.json): passes close,
# crosses close, attempted dribbles passed, tackles failed, clearances failed. Every thin-2 line is 0U (decision 3).
# Caveat kept from sg-stats: the live crosses / attempted-dribbles histories hold only non-zero games.
THIN2_VERSION = 'thin-2'
THIN2_PRIOR = {
    'passes_attempted': {'G': (32.3765, 0.067), 'D': (39.3118, 0.3574), 'M': (29.7197, 0.4524), 'F': (14.1935, 0.5557), 'U': (28.646, 0.5359)},
    'tackles': {'G': (0.0264, 1.7253), 'D': (1.3439, 0.3124), 'M': (1.2789, 0.4221), 'F': (0.61, 0.7262), 'U': (1.0368, 0.6137)},
    'crosses': {'G': (0.001, 1.0), 'D': (0.9768, 2.3923), 'M': (1.4825, 1.5961), 'F': (1.1228, 1.924), 'U': (1.1337, 2.137)},
    'clearances': {'G': (1.0132, 0.1813), 'D': (3.4468, 0.467), 'M': (0.9822, 0.9158), 'F': (0.4663, 0.9731), 'U': (1.6, 1.42)},
    'attempted_dribbles': {'G': (0.0174, 2.1281), 'D': (0.5757, 1.3745), 'M': (1.0598, 0.7613), 'F': (1.4643, 0.892), 'U': (0.9523, 1.2538)},
}
THIN2_K = {'passes_attempted': 1, 'tackles': 5, 'crosses': 1, 'clearances': 3, 'attempted_dribbles': 2}
# thin-t2 (soccer-grades-1120 gaps): tennis aces / double faults / break points won (full match) under 5 exact matches.
# Gamma-Poisson population prior per (tour, best_of): theScore ATP / WTA singles details, tune window 2026-05..08-31,
# K by tune log loss; holdout 2026-09-01..11-19 scored once on the frozen definition
# (cs2_scout_ops/logs/soccer_grades_1120/gaps_1120/wf_thin_t2.py, thin_t2_walkforward.json). Challenger / WTA 125 use
# their tour's prior (untested on those levels). Every thin-t2 line is 0U (decision 3).
THIN_T2_VERSION = 'thin-t2'
THIN_T2_PRIOR = {"aces": {"atp|3": [5.5537, 0.4458], "atp|5": [9.9415, 0.3679], "wta|3": [2.5458, 0.7849]}, "double_faults": {"atp|3": [3.0212, 0.2238], "atp|5": [4.2592, 0.2307], "wta|3": [3.7208, 0.2648]}, "breakpoints_won": {"atp|3": [2.1854, 0.0903], "atp|5": [3.6656, 0.1135], "wta|3": [3.9361, 0.0643]}}
THIN_T2_K = {"aces": 2, "double_faults": 3, "breakpoints_won": 12}
THIN_T2_TIERS = {"aces": "failed", "double_faults": "failed", "breakpoints_won": "failed"}
LEAN_CAP_VERSION = 'thin-3-lean-cap'   # soccer 0-game thin letters capped at Lean (see make_forecast)
THIN2_TIERS = {'passes_attempted': 'close', 'tackles': 'failed', 'crosses': 'close', 'clearances': 'failed',
               'attempted_dribbles': 'passed'}


def position_group(role):
    """G / D / M / F from a listed position ('Goalkeeper', 'Defender', 'Center Back', 'Midfielder', 'Forward', ...);
    U when unknown (the all-players prior)."""
    r = str(role or '').lower()
    if 'goal' in r or r in ('g', 'gk'):
        return 'G'
    if 'defen' in r or 'back' in r or r in ('d', 'df'):
        return 'D'
    if 'midfield' in r or r in ('m', 'mf'):
        return 'M'
    if any(x in r for x in ('forward', 'striker', 'wing', 'attack')) or r in ('f', 'fw'):
        return 'F'
    return 'U'

# Grade leak guard (2026-11-18). Frozen: changing it changes grades and needs a walk-forward test first.
FORECAST_INPUTS = _inputs() | PROMOTED_INPUTS
# sa-inputs-1 (exp-proj-1121): Shots Assisted reads FotMob chances_created (+ the minutes row that anchors each game).
# Those rows were never forecast inputs for the four sg-scope promoted competitions, so every such line fell to the
# thin-2 population prior (a constant 0.616 projection, sample 0) whatever the player's history. Behind
# SOCCER_SA_INPUTS (rollback =0); evidence cs2_scout_ops/logs/audit_1121/round2/expansion/.
SA_INPUT_ROWS = frozenset((c, 'fotmob', s) for c in ('mex.1', 'aus.1', 'usa.1', 'uefa.champions')
                          for s in ('chances_created', 'minutes'))


def sa_inputs_on():
    import os
    return os.environ.get('SOCCER_SA_INPUTS', '0') == '1'


GA_PRIOR_VERSION = 'ga-prior-1'


def ga_prior(sport, stat, role):
    """ga-prior-1: (m0, K) of the thin-1 Gamma-Poisson prior for soccer goals / assists lines with 5+ games, or None.
    The fixed +.5 prior over-states the top scorers (audit_1121 recon: goals p_over 0.55-0.60 hit 41%, assists 25-36%).
    m0 / K are thin-1's (tune window before 2026-09-01). Behind SOCCER_GA_PRIOR (default off; rollback =0)."""
    import os
    if sport != 'soccer' or stat not in ('goals', 'assists') or os.environ.get('SOCCER_GA_PRIOR', '0') != '1':
        return None
    group = position_group(role)
    group = group if group in THIN_PRIOR[stat] else 'U'
    return {'version': GA_PRIOR_VERSION, 'group': group, 'm0': THIN_PRIOR[stat][group][0], 'k': THIN_K[stat]}


TENNIS_CAP_VERSION = 'tt-cap-1'


def tennis_thin_cap_on():
    """tt-cap-1: failed-test thin letters capped at Lean, like soccer thin-3. Default OFF (prover, exp-proj-1121): no
    real-line walk-forward exists (0 settled real thin rows) and the cap removes letters (recon: 16,430-7,404 train,
    2,915-1,241 holdout on synthetic lines) - an open owner call that needs a board preview (grades-accuracy-not-fewer).
    TENNIS_THIN_LEAN_CAP=1 turns it on."""
    import os
    return os.environ.get('TENNIS_THIN_LEAN_CAP', '0') == '1'


UD_CHANCE_VERSION = 'ud-chance-1'


def ud_chance_letter_on():
    """ud-chance-1: tennis Underdog letters from the model chance only (payout-agnostic). Failed its real-line test
    (CI crosses 0, 4 days) -> default OFF; shadow evidence only."""
    import os
    return os.environ.get('TENNIS_UD_CHANCE_LETTER', '0') == '1'


# tpay-1 (tennis-sample-1210): the offered side's REAL payout saved on each new tennis forecast, so letters can be scored at the
# payout members get (the admin export carried no per-side multiplier or line type; ts-1's letter check could only bound
# them). Record only: publish() adds it to the row it saves (make_forecast's output and the forecast id never include it)
# and leaves it out of the board publication, so ids, letters, stakes, sides and the board are byte-identical; the offer
# revision (inside the id) already pins these exact prices. A row saved before tpay-1 keeps its bytes (INSERT OR IGNORE by
# id). Rollback TENNIS_PAYOUT_CAPTURE=0 (no capture: saved payloads exactly as before).
PAYOUT_CAPTURE_VERSION = 'tpay-1'
PAYOUT_CAPTURE_KEY = 'offered_payout'


def payout_capture_on():
    import os
    return os.environ.get('TENNIS_PAYOUT_CAPTURE', '1').strip() != '0'


def offered_payout(offer, forecast):
    """{'version', 'platform', 'line_type', 'side', 'multiplier', 'multipliers', 'break_even'} of the forecast's graded
    side: the platform's line type (Underdog line_type / PrizePicks odds_type, as the offer row carries it), the side's
    payout multiplier and both sides' (None = not published, e.g. PrizePicks), and the break-even the policy grades that
    side against (the same policy.grade inputs make_forecast uses; None = payout unknown)."""
    sides = offer.get('sides') or {}

    def mult(s):
        v = (sides.get(s) or {}).get('multiplier')
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    side = forecast['side']
    variant = offer.get('variant') or 'unknown'
    be = policy.grade(forecast['p_side'], offer['platform'], variant, multiplier=(sides.get(side) or {}).get('multiplier'))
    return {'version': PAYOUT_CAPTURE_VERSION, 'platform': offer.get('platform'), 'line_type': variant, 'side': side,
            'multiplier': mult(side), 'multipliers': {s: mult(s) for s in ('over', 'under') if s in sides},
            'break_even': be.break_even}


def with_payout(offer, forecast):
    """The forecast publish() saves: tpay-1 adds offered_payout to a new tennis row (flag on); everything else unchanged.
    make_forecast's output and the forecast id never include it."""
    if offer.get('sport') != 'tennis' or not payout_capture_on():
        return forecast
    return {**forecast, PAYOUT_CAPTURE_KEY: offered_payout(offer, forecast)}


HALF_GUARD_VERSION = 'half-thin-guard-1'


def half_thin_guard_on():
    """half-thin-guard-1 (audit_1128): the thin-1 / thin-2 population priors were fitted on FULL-MATCH (regulation) boxes.
    A first-half / second-half count line with under 5 exact half games (no collector writes half history today, so
    every such line) used to take that full-match prior as if it were the half's - e.g. PP shots 0.5 1H for a forward
    printed the full-match projection 1.58 and p_over 0.71. With SOCCER_HALF_THIN_GUARD=1 such a line gets no forecast
    (more_exact_history_needed) instead. Latent today (0 half rows in the export). Default OFF: whether a half line
    should then carry a 0U Lean letter instead of none is an owner call (every-prop-gets-a-letter mandate)."""
    import os
    return os.environ.get('SOCCER_HALF_THIN_GUARD', '0') == '1'


def forecast_inputs():
    """FORECAST_INPUTS plus the rows a walk-forward-gated flag switches on (read per call: flags flip without a restart)."""
    return FORECAST_INPUTS | SA_INPUT_ROWS if sa_inputs_on() else FORECAST_INPUTS


XCOMP_VERSION = 'xc-1'


def xcomp_on():
    """xc-1 (soccer-history-1203): a soccer player with fewer than MIN_GAMES kept games in the fixture's own competition
    also reads his games in the OTHER competitions that hold the same exact ESPN athlete id (a Champions League line
    reads the player's league games). Only games still in the other competition's 100-day match catalog are found (the
    history job prunes matches.json at today - 100 days), so a summer transfer's old league counts only for its last
    100 days. Each game keeps its own competition and passes the input check by THAT competition (history_input_kept),
    so only already-tested (competition, source, stat) rows can carry weight; a line with MIN_GAMES own-competition
    games is untouched. Research (worker) reads the other stores; member requests read research.json only. Default OFF
    and, with XCOMP_PASSED_TARGETS empty, a no-op even when on. SOCCER_XCOMP_HISTORY=1 turns it on; with it off (or a
    fixture outside XCOMP_PASSED_TARGETS) a carried research entry's other-competition games are ignored by the forecast
    and the card (rollback)."""
    import os
    return os.environ.get('SOCCER_XCOMP_HISTORY', '0') == '1'


# xc-1 walk-forward (2026-12-03, cs2_scout_ops/logs/soccer_history_1203/wf_xc1.py, frozen before scoring; rule: upper
# 95% bound of [ECE(target, ON) - ECE(graded league control)] <= 0.03 AND |bias| (ON) <= 0.03, >= 300 cases):
#   domestic cups, ESPN  : n 7601 / 105 matches, bias -0.027, ECE-ctl CI [0.012, 0.039]  -> FAILED (Brier ON-OFF
#                          +0.0019..+0.0089, Under share 77% -> 90%)
#   domestic cups, FotMob: not scored (no cup FotMob rows)                                 -> not tested
#   Champions League, ESPN  : n 7055 / 275 matches, bias -0.002, ECE-ctl CI [-0.002, 0.018] -> calibration-only pass
#   Champions League, FotMob: n 3315 / 109 matches, bias +0.008, ECE-ctl CI [-0.006, 0.025] -> calibration-only pass
# The Champions League pass is calibration-only; selection, per-stat and real-line checks are NOT met (review
# 2026-12-03): FotMob passes_attempted side hit 49.9% ON vs 55.4% OFF with 99.4% Unders, ESPN saves 47.4% vs 56.8%,
# pooled FotMob side hit 63.7% vs 65.1% and Under share 79% -> 90%. So NO competition is listed and the flag reads
# nothing. Preconditions before any competition is listed here: (1) re-score with production's FotMob zero-fill
# behaviour (SOCCER_FM_ZERO_FILL off for crosses / attempted_dribbles); (2) score the component path (fantasy / sums);
# (3) per-stat results with match-clustered CIs, role from pre-match rows only; (4) hit rate at real offered lines with
# the Over/Under share. Also: merge-not-shrink of player-competitions.json is in; carrying the previous research entry
# when the index or another store cannot be read is NOT (a failed read drops the borrowed games until the next read).
XCOMP_PASSED_TARGETS = frozenset()      # none passed the full check (above)


def xcomp_applies(competition):
    """xc-1 on AND the fixture's competition passed the walk-forward (XCOMP_PASSED_TARGETS)."""
    return competition in XCOMP_PASSED_TARGETS and xcomp_on()


def game_competition(g, ident):
    """The competition a history game was played in: its own tag (xc-1 games from another store) or the fixture's."""
    return g.get('competition') or ident.get('competition')


def own_inputs_kept(games, ident, stat, component=False, inputs=None):
    """How many of the fixture-competition games (no xc-1 tag) an input check keeps - research's 'thin?' test for xc-1
    (clock-free, like history_input_kept). Component games: every source part must be an input row."""
    inputs = FORECAST_INPUTS if inputs is None else inputs
    comp = ident.get('competition')
    n = 0
    for g in games:
        if g.get('competition'):
            continue
        if component:
            from .expansion_stats import unpack_sources
            srcs = unpack_sources(g.get('sources'))
            n += bool(srcs) and all((comp, s, p) in inputs for s, p in srcs if s != 'catalog')
        else:
            n += (comp, g.get('source'), stat) in inputs
    return n


PRIOR_SHRINK_VERSION = 'ps-1'
# ps-1 (soccer-history-1203): the chance of a soccer line with NO past game at its stat (thin-1 / thin-2 population prior
# alone, n = 0) pulled toward 50%: q' = 0.5 + LAMBDA * (q - 0.5) on the non-push conditional chance; side unchanged.
# LAMBDA fitted on the thin-3 TUNE window only (matches before 2026-09-01, book-proxy lines), holdout scored once
# (cs2_scout_ops/logs/soccer_history_1203/wf_ps1.py, frozen sha in wf_ps1.frozen.sha256). Families: the count stats the
# tune data covers (thin-1 ESPN counts, thin-2 FotMob counts); component thin rows (fantasy scores, sums) are not shrunk.
# Result 2026-12-03 (wf_ps1.json): BOTH FAILED the pre-registered thin-3 rule on the holdout, so nothing is listed in
# PRIOR_SHRINK_LAMBDA and SOCCER_PRIOR_SHRINK=1 changes nothing. thin-2 lambda 0.64: Brier 0.2219 vs 0.2293 off (base
# 0.2221) but bias +0.043 (CI +0.037..+0.049; per stat passes -0.051, crosses +0.108). thin-1 lambda 0.92: bias -0.007
# (CI -0.012..-0.003), Brier 0.1576 vs 0.1588 off (base 0.1636), but the [.50,.60) and [.72,1] bands miss their Wilson
# intervals. Real offered 0-game lines (69 props, 13 matches): printed 0.701 -> 0.651, hit 0.580 either way.
PRIOR_SHRINK_TUNED = {THIN_VERSION: 0.92, THIN2_VERSION: 0.64}    # tune-window fit, kept for the record / preview only
PRIOR_SHRINK_LAMBDA = None          # {family: lambda} of the families whose holdout PASSED; None = none passed
PRIOR_SHRINK_FAMILIES = (THIN_VERSION, THIN2_VERSION)


def prior_shrink_on():
    """ps-1: default OFF (SOCCER_PRIOR_SHRINK=1 turns it on). Owner call: it moves only the printed chance of 0-game lines
    (already Lean, 0.5U); hit rate, graded count and the Over/Under balance are unchanged by construction."""
    import os
    return os.environ.get('SOCCER_PRIOR_SHRINK', '0') == '1' and PRIOR_SHRINK_LAMBDA is not None


def encode(x):
    return json.dumps(x, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(x):
    return hashlib.sha256(encode(x).encode()).hexdigest()


def offer_key(o):
    return digest([o[k] for k in ('sport', 'platform', 'offer_id', 'revision')])


def tennis_full_support(stat, best_of):
    """Finite full-match tennis support for a best-of-3/5 line (None: an open count such as aces)."""
    sets = best_of
    to_win = (sets+1)//2
    return {'games_won':list(range(7*to_win+6*(to_win-1)+1)), 'games_played':list(range(6*to_win,13*sets+1)),
            'sets_won':list(range(to_win+1)), 'sets_played':list(range(to_win,sets+1)),
            'tie_breakers_played':list(range(sets+1))}.get(stat)


def history_input_kept(g, ident, sport, stat, scope, context, support):
    """fit()'s clock-free input filters (research counts th-depth-1 room with the same rule)."""
    value = g.get('value')
    if (game_competition(g, ident), g.get('source'), stat) not in FORECAST_INPUTS:
        return False   # weight 0: research-only source / competition / stat (grade leak guard; xc-1: the game's own)
    if (g['event_id'] == ident['event_id'] or isinstance(value, bool) or
            not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 or int(value) != value):
        return False
    if sport == 'tennis' and scope == 'full_game' and g.get('best_of') != context.get('best_of'):
        return False
    if sport == 'tennis' and context.get('surface') and g.get('surface') != context['surface']:
        return False
    return support is None or value in support


def fit(offer, facts, now):
    """Return a pre-match predictive distribution or an explicit missing input.

    Full tennis matches require known format in both current and historical
    matches. First-set scores have their own finite support. No full-match
    history is borrowed for a half/set, or from another competition.
    """
    ident = facts.get('identity') or {}
    if not ident or parse_utc(offer['start']) <= parse_utc(now):
        return None, 'identity_or_start'
    if ident.get('player_id') in GATED_PLAYERS:
        # fl-1203 rollback guard: SOCCER_FM_LINK_1203 off -> a gated FotMob link's stored rows are ignored (as on main)
        facts = {**facts, 'games': drop_gated_fotmob(facts.get('games') or [], ident['player_id'])}
    event = facts.get('event') or {}
    if (event.get('event_id') != ident['event_id'] or event.get('status') != 'scheduled' or
            not event.get('start') or parse_utc(event['start']) <= parse_utc(now)):
        return None, 'canonical_event_not_scheduled'
    sport, stat, scope = offer['sport'], offer['stat'], offer['scope']
    if sport == "tennis":
        from .tennis_schedule import conflict
        if conflict(offer, facts):
            return None, "fixture_time_changed"
    if COMPETITIONS.get(ident.get('competition'),(None,))[0] != sport:
        return None, 'competition_mismatch'
    expected_scope = scope
    support = None
    scope_rule = extra_time_p = tennis_rule = None
    context = facts.get('context') or {}
    if any(context.get(k) and parse_utc(context[k])>parse_utc(now) for k in ('surface_known_at','format_known_at')):
        return None, 'future_context'
    if facts.get('doubles'):
        # doubles-1 (soccer-grades-1120 fair): a tennis pair line - its own population model (expansion_doubles)
        from . import expansion_doubles
        return expansion_doubles.fit(offer, facts, now)
    component = stats.model_of(offer)
    if component == 'first_half_goals' and facts.get('scope') == 'first_half':
        component = None    # first-half goal history in the facts (no collector writes it today): the e6e155d count path
    if component:
        # sg-stats component models (fantasy scores, sums, first-half goals, 2nd-set games): stats the count model
        # below never graded. Every other offer takes the unchanged path.
        fitted, reason = stats.fit(offer, facts, now, forecast_inputs(), parse_utc, MIN_GAMES)
        if fitted is not None and any(g.get('competition') for g in fitted.get('inputs') or ()):
            fitted['history_competitions'] = xcomp_mark(fitted['inputs'], ident)     # xc-1 (flag on) only
        return fitted, reason
    if sport == 'soccer':
        if stat not in SOCCER_COUNTS:
            return None, 'stat_not_modelled'
        if scope == 'full_game':
            if ident['competition'] not in REGULATION_LEAGUES:
                # sg-scope: decided per fixture (expansion_scope): no extra time possible -> the line is the
                # regulation total; extra time possible -> the platform rule (PrizePicks counts extra time: mixture
                # model below; Underdog does not: regulation total). REGULATION_LEAGUES keep their unchanged path.
                scope_rule = facts.get('scope_rule') or {}
                settle_as = expansion_scope.settlement(offer['platform'], scope_rule.get('extra_time'))
                if settle_as is None:
                    return None, 'extra_time_scope_unverified'
                if settle_as == 'regulation_plus_extra_time':
                    extra_time_p = scope_rule.get('p_extra_time')
                    if not isinstance(extra_time_p, (int, float)) or not 0 <= extra_time_p < 1:
                        return None, 'extra_time_scope_unverified'
            expected_scope = 'regulation'
        if scope not in ('full_game', 'regulation', 'first_half', 'second_half'):
            return None, 'period_not_modelled'
    elif sport == 'tennis':
        if scope == 'set1' and stat in ('games_won', 'games_played'):
            support = list(range(8)) if stat == 'games_won' else list(range(6, 14))
        elif scope == 'full_game' and stat in ('aces', 'double_faults', 'breakpoints_won',
                                              'games_won','games_played','sets_won','sets_played','tie_breakers_played'):
            rule = facts.get('format_rule') or {}
            if context.get('best_of') is None and rule.get('best_of') in (3, 5):
                # sg-scope: tour rule from ESPN's Grand Slam flag (expansion_formats.tour_rule), full-match lines only.
                context, tennis_rule = {**context, 'best_of': rule['best_of']}, rule
            if context.get('best_of') not in (3, 5):
                return None, 'match_format_missing'
            support = tennis_full_support(stat, context['best_of'])
        else:
            return None, 'stat_or_period_not_modelled'
    else:
        return None, 'wrong_sport'
    if facts.get('scope') != expected_scope:
        return None, 'history_period_mismatch'
    pool = facts.get('games') or []
    # xc-1: games from another competition's store (tagged with it) are read only when the fixture's own competition
    # leaves fewer than MIN_GAMES kept games, only for XCOMP_PASSED_TARGETS fixtures, and only with
    # SOCCER_XCOMP_HISTORY=1 (otherwise ignored, as on main)
    foreign = [g for g in pool if g.get('competition')]
    if foreign:
        pool = [g for g in pool if not g.get('competition')]
    depth = sport == 'tennis' and scope == 'full_game' and tennis_history_depth_on()
    if depth:
        # th-depth-1: format-matched games past the newest 20 (none is fine: the format_index best-ofs still count)
        pool = [*pool, *(facts.get('history_extra') or [])]
    elif any(g.get('format_index') for g in pool):
        # rollback: research built with the flag on (carried until it is re-read) - such a game's best-of came from
        # formats.json, which the off path never reads: as on main, its format is unknown
        pool = [{**g, 'best_of': None} if g.get('format_index') else g for g in pool]

    def pick(candidates):
        games, seen = [], set()
        # Compare instants, not offset-bearing text; for a repeated event prefer
        # the latest correction available at the forecast cutoff below.
        for g in sorted(candidates, key=lambda x: (parse_utc(x['date']),
                         parse_utc(x.get('known_at') or x['date'])), reverse=True):
            if (g['event_id'] in seen or not g.get('known_at') or parse_utc(g['known_at']) > parse_utc(now) or
                    parse_utc(g['date']) >= parse_utc(now) or
                    not history_input_kept(g, ident, sport, stat, scope, context, support)):
                continue
            seen.add(g['event_id'])
            games.append(g)
            if len(games) == 20:
                break
        return games
    games = pick(pool)
    if len(games) < MIN_GAMES and foreign and sport == 'soccer' and xcomp_applies(ident.get('competition')):
        games = pick(pool + foreign)
    thin = tennis_thin = None
    if len(games) < MIN_GAMES and sport == 'tennis' and support is not None:
        # thin-t1 (soccer-grades-1120): tennis finite-score lines under 5 exact matches - population prior per
        # (tour gender, best_of, scope, stat); walk-forward FAILED for every stat -> 0U with that reason.
        tp = thin_tennis.prior(ident.get('competition'), context.get('best_of'), scope, stat, support)
        if tp is None:
            return None, 'more_exact_history_needed'
        tennis_thin = {'version': thin_tennis.VERSION, 'k': tp[1], 'games': len(games), 'tier': 'failed',
                       'prior': 'tour population (ESPN ATP/WTA, tune window thin player-matches)'}
        tennis_pop = tp[0]
    elif len(games) < MIN_GAMES:
        if sport == 'soccer' and expected_scope != 'regulation' and half_thin_guard_on():
            return None, 'more_exact_history_needed'   # half-thin-guard-1: full-match priors never price a half
        # a competition whose ESPN rows are not a tested input (e.g. aus.1 saves): weight 0 - the prior alone (n = 0)
        group = position_group(facts.get('role') or offer.get('role'))
        if sport == 'soccer' and stat in THIN_PRIOR and all(g.get('source') == 'espn' for g in games):
            if group not in THIN_PRIOR[stat]:
                group = 'U'
            thin = {'version': THIN_VERSION, 'group': group, 'k': THIN_K[stat], 'm0': THIN_PRIOR[stat][group][0],
                    'alpha0': THIN_PRIOR[stat][group][1], 'games': len(games), 'tier': THIN_TIERS[stat]}
        elif sport == 'tennis' and stat in THIN_T2_PRIOR and scope == 'full_game':
            key = f"{'wta' if ident.get('competition') in ('wta', 'wta125') else 'atp'}|{context.get('best_of')}"
            if key not in THIN_T2_PRIOR[stat]:
                return None, 'more_exact_history_needed'
            thin = {'version': THIN_T2_VERSION, 'group': key, 'k': THIN_T2_K[stat], 'm0': THIN_T2_PRIOR[stat][key][0],
                    'alpha0': THIN_T2_PRIOR[stat][key][1], 'games': len(games), 'tier': THIN_T2_TIERS[stat]}
        elif sport == 'soccer' and stat in THIN2_PRIOR and all(g.get('source') == 'fotmob' for g in games):
            # thin-2 (FotMob count stats; A-League / newer competitions with few or no FotMob games read so far)
            if group not in THIN2_PRIOR[stat]:
                group = 'U'
            thin = {'version': THIN2_VERSION, 'group': group, 'k': THIN2_K[stat], 'm0': THIN2_PRIOR[stat][group][0],
                    'alpha0': THIN2_PRIOR[stat][group][1], 'games': len(games), 'tier': THIN2_TIERS[stat]}
        else:
            return None, 'more_exact_history_needed'
    values = [g['value'] for g in games]
    n = len(values)
    avg = sum(values) / n if n else 0.0
    ga = None
    if thin is not None:
        mu = (sum(values) + thin['k'] * thin['m0']) / (n + thin['k'])
        shape = 1 / thin['alpha0']
        prob = shape / (shape + mu)
        support, mass, cumulative = [], [], 0.0
        for k in range(4096):
            pk = math.exp(math.lgamma(k+shape)-math.lgamma(shape)-math.lgamma(k+1)
                          +shape*math.log(prob)+k*math.log1p(-prob))
            support.append(k)
            mass.append(pk)
            cumulative += pk
            if k > mu and cumulative > 1-1e-10:
                break
        total = sum(mass)
        mass = [p/total for p in mass]
        model = 'thin-history-population-prior'
    elif tennis_thin is not None:
        mass = thin_tennis.mass(values, support, tennis_pop, tennis_thin['k'])
        model = 'thin-history-population-prior-finite'
    elif support is not None and sport == 'tennis' and (shrink := thin_tennis.shrink_prior(
            ident.get('competition'), context.get('best_of'), scope, stat, support, now)) is not None:
        # tp-shrink-1 (TENNIS_POP_SHRINK=1, default off) / ts-1 (tennis-sample-1210, TENNIS_SAMPLE=1, default off: forecasts
        # made from TENNIS_SAMPLE_FROM on): K tour pseudo-matches instead of one uniform pseudo-match
        mass = thin_tennis.mass(values, support, shrink[0], shrink[1])
        model = 'finite-score-population-shrink'
    elif support is not None:
        # One total pseudogame spread across the finite score support. A market
        # with more possible scores must not silently receive a stronger prior.
        mass = [(values.count(k) + 1/len(support)) / (n + 1) for k in support]
        model = 'finite-score-dirichlet'
    else:
        # Poisson-Gamma posterior predictive; observed overdispersion can only
        # widen this distribution. The .5 prior avoids certainty after all zeros.
        mu = (sum(values) + .5) / n
        variance = sum((v-avg)**2 for v in values) / (n-1)
        alpha = max(1 / (sum(values)+.5), (variance-mu)/(mu*mu))
        ga = ga_prior(sport, stat, facts.get('role') or offer.get('role'))
        if ga is not None:
            # ga-prior-1 (SOCCER_GA_PRIOR=1, default off): goals / assists shrink toward the thin-1 population rate of
            # the position group (K pseudo-games) instead of the fixed half-goal prior; dispersion as before.
            mu = (sum(values) + ga['k'] * ga['m0']) / (n + ga['k'])
            alpha = max(1 / (sum(values) + ga['k'] * ga['m0']), (variance-mu)/(mu*mu))
        shape = 1 / alpha
        prob = shape / (shape + mu)
        support, mass, cumulative = [], [], 0.0
        for k in range(4096):
            pk = math.exp(math.lgamma(k+shape)-math.lgamma(shape)-math.lgamma(k+1)
                          +shape*math.log(prob)+k*math.log1p(-prob))
            support.append(k)
            mass.append(pk)
            cumulative += pk
            if k > mu and cumulative > 1-1e-10:
                break
        if sum(mass) < 1-1e-6:
            return None, 'distribution_tail_unresolved'
        total = sum(mass)
        mass = [p/total for p in mass]
        model = 'overdispersed-count-predictive'
        if extra_time_p is not None and expansion_scope.ET_SHARE > 0:
            # Same player rate for 30 more minutes: with P(extra time), the count is Poisson((1+share)*rate) under
            # the same Gamma posterior, i.e. the same shape at mean (1+share)*mu. Mixture of the two predictives.
            mu2 = mu*(1+expansion_scope.ET_SHARE)
            prob2 = shape / (shape + mu2)
            mass2, cumulative = [], 0.0
            for k in range(4096):
                pk = math.exp(math.lgamma(k+shape)-math.lgamma(shape)-math.lgamma(k+1)
                              +shape*math.log(prob2)+k*math.log1p(-prob2))
                mass2.append(pk)
                cumulative += pk
                if k > mu2 and cumulative > 1-1e-10:
                    break
            if sum(mass2) < 1-1e-6:
                return None, 'distribution_tail_unresolved'
            total2 = sum(mass2)
            width = max(len(mass), len(mass2))
            mass = [(1-extra_time_p)*(mass[k] if k < len(mass) else 0.0) +
                    extra_time_p*(mass2[k]/total2 if k < len(mass2) else 0.0) for k in range(width)]
            support = list(range(width))
            model = 'overdispersed-count-predictive+extra-time-mixture'
    line = offer['line']
    probs = {name: sum(p for k,p in zip(support,mass) if rule(k)) for name,rule in
             [('over', lambda k:k>line), ('under', lambda k:k<line), ('push', lambda k:k==line)]}
    cumulative, quantiles = 0, []
    for k,p in zip(support,mass):
        cumulative += p
        if not quantiles and cumulative >= .1:
            quantiles.append(k)
        if len(quantiles) == 1 and cumulative >= .9:
            quantiles.append(k)
            break
    out = {'model_version': VERSION, 'distribution': model, 'sample': n,
           'projection': sum(k*p for k,p in zip(support,mass)), 'range80': quantiles,
           'p_over': probs['over'], 'p_under': probs['under'], 'p_push': probs['push'],
           'inputs': games, 'history_scope': expected_scope,
           'context_used': {k:context[k] for k in ('best_of','surface') if k in context} if sport=='tennis' else {},
           'calibrated': False}
    if scope_rule is not None:
        # sg-scope: only on lines this release unlocked (never on a REGULATION_LEAGUES line - their bytes stay).
        out['scope_rule'] = {k: scope_rule[k] for k in ('version','extra_time','basis','stage','stage_type',
                             'p_extra_time','p_basis') if scope_rule.get(k) is not None}
        out['settlement_scope'] = 'regulation_plus_extra_time' if extra_time_p is not None else 'regulation'
        if extra_time_p is not None:
            out['extra_time'] = {'p': extra_time_p, 'share_of_regulation_rate': expansion_scope.ET_SHARE,
                                 'settlement_rule': 'expansion_scope.PLATFORM_RULES:' + offer['platform']}
            out['settle_scopes'] = ['full_game', 'regulation']   # extra-time box totals first, else the 90 minutes
    if tennis_rule is not None:
        out['format_rule'] = {k: tennis_rule[k] for k in ('best_of', 'basis') if k in tennis_rule}
    if model.startswith('overdispersed-count-predictive') and ga is not None:
        out['ga_prior'] = ga
    if any(g.get('deep') or g.get('format_index') for g in games) and tennis_history_depth_on():
        out['history_depth'] = HISTORY_DEPTH_VERSION
    if model == 'finite-score-population-shrink':
        out['pop_shrink'] = {'version': thin_tennis.shrink_version(), 'k': thin_tennis.SHRINK_K}
    if thin is not None or tennis_thin is not None:
        out['thin_model'] = thin or tennis_thin
        out['stake_tier'] = out['thin_model']['tier']
    if any(g.get('competition') for g in games):
        out['history_competitions'] = xcomp_mark(games, ident)
    return out, None


def xcomp_mark(games, ident):
    """xc-1 marker (only on a forecast that kept another competition's game): the competitions of its kept games."""
    return {'version': XCOMP_VERSION, 'competitions': sorted({game_competition(g, ident) for g in games})}


def prior_shrink(fitted, offer):
    """ps-1 on a fitted 0-game soccer count line (flag on): p_over / p_under pulled toward the non-push 50%, p_push kept.
    -> the fitted dict unchanged, or a copy with the shrunk chances and a 'prior_shrink' record."""
    thin = fitted.get('thin_model') or {}
    if (offer['sport'] != 'soccer' or not prior_shrink_on() or fitted.get('component_model') or
            thin.get('games') != 0 or thin.get('version') not in PRIOR_SHRINK_FAMILIES):
        return fitted
    lam = PRIOR_SHRINK_LAMBDA.get(thin['version'])          # only the families whose holdout passed are listed
    nonpush = 1 - fitted['p_push']
    if lam is None or nonpush <= 1e-9:
        return fitted
    q = fitted['p_over'] / nonpush
    q2 = .5 + lam * (q - .5)
    return {**fitted, 'p_over': q2 * nonpush, 'p_under': (1 - q2) * nonpush,
            'prior_shrink': {'version': PRIOR_SHRINK_VERSION, 'lambda': lam, 'p_over_model': fitted['p_over'],
                             'p_under_model': fitted['p_under']}}


def make_forecast(offer, facts, now):
    fitted, reason = fit(offer, facts, now)
    if fitted is None:
        return None, reason
    fitted = prior_shrink(fitted, offer)          # ps-1 (SOCCER_PRIOR_SHRINK=1, default OFF): 0-game chances only
    nonpush = 1-fitted['p_push']
    if nonpush <= 1e-9:
        return None, 'no_decisive_probability'
    # Pick'em probability and the shared policy are conditional on a non-push.
    side_probs = {s:fitted['p_'+s]/nonpush for s in ('over','under')}
    offered = [s for s in side_probs if s in offer['sides']]
    if not offered:
        return None, 'no_offered_side'
    # soccer-grades-1120 decision 1 (2026-11-20): the graded side is the higher-chance OFFERED side, with the model's
    # chance for that side (gradecore.policy.grade_offer's rule). A one-sided line whose model side is the other one gets
    # the offered side's own (low) chance and letter - never a letter for a side the line does not offer. Lines that
    # offer the model's side (every two-sided line) choose exactly as before: byte-identical payloads and ids.
    chosen = max(offered, key=side_probs.get)
    grade = policy.grade(side_probs[chosen], offer['platform'], offer.get('variant') or 'unknown',
                         multiplier=offer['sides'][chosen].get('multiplier'))
    result = {**fitted, 'identity': facts['identity'], 'sport':offer['sport'], 'stat':offer['stat'],
              'scope':offer['scope'], 'line':offer['line'], 'platform':offer['platform'],
              'offer_id':offer['offer_id'], 'offer_revision':offer['revision'], 'start':offer['start'],
              'made_at':now, 'side':chosen, 'p_side':side_probs[chosen], 'grade':grade.letter,
              'grade_policy':grade.policy, 'grade_reason':list(grade.reasons),
              'units':None, 'stake_reason':'Stakes are not assigned by this new model.',
              'probability_basis':'Conditional on a completed, non-push result; model estimate, not calibrated.'}
    if fitted.get('component_model') and not fitted.get('thin_model'):
        # 0 units with a definite reason by walk-forward tier (display gd-1 keeps the letter on a 0U line).
        result.update(units=0.0, stake_reason=stats.STAKE_REASONS[fitted['stake_tier']])
    elif fitted.get('doubles_model'):
        from .expansion_doubles import REASONS as DOUBLES_REASONS
        result.update(units=0.0, stake_reason=DOUBLES_REASONS[fitted['stake_tier']])
    elif fitted.get('thin_model'):
        result.update(units=0.0, stake_reason=THIN_REASONS[fitted['stake_tier']])
    if grade.letter is None:
        # soccer-grades-1120 (owner 2026-11-20: every offered prop gets a letter; testing decides only the stake):
        # where the policy has no letter - the payout of a demon / goblin / alternate line is not published - the letter
        # is the band of the offered side's own chance (the same LETTER_CUTS, the NBA/NFL rg-1 basis, payout-agnostic)
        # at 0 units with the reason. Lines the policy grades are untouched (byte-identical payloads and ids).
        basis = 'chance_payout_unknown'
        why = f"0U: the payout of this {offer.get('variant') or 'unknown'} line is not published - letter from the model chance only."
        result.update(grade=policy.letter_for(side_probs[chosen]), letter_basis=basis, units=0.0,
                      grade_reason=[*result['grade_reason'], why])
        if not fitted.get('component_model') and not fitted.get('thin_model'):
            result['stake_reason'] = why
    if (offer['sport'] == 'tennis' and offer['platform'] == 'underdog' and grade.letter is not None
            and ud_chance_letter_on()):
        # ud-chance-1 (exp-proj-1121, TENNIS_UD_CHANCE_LETTER=1, default OFF): the letter is the band of the model
        # chance alone, not of chance vs the per-side Underdog payout. audit_1121: the reduced-payout side keeps winning
        # (printed Leans at p >= 0.55 went 55-24 while printed letters went 79-63 on real first_seen lines). Real-line
        # re-score (cs2_scout_ops/logs/audit_1121/round2/expansion/r2b/real_tennis_results.json): letters 79-63 (55.6%)
        # -> 134-87 (60.6%), match-grouped CI of the letter-hit gain -0.9..+10.6 pts over 4 days -> not passed, so OFF.
        letter = policy.letter_for(side_probs[chosen])
        if letter != result['grade']:
            result.update(grade=letter, letter_basis='chance_payout_agnostic',
                          ud_chance={'version': UD_CHANCE_VERSION, 'policy_letter': grade.letter})
    thin = fitted.get('thin_model') or {}
    if (offer['sport'] == 'soccer' and thin and thin.get('games') == 0 and
            result['grade'] not in (None, policy.LEAN)):
        # thin-3 fallback (soccer-grades-1120 fair, cs2_scout_ops/logs/soccer_grades_1120/fair_1120/wf_thin3.py +
        # thin3_walkforward.json): a soccer player with NO past game at this stat gets the population prior alone, which
        # does not know the player's level - on live member lines those letters ran 39 Under / 9 Over outside Lean and the
        # prior-only chances failed the pre-registered test at book-like lines for every candidate prior (thin-2 as is,
        # starter-like, league starter-like, league all-minutes). Kept as a letter, capped at Lean; chance unchanged.
        result.update(grade=policy.LEAN, lean_cap={'version': LEAN_CAP_VERSION, 'model_letter': result['grade']},
                      grade_reason=[*result['grade_reason'], 'Lean: no past games at this stat.'])
    elif (offer['sport'] == 'tennis' and thin and thin.get('tier') == 'failed' and tennis_thin_cap_on() and
          result['grade'] not in (None, policy.LEAN)):
        # tt-cap-1 (exp-proj-1121, owner open item): tennis thin-t1 / thin-t2 (under 5 exact past matches) missed their
        # walk-forward for every stat, yet printed A+..B letters. Same rule as soccer thin-3 and doubles-1: kept as a
        # letter, capped at Lean; side and chance unchanged. Default OFF; on with TENNIS_THIN_LEAN_CAP=1.
        result.update(grade=policy.LEAN, lean_cap={'version': TENNIS_CAP_VERSION, 'model_letter': result['grade']},
                      grade_reason=[*result['grade_reason'], 'Lean: fewer than 5 past matches at this stat.'])
    elif fitted.get('doubles_model') and fitted['stake_tier'] == 'failed' and result['grade'] not in (None, policy.LEAN):
        # doubles-1: no pair input at all, and the population pmf missed its walk-forward (ATP total games: holdout
        # matches ran longer than the tune window, so the prior leans Under) - same rule as thin-3: letter capped at Lean
        result.update(grade=policy.LEAN, lean_cap={'version': LEAN_CAP_VERSION, 'model_letter': result['grade']},
                      grade_reason=[*result['grade_reason'], 'Lean: population model missed its test.'])
    # elig-1 / hc-1 (expansion-elig-1204, containment holds, cs2_scout_ops/logs/expansion_elig_1204/PREREG.md): a letter
    # on a line that used no player game, or under MIN_GAMES while the player has MIN_GAMES+ stored games (a source not
    # read yet), goes to Lean at 0U; side and chance unchanged. Rows the caps above took to Lean keep bytes and ids.
    # Rollback EXPANSION_ELIG_1=0 / EXPANSION_COVERAGE_HOLD=0 (byte-identical to the previous release).
    from . import expansion_elig
    result = expansion_elig.apply(result, fitted, facts, forecast_inputs(), MIN_GAMES)
    result['id'] = digest({k:v for k,v in result.items() if k != 'made_at'})
    return result, None


HARD_BYTES = 2 * MAX_BYTES   # sg-stability: MAX_BYTES is the alert / archive target, this the write stop


def storage(sport):
    """{'live_mb', 'cap_mb', 'hard_mb', 'full'} of forecasts.db (live pages: rows slimmed into the archive free pages
    that new forecasts reuse)."""
    from . import expansion_archive as xa
    live = xa.live_bytes(boards.root(sport)/'forecasts.db')
    return {'live_mb': round(live/1048576, 1), 'cap_mb': MAX_BYTES//1048576, 'hard_mb': HARD_BYTES//1048576,
            'full': live >= HARD_BYTES}


def connect(sport):
    root = boards.root(sport)
    root.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(root/'forecasts.db', timeout=2)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL')
    c.execute('CREATE TABLE IF NOT EXISTS owner(sport TEXT PRIMARY KEY)')
    owners = [r[0] for r in c.execute('SELECT sport FROM owner')]
    if owners and owners != [sport]:
        c.close()
        raise ValueError('forecast store belongs to another sport')
    c.execute('INSERT OR IGNORE INTO owner VALUES (?)',(sport,))
    c.execute('CREATE TABLE IF NOT EXISTS forecasts(id TEXT PRIMARY KEY, offer_key TEXT, competition TEXT, event_id TEXT, start TEXT, payload TEXT)')
    c.execute('CREATE INDEX IF NOT EXISTS forecast_events ON forecasts(competition,event_id,start)')
    c.execute('CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY, forecast_id TEXT, made_at TEXT, payload TEXT)')
    # slip settlement / record / export reads (sports/expansion_settle.py) look reviews up by forecast id
    c.execute('CREATE INDEX IF NOT EXISTS reviews_forecast ON reviews(forecast_id)')
    c.commit()
    return c


def publish(sport, now=None, budget_s=8):
    from types import SimpleNamespace
    now = now or now_utc()
    deadline = time.monotonic()+budget_s
    status, board = boards.board(SimpleNamespace(query={'sport':sport}))
    if status != 200:
        return {'state':'quotes_unavailable'}
    facts = research.saved(sport).get('players',{})
    counts, current, detail = {}, {}, {}
    reached = set()             # F1 (sweep 2026-11-23): every offer key this run processed, published or declined
    full = storage(sport)['full']
    with closing(connect(sport)) as c:
        # Component-model offers go after every count-model offer, so the budget never drops an existing grade.
        for offer in sorted(board['offers'],key=lambda x:(stats.model_of(x) is not None, x['start'])):
            if time.monotonic() >= deadline:
                counts['budget'] = counts.get('budget',0)+1
                break
            reached.add(offer_key(offer))
            fact = facts.get(research.key(offer),{})
            forecast, reason = make_forecast(offer, fact, now)
            if forecast is None:
                counts[reason] = counts.get(reason,0)+1
                # sg-scope: the competition / stat / platform of each pending reason (learning-status.json, ops)
                comp = (fact.get('identity') or {}).get('competition') or offer.get('competition_code') or 'unlinked'
                k = '|'.join((reason, comp, offer['stat'], offer['platform']))
                detail[k] = detail.get(k,0)+1
                continue
            ident = forecast['identity']
            key = offer_key(offer)
            if not full:
                c.execute('INSERT OR IGNORE INTO forecasts VALUES (?,?,?,?,?,?)',
                          (forecast['id'],key,ident['competition'],ident['event_id'],offer['start'],
                           encode(with_payout(offer, forecast))))     # tpay-1: record only (tennis, TENNIS_PAYOUT_CAPTURE)
            # Reuse the original issuance time; repeated runs never rewrite it.
            got = c.execute('SELECT payload FROM forecasts WHERE id=?',(forecast['id'],)).fetchone()
            if got is None:             # store at its hard stop: a forecast that was never saved is not published
                counts['storage_full'] = counts.get('storage_full',0)+1
                continue
            frozen = json.loads(got[0])
            if 'archived' in frozen:    # slimmed rows are of started events only - never on the board
                counts['archived_conflict'] = counts.get('archived_conflict',0)+1
                continue
            current[key] = {k:v for k,v in frozen.items() if k not in ('inputs', PAYOUT_CAPTURE_KEY)}
        if sport == 'tennis':        # tennis-sides-1 (SCOUT_TENNIS_SIDES, recorded out of sight by default; 0 = `current` itself)
            from . import expansion_forecasts as fc, tennis_sides
            current = tennis_sides.second_pass(fc, c, current, board['offers'], lambda o: facts.get(research.key(o), {}), now, counts)
        c.commit()
    path = boards.root(sport)/'forecasts.json'
    eligible = {offer_key(o) for o in board['offers']}
    previous = {}
    try:
        if path.stat().st_size <= 4_000_000:
            old = json.loads(path.read_text(encoding='utf-8'))
            if old.get('sport') == sport and isinstance(old.get('forecasts'), dict):
                previous = old['forecasts']
    except (OSError, ValueError, AttributeError):
        previous = {}
    if counts.get('budget'):
        # sg-stability: a run cut by its time budget keeps the previous publication of every offer it did not reach
        # (same offer revision = the same frozen forecast) instead of dropping those grades for a cycle.
        # F1 (sweep 2026-11-23): only offers it did NOT reach. An offer the run reached and declined (event no longer
        # scheduled = postponed/cancelled, identity lost, storage full, archived conflict) never gets its old letter
        # back; carry_declined counts the letters the old rule would have republished.
        would = [k for k in previous if k in eligible and k not in current]
        kept = {k: previous[k] for k in would if k not in reached}
        # elig-1 / hc-1 (expansion-elig-1204, PREREG_ADDENDUM_2 section 5): never carry a letter the holds would now take
        # to Lean (judged on the stored entry with the offer's current research entry); both flags =0: main's carry
        from . import expansion_elig
        by_key = {offer_key(o): o for o in board['offers']}
        kept = {k: v for k, v in kept.items() if expansion_elig.carry_ok(
            v, facts.get(research.key(by_key[k])) if k in by_key else None, forecast_inputs(), MIN_GAMES)}
        if sport == "tennis":
            from .tennis_schedule import conflict
            kept = {k: v for k, v in kept.items() if not conflict(
                by_key[k], facts.get(research.key(by_key[k])) or {})}
        current.update(kept)
        counts['carried'] = len(kept)
        if len(would) > len(kept):
            counts['carry_declined'] = len(would) - len(kept)
    current = fit_publication(current)
    # sweep 2026-11-23 ST-2: an offer briefly OFF the board at publish time (a PrizePicks league tab past its 300 s age rule
    # until the next tab read) keeps its previous publication, so the saved letter is back the moment the row returns
    # instead of a cycle without a grade. Only offers not on this board (an on-board offer that gave no forecast now is
    # never given its old letter back), not started, into the bytes fit_publication left (never evicting a current entry),
    # soonest start first. attach() still serves only keys of offers on the board it answers for; the key encodes the
    # offer revision, so a moved line never matches.
    from . import expansion_elig
    held_off = {k for k, v in previous.items() if not expansion_elig.carry_ok(v, None, forecast_inputs(), MIN_GAMES)}
    off = carry_off_board({k: v for k, v in previous.items() if k not in held_off}, current, eligible, now,
                          live_offers={(o.get('platform'), str(o.get('offer_id'))) for o in board['offers']})
    declined_off = len(held_off - set(current) - eligible)
    if declined_off:
        counts['carry_off_board_declined'] = declined_off   # elig-1 (addendum 2 section 5): a 0-game letter is never carried
    if off:
        counts['carried_off_board'] = len(off)
        current = {**current, **off}
    if sport == 'tennis':            # tennis-sides-1: entries carried from a run under another mode
        current = tennis_sides.current_mode(current)
    atomic_json(path, {'sport':sport,'at':now,'forecasts':current})
    return {'published':len(current),'letters':sum(bool(v['grade']) for v in current.values()),'pending':counts,
            'pending_by':dict(sorted(detail.items(), key=lambda kv:(-kv[1],kv[0]))[:60])}


PUBLICATION_BYTES = 3_800_000   # attach() ignores a forecasts.json over 4,000,000 bytes (every grade of the sport)


def _entry_bytes(k, v):
    return len(json.dumps(v, separators=(',', ':'))) + len(k) + 6


def carry_off_board(previous, current, on_board, now, limit=PUBLICATION_BYTES, live_offers=()):
    """{key: entry} of the previous publication to keep for offers not on the board now: not in `current`, not on the board,
    a saved (non-archived) forecast whose start is after `now`, added soonest start first while the file stays under `limit`
    (the same byte count as fit_publication). An offer still on the board under another revision (live_offers: its
    (platform, offer_id)) is superseded, never carried. `current` is never touched."""
    try:
        t_now = parse_utc(now)
    except (TypeError, ValueError):
        return {}
    cand = []
    for k, v in (previous or {}).items():
        if k in current or k in on_board or not isinstance(v, dict) or 'archived' in v:
            continue
        if (v.get('platform'), str(v.get('offer_id'))) in live_offers:
            continue                                    # the same offer at a new revision (moved line): superseded
        try:
            st = parse_utc(v.get('start'))
            if st > t_now:
                cand.append((st, k, v))
        except (TypeError, ValueError, AttributeError):
            continue
    if not cand:
        return {}
    total = sum(_entry_bytes(k, v) for k, v in current.items()) + 64
    out = {}
    for st, k, v in sorted(cand, key=lambda t: (t[0], t[1])):
        size = _entry_bytes(k, v)
        if total + size > limit:
            break
        out[k] = v
        total += size
    return out


def fit_publication(current, limit=PUBLICATION_BYTES):
    """Keep forecasts.json readable: over the limit, leave out the furthest-out starts until it fits (never the whole
    sport). Under the limit nothing changes (same dict, same order)."""
    sizes = {k: len(json.dumps(v, separators=(',', ':'))) + len(k) + 6 for k, v in current.items()}
    total = sum(sizes.values()) + 64
    if total <= limit:
        return current
    drop = set()
    for k in sorted(current, key=lambda k: (current[k].get('start') or '', k), reverse=True):
        if total <= limit:
            break
        drop.add(k)
        total -= sizes[k]
    return {k: v for k, v in current.items() if k not in drop}


SLIM_AFTER_DAYS = 7
SLIM_KEEP_BYTES = 1024          # payload keys whose JSON is larger than this move to the archive file only
SLIM_REQUIRED = ('id', 'identity', 'stat', 'history_scope', 'line', 'side', 'projection', 'grade', 'p_side', 'platform',
                 'offer_id', 'offer_revision', 'start', 'made_at', 'model_version', 'scope', 'sport')


def slim(payload, file, required=SLIM_REQUIRED):
    """The payload with its large keys removed (they are in the verified archive `file`) - every small key and every
    `required` key is kept verbatim."""
    out = {k: v for k, v in payload.items() if k in required or len(encode(v)) <= SLIM_KEEP_BYTES}
    out['archived'] = file
    return out


def compact(sport, now=None, budget_s=4, days=SLIM_AFTER_DAYS):
    """Slim forecasts of events that started more than `days` ago and were already checked once: the full row goes
    to a verified archive file (<sport>/archive/forecasts/), the store keeps what settle() reads. Lossless."""
    from datetime import timedelta
    from . import expansion_archive as xa
    now = now or now_utc()
    t0 = time.monotonic()
    if storage(sport)['live_mb'] >= 0.5 * MAX_BYTES / 1048576:
        days = min(days, 1)             # past half the cap: checked events slim after a day (safe at any age)
    cutoff = (parse_utc(now) - timedelta(days=days)).strftime('%Y-%m-%dT%H:%M:%SZ')
    adir = boards.root(sport)/'archive'/'forecasts'
    out = {'rows': 0, 'parts': 0}
    cols = ('id', 'offer_key', 'competition', 'event_id', 'start', 'payload')
    with closing(connect(sport)) as c:
        c.execute('CREATE TABLE IF NOT EXISTS checked(event_key TEXT PRIMARY KEY, at TEXT)')
        xa.ensure(c)
        c.commit()
        out['leftovers_removed'] = xa.remove_leftovers(c, adir, 'forecasts')
        while time.monotonic() - t0 < budget_s:
            rows = c.execute('''SELECT f.id,f.offer_key,f.competition,f.event_id,f.start,f.payload FROM forecasts f
                JOIN checked k ON k.event_key=f.competition||'|'||f.event_id
                WHERE f.start<? AND json_extract(f.payload,'$.archived') IS NULL ORDER BY f.start,f.id LIMIT 2000''',
                             (cutoff,)).fetchall()
            if not rows:
                break
            rows = [tuple(r) for r in rows]
            name = xa.next_name(c, adir, 'forecasts')
            res = xa.archive_part(c, adir, 'forecasts', 'forecasts', cols, rows,
                                  'UPDATE forecasts SET payload=? WHERE id=?',
                                  [(encode(slim(json.loads(r[5]), name)), r[0]) for r in rows],
                                  key_col='start')
            out['rows'] += res['rows']
            out['parts'] += 1
        out['archived'] = xa.stats(c)
    out['seconds'] = round(time.monotonic()-t0, 2)
    return out


@lru_cache(maxsize=2)
def _saved(path, stamp, size):
    from pathlib import Path
    return json.loads(Path(path).read_text(encoding='utf-8'))


def attach(sport, data):
    path = boards.root(sport)/'forecasts.json'
    try:
        st = path.stat()
        if st.st_size > 4_000_000:
            return data
        saved = _saved(str(path),st.st_mtime_ns,st.st_size)
        if saved.get('sport') != sport:
            return data
        eligible = {offer_key(o) for o in data['offers']}
        if sport == "tennis" and data.get("research"):
            from .tennis_schedule import conflict
            for o in data["offers"]:
                fact = data["research"].get(research.key(o)) or {}
                if conflict(o, fact):
                    eligible.discard(offer_key(o))
        # forecasts_at: the publication time, the member board's freshness test (made_at is the frozen first-issue time)
        return {**data, 'forecasts':{k:v for k,v in saved['forecasts'].items() if k in eligible}, 'forecasts_at': saved.get('at')}
    except (OSError, ValueError, KeyError):
        return data


def _did_not_play(f, by_key):
    """audit_1128 expsettle (DNP): the event's did-not-play marker rows for this forecast's player (expansion_soccer
    APPEARANCE_STAT: an unused substitute of a confirmed match-day squad), only when every one is final and says did not
    play and NO stored row of the event says the player played (any stat, any source). [] = no fact: the leg stays pending.
    SOCCER_DNP_VOID=0 (expansion_soccer.dnp_void_on): always [] - no void, the origin/main rule."""
    from .expansion_soccer import APPEARANCE_STAT, dnp_void_on
    if not dnp_void_on():
        return []
    pid = f['identity']['player_id']
    marks, played = [], False
    for (player, stat, _scope), rows in by_key.items():
        if player != pid:
            continue
        if stat == APPEARANCE_STAT:
            marks += rows
        elif any(o.participation != 'did_not_play' for _, o in rows):
            played = True
    if played or not marks or not all(o.final and o.participation == 'did_not_play' for _, o in marks):
        return []
    return marks


def _played_rows(f, by_key):
    """Every stored row of the event that says this forecast's player played (any real stat, any source) - the same
    'played' test _did_not_play uses."""
    from .expansion_soccer import APPEARANCE_STAT
    pid = f['identity']['player_id']
    return [(r, o) for (player, stat, _scope), rows in by_key.items() if player == pid and stat != APPEARANCE_STAT
            for r, o in rows if o.participation != 'did_not_play']


# soccer-subvoid-1220: platforms whose published soccer rule voids a player who did not START (a substitute who came on
# included). Rule pages read 2026-12-20 (quotes in expansion_soccer.SUB_STAT's note):
#   prizepicks  help-center/dnps-reboots-and-ties: soccer requires players to start the game to be considered active
#   underdog    articles 11006231 (Pick'em Scoring - Soccer/FIFA), 8923389, 10982402: not starting voids, even if the player
#               enters later as a substitute
# Soccer forecasts are saved for these two platforms only (the Sleeper / Dabble / Splash / EPICK boards are never settled
# here). Any other platform keeps the old rule (graded at his stats). Underdog's 2H clause ("plays one second in the second
# half ... 2H projections will grade") is a second-half exception: a second_half scope is never sub-voided.
SUBVOID_PLATFORMS = frozenset({'prizepicks', 'underdog'})
SUB_RULE = 'soccer_sub_not_started'


def _sub_marks(f, by_key):
    """The event's SUB_STAT marker rows for this forecast's player (a substitute who came on, confirmed lineup), only when
    every one is final and typed did_not_play; [] otherwise. Ignores the kill switch and the platform (see _sub_void)."""
    from .expansion_soccer import SUB_STAT
    pid = f['identity']['player_id']
    # keyed lookups only (parse_summary writes the marker at the match's scope): never a scan of the event per forecast
    marks = [ro for scope in ('regulation', 'full_game') for ro in by_key.get((pid, SUB_STAT, scope), ())]
    if not marks or not all(o.final and o.participation == 'did_not_play' for _, o in marks):
        return []
    return marks


def _sub_void(f, by_key):
    """soccer-subvoid-1220: the marker rows that void this leg (the player came on as a substitute and the forecast's
    platform requires a start), or [] = settle as before. SOCCER_SUBVOID_1220=0: always []."""
    from .expansion_soccer import subvoid_on
    if not subvoid_on() or f.get('platform') not in SUBVOID_PLATFORMS or f.get('scope') == 'second_half':
        return []
    return _sub_marks(f, by_key)


def _sub_flip(c, f, by_key, actual, result_ids, sub):
    """(skip, previous) for a review about to be written for a used substitute. The review id is digest([forecast,
    result_ids]), so after a verdict flip (kill switch turned off, then on again) the earlier review's id would already
    exist and INSERT OR IGNORE would leave the other verdict latest for ever. When the latest review's sub-void verdict
    differs from this one -> previous = its id (the caller keys the new review on it, and records 'supersedes'). When
    the latest review already says exactly this -> skip. Players with no marker rows: (False, None), the old path."""
    if not _sub_marks(f, by_key):
        return False, None
    last = c.execute('SELECT id, payload FROM reviews WHERE forecast_id=? ORDER BY rowid DESC LIMIT 1',
                     (f['id'],)).fetchone()
    if last is None:
        return False, None
    rv = json.loads(last[1])
    was = rv.get('void_rule') == SUB_RULE
    if was != sub:
        return False, last[0]
    if rv.get('result_ids') == result_ids and rv.get('actual') == actual:
        return True, None
    return False, None


def _supersede_void(c, f, by_key, now):
    """audit_1128 expsettle (sticky void): a forecast with no result and no did-not-play fact used to be skipped, so a void
    written from the ESPN marker stayed its latest review even after another source (e.g. a FotMob minutes row) said the
    player played - the leg stayed void for ever. When the latest review (max rowid, as expansion_settle reads it) is a
    did-not-play void and a stored row now says the player played, append a NEW review (actual / outcome None,
    participation ['played_unsettled']) so the void is no longer the latest and the leg is pending again. The old review
    is never deleted or changed. Not gated by SOCCER_DNP_VOID: no origin/main source writes a did-not-play row, so it is
    inert on main's data, and it is what releases a void written before a rollback. Returns rows added (0 / 1)."""
    played = _played_rows(f, by_key)
    if not played:
        return 0
    last = c.execute('SELECT payload FROM reviews WHERE forecast_id=? ORDER BY rowid DESC LIMIT 1', (f['id'],)).fetchone()
    if last is None:
        return 0
    rv = json.loads(last[0])
    if not (rv.get('actual') is None and rv.get('participation') == ['did_not_play']):
        return 0
    result_ids = sorted(r['record_id'] for r, _ in played)
    report = {'forecast_id': f['id'], 'actual': None, 'outcome': None, 'won': None, 'projection_error': None,
              'result_ids': result_ids, 'known_at': max(o.known_at for _, o in played),
              'kind': 'model_evaluation', 'book_settlement': False, 'participation': ['played_unsettled']}
    return c.execute('INSERT OR IGNORE INTO reviews VALUES (?,?,?,?)',
                     (digest([f['id'], 'played_unsettled', result_ids]), f['id'], now, encode(report))).rowcount


# audit_1128 expsettle (rotation): settle() used to take the 50 least-recently-checked started events with no end state, so
# an event checked at kickoff (no result yet) waited a full rotation of every past event (growing ~35 events / day) for its
# first real check. Now: an event not yet checked RESULT_LAG_S after its start goes first; an event with a review that was
# already checked once CORRECTION_DAYS after its start is retired (provider corrections land well inside that window). An
# event with no review at all keeps its place in the rotation (a late backfill can still settle it). Kill switch: SOCCER_TENNIS_SETTLE_ROTATION=0 (the old order, byte-identical).
RESULT_LAG_S = 3 * 3600
CORRECTION_DAYS = 7
SETTLE_EVENTS = 50


def settle_rotation_on():
    import os
    return os.environ.get('SOCCER_TENNIS_SETTLE_ROTATION', '1') != '0'


def _settle_queue(c, now):
    if not settle_rotation_on():
        return c.execute('''SELECT f.competition,f.event_id FROM forecasts f
            LEFT JOIN checked k ON k.event_key=f.competition||'|'||f.event_id
            WHERE f.start<? GROUP BY f.competition,f.event_id ORDER BY COALESCE(k.at,''),f.start LIMIT 50''',(now,)).fetchall()
    t_now = parse_utc(now)
    from . import expansion_queue
    if expansion_queue.covered(c):
        reviewed = {r[0] for r in c.execute(expansion_queue.REVIEWED)}
        started = c.execute(expansion_queue.STARTED, (now,))
    else:
        reviewed = {r[0] for r in c.execute('''SELECT DISTINCT f.competition||'|'||f.event_id FROM reviews v
                JOIN forecasts f ON f.id=v.forecast_id''')}
        started = c.execute('''SELECT f.competition,f.event_id,MIN(f.start) AS start,k.at AS at FROM forecasts f
                LEFT JOIN checked k ON k.event_key=f.competition||'|'||f.event_id
                WHERE f.start<? GROUP BY f.competition,f.event_id''',(now,))
    due = []
    for r in started:
        try:
            start = parse_utc(r['start'])
            at = parse_utc(r['at']) if r['at'] else None
        except (TypeError, ValueError):
            start, at = None, None
        if start is None:
            due.append((1, r['at'] or '', r['start'] or '', r))
            continue
        age = (t_now - start).total_seconds()
        lag = None if at is None else (at - start).total_seconds()
        if lag is not None and lag >= CORRECTION_DAYS * 86400 and r['competition'] + '|' + r['event_id'] in reviewed:
            continue                     # retired: reviewed, and checked once after its correction window
        first = lag is None or (lag < RESULT_LAG_S <= age)    # never checked / last checked before results could exist
        due.append((0 if first else 1, r['at'] or '', r['start'], r))
    due.sort(key=lambda x: x[:3])
    return [x[3] for x in due[:SETTLE_EVENTS]]


def settle(sport, now=None, budget_s=3):
    """Append model outcome reviews, including corrections; never mutate a pick.

    This is model evaluation conditional on completed play, not bookmaker
    settlement. Missing, conflicting, retired and void results never become 0.
    """
    now = now or now_utc()
    deadline = time.monotonic()+budget_s
    added = 0
    with closing(connect(sport)) as c:
        c.execute('CREATE TABLE IF NOT EXISTS checked(event_key TEXT PRIMARY KEY, at TEXT)')
        before = time.monotonic()
        rows = _settle_queue(c, now)
        queue_s = round(time.monotonic() - before, 4)
        visited = 0
        for event in rows:
            if time.monotonic() >= deadline:
                break
            visited += 1
            comp, eid = event['competition'],event['event_id']
            if '_doubles:' in eid:
                # doubles-1: the final's games / sets from doubles-matches.json (no singles store holds doubles)
                from . import expansion_doubles
                for row in c.execute('SELECT id,payload FROM forecasts WHERE competition=? AND event_id=?',(comp,eid)):
                    f = json.loads(row['payload'])
                    actual, result_ids = expansion_doubles.actual(f, boards.root(sport))
                    if actual is None:
                        continue
                    rid = digest([f['id'],result_ids])
                    outcome = 'push' if actual==f['line'] else 'over' if actual>f['line'] else 'under'
                    report = {'forecast_id':f['id'],'actual':actual,'outcome':outcome,
                              'won':None if outcome=='push' else outcome==f['side'],
                              'projection_error':f['projection']-actual,'result_ids':result_ids,'known_at':now,
                              'kind':'model_evaluation','book_settlement':False}
                    added += c.execute('INSERT OR IGNORE INTO reviews VALUES (?,?,?,?)',
                                       (rid,f['id'],now,encode(report))).rowcount
                c.execute('INSERT OR REPLACE INTO checked VALUES (?,?)',(comp+'|'+eid,now))
                c.commit()
                continue
            path = isolated_database(boards.root(sport).parent,comp)
            if not path.exists():
                continue
            with closing(store.connect(path,read_only=True)) as source:
                observations = store._latest_rows(source,'stat','event_id=?',[eid],now,2000)
            by_key = {}
            for row in observations:
                obs = store._rec(row)
                by_key.setdefault((obs.participant_id,obs.stat,obs.scope),[]).append((row,obs))
            for row in c.execute('SELECT id,payload FROM forecasts WHERE competition=? AND event_id=?',(comp,eid)):
                f = json.loads(row['payload'])
                # soccer-subvoid-1220: a substitute who came on is void on the start-rule platforms, whatever his stats
                sub_rows = _sub_void(f, by_key)
                if sub_rows:
                    actual, candidates = None, sub_rows
                elif f.get('component_model'):
                    actual, candidates = stats.actual(f, by_key)
                    if not candidates:
                        candidates = _did_not_play(f, by_key)
                        if not candidates:
                            added += _supersede_void(c, f, by_key, now)
                            continue
                else:
                    candidates = []
                    for result_scope in f.get('settle_scopes') or [f['history_scope']]:
                        candidates = by_key.get((f['identity']['player_id'],f['stat'],result_scope),[])
                        if candidates:
                            break
                    zero = False
                    if (not candidates and f['stat'] in FM_ZERO_STATS and f['history_scope'] == 'regulation'
                            and fm_zero_settle_on()):
                        # fm-zero-1: FotMob reported the player's match (minutes row) and omitted the stat = 0. Off by default
                        # (no published platform rule settles an omitted stat at 0; starter status is not checked - see
                        # fm_zero_settle_on). No FotMob minutes row yet -> no review (wait, never a guessed 0).
                        candidates = [(r, o) for r, o in by_key.get((f['identity']['player_id'], 'minutes', 'regulation'), [])
                                      if o.source == 'fotmob']
                        zero = bool(candidates)
                    if not candidates:
                        candidates = _did_not_play(f, by_key)
                        if not candidates:
                            added += _supersede_void(c, f, by_key, now)
                            continue
                        actual = None
                    elif zero:
                        valid = all(o.final and o.participation == 'played' and o.value is not None and 0 < o.value <= 90
                                    for _, o in candidates)
                        actual = 0.0 if valid else None
                    else:
                        values = {o.value for _,o in candidates}
                        valid = all(o.final and o.participation=='played' and o.value is not None and math.isfinite(o.value)
                                    for _,o in candidates) and len(values)==1
                        actual = next(iter(values)) if valid else None
                result_ids = sorted(r['record_id'] for r,_ in candidates)
                rid = digest([f['id'],result_ids])
                skip, previous = _sub_flip(c, f, by_key, actual, result_ids, bool(sub_rows))
                if skip:
                    continue
                outcome = None if actual is None else 'push' if actual==f['line'] else 'over' if actual>f['line'] else 'under'
                report = {'forecast_id':f['id'],'actual':actual,'outcome':outcome,
                          'won':None if outcome in (None,'push') else outcome==f['side'],
                          'projection_error':None if actual is None else f['projection']-actual,
                          'result_ids':result_ids,'known_at':max(o.known_at for _,o in candidates),
                          'kind':'model_evaluation','book_settlement':False,
                          # slip legs (expansion_settle): every source saying "did not play" voids a member's leg
                          'participation':sorted({str(o.participation) for _,o in candidates})}
                if sub_rows:
                    report['void_rule'] = SUB_RULE
                if previous is not None:
                    rid = digest([f['id'], result_ids, previous, actual])
                    report['supersedes'] = previous
                added += c.execute('INSERT OR IGNORE INTO reviews VALUES (?,?,?,?)',
                                   (rid,f['id'],now,encode(report))).rowcount
            c.execute('INSERT OR REPLACE INTO checked VALUES (?,?)',(comp+'|'+eid,now))
            c.commit()
    return {'added':added, 'queued':len(rows), 'queue_s':queue_s, 'visited':visited}
