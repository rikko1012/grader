"""Soccer/tennis data adapter for Grader's existing board and player drawer.

Uses the existing private Sports connection. No sports imports, model fitting,
provider calls or history database reads occur in the main web process.
"""
import hashlib
import json
import research_trends
import math
import os
import re
import time
from collections import defaultdict
from datetime import datetime, timezone

import card_grade_inputs
import card_sample
import expansion_leagues
from offer_contracts import expansion_cal_tier, expansion_context, expansion_px, expansion_reliability as reliability, expansion_results
import offer_sides
import units_all
import workspace_sports as remote
import workspace_expansion_ladder as ladder

SPORTS = ('soccer', 'tennis')
Down = remote.Down
PERIODS = {'full_game': 'Full match', 'regulation': 'Regulation time', 'set1': 'First set',
           'first_half': 'First half', 'second_half': 'Second half'}
_SNAP = {}


def reset():
    _SNAP.clear()
    _LINKED.clear()


def _key(offer):
    return hashlib.sha256(json.dumps([offer[k] for k in
        ('sport', 'platform', 'event_id', 'player_id', 'stat', 'scope')],
        separators=(',', ':')).encode()).hexdigest()[:32]


def _tally(games, line, n):
    window = games[:n]
    return {'n': len(window), 'over': sum(g['value'] > line for g in window),
            'under': sum(g['value'] < line for g in window), 'push': sum(g['value'] == line for g in window)}


def _eligible(offer, sport, now):
    try:
        return (offer['sport'] == sport and
                ('stat' not in offer or offer.get('variant') == 'standard' or
                 (offer.get('platform') == 'underdog' and offer.get('variant') == 'balanced')) and
                datetime.fromisoformat(offer['start'].replace('Z', '+00:00')).timestamp() > now and
                # datetime keeps microseconds. Binary epoch seconds can differ by one ULP
                # even within that same microsecond on Windows. Keep the exact 300s expiry.
                0 <= round(now-datetime.fromisoformat(offer['observed_at'].replace('Z', '+00:00')).timestamp(), 6) < 300)
    except (KeyError, TypeError, ValueError, OSError, OverflowError, AttributeError):
        return False


# sports/expansion_stats.UNSETTLED (this process never imports sports modules; a test pins the two equal): component models
# with no generic result. The additional worker rules below require a complete source identity on this exact revision.
# 2nd Set Total Games still requires TENNIS_SET2_SETTLE=1 (default off, owner decision). The variable is
# read here AND by the sports service (expansion_stats.set2_settle_on): set it on both together.
UNSETTLED_COMPONENTS = frozenset({'fantasy_goalie', 'fantasy_tennis', 'first_half_goals', 'set2_games'})


def _unsettled_components():
    import os
    if os.environ.get('TENNIS_SET2_SETTLE', '0') == '1':
        return UNSETTLED_COMPONENTS - {'set2_games'}
    return UNSETTLED_COMPONENTS
# No generic half box. The first-half goal rule reads a separate verified result.
UNSETTLED_SOCCER_SCOPES = frozenset({'first_half', 'second_half'})


def result_evidence(f, offer, record):
    """Bind the unmodified worker forecast to this member row, including the native quote id."""
    proof = expansion_results.evidence(f)
    if not proof:
        return None
    try:
        if (any(f[k] != offer[k] for k in ('sport', 'platform', 'offer_id', 'stat', 'scope', 'line', 'start'))
                or offer['revision'] != proof['revision'] or record['sport'] != f['sport']
                or record['player']['id'] != proof['player_id'] or record['event']['id'] != proof['event_id']
                or record['event']['start_utc'] != proof['start'] or record['market']['stat'] != f['stat']
                or record['market']['period'] != f['scope'] or record['offer']['revision'] != proof['revision']
                or record['offer']['line'] != f['line'] or record['offer']['platform'] != f['platform']
                or record['offer']['offer_id'] != 'e-' + hashlib.sha256(f['offer_id'].encode()).hexdigest()[:24]
                or record['scout']['read_rev'] != f['id']
                or (f['stat'] == 'fantasy_goalie' and record['player']['role'] not in ('Goalkeeper', 'GK', 'G'))):
            return None
        return proof
    except (KeyError, TypeError, AttributeError):
        return None


def line_type_of(o):
    """The member line type of one offer. Underdog's ordinary two-way line is its 'balanced' variant (the only Underdog variant
    _eligible admits); it is a standard line, as workspace_sports.line_type_of maps it for NBA / NFL. Audit 2026-11-28: the raw
    variant was copied, so the member rule 'No goblins or demons' (and the EV slips, which force it) dropped every Underdog soccer /
    tennis leg and the line tag read 'balanced'. Rollback EXPANSION_UD_BALANCED_STANDARD=0 (read per board build)."""
    v = o.get('variant') or 'standard'
    if v == 'balanced' and o.get('platform') == 'underdog' and os.environ.get('EXPANSION_UD_BALANCED_STANDARD', '1') != '0':
        return 'standard'
    return v


PUBLICATION_FRESH_S = 86400     # a forecasts.json publication older than this is not read (the publisher stopped)


def _forecast(o, research, forecasts, published_at=None):
    """The saved forecast of this exact offer revision, or None. A frozen forecast keeps its first-issue made_at for as long as
    its offer revision is unchanged (sports/expansion_forecasts.publish republishes it), so its age is not a freshness test:
    sweep 2026-11-23 ST-1 - letters disappeared 24 h after first issue even before kickoff. The publication's own time
    (forecasts_at, when the sports service sends it) is; made_at must still be in the past and before the start."""
    key = hashlib.sha256(json.dumps([o[k] for k in ('sport','platform','offer_id','revision')],
        sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    f = forecasts.get(key) or {}
    try:
        if (f['identity'] != research['identity'] or
                expansion_context.stale(o, research, f, time.time(), published_at, PUBLICATION_FRESH_S) or
                any(f[k] != o[k] for k in ('sport','stat','scope','line','platform','offer_id','start')) or
                f['offer_revision'] != o['revision'] or f['side'] not in ('over','under') or
                (f['side'] not in o['sides'] and f.get('grade') is not None) or
                type(f['projection']) not in (int, float) or not math.isfinite(f['projection']) or f['projection'] < 0):
            return None
        if 'reliability' in f:
            # Already withheld by the sports service. All identity, quote revision
            # and publication-time checks above still apply. Never a playable row.
            return f if reliability.protected(f) else None
        if 'omitted_inverse' in f:
            # Reconstruct the complement only for the private mass and os-3
            # checks. A missing price cannot create a playable opposite side.
            other = reliability.inverse(f)
            if (f['omitted_inverse'] != reliability.RULE or not other or other in o['sides'] or
                    f['side'] not in o['sides'] or 'p_' + other in f):
                return None
            f = {**f, 'p_' + other: 1 - f['p_push'] - f['p_'+f['side']]}
        probabilities = [f['p_'+s] for s in ('over','under','push')]
        if (any(type(p) not in (float,int) or not math.isfinite(p) or not 0<=p<=1
                for p in (*probabilities, f['p_side'])) or abs(sum(probabilities)-1)>1e-6 or f['p_push']>=1):
            return None
        if abs(f['p_side']-f['p_'+f['side']]/(1-f['p_push']))>1e-6:
            return None
        # soccer-grades-1120 decision 1: the graded side is the higher-chance OFFERED side (on a one-sided line it may be
        # the lower-chance side). Two-sided lines: the same check as before.
        offered = [f['p_'+s] for s in ('over','under') if s in o['sides']] or probabilities[:2]
        if f['p_side']+1e-6 < max(offered)/(1-f['p_push']):
            return None
        regrade = lambda p: _letter_at(p, o, f['side'])
        # cal-tier-1220 after px-1: the shown chance per grade tier (gradecore/cal_tier.py; passed sports only, standard lines -
        # the member line type, so Underdog's 'balanced' two-way line counts as standard, as it did in the fit)
        kind = line_type_of(o)
        shown = expansion_px.correct(f, regrade, kind, all(s in o['sides'] for s in ('over', 'under')))      # px-1 / px-2
        shown = expansion_cal_tier.correct(shown, regrade, kind)
        # The failed-band decision is based on the frozen, raw forecast.
        # Compressing an 84% estimate to 58% cannot clear its no-stake rule.
        if f.get("grade") and reliability.ga_opened(f):
            shown = {**shown, "ga": GA_MARK}
        return shown
    except (KeyError,ValueError,TypeError,OverflowError):
        return None


def _letter_at(p, o, side):
    """px-1: the stored letter's own rule (sports/expansion_forecasts.make_forecast) read at the corrected chance."""
    import workspace_api
    return workspace_api.policy_letter(p, o['platform'], o.get('variant') or 'unknown', (o['sides'].get(side) or {}).get('multiplier'))


def member_stake_reason(f, saved_games=None, shown=None):
    """Decision 2 (2026-11-20): the member-visible stake reason is a short, definite fact. The stored forecast keeps its
    full reason (admin / ops / logs); its bytes and id never change for this. "under 5 past games" only when the card's
    own saved game log really holds fewer than 5 (a thin model can also run on weight-0 / other-format history).
    shown: ua-1's stake for this line (the grade's stake, Lean 0.5U) - the same fact after it, the number is the shown stake."""
    text = _stake_reason_0(f, saved_games)
    if shown is not None and text.startswith('Stake 0U'):
        text = f'Stake {shown:g}U' + text[len('Stake 0U'):]
    if (f.get('grade') == 'Lean' and not f.get('lean_cap') and 'no edge against break-even' in (f.get('grade_reason') or ())
            and 'payout' not in text):
        # qa-boards-1210 (boards-6): a high chance that reads Lean (87.5% Lean beside 71.9% A) is the policy's own rule - at this
        # side's payout the chance does not clear break-even. Said on the row; letter, chance and stake unchanged.
        text += ' · Lean: no edge at this payout'
    return text


def _stake_reason_0(f, saved_games=None):
    if f.get('letter_basis') == 'chance_payout_unknown':
        return 'Stake 0U · payout not published'
    held = elig_hold(f)
    if f.get('thin_model') and saved_games is not None and saved_games >= 5 and units_all.elig_display_on() and held:
        # elig-1d: a held / no-player-games line whose card log holds 5+ games the model did not read (weight-0 store, other
        # format): the fact is the model's own sample, never "new model" (13 ksa.1 rows said "new model" beside "Model
        # estimate from 0 completed games"). Only rows elig_hold() names (PREREG_ADDENDUM_2 section 6): a staked thin row with
        # 1-4 model games keeps main's wording.
        return elig_reason(held, f.get('sport'))
    if f.get('thin_model') and (saved_games is None or saved_games < 5):
        return 'Stake 0U · under 5 past matches' if f.get('sport') == 'tennis' else 'Stake 0U · under 5 past games'
    if f.get('thin_model'):
        return 'Stake 0U · new model'
    units = f.get('units')
    if isinstance(units, (int, float)) and units > 0:
        return f'Stake {units:g}U'
    # never the stored text (it carries test / process detail for admin and logs only)
    return 'Stake 0U · new model'


def _ua_pick(offer, f):
    """ua-1: True when Grader's side is a pick members can take - that side is offered, and on a one-sided line the model itself
    does not favour the side the app leaves out. os-3 (owner 2026-12-01: no arbitrary 50% threshold): the test is the model's own
    two chances (p_over vs p_under), never a fixed cut; whether such a line carries a stake at all is offer_sides.payout_cover's
    (actual payout, settlement, break-even), behind SCOUT_ONESIDED_STAKE_RULE."""
    side = f.get('side')
    if side not in ('over', 'under') or not (offer.get(side) or {}).get('offered'):
        return False
    other = 'under' if side == 'over' else 'over'
    if not (offer.get(other) or {}).get('offered'):
        try:
            return float(f['p_' + side]) >= float(f['p_' + other])
        except (KeyError, TypeError, ValueError):
            return False
    return True


# expansion-elig-1204 member layer for lines the forecast held (elig-1 / hc-1 / elig-1f / xrg-1) or whose model used no player game:
#   elig-1s (units_all.elig_zero_stake_on, EXPANSION_ELIG_ZERO_STAKE): the stake is 0U, not the ua-1 Lean floor;
#   elig-1d (units_all.elig_display_on, EXPANSION_ELIG_DISPLAY): a carried pre-elig letter on a no-player-games line is shown as
#            Lean, and the stake reason states the model's own sample - independent of the 0U choice;
#   ecw-1   (units_all.expansion_chance_withhold_on, EXPANSION_CHANCE_WITHHOLD, round 2): a held line shows no chance anywhere a
#            member reads it (lane A2's cw-1204 record contract) and names its hold in a few plain words;
#   elig-1p (units_all.elig_passed_stake_on, EXPANSION_ELIG_PASSED_STAKE, round 2): a letter on a 1-4-game thin line whose tier
#            passed keeps its letter and chance at the tested stake rule's 0U.
# = sports.expansion_elig.HOLD_VERSIONS (sports/tests/test_expansion_elig_1204.py pins them equal; no sports/ import here).
ELIG_HOLD_VERSIONS = ('elig-1', 'hc-1', 'elig-1f', 'xrg-1')
ELIG_ZERO_REASON = 'Stake 0U · no player games in the model'
ELIG_COVERAGE_REASON = 'Stake 0U · under 5 player games in the model'
# = sports.expansion_elig PASSED_TIER / RATIO_* and expansion_forecasts.MIN_GAMES (pinned equal by the same test)
ELIG_PASSED_TIER = 'passed'
ELIG_FAILED_TIER = 'failed'
ELIG_MIN_GAMES = 5
RATIO_P_MIN, RATIO_LOW, RATIO_HIGH, RATIO_MIN_LINE = 0.85, 0.5, 2.0, 1.0
TT_CAP_VERSION = 'tt-cap-1'                              # = sports.expansion_forecasts.TENNIS_CAP_VERSION (default OFF there)


GA_MARK = 'ga-1'                                  # = gradecore.open_grades.MARK
GA_STAKE_TEXT = 'No stake on this grade.'         # = workspace_sports.GA_STAKE_TEXT


def ga_opened(forecast, f, held):
    """ga-1 (EXPANSION_OPEN / GRADE_ALL_OPEN, owner 2026-12-21, LETTERS ONLY): True for a lettered line whose letter only an
    evidence hold withheld - the worker's opened elig-1f / hc-1 B2 letter (f['ga']), the reliability failed-cohort arm, or this
    layer's own elig-1f rule ('failed', not tt-cap-1). Never elig-1 / no player games ('zero'), hc-1 B3, xrg-1 ('ratio') or a
    line printing >= 85% with the projection over 2x / under half the line."""
    if not f or f.get('grade') in (None, 'Lean') or not reliability._ga_open() or ratio_extreme(f):
        return False
    if held is None:
        return f.get('ga') == GA_MARK or reliability.ga_opened(forecast)
    return held == 'failed' and (f.get('lean_cap') or {}).get('version') != TT_CAP_VERSION


def elig_reason(kind, sport, units=0.0):
    """The member stake fact of a held / no-player-games line: 'zero', 'coverage', 'failed', 'passed' or 'ratio'; tennis counts
    matches."""
    unit = 'matches' if sport == 'tennis' else 'games'
    if kind == 'ratio':
        fact = 'projection far from the line'
    elif kind == 'zero':
        fact = f'no player {unit} in the model'
    else:
        fact = f'under 5 player {unit} in the model'
    return f'Stake {units:g}U · {fact}'


def _model_games(f):
    """The player games the forecast used: thin_model.games on a thin line, else sample."""
    thin = f.get('thin_model') or {}
    g = thin.get('games') if thin else f.get('sample')
    return g if isinstance(g, int) and not isinstance(g, bool) else None


def _thin_few(f):
    """(tier) of a thin, non-doubles line with 1-4 player games, else None."""
    thin = f.get('thin_model') or {}
    g = thin.get('games')
    if (not thin or f.get('doubles_model') is not None or not isinstance(g, int) or isinstance(g, bool)
            or not 1 <= g < ELIG_MIN_GAMES):
        return None
    return thin.get('tier') or 'missing'


def ratio_extreme(f):
    """= sports.expansion_elig.ratio_extreme: a printed side chance >= 85% with the projection over 2x the line (Over) or under
    half of it (Under), line >= 1."""
    try:
        p, proj, line, side = float(f['p_side']), float(f['projection']), float(f['line']), f['side']
    except (KeyError, TypeError, ValueError):
        return False
    if p < RATIO_P_MIN or line < RATIO_MIN_LINE:
        return False
    return (side == 'over' and proj > RATIO_HIGH * line) or (side == 'under' and proj < RATIO_LOW * line)


def elig_hold(f):
    """The held kind of a stored forecast, or None. Pure: the flags act in _record.
      'zero'     no player game used, or held by elig-1;
      'coverage' held by hc-1;
      'failed'   held by elig-1f (or tt-cap-1), or any line on a 1-4-game thin model whose tier failed its registered test
                 (close / untested / missing too only with EXPANSION_ELIG_UNPASSED_THIN=1, default OFF);
      'ratio'    held by xrg-1, or any line printing >= 85% with the projection over 2x / under half the line (only with
                 EXPANSION_RATIO_GUARD=1, default OFF since the combined-1204 policy pass).
    The pure conditions also name a carried letter from before round 2 (elig-1d shows it as Lean) and a policy Lean (ecw-1
    withholds its chance) - PREREG_ADDENDUM_3 section 4. 'failed' / 'ratio' follow the rule's own variable on this service
    (EXPANSION_ELIG_FAILED_THIN / EXPANSION_RATIO_GUARD, units_all), so each rule rolls back alone: =0 on both services."""
    if not f:
        return None
    cap = (f.get('lean_cap') or {}).get('version')
    if cap == ELIG_HOLD_VERSIONS[0] or (_model_games(f) == 0 and (units_all.elig_doubles_zero_on() or not _doubles_passed(f))):
        # combined-1204 review: a doubles row whose population tier PASSED (0 player games by design) is not held by default
        # (= sports.expansion_elig.doubles_passed / doubles_zero_on, EXPANSION_ELIG_DOUBLES_ZERO, default OFF)
        return 'zero'
    if cap == ELIG_HOLD_VERSIONS[1]:
        return 'coverage'
    failed_on, ratio_on = units_all.elig_failed_thin_on(), units_all.ratio_guard_on()
    if cap in (TT_CAP_VERSION, ELIG_HOLD_VERSIONS[2]) and failed_on:
        # PREREG_ADDENDUM_4 section 4: tt-cap-1 follows elig-1f's variable too (=0: the line reads as on main)
        return 'failed'
    if cap == ELIG_HOLD_VERSIONS[3] and ratio_on:
        return 'ratio'
    tier = _thin_few(f)
    if failed_on and tier is not None and (tier == ELIG_FAILED_TIER or
                                           (tier != ELIG_PASSED_TIER and units_all.elig_unpassed_thin_on())):
        # combined-1204 policy pass: only a tier that FAILED its registered test is held by default; close / untested / missing
        # only with EXPANSION_ELIG_UNPASSED_THIN=1 (default OFF, no tested basis)
        return 'failed'
    if ratio_on and ratio_extreme(f):
        return 'ratio'
    return None


def _doubles_passed(f):
    """= sports.expansion_elig.doubles_passed: a doubles population row whose walk-forward tier passed."""
    return bool(f.get('doubles_model')) and f.get('stake_tier') == ELIG_PASSED_TIER


# combined-1204 review: the thin tiers elig-1p shows at their stored 0U - passed, and the tiers that did not fail ('close',
# 'untested'). Each has a registered 0U stake rule (sports.expansion_forecasts.THIN_REASONS, stored on the forecast), so a
# thin row that did not fail is never staked above one whose tier passed. 'failed' is elig-1f's hold; a missing tier is
# untouched (no registered rule).
ELIG_PASSED_STAKE_TIERS = (ELIG_PASSED_TIER, 'close', 'untested')


def elig_passed(f):
    """elig-1p: a letter or Lean on a 1-4-game thin line whose walk-forward tier passed, or is 'close' / 'untested' (no hold;
    combined-1204 review). PREREG_ADDENDUM_4 section 3: a Lean too (addendum 3 required a letter, so the same tier's Lean kept
    ua-1's 0.5U while its letters showed 0U)."""
    return bool(f) and f.get('grade') is not None and not f.get('lean_cap') and _thin_few(f) in ELIG_PASSED_STAKE_TIERS


COMPONENT_UNPASSED = ('failed', 'close', 'untested')      # = sports/expansion_stats.STAKE_REASONS keys other than 'passed'


def elig_component(f):
    """elig-1c (PREREG_ADDENDUM_4 section 2): a graded component-model line (not thin, not doubles) whose walk-forward tier is
    PRESENT and failed / close / untested. A missing tier is not 'not passed' (count-model lines carry none)."""
    return (bool(f) and f.get('grade') is not None and bool(f.get('component_model')) and not f.get('thin_model') and
            f.get('doubles_model') is None and f.get('stake_tier') in COMPONENT_UNPASSED)


def hold_of(kind, f, sport):
    """ecw-1: the hold a withheld line names on the row (short) and the card (reason). Definite facts only."""
    unit = 'matches' if sport == 'tennis' else 'games'
    if kind == 'ratio':
        over = f.get('side') == 'over'
        try:
            proj, line = f'{float(f["projection"]):.1f}', f'{float(f["line"]):g}'
        except (KeyError, TypeError, ValueError):
            proj = line = None
        short = 'Projection far above line' if over else 'Projection far below line'
        rel = 'more than twice' if over else 'under half'
        what = f"Grader's projection {proj} is {rel} the line {line}" if proj else f"Grader's projection is {rel} the line"
        return {'short': short, 'reason': f'{what}, so Grader shows no chance on this line'}
    if kind == 'zero':
        # qa-boards-1210 (boards-22): 'No player games' read as a contradiction beside the row's own L5 / L10 / L20 tallies (stored
        # games the model did not read): the short label says what the model used
        return {'short': f'Model used 0 past {unit}', 'reason': f"The model used none of this player's past {unit} at this stat, so "
                                                         'Grader shows no chance on this line'}
    if kind == 'coverage':
        return {'short': f'Under 5 player {unit}', 'reason': f"The model used under 5 of this player's past {unit} at this stat "
                                                              'while more are stored, so Grader shows no chance on this line'}
    return {'short': f'Under 5 player {unit}', 'reason': f"The model used under 5 of this player's past {unit} at this stat, so "
                                                          'Grader shows no chance on this line'}


WITHHELD_STAKE = 'No stake: Grader shows no chance on this line'


def withhold_record(rec, hold):
    """ecw-1 (= workspace_sports.withhold_record's record contract, lane A2 cw-1204): no chance on the record; the forecast store,
    as-shown records and logged receipts keep every number. PREREG_ADDENDUM_4 section 1: runs AFTER os-3 (offer_sides.apply), so
    the line keeps the os-3 kind / actionable it has with the flag off, and scrubs every chance os-3 printed: offer_fact.model_p,
    the percent in offer_fact.label (and its copy at the head of validation.detail), and a payout_cover stake text."""
    s_ = rec['scout']
    s_.update(p_side=None, p_over=None, p_under=None, p_push=None, chance_withheld=True, hold=hold)
    s_.pop('shown', None)
    s_.pop('chance_basis', None)
    _remove_missing_chance(s_)


def _remove_missing_chance(s_):
    fact = s_.get('offer_fact')
    if not isinstance(fact, dict):
        return
    fact = s_['offer_fact'] = dict(fact)
    fact.pop('model_p', None)
    old = fact.get('label')
    if old is not None:
        ms, text = fact.get('model_side'), str(fact.get('text') or '')
        new = (f"Model: {offer_sides.WORD[ms]} · {text[:1].lower()}{text[1:]}" if ms in offer_sides.WORD and text
               else text or None)
        fact['label'] = new
        v = s_.get('validation')
        if isinstance(v, dict) and str(v.get('detail') or '').startswith(old):
            s_['validation'] = dict(v, detail=(new or '') + str(v['detail'])[len(old):])
    if 'stake' in fact:
        if s_.get('stake_reason') == fact['stake']:
            s_['stake_reason'] = WITHHELD_STAKE
        fact['stake'] = WITHHELD_STAKE


ELIG_DISPLAY_VERSION = 'elig-1d'                          # = units_all.ELIG_ZERO_VERSION's display twin (EXPANSION_ELIG_DISPLAY)


# The web process never imports sports/ (server isolation: sports/tests/test_isolation_server.py), so the two forecast-side
# rules the card series must follow are mirrored here; sports/tests/test_soccer_history_1203.py pins them equal.
XCOMP_PASSED_TARGETS = frozenset()                       # = sports.expansion_forecasts.XCOMP_PASSED_TARGETS
GATED_FOTMOB_PLAYERS = frozenset({'soccer:player:espn:409541', 'soccer:player:espn:236322', 'soccer:player:espn:297370',
                                  'soccer:player:espn:238318', 'soccer:player:espn:395625'})  # mirrors the sports service


def member_games(research):
    """The card's game series (newest 20): research's games, minus what the forecast may not read - other-competition
    games where xc-1 does not apply (SOCCER_XCOMP_HISTORY + XCOMP_PASSED_TARGETS) and a gated FotMob link's rows while
    SOCCER_FM_LINK_1203 is off (fl-1203). unpark-3-1220: the link is LIVE - unset = on here, as on the sports service
    (sports/flags.py SOCCER_LIVE_1220); rollback = "0" on this web service AND the sports service. Pure, no imports."""
    games = research.get('games') or []
    identity = research.get('identity') or {}
    if games and any(g.get('competition') for g in games) and not (
            identity.get('competition') in XCOMP_PASSED_TARGETS and os.environ.get('SOCCER_XCOMP_HISTORY', '0') == '1'):
        games = [g for g in games if not g.get('competition')]
    if (games and identity.get('player_id') in GATED_FOTMOB_PLAYERS and
            os.environ.get('SOCCER_FM_LINK_1203', '1') != '1'):
        games = [g for g in games if g.get('source') != 'fotmob' and 'fotmob:' not in str(g.get('sources') or '')]
    return games[:20]


def shown_name(name):
    """qa-boards-1210 (boards-15): a feed's birth-year disambiguator ("Kenta (2004) Miyoshi") is not part of the name members read.
    Identity, history and forecasts key on the player id, never this text."""
    import re
    t = str(name or '')
    return re.sub(r'\s{2,}', ' ', re.sub(r'\s*\((?:19|20)\d\d\)\s*', ' ', t)).strip() or t


def rule_name(player):
    """The name the slip rules and EV keys read: the feed's own (shown_name strips its year tag for display only)."""
    return player.get('feed_name') or player.get('name') or ''


def _display_opponent(o, identity=None):
    if o.get('opponent') or o['sport'] != 'soccer':
        return o.get('opponent') or ''
    teams = o.get('teams')
    if not isinstance(teams, (list, tuple)) or len(teams) != 2 or not all(isinstance(t, str) and t.strip() for t in teams):
        return ''

    def names(values):
        if not isinstance(values, (list, tuple)):
            return set()
        return {v.strip().casefold() for v in values if isinstance(v, str) and v.strip()}

    aliases = o.get('team_aliases')
    if not isinstance(aliases, (list, tuple)) or len(aliases) != 2:
        aliases = ((), ())
    club = names([o.get('team')]) | names(o.get('team_names'))
    matches = [i for i in range(2) if club & (names([teams[i]]) | names(aliases[i]))]
    if (not matches and o.get('platform') == 'prizepicks' and (identity or {}).get('competition') == 'eng.2'
            and str(identity.get('event_id')).startswith('soccer:espn:eng.2:')):
        # The worker already verified the exact fixture, player and club.
        # PP prints a shorter player team label than its own match title.
        full = {'Bristol C': 'Bristol City', 'West Brom': 'West Bromwich'}.get(o.get('team'))
        matches = [i for i, team in enumerate(teams) if team == full]
    return teams[1 - matches[0]].strip() if len(matches) == 1 else ''


# fix-labels-1220 (ST-9): separators that already join two sides in a feed's match text (PrizePicks tennis singles use ' \u00b7 ')
_MATCH_SEPARATORS = (' \u00b7 ', ' vs ', ' vs. ', ' v ', ' @ ', ' \u2013 ', ' \u2014 ', ' - ')


def _tennis_pair_opponent(o, shown):
    """ST-9: a PrizePicks tennis doubles offer whose match text is only the OTHER pair (no opponent field, the player's own
    name absent, no separator joining two sides) -> that pair, else ''. Display only."""
    match = o.get('match')
    if (o.get('sport') != 'tennis' or o.get('platform') != 'prizepicks' or o.get('opponent')
            or not isinstance(match, str) or not match.strip() or not shown):
        return ''
    text = match.strip()
    if any(sep in text for sep in _MATCH_SEPARATORS) or shown.casefold() in text.casefold():
        return ''
    return text


# fix-labels-1220 (ST-1): the hold of a row with past results and no forecast for this exact line. One definite wording, true
# whether the stat has no model (fouls_suffered) or its forecast is not yet re-published for this revision - never the old
# 'Player research' / 'projections are not released' status label. Dota keeps its own path (dw-1211).
HISTORY_HOLD = {'short': 'Research', 'reason': 'Past results at this stat and period.'}
LEGACY_HISTORY_HOLD = {'short': 'Player research', 'reason': 'Verified game history. Grader projections are not released.'}
LINE_ONLY_HOLD = {'short': 'Line only', 'reason': 'The app lists this line.'}


def _history_hold(sport, other_scope=False):
    if sport not in ('soccer', 'tennis') or not remote.no_status_labels_on():
        return dict(LEGACY_HISTORY_HOLD)
    # review: history kept at another scope than the line's period (soccer regulation time vs a full-match line - the detail
    # sentence says so) never claims "this period"
    return dict(HISTORY_HOLD, reason='Past results at this stat.') if other_scope else dict(HISTORY_HOLD)


def _held_estimate(record, f):
    """The point estimate, identity and history are still usable for research."""
    s = record['scout']
    why = ('Past matches alone have overstated the chance against new opponents.'
           if record['sport'] == 'tennis' else
           'Past games alone have overstated the chance for this matchup.')
    hold = {'short': 'History only', 'reason': why + ' No reliable percentage or stake.'}
    if elig_hold(f) == 'zero':
        # fix-labels-1220 (ST-8): a forecast that used none of the player's past games never claims past games overstated
        # it - the row states elig-1's own zero fact. Display text only: the chance stays withheld, 0U, no slip.
        hold = hold_of('zero', f, record['sport'])
    s.update(side=f['side'], read_rev=f['id'], projection=f['projection'], range80=f.get('range80'),
             grade=f['grade'], units=0.0, model_version=f['model_version'], forecast_at=f['made_at'],
             stake_reason=hold['reason'], reliability=reliability.RULE,
             validation={'kind': 'history', 'label': hold['short'], 'detail': hold['reason'].rstrip('.') + '.'})
    record['slip_ok'] = False
    offer_sides.apply(record)
    withhold_record(record, hold)
    return record


def _unavailable_estimate(record, f):
    """Keep the estimate on the side the app actually lists. Never sell the inverse."""
    s = record['scout']
    side = reliability.inverse(f)
    if not side or record['offer'][side]['offered']:
        return
    s['p_' + side] = None
    if (s.get('offer_fact') or {}).get('kind') == 'model_side_not_offered':
        _remove_missing_chance(s)
        s['offer_fact']['chance_withheld'] = True


def _opponent_team(o, research):
    """ESPN's id of the opposing team, as the sports service proved it for this very match, else None."""
    ident, team = research.get('identity') or {}, research.get('opponent_id')
    if (o.get('sport') == 'soccer' and isinstance(team, str) and re.fullmatch(r'soccer:team:espn:[1-9][0-9]{0,19}', team)
            and str(ident.get('event_id')).startswith(f"soccer:espn:{ident.get('competition')}:")):
        return team
    return None


def settles_line(o, research, forecast=None):
    """A full-match soccer line whose match has no extra time: the player's regulation-time games are the full matches this line
    settles on, exactly as the forecast reads them (sports/expansion_forecasts.fit). True only on that proof."""
    if o.get('sport') != 'soccer' or o.get('scope') != 'full_game' or research.get('scope') != 'regulation':
        return False
    f = forecast or {}
    if f.get('settlement_scope') == 'regulation_plus_extra_time':
        return False
    rule = f.get('scope_rule') or research.get('scope_rule') or {}
    if rule.get('extra_time') is not None:
        return rule['extra_time'] == 'none'
    return (research.get('identity') or {}).get('competition') in expansion_context.REGULATION_LEAGUES


def _record(o, research, forecast=None):
    identity = research['identity']
    games = member_games(research)
    rid = 'e-' + hashlib.sha256(str(o['offer_id']).encode()).hexdigest()[:24]
    def side(name):
        value = o['sides'].get(name)
        return {'offered': value is not None, 'payout': value.get('multiplier') if value else None, 'price': None}
    period = o['scope']
    scope = research['scope']
    context_note = ('Historical soccer results cover regulation time. The app’s full-match settlement rules still apply.'
                    if scope != period else 'Historical results at this line, not a predicted chance.')
    # rel-1210b review: soccer / tennis only - Dota's history, card-data and cross-platform joins match on this name (workspace_dota,
    # dota_history), so a Dota record keeps the feed's name exactly as on main
    shown = shown_name(o['player']) if o['sport'] in ('soccer', 'tennis') else o['player']
    opponent = _display_opponent(o, identity)
    label = o['match']
    pair_opponent = _tennis_pair_opponent(o, shown)
    if pair_opponent:
        # ST-9: name both pairs, in one fixed order, so both pairs' rows carry the same match label
        opponent, label = pair_opponent, ' \u00b7 '.join(sorted((shown, pair_opponent), key=str.casefold))
    role = research.get('role') or o.get('role') or ''
    if o['sport'] == 'soccer' and role == 'Midfielider':
        role = 'Midfielder'
    competition_label = expansion_leagues.label(identity['competition'])
    if (o['sport'] == 'tennis' and not identity['competition'] and identity['event_id'] == o.get('event_id')
            and identity['player_id'] == o.get('player_id')):
        from offer_contracts import tennis_challenger_log
        if tennis_challenger_log.listed(o):
            competition_label = "Men's ITF singles"
    record = {'sport': o['sport'], 'key': '|'.join([identity['event_id'], identity['player_id'], o['stat'], period, str(o['line'])]),
        'event': {'id': identity['event_id'], 'id_kind': 'canonical', 'label': label,
                  'teams': [v for v in (o.get('team'), opponent) if v],
                  'competition': identity['competition'], 'competition_label': competition_label,
                  'best_of': expansion_context.best_of(o, research, time.time()),
                  'start_utc': o['start'], 'lock_utc': o['start'], 'status': 'scheduled'},
        'player': {'id': identity['player_id'], 'key': identity['player_id'], 'name': shown,
                   'team': o.get('team') or '', 'opponent': opponent, 'role': role,
                   # rel-1210b review: the feed's own name (year tag kept) only where it differs - the slip rules (Underdog both-sides,
                   # tennis 'team') and EV keys read it, as before boards-15, so a display tweak never merges two same-named players
                   **({'feed_name': o['player']} if shown != o['player'] else {}),
                   # The team facts of the index carry ESPN's team id; the app's short team name fits few of them.
                   **({'opponent_id': rival} if (rival := _opponent_team(o, research)) else {})},
        'market': {'stat': o['stat'], 'stat_label': o['label'], 'period': period,
                   'period_label': PERIODS.get(period, period), 'line_type': line_type_of(o)},
        'offer': {'platform': o['platform'], 'platform_label': remote.LABEL.get(o['platform'], o['platform']),
                  'offer_id': rid, 'revision': o['revision'], 'revision_kind': 'exact', 'line': o['line'],
                  'seen_at': o['observed_at'], 'over': side('over'), 'under': side('under'),
                  'moved_from': None, 'moved_at': None},
        'scout': {'side': None, 'read_rev': 'history-only', 'p_side': None, 'p_over': None, 'p_under': None,
                  'p_push': None, 'projection': None, 'range80': None, 'grade': None, 'units': None,
                  'stake_reason': None, 'model_version': None, 'forecast_at': None,
                  'hold': _history_hold(o['sport'], scope != period),
                  'validation': {'kind': 'history', 'label': _history_hold(o['sport'])['short'], 'detail': context_note}},
        'history': {**{f'l{n}': _tally(games, o['line'], n) for n in (5, 10, 20)},
                    'avg': sum(g['value'] for g in games[:10])/len(games[:10]) if games else None, 'recent': None,
                    'scope': scope, 'scope_label': PERIODS.get(scope, scope),
                    **({'settles_line': True} if settles_line(o, research, forecast) else {})},
        'market_chance': None, 'state': {'kind': 'ok', 'reason': None},
        'research_only': True}
    if expansion_context.substitute(o, research, time.time()):
        why = "Listed as a substitute. This line requires a start."
        record.update(slip_ok=False, view_only=True)
        record["scout"].update(
            hold=dict(short="Not starting", code="av_not_starting", reason=why),
            validation=dict(kind="history", label="Not starting", detail=why))
        return record
    if forecast:
        # The web service can receive a carried full forecast or a publication
        # already protected by the sports service. Apply one decision to both.
        f = reliability.member_copy(forecast)
        if reliability.protected(f):
            return _held_estimate(record, f)
        unit = 'matches' if o['sport'] == 'tennis' else 'games'
        basis = (f"Model estimate from {f['sample']} completed {unit} at the same stat and period and the average of "
                 "similar players. " if f.get('thin_model') or f.get('population_model') else
                 f"Model estimate from {f['sample']} completed {unit} at the same stat and period. ")
        if period == 'first_half' and f.get('component_model') == 'first_half_goals':
            # This model reads goals of whole matches and scales them; no first-half goal of the player goes in.
            basis = (f"Model estimate from {f['sample']} completed {unit} (regulation time)" +
                     (" and the average of similar players" if f.get('thin_model') or f.get('population_model') else "") +
                     ", scaled to the first half. ")
        detail = (basis +
                  f"The forecast allows for variation between {unit}. Chances are conditional on a non-push result.")
        record['scout'].update(side=f['side'],read_rev=f['id'],p_side=f['p_side'],
            p_over=f['p_over']/(1-f['p_push']),p_under=f['p_under']/(1-f['p_push']),p_push=f['p_push'],
            projection=f['projection'],range80=f['range80'],grade=f['grade'],
            model_version=f['model_version'],forecast_at=f['made_at'],stake_reason=member_stake_reason(f, len(games)),
            units=0.0 if f['grade'] else None,   # every soccer / tennis stake is 0U today: the card says so, never a dash
            # no letter: a short fact, never the stored grade_reason (test / process detail stays in admin and logs)
            hold=None if f['grade'] else {'short':'Model estimate','reason':'No grade for this line.'},
            validation={'kind':'model_estimate','label':'Model estimate','detail':detail})
        # owner 2026-11-26: a line with a saved forecast can go on a slip (recheck, track and settle: check_leg / settle below);
        # research_only stays for the history notes the card shows. Not a line whose book total may include extra time: its review
        # can fall back to the 90-minute value (expansion_forecasts settle_scopes), which is not what the app settles.
        # audit_1128 expsettle: nor a stat whose review can never be written (sports/expansion_stats.UNSETTLED): its leg
        # would pend for ever and hold the whole slip open.
        if f['grade'] and units_all.enabled():
            if _ua_pick(record['offer'], f):
                # ua-1 (owner 2026-11-30 "Every prop, Leans 0.5U"): the letter's stake (A+ 3U ... B 0.5U, Lean 0.5U); the stored
                # forecast keeps its own (None / 0), and Auto-build keeps gating on the letter
                u_ = units_all.shown(f.get('units'), f['grade'])
                record['scout'].update(units=u_, units_model=f.get('units') or 0.0, stake_reason=member_stake_reason(f, len(games), shown=u_))
            else:
                # no pick to stake (as CS2 / LoL): Grader's side is not offered, or the line offers one side only and the model's
                # chance on it is under 50% (its side is the one not offered). No stake is drawn - never '0U' words
                record['scout'].update(units=None, stake_reason=None)
        held = elig_hold(f) if f['grade'] else None
        ga = ga_opened(forecast, f, held)
        if ga:
            held = None             # ga-1: the evidence hold is open for the LETTER only (0U, never slip_ok: below)
        hold_doc = None
        if held:
            # elig-1d (EXPANSION_ELIG_DISPLAY, default ON): a carried publication from before elig-1 that still holds a letter on a
            # no-player-games line is shown as the Lean it now is. elig-1s (EXPANSION_ELIG_ZERO_STAKE, default ON): held lines are
            # 0U with a definite fact, never the Lean floor; off, the Lean floor (ua-1) with the same fact.
            # Round 2: the same guard for a carried letter the worker's elig-1f / xrg-1 would now hold ('failed', 'ratio').
            guard = held != 'coverage' and f['grade'] != 'Lean' and units_all.elig_display_on()
            acted = []
            if guard:
                record['scout']['grade'] = 'Lean'
                acted.append(ELIG_DISPLAY_VERSION)
            if record['scout']['units'] is not None:
                if units_all.elig_zero_stake_on():
                    if (record['scout']['units'], record['scout'].get('stake_reason')) != (0.0, elig_reason(held, o['sport'])):
                        acted.append(units_all.ELIG_ZERO_VERSION)
                    record['scout'].update(units=0.0, stake_reason=elig_reason(held, o['sport']))
                elif guard and units_all.enabled():
                    u_ = units_all.shown(f.get('units'), 'Lean')
                    record['scout'].update(units=u_, stake_reason=elig_reason(held, o['sport'], u_))
            if units_all.expansion_chance_withhold_on():
                # ecw-1 (round 2, PREREG_ADDENDUM_3 section 4): a held line shows no chance and names its hold - withheld after
                # os-3 below (PREREG_ADDENDUM_4 section 1)
                hold_doc = hold_of(held, f, o['sport'])
                acted.append(units_all.EXPANSION_WITHHOLD_VERSION)
            if acted:
                # as-shown marker (PREREG_ADDENDUM_2 section 6): which member layer acted and the stored forecast's letter, so
                # receipts made under elig-1s / elig-1d are separable later; rows the layer leaves alone carry nothing new
                record['scout']['elig'] = {'version': '+'.join(sorted(set(acted))), 'model_letter': f['grade']}
        elif (elig_passed(f) and record['scout']['units'] is not None and units_all.enabled() and
              units_all.elig_passed_stake_on()):
            # elig-1p (round 2, PREREG_ADDENDUM_3 section 2): the passed tier's tested stake rule is 0U until settled real lines;
            # the letter and chance stay
            record['scout'].update(units=0.0, stake_reason=elig_reason('passed', o['sport']))
            record['scout']['elig'] = {'version': units_all.ELIG_PASSED_VERSION, 'model_letter': f['grade']}
        elif (elig_component(f) and record['scout']['units'] is not None and units_all.enabled() and
              units_all.elig_component_stake_on()):
            # elig-1c (PREREG_ADDENDUM_4 section 2): a component model whose walk-forward tier did not pass shows its stored 0U with
            # main's own stake text (not ua-1's table stake); the letter and chance stay
            new = (0.0, member_stake_reason(f, len(games)))
            if (record['scout']['units'], record['scout'].get('stake_reason')) != new:
                record['scout'].update(units=new[0], stake_reason=new[1])
                record['scout']['elig'] = {'version': units_all.ELIG_COMPONENT_VERSION, 'model_letter': f['grade']}
        if f.get('px_no_signal') and record['scout']['units'] is not None and hold_doc is None:
            record['scout'].update(units=0.0, stake_reason=expansion_px.NO_SIGNAL_TEXT)      # px-1: no stake on a stat with no signal
        record['slip_ok'] = (f.get('settlement_scope') != 'regulation_plus_extra_time' and
                             (result_evidence(f, o, record) is not None if expansion_results.required(f)
                              else f.get('component_model') not in _unsettled_components()) and
                             not (o['sport'] == 'soccer' and f.get('history_scope') in UNSETTLED_SOCCER_SCOPES))
        # A cached worker-only grade retains its restriction through a web-first rollback.
        if ga or f.get('ga') == GA_MARK:
            # ga-1 (owner 2026-12-21 "grade any prop", LETTERS ONLY): the letter and chance show; 0U, never a slip leg, POTD or
            # alert pick
            sc_ = record['scout']
            if not ga and not held:
                sc_['grade'] = 'Lean'
            sc_.update(units=0.0 if sc_.get('units') is not None else None, stake_reason=GA_STAKE_TEXT, ga=GA_MARK)
            if 'units_model' in sc_:
                sc_['units_model'] = 0.0
            sc_.pop('elig', None)
            record['slip_ok'] = False
        offer_sides.apply(record)       # os-3: an unavailable side is never actionable (grader values untouched)
        if hold_doc is not None:
            withhold_record(record, hold_doc)   # Keep the offer and its availability facts visible after os-3.
            record['slip_ok'] = False          # check_leg rejects withheld chances on either side.
        else:
            _unavailable_estimate(record, f)
    return record


def _last_name(name):
    import unicodedata
    words = "".join(c for c in unicodedata.normalize("NFKD", str(name or "").casefold()) if c.isalnum() or c.isspace()).split()
    return words[-1] if words else ""


def one_spelling(records):
    """Tennis: a match names both of its players, each in one spelling. The provider's own player ids in one of its events are the link
    (the feed can write "Aleksandr" on a player's own lines and "Alexander" on the rival's); a name alone never joins anyone, and two
    names whose last word differs are left as they are. Display names only: no id, key, offer, history or stake is touched. The other
    spellings of the opponent stay on the record (player.opponent_names), because past meetings are found by name.
    -> {event id: {name shown: {the other spellings}}} for the match price, which can be listed under either one."""
    events, other = {}, {}
    for r in records:
        e, p = r["event"], r["player"]
        if e.get("id") and p.get("id") and ":combo:" not in str(e["id"]):
            events.setdefault(e["id"], {}).setdefault(p["id"], []).append(r)
    for eid, people in events.items():
        shown = {}
        for pid, rows in people.items():
            count = {}
            for r in rows:
                count[r["player"]["name"]] = count.get(r["player"]["name"], 0) + 1
            shown[pid] = min(count, key=lambda n: (-count[n], n))
        for pid, rows in people.items():
            rival = next((n for q, n in shown.items() if q != pid), None) if len(people) == 2 else None
            for r in rows:
                e, p = r["event"], r["player"]
                name, said = p["name"], p.get("opponent") or ""
                if name != shown[pid] and _last_name(name) == _last_name(shown[pid]):
                    p.setdefault("feed_name", name)
                    p["name"] = shown[pid]
                    if p.get("team") == name:
                        p["team"] = shown[pid]
                    other.setdefault(eid, {}).setdefault(shown[pid], set()).add(name)
                if rival and said and said != rival and _last_name(said) == _last_name(rival):
                    p["opponent"] = rival
                    if e.get("label") == said:
                        e["label"] = rival
                    other.setdefault(eid, {}).setdefault(rival, set()).add(said)
                if p["name"] and p.get("opponent") and p["name"] != p["opponent"] and p.get("team") in ("", None, p["name"]):
                    e["teams"] = [p["name"], p["opponent"]]
        for r in (r for rows in people.values() for r in rows):
            if names := other.get(eid, {}).get(r["player"].get("opponent")):
                r["player"]["opponent_names"] = sorted(names)       # past meetings can be saved under any of them (workspace_h2h.enrich)
    return other


def view_only_on():
    """bc-1212: unlinked / no-history offers are shown as view-only rows (default ON; EXPANSION_VIEW_ONLY=0 = main's hide)."""
    return os.environ.get('EXPANSION_VIEW_ONLY', '1') != '0'


# bc-1212: main's own sports words for a row with no forecast (workspace_sports.no_forecast / workspace_dota.HOLD)
NO_FORECAST = {'short': 'No forecast', 'reason': 'Grader has no forecast for this line.'}
NO_GRADED_FORECAST = {'short': 'No forecast', 'reason': 'Grader has no graded forecast for this line.'}
_LINKED = {}            # sport -> {(platform, offer_id)} current offers that had research (history or a letter) on a build


def _saved_forecast(o, forecasts):
    """True when the sports service published any forecast for this exact offer revision (the _forecast key), whatever its
    identity or letter: the line is linked, so missing research now is a load blip, not "no forecast"."""
    key = hashlib.sha256(json.dumps([o.get(k) for k in ('sport', 'platform', 'offer_id', 'revision')],
        sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    return bool(forecasts.get(key))


def provider_research(o, research=None):
    """The research block of an offer whose player / match is not linked to our results: the feed's own ids (never a guessed
    link), no games. The scope is research's when the sports service sent one, else the offer's."""
    research = research or {}
    return {'identity': {'event_id': o['event_id'], 'player_id': o['player_id'],
                         'competition': o.get('competition_code') or None},
            'games': [], 'scope': research.get('scope') or o['scope']}


def _tennis_schedule_history(o, research, now):
    """Display only the verified player's past results, with the app's event ID.
    A mismatched time is never a forecast identity or a cross-app book join.
    """
    if (o.get('sport') != 'tennis' or research.get('identity')
            or os.getenv('SCOUT_TENNIS_SCHEDULE_HISTORY_1213', '1') != '1'):
        return
    block = research.get("schedule_history")
    if not isinstance(block, dict):
        return
    def stamp(x):
        t = datetime.fromisoformat(x.replace("Z", "+00:00"))
        if t.tzinfo is None:
            raise ValueError
        return t.timestamp()
    try:
        fields = ("platform", "event_id", "player_id", "player", "opponent", "start", "stat", "scope")
        if (block["bound"] != {k:o[k] for k in fields}
                or research.get("scope") != o["scope"] or not _history_ok(block)
                or not 0 < len(block["games"]) <= 20):
            return
        checked, scheduled = stamp(block["as_of"]), stamp(block["schedule"])
        if not (0 <= now - checked < 1200 and scheduled > now
                and 7200 < abs(scheduled - stamp(o["start"])) <= 26 * 3600):
            return
        games = block["games"]
        if (len({g["event_id"] for g in games}) != len(games)
                or any(not (stamp(g["date"]) < checked and stamp(g["known_at"]) <= checked)
                       for g in games)):
            return
        return dict(provider_research(o), games=games)
    except (AttributeError, KeyError, ValueError, OverflowError, TypeError, OSError):
        return


def no_forecast(rec, kind):
    """A view-only row (bc-1212): no letter, no stake, no chance, no history tally; the hold names the fact in main's words.
    kind 'unlinked' = the feed's player / match is not linked to our results (the event id is the feed's own)."""
    sc = rec['scout']
    sc.update(side=None, read_rev='history-only', p_side=None, p_over=None, p_under=None, p_push=None, projection=None,
              range80=None, grade=None, units=None, stake_reason=None, model_version=None, forecast_at=None,
              hold=dict(NO_GRADED_FORECAST if kind == 'no_history_estimate' else NO_FORECAST))
    sc['validation'] = {'kind': 'history', 'label': sc['hold']['short'], 'detail': sc['hold']['reason']}
    if kind == 'unlinked':
        rec['event']['id_kind'] = rec['offer']['platform']
    # no saved games: no 0-of-0 tallies (the Dota view-only rows' shape), the period labels stay
    rec['history'] = {**{k: None for k in ('l5', 'l10', 'l20', 'avg', 'recent')},
                      'scope': rec['history'].get('scope'), 'scope_label': rec['history'].get('scope_label')}
    rec['slip_ok'] = False
    rec['view_only'] = True
    return rec


def _line_usual(o, blocks, forecast=None):
    """lu-1: the sports worker's "line vs usual" block for this exact standard line (sports/expansion_line_usual.py), or None.
    Only for the line it was computed at (a line that moved since the research run gets none) and while SCOUT_LINE_USUAL is
    not "0". Display only: nothing on the record, the side, the chance or the stake reads it."""
    if not isinstance(blocks, dict) or os.environ.get('SCOUT_LINE_USUAL', '1') == '0' or line_type_of(o) != 'standard':
        return None
    b = blocks.get(_key(o))
    if not isinstance(b, dict) or b.get('version') != 'lu-1' or b.get('line') != o.get('line'):
        return None
    if 'forecast_id' in b and b['forecast_id'] != (forecast or {}).get('id'):
        return None             # lu-2: reasons stay beside the exact forecast revision they were logged with (else none)
    return b


# soccer-collapse-1201: the member board's coverage per build against the build before, per sport. A drop of WATCH_DROP or more
# (from at least WATCH_MIN) is logged (stderr + /admin/expansion_watch.json) with its side: "offers" (the sports service's
# current offers fell - its quotes job classes the cause: sports ops expansion_pp_soccer.collapse), "identity_missing" (offers
# stayed, their research identity did not - a mapping failure) or "history_missing" (identity there, no saved games / graded
# forecast - an incomplete history load). Process memory only; nothing on a member answer changes.
WATCH_MIN, WATCH_DROP, WATCH_EVENTS = 10, 0.5, 30
_WATCH = {}


def _watch(sport, cov, now):
    w = _WATCH.setdefault(sport, {'events': [], 'counts': {}, 'last': None, 'builds': 0})
    prev, w['last'] = w['last'], dict(cov, at=now)
    w['builds'] += 1
    if not prev:
        return None
    cause = None
    if prev['current_offers'] >= WATCH_MIN and cov['current_offers'] <= prev['current_offers'] * (1 - WATCH_DROP):
        cause = 'offers'
    elif prev['with_history'] >= WATCH_MIN and cov['with_history'] <= prev['with_history'] * (1 - WATCH_DROP):
        cause = ('identity_missing' if cov['no_identity'] - prev['no_identity'] >= cov['no_history'] - prev['no_history']
                 else 'history_missing')
    if not cause:
        return None
    ev = {'at': datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'sport': sport, 'cause': cause,
          'before': {k: prev[k] for k in cov}, 'after': dict(cov)}
    w['counts'][cause] = w['counts'].get(cause, 0) + 1
    w['events'] = (w['events'] + [ev])[-WATCH_EVENTS:]
    try:
        import sys
        sys.stderr.write('expansion board drop: ' + json.dumps(ev, separators=(',', ':')) + '\n')
    except Exception:       # noqa: BLE001 - logging never fails a build
        pass
    return ev


def watch_doc():
    """Admin (GET only): the per-sport coverage watch above."""
    return {'min': WATCH_MIN, 'drop': WATCH_DROP,
            'sports': {k: {'builds': v['builds'], 'last': v['last'], 'counts': dict(v['counts']), 'events': list(v['events'])}
                       for k, v in list(_WATCH.items())}}


def _waiting(o):
    """A currently quoted line, separately indexed for its card only.
    A saved leg still needs a full check before it can be used again."""
    research = provider_research(o)
    rec = no_forecast(_record(o, research), "unlinked")
    if remote.no_status_labels_on():
        # fix-labels-1220 (ST-1): the definite fact, never "Updating"; never "No forecast" either (a saved forecast may exist)
        short, reason = LINE_ONLY_HOLD['short'], LINE_ONLY_HOLD['reason']
    else:
        short, reason = "Updating", "The app still lists this line. Player research is refreshing."
    rec["scout"].update(read_rev="refresh", hold={"short":short,"reason":reason},
                        validation={"kind":"history","label":short,"detail":reason})
    return {"rec":rec, "research":research, "offer":o, "forecast":None, "events":[]}


def _price_ok(o):
    # Never let one truncated provider row discard its healthy siblings or
    # send a non-finite line to a JSON client. One offered side is sufficient.
    sides = o.get("sides")
    return (isinstance(sides, dict) and any(isinstance(sides.get(k), dict) for k in ("over", "under"))
            and all(sides.get(k) is None or isinstance(sides[k], dict) for k in ("over", "under"))
            and type(o.get("line")) in (int, float) and math.isfinite(o["line"])
            and all(isinstance(o.get(k), str) and o[k] for k in
                    ("platform", "offer_id", "revision", "event_id", "player_id", "stat", "scope", "player"))
            and all(isinstance(o.get(k), str) for k in ("label", "match")))


def _history_ok(research):
    if not isinstance(research, dict):
        return False
    games = research.get("games") or []
    return (isinstance(games, list) and
            all(isinstance(g, dict) and isinstance(g.get("date"), str) and g["date"]
                and isinstance(g.get("source"), str) and type(g.get("value")) in (int, float)
                and math.isfinite(g["value"]) for g in games[:20]))


SAME_S = 60          # a board the sports service calls unchanged is still made again at this age: some of its rules look at the clock
_TAG = {}            # sport -> the ETag of the last full document (kept with the board made from it)


KEEP_S = 150         # keep-0101: how long graded rows outlive a full document the sports service was too busy to send


def keep_on():
    return os.getenv('SCOUT_EXP_KEEP_0101', '1') != '0'


def _kept_rows(prev, now):
    """keep-0101 (owner's rule: a short failure never changes a grade). The sports service answered "busy" about every quarter of an hour
    and each time every soccer letter was gone until the next read. -> {(platform, row id): the row as the members have it} of the
    last full board, while that board's own price clock runs and for KEEP_S at most; a second busy answer does not start it again."""
    if not (keep_on() and prev and prev.get('ua') == units_all.key() and (not prev.get('quote_only') or prev.get('kept_from'))):
        return {}
    if not (0 <= now - prev.get('kept_from', prev['at']) < KEEP_S and now < (prev.get('price_due') or 0)):
        return {}
    rows = {(r['offer']['platform'], r['offer']['offer_id']): r for r in json.loads(prev['body'])['records']}
    return {k: rows[k] for k in prev['index'] if k in rows}


def _kept_extras(prev, doc, kept, now):
    """keep-0101: the smaller answer says nothing about PrizePicks' alternate lines, so 192 of them left the board with every busy
    moment. The last ones read stay with the kept rows, each to its own five minutes and kickoff at most. Not when PrizePicks'
    own read failed, and not where a standard line has come up for the same player and prop."""
    if not (kept and ladder.enabled() and view_only_on()):
        return []
    src = (doc.get('sources') or {}).get(ladder.APP) or {}
    if src.get('ok') is not True or src.get('carried'):
        return []
    now_listed = [o for o in doc['offers'] if isinstance(o, dict) and o.get('platform') == ladder.APP]
    standard = {_key(o) for o in now_listed if o.get('variant') == 'standard'}
    starts = defaultdict(set)                                   # a match that was moved or taken down takes its alternates with it
    for o in now_listed:
        starts[o.get('event_id')].add(o.get('start'))
    for (app, _), x in prev['index'].items():
        if app == ladder.APP:
            starts.setdefault(x['offer']['event_id'], set())
    rows = {(r['offer']['platform'], r['offer']['offer_id']): r for r in json.loads(prev['body'])['records'] if r.get('price_ladder_only')}
    return [(k, item, rows[k]) for k, item in (prev.get('pending_cards') or {}).items()
            if k in rows and ladder.open_card(item, doc['sport'], now) and _key(item['offer']) not in standard
            and starts.get(item['offer']['event_id'], {item['offer']['start']}) == {item['offer']['start']}]


def _same_offer(o, old):
    """The very line the kept row was graded on: only the time it was read may differ."""
    return {k: v for k, v in o.items() if k != 'observed_at'} == {k: v for k, v in old.items() if k != 'observed_at'}


def _current_document(srv, sport, etag=None, first=False):
    """On a transport failure, try the smaller current snapshot once.
    Both reads use the internal service and independent bounded cooldowns.
    No re-use of a prior board, no alternate host, no provider fetch."""
    path = '/api/sports/expansion/board'
    try:
        doc, _TAG[sport] = remote.call(srv, path, {'sport': sport, 'research': '1'}, **({'etag': etag} if etag else {}))
        if etag and doc is remote._NOT_MODIFIED:
            return doc, False
        if not isinstance(doc, dict) or doc.get('sport') != sport:
            raise remote.Down('wrong sport')
        if not isinstance(doc.get('offers'), list):
            raise remote.Down('invalid inventory')
        return doc, False
    except remote.Down as exc:
        why = str(exc)
        if not view_only_on() or not (why.startswith(path + ' 5') or why in {
                'response over the cap', 'not json', 'invalid inventory',
                'TimeoutError', 'timeout', 'URLError', 'RemoteDisconnected', 'ConnectionResetError',
                'IncompleteRead', 'BadGzipFile', 'EOFError', 'waiting after a failure'}):
            raise
    if first and keep_on() and why.startswith(path + ' 503'):
        # Nothing graded to show yet: one more try for the full document once its pause is over, before a board without letters.
        q = {'sport': sport, 'research': '1'}
        time.sleep(min(max(remote._hold(path, q)['until'] - time.time(), 0) + .05, remote.BREAK_S + .05))
        try:
            doc, tag = remote.call(srv, path, q)
            if isinstance(doc, dict) and doc.get('sport') == sport and isinstance(doc.get('offers'), list):
                _TAG[sport] = tag
                return doc, False
        except remote.Down:
            pass
    doc, _ = remote.call(srv, path, {'sport': sport}, timeout=2.0)
    if not isinstance(doc, dict) or doc.get('sport') != sport or not isinstance(doc.get('offers'), list):
        raise remote.Down('invalid price snapshot')
    # Explicit allowlist. Even an upstream cache serving the wrong variant
    # cannot reattach a forecast to a quote-only response.
    return {k:doc[k] for k in ('sport','sources','offers','invalid_rows') if k in doc}, True


def _pending_point(offer, research, doc, now):
    """Display a validated price-only update. Never hand it to a pick or a receipt."""
    if (not doc.get('model_points') or os.environ.get('SCOUT_PRICE_REFRESH_PROJECTION','1') == '0'
            or offer['platform'] != 'underdog' or offer.get('variant') != 'balanced'
            or not research.get('identity') or not _eligible(offer, doc.get('sport'), now)):
        return
    try:
        key = hashlib.sha256(json.dumps([offer[k] for k in ('sport','platform','offer_id','revision')],
            separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        if key in (doc.get('forecasts') or {}):
            return
        p = doc['model_points'].get(key)
        if not p:
            return
        def epoch(val):
            dt = datetime.fromisoformat(val.replace('Z','+00:00'))
            if dt.tzinfo is None:
                raise ValueError("unverified price time")
            return dt.timestamp()
        if (p['offer_revision'] != offer['revision'] or p['identity'] != research['identity']
                or any(p[k] != offer[k] for k in ('line', 'start', 'stat', 'scope'))
                or p['published_at'] != doc.get('forecasts_at')
                or not 0 <= now-epoch(p['published_at']) < 600
                or not epoch(p['made_at']) <= epoch(p['published_at']) < epoch(offer['start'])
                or type(p['projection']) not in (int,float)
                or not math.isfinite(p['projection']) or p['projection'] < 0
                or not isinstance(p['model_version'], str) or not p['model_version']
                or not offer.get('sides') or set(offer['sides'])-{'over','under'}):
            return
        for side in offer['sides'].values():
            m=side.get('multiplier')
            if type(m) not in (int,float) or not math.isfinite(m) or m <= 0:
                return
        if not member_games(research):
            # A first-half forecast uses regulation goals as an input. Never turn
            # those goals into first-half history, hit counts or outcomes.
            if (offer.get('sport') != 'soccer' or offer.get('stat') != 'goals'
                    or offer.get('scope') != 'first_half' or p.get('component_model') != 'first_half_goals'
                    or type(p.get('sample')) is not int or not 0 < p['sample'] <= len(research.get('model_games') or ())
                    or not _history_ok({'games': research['model_games']})):
                return
        return p
    except (KeyError, TypeError, ValueError, AttributeError, OSError, OverflowError):
        return


def _apply_point(rec, p):
    if any(rec['scout'].get(k) is not None for k in ('projection','grade','side','p_side','p_over','p_under')):
        return
    if remote.no_status_labels_on():
        # fix-labels-1220 (ST-1): main's own no-letter wording (the projection is a model estimate; no grade at this price),
        # never the status label 'Checking price'. The row, its projection, read_rev and price_pending are unchanged.
        short, reason, detail = 'Model estimate', 'No grade for this line.', 'Model estimate. No grade for this line.'
    else:
        short = 'Checking price'
        reason = detail = 'The multiplier changed. This projection is unchanged. The grade needs a fresh price check.'
    rec['scout'].update(projection=p['projection'], model_version=p['model_version'], forecast_at=p['made_at'],
                        read_rev='price-check-' + p['offer_revision'] + '-' + p['published_at'], units=0,
                        hold={'short':short, 'reason':reason},
                        validation={'kind':'model_estimate','label':short,'detail':detail})
    rec.update(slip_ok=False, research_only=True, price_pending=True)
    for window in ('l5','l10','l20'):
        if not (rec['history'].get(window) or {}).get('n'):
            rec['history'][window] = None


def short_sets(sport, identity):
    """A verified edition only. Never apply the rule by athlete, inferred format or tour."""
    if sport != 'tennis' or not identity or identity.get('competition') != 'atp':
        return False
    # ESPN 865-2026. All 15 singles matches carry Next Gen ATP Finals.
    # https://www.nextgenatpfinals.com/en/event/rules-and-innovations
    event = str(identity.get('event_id') or '')
    prefix = 'atp:espn:atp:865-2026:'
    return event.startswith(prefix) and event[len(prefix):].isascii() and event[len(prefix):].isdigit()


def _fixture_clock(offer, research, now):
    """Both the book and the verified event must still be open."""
    first = offer['start']
    if 'event' not in research or not expansion_context.matches(offer, research):
        return first, first
    event = research.get('event') or {}
    ident = research.get('identity') or {}
    if (not ident.get('event_id') or event.get("event_id") != ident['event_id']
            or event.get('status') != 'scheduled'):
        return None
    kickoff = event.get('start')
    try:
        start = datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
        price_end = datetime.fromisoformat(first.replace("Z", "+00:00"))
        if (start.tzinfo is None or price_end.tzinfo is None or min(start, price_end).timestamp() <= now
                or abs((start - price_end).total_seconds()) > 7200):
            return None
    except (TypeError, ValueError, OverflowError, AttributeError, OSError):
        return None
    return kickoff, kickoff if start < price_end else first


def _good_until(offers, clocks, now):
    """When the first of these current lines ends (its start or lock, or 300 s after it was read), at most SAME_S from now."""
    return min(now + SAME_S, _quote_deadline(offers, clocks))


def _quote_deadline(offers, clocks):
    ends = [float("inf")]
    for o in offers:
        for t, more in ((o['start'], 0), (clocks.get((o['platform'], o['offer_id']), (None, None))[1], 0), (o['observed_at'], 300)):
            if t:
                ends.append(datetime.fromisoformat(t.replace('Z', '+00:00')).timestamp() + more)
    return min(ends)


def _soccer_retry(prev, o, sources, now, locks):
    """A live price may still have a separately verified regulation log.

    The previous price, grade and identity never become the new row. Keep
    only the earlier lock and the same revision's unexpired, completed games.
    A second price-only read cannot move either deadline.
    """
    try:
        book = o['platform']
        binding = expansion_context.binding(o)
        if not binding:
            return
        key = book, 'e-' + hashlib.sha256(o['offer_id'].encode()).hexdigest()[:24]
        previous = prev['index'].get(key)
        lock = prev.get('retry_locks', {}).get(binding)
        if previous:
            q = previous['research']
            if q.get('fixture_binding') != binding or not q.get('event'):
                return
            lock = _fixture_clock(o, q, prev['at'])
        if lock and lock[1] != o['start']:
            locks[binding] = lock
        old = previous or prev['pending_cards'].get(key)
        if not old or (previous and not lock):
            return
        prior, r = old['offer'], old['rec']
        src = sources[book]
        if (src.get('ok') is not True or src.get('carried') or prev['feeds'][book]['state'] != 'ok'
                or not 0 <= now - _soccer_stamp(src['checked_at']) < 300
                or not 0 <= now - _soccer_stamp(prev['feeds'][book]['at']) < 300
                or not _eligible(prior, 'soccer', now) or expansion_context.binding(prior) != binding
                or _soccer_stamp(o['observed_at']) < _soccer_stamp(r['offer']['seen_at'])
                or any(o.get(k) != prior.get(k) for k in
                       ('offer_id', 'revision', 'variant', 'sides', 'line', 'label'))
                or r['offer']['revision'] != o['revision'] or r['offer']['line'] != o['line']
                or o['scope'] != 'full_game' or o['stat'] == 'goalie_saves_combo'):
            return
        if not previous:
            receipt = old.get('retry_log')
            if receipt and receipt[0] > now and receipt[1] == binding:
                return receipt
            return
        ident = q['identity']
        checked, published = _soccer_stamp(q['checked_at']), _soccer_stamp(prev['research_at'])
        if (r.get('view_only') or r['event']['id_kind'] != 'canonical'
                or r['event']['id'] != ident['event_id'] or r['player']['id'] != ident['player_id']
                or not ident['event_id'].startswith('soccer:espn:' + ident['competition'] + ':')
                or not ident['player_id'].startswith('soccer:player:espn:')
                or not ident['player_id'].split(':')[-1].isdigit()
                or o.get('competition_code') not in (None, ident['competition'])
                or q['scope'] != 'regulation' or q.get('stats_complete') is False
                or any(q.get(k) for k in ('error', 'ingest_ramp', 'component_model', 'gated_link'))
                or not checked <= published <= prev['at'] <= now):
            return
        # Same ten-minute research recheck and five-minute price limits as
        # the producer. Re-observing a price never renews the original log.
        until = min(checked + 600, _soccer_stamp(r['offer']['seen_at']) + 300, _soccer_stamp(lock[1]),
                    _soccer_stamp(prev['feeds'][book]['at']) + 300)
        if until > now:
            games = _soccer_log_games(q, ident, o['stat'], now - 600, published)
            if games and r['history'].get('l10') == _tally(games, o['line'], 10):
                return until, binding, games, r['history'].get('settles_line') is True
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return


def _board_samples(records, index, sources, now, cards=None):
    """Show the verified card log at this exact line, independently of its grade.

    Only the response copy gets the three finite windows. Neither the graded
    row, the forecast inputs, the bookmaker join nor the slip index changes.
    """
    due = float("inf")
    if os.getenv("SCOUT_RESEARCH_SAMPLES_1226", "1") == "0":
        return records, due
    shown = None
    for i, r in enumerate(records):
        try:
            hist = r.get("history") or {}
            half = (r.get("sport") == "soccer" and r["market"].get("period") == "first_half"
                    and r["market"].get("stat") == "goals" and not r.get("price_ladder_only"))
            if half:
                # A first-half projection uses regulation data. Its zero-game
                # placeholders are not actual results. Never replace even a
                # small genuine sample or hide an internally conflicting one.
                if (r["event"].get("started") or r["event"].get("locked")
                        or any(hist.get(w) is not None and not all(
                            type(hist[w].get(k)) is int and hist[w][k] == 0
                            for k in ("n", "over", "under", "push")) for w in ("l5", "l10", "l20"))):
                    continue
            elif hist.get("l10"):
                continue
            price = r["offer"]
            key = price["platform"], price["offer_id"]
            extra = bool(r.get("price_ladder_only"))
            item = (cards or {}).get(key) if extra else index.get(key)
            if not item or (item.get("forecast") and not half) or not (item.get("score_log") if extra else
                                                       item.get("athlete_log") or item.get("first_half_log")):
                continue
            o, log = item["offer"], item["research"]
            f = sources[key[0]]
            if (f.get("ok") is not True or f.get("carried") or log.get("games") or log.get("error")
                    or price.get("revision") != o["revision"] or price.get("line") != o["line"]
                    or r["market"]["stat"] != o["stat"] or r["market"]["period"] != o["scope"]
                    or r["event"]["status"] != "scheduled"):
                continue
            def stamp(v):
                t = datetime.fromisoformat(v.replace("Z", "+00:00"))
                if not t.tzinfo:
                    raise ValueError
                return t.timestamp()
            until = min(stamp(o["start"]), stamp(o["observed_at"]) + 300)
            if extra and r["sport"] == "tennis" and r.get("view_only"):
                from offer_contracts import tennis_score_log
                games, until = tennis_score_log.read(item, now)
                kind = "player"
            elif r["sport"] == "tennis" and r.get("view_only") and item.get("athlete_log"):
                from offer_contracts import tennis_player_log
                proof = item["athlete_log"]
                games = tennis_player_log.games(o, proof, now)
                kind = "player"
                until = min(until, stamp(proof["as_of"]) + 1200)
                if "prior_start" in proof:
                    until = min(until, stamp(proof["prior_start"]))
            elif half and item.get("first_half_log"):
                from offer_contracts import soccer_first_half
                for boundary in ("lock_utc", "start_utc"):
                    if r["event"].get(boundary) is not None:
                        until = min(until, stamp(r["event"][boundary]))
                until = min(until, stamp(log["checked_at"]) + PUBLICATION_FRESH_S)
                games = soccer_first_half.games(o, log, item["first_half_log"], now)
                kind = "first_half_starts"
            else:
                continue
            if not games or not now < until or stamp(o["observed_at"]) > now:
                continue
            sample = {"kind":kind, "until":int(until * 1000), "line":o["line"],
                      "avg10":round(sum(g["value"] for g in games[:10]) / min(len(games), 10), 3),
                      **{"l"+str(n):_tally(games, o["line"], n) for n in (5, 10, 20)}}
            if kind == "player" and not extra and item["athlete_log"].get("competition") == "atp_challenger":
                sample["competition"] = "atp_challenger"
            if shown is None:
                shown = records.copy()
            shown[i] = dict(r, research_sample=sample)
            # A log linked by name (tennis_player_log.named) shows results only: no projection, chance or letter is made of it.
            if (kind == "player" and "competition" not in sample
                    and not (item.get("athlete_log") or {}).get("name_link")):
                import form_projection
                import grade_every
                if grade_every.enabled():
                    shown[i] = form_projection.attach(shown[i], games, until, now)
                    if "form_projection" in shown[i]:
                        # Private card receipt. Never change the raw slip row.
                        item["form_until"] = shown[i]["form_projection"]["until"]
            due = min(until, due)
        except (ValueError, KeyError, IndexError, AttributeError, TypeError, OverflowError, OSError):
            continue
    return shown if shown is not None else records, due


def _soccer_board_games(records, index, cards, sources, now):
    """Display-only game filters, never a player, prediction, or receipt join."""
    if os.getenv("SCOUT_SOCCER_BOARD_GAMES", "1") != "1":
        return records

    def stamp(value):
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if not d.tzinfo:
            raise ValueError
        return d.timestamp()

    games, out = {}, {}
    for r in records:
        try:
            shown = r["offer"]
            book = shown["platform"]
            key = book, shown["offer_id"]
            item = index.get(key) or cards.get(key)
            if (book not in ("prizepicks", "underdog") or sources[book].get("ok") is not True
                    or sources[book].get("carried") or not item or item["rec"] is not r
                    or (key not in index and not r.get("price_ladder_only"))):
                continue
            o = item["offer"]
            gid = o["event_id"]
            prefix = "soccer:" + book + ":"
            teams = tuple(o["teams"])
            if (not gid.startswith(prefix) or not gid[len(prefix):].isdigit() or not all(teams)
                    or len(teams) != 2 or len(set(teams)) != 2):
                continue
            games.setdefault(gid, []).append((o, r, key in index))
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
    for gid, group in games.items():
        try:
            if not any(r["event"]["id"] == gid for _, r, _ in group):
                continue
            evidence, targets, clubs, aliases, canonical = set(), [], set(), {}, set()
            for o, r, regular in group:
                quote, event = r["offer"], r["event"]
                book, team, pair = o["platform"], o["team"], tuple(o["teams"])
                kickoff, seen = stamp(o["start"]), stamp(o["observed_at"])
                evidence.add((book, pair, kickoff, seen, o.get("competition"), o.get("competition_code")))
                if (o["sport"] != "soccer" or r["sport"] != "soccer" or quote["platform"] != book
                        or quote["revision"] != o["revision"] or quote["line"] != o["line"]
                        or r["market"]["stat"] != o["stat"] or r["market"]["period"] != o["scope"]
                        or quote["offer_id"] != "e-" + hashlib.sha256(o["offer_id"].encode()).hexdigest()[:24]
                        or not 0 <= now - seen < 300 or not kickoff > now or event["status"] != "scheduled"
                        or stamp(event["start_utc"]) != kickoff or stamp(event["lock_utc"]) != kickoff):
                    break
                if event["id"] == gid:
                    if (event["id_kind"] == book and r.get("view_only") is True and r.get("slip_ok") is False
                            and r["player"]["id"] == o["player_id"] and r["player"]["team"] == team):
                        targets.append((r, team, o["stat"] == "goalie_saves_combo"))
                elif regular and event["id_kind"] == "canonical":
                    comp = event["competition"]
                    if (not comp or o.get("competition_code") not in (None, comp)
                            or not event["id"].startswith("soccer:espn:" + comp + ":")):
                        break
                    canonical.add(event["id"])
                    names = {team, *(o.get("team_names") or ())}
                    hits = names.intersection(pair)
                    if len(hits) == 1 and r["player"]["team"] == team:
                        club, = hits
                        if aliases.setdefault(team, club) != club:
                            break
                        clubs.add(club)
            else:
                if len(canonical) == len(evidence) == 1 and clubs == set(pair):
                    for row, team, combo in targets:
                        parts = team.split("/")
                        sides = {aliases.get(t, t) for t in parts}
                        if (combo and len(parts) == 2 and sides == clubs) or (not combo and len(parts) == 1 and sides <= clubs):
                            out[id(row)] = next(iter(canonical))
        except (TypeError, ValueError, KeyError, AttributeError, OSError, OverflowError):
            continue
    return [dict(r, board_game=out[id(r)]) if id(r) in out else r for r in records] if out else records


def build_boot_body(sport, doc, saved_at, now=None):
    """G8c: rebuild a soccer/tennis board body purely from a saved full upstream doc at current
    `now` using the current process's code/policy without mutating _SNAP, _TAG, or _LINKED."""
    if sport not in SPORTS or not isinstance(doc, dict) or doc.get('sport') != sport or not isinstance(doc.get('offers'), list):
        return None, None
    return _build(None, sport, boot_doc=(doc, saved_at, now))


def _build(srv, sport, *, boot_doc=None):
    # boards-1223: an unchanged document (304) keeps the board made from it, until one of its lines ends (workspace_newsports._build)
    if boot_doc is not None:
        doc, saved_at, forced_now = boot_doc
        prev, quote_only, etag = None, False, None
    else:
        prev = _SNAP.get(sport)
        same = (prev if remote.same_on() and prev and prev.get('etag') and prev.get('ua') == units_all.key() and time.time() < prev['good_until']
                else None)
        doc, quote_only = _current_document(srv, sport, *((same['etag'],) if same else ()), **({} if prev else {'first': True}))
        if same and doc is remote._NOT_MODIFIED:
            if time.time() < same['good_until']:
                if sport == "soccer" and os.getenv("SCOUT_RESEARCH_1220") != "0":
                    import supplemental_books
                    supplemental_books.refresh(srv, sport)
                same['at'] = time.time()
                _SNAP[sport] = same
                return 200, same['body']
            doc, quote_only = _current_document(srv, sport)
        etag = _TAG.get(sport) if not quote_only else None
    sources = doc.get('sources') or {}
    if not isinstance(sources, dict):
        if boot_doc is not None:
            return None, None
        raise remote.Down('invalid source states')
    # Reuse the already-loaded Kambi response; never make a provider call here.
    if boot_doc is None and sport in ("soccer", "tennis") and os.getenv("SCOUT_RESEARCH_1220") != "0":
        import supplemental_books
        supplemental_books.observe(sport, doc)
        supplemental_books.refresh(srv, sport)          # all-props-1222: soccer's own sportsbook panel (never delays or fails this board)
    carried = {k for k,v in sources.items() if isinstance(v,dict) and not v.get('ok') and v.get('carried')}
    records, index, props = [], {}, {}
    eligible = no_identity = no_history = shown_view = 0
    pending, linked_now, current = set(), set(), set()
    import primary_offer_parity
    admitted = []
    refreshing = {}
    clocks = {}
    retry_locks, retry_logs = {}, {}
    now = (time.time() if forced_now is None else float(forced_now)) if boot_doc is not None else time.time()
    kept, kept_offers = _kept_rows(prev, now) if quote_only else {}, []
    rejected = damaged = invalid = closed = 0
    for o in doc.get('offers', []):
        if not _eligible(o, sport, now):
            continue
        if not _price_ok(o):
            rejected += 1
            invalid += 1
            continue
        try:
            facts = (doc.get('research') or {}).get(_key(o)) or {}
            fixture = _fixture_clock(o, facts, now)
            if quote_only and sport == 'soccer' and prev:
                log = _soccer_retry(prev, o, sources, now, retry_locks)
                lock = retry_locks.get(expansion_context.binding(o))
                if lock:
                    fixture = lock if _soccer_stamp(lock[1]) > now else None
                retry_logs.pop((o['platform'], o['offer_id']), None)
                if log and fixture:
                    retry_logs[o['platform'], o['offer_id']] = log
            elif (sport == 'soccer' and fixture and fixture[1] != o['start']
                  and facts.get('fixture_binding') and facts['fixture_binding'] == expansion_context.binding(o)):
                # A changed native offer ID still cannot extend this same verified fixture.
                retry_locks[facts['fixture_binding']] = fixture
        except (ValueError, KeyError, TypeError, AttributeError):
            fixture = None
        if not fixture:
            closed += 1
            continue
        if fixture != (o['start'], o['start']):
            clocks[o['platform'], o['offer_id']] = fixture
        eligible += 1
        current.add((o['platform'], o['offer_id']))
        if eligible <= primary_offer_parity.LIMIT:
            admitted.append(o)
        if kept:
            k = (o['platform'], 'e-' + hashlib.sha256(str(o['offer_id']).encode()).hexdigest()[:24])
            r = kept.get(k)
            if r and _same_offer(o, prev['index'][k]['offer']) and _soccer_stamp(r['event']['lock_utc']) > now:
                index[k] = prev['index'][k]
                records.append(r)
                props.setdefault((r['event']['id'], r['player']['key'], r['market']['stat'], r['market']['period']), []).append(k)
                kept_offers.append(prev['index'][k]['offer'])
                shown_view += bool(r.get('view_only'))
                retry_logs.pop((o['platform'], o['offer_id']), None)
                continue
        if quote_only or o['platform'] in carried:
            pending.add((o['platform'], 'e-' + hashlib.sha256(o['offer_id'].encode()).hexdigest()[:24]))
            if view_only_on():
                refreshing[o['platform'], o['offer_id']] = o
            continue
        try:
            research = facts
            if o.get('stat') == 'goalie_saves_combo':
                research = {}
            if not expansion_context.matches(o, research) or not _history_ok(research):
                raise ValueError("incomplete player history")
            # bc-1212 (owner 2026-12-12 "we should have all lines for all sports"): every current standard line the book offers is
            # on the board. A line whose player / match is not linked to our results yet, or that has no saved games and no
            # lettered forecast, is a view-only row (no letter, no stake, no chance: "No forecast"); before, it was left off and
            # only counted. It is never tracked or put on a slip (check_leg: no saved forecast). Rollback EXPANSION_VIEW_ONLY=0.
            view_only = pending_point = None
            ok_ = (o['platform'], o['offer_id'])
            # transient-failure rule (soccer-collapse-1201): a line that was linked / had history on an earlier build, or that has a
            # saved forecast of this exact revision, and lost its research now is a load blip - it stays off the actionable index and rechecks
            # as "retry" (never shown as "No forecast" while its forecast exists)
            seen = False if boot_doc is not None else (ok_ in _LINKED.get(sport, ()))
            special = short_sets(sport, research.get('identity'))
            bench = expansion_context.substitute(o, research, now)
            schedule = _tennis_schedule_history(o, research, now)
            if not research.get('identity'):
                no_identity += 1
                if not view_only_on() or (seen and not schedule) or _saved_forecast(o, doc.get('forecasts') or {}):
                    pending.add((o['platform'], 'e-' + hashlib.sha256(str(o['offer_id']).encode()).hexdigest()[:24]))
                    if view_only_on():
                        refreshing[ok_] = o
                    continue
                view_only = None if schedule else 'unlinked'
                research = schedule or provider_research(o, research)
                forecast = None
            else:
                forecast = None if special or bench else _forecast(o, research, doc.get('forecasts') or {}, doc.get('forecasts_at'))
                if not forecast and not special and not bench:
                    pending_point = _pending_point(o, research, doc, now)
                if not special and not bench and not pending_point and not member_games(research) and not (forecast and forecast.get('grade')):
                    no_history += 1
                    # an unlettered saved estimate with no games is shown view-only (no chance, "no graded forecast")
                    if not view_only_on() or seen:
                        pending.add((o['platform'], 'e-' + hashlib.sha256(str(o['offer_id']).encode()).hexdigest()[:24]))
                        if view_only_on():
                            refreshing[ok_] = o
                        continue
                    view_only = 'no_history_estimate' if forecast else 'no_history'
                    forecast = None             # an unlettered estimate with no saved games: no chance shown
                else:
                    linked_now.add(ok_)
            r = _record(o, research, forecast)
            # Keep the forecast and decision document unchanged. Add optional display fields at presentation only.
            if r['history'].get('scope') == r['market']['period']:
                r['history'].update(research_trends.fields(member_games(research), o['line'], r['history'].get('l10')))
            if ok_ in clocks:
                r['event']['start_utc'], r['event']['lock_utc'] = clocks[ok_]
                if forecast and expansion_results.required(forecast):
                    r['slip_ok'] = False  # a corrected start no longer matches the original forecast proof
            if schedule:
                reason = "The app and tournament list different start times. These are this player's past results. No forecast until the times agree."
                r['event']['id_kind'] = o['platform']
                r.update(forecast_pending=True, research_only=True, slip_ok=False)
                r['scout'].update(hold={'short':'Check start time','reason':reason},
                                  validation={'kind':'history','label':'Check start time','detail':reason})
            if pending_point:
                _apply_point(r, pending_point)
            if special:
                reason = ('Next Gen ATP Finals uses best of five short sets to four games with a tiebreak at 3-3. '
                          'Past results include standard sets. No standard-format projection applies here.')
                r.update(format_note=True, research_only=True, slip_ok=False)
                r['scout'].update(hold={'short': 'Short sets', 'reason':reason},
                                  validation={'kind':'history','label':'Short sets','detail':reason})
            if not special and not bench and not forecast and not view_only and research.get('point') and len(member_games(research)) == len(research.get('games') or []):
                import workspace_points
                workspace_points.attach(r, research['point'])
            if o.get('platform') == 'underdog' and entry_link({'offer': o}, None):
                r['offer']['has_entry_link'] = True
            if view_only:
                no_forecast(r, view_only)
            elif (sport == 'soccer' and forecast and not bench and not special and not pending_point
                  and (r['scout'].get('offer_fact') or {}).get('kind') == 'model_side_not_offered'):
                # An omitted inverse can coexist with a released Over. Nothing
                # from the inverse, historical tallies or payouts is a forecast.
                try:
                    import grade_every
                    f, published = forecast, _soccer_stamp(doc['forecasts_at'])
                    rule = research.get('scope_rule') or {}
                    regular = research['identity']['competition'] in (
                        'eng.1', 'esp.1', 'ger.1', 'ita.1', 'fra.1', 'bra.1', 'por.1', 'sco.1', 'tur.1')
                    if (o['platform'] == 'underdog' and set(o['sides']) == {'over'} and o['scope'] == 'full_game'
                            and research['fixture_binding'] and research['fixture_binding'] == expansion_context.binding(o)
                            and f['history_scope'] == research['scope'] == 'regulation'
                            and f.get('settlement_scope') in (None, 'regulation')
                            and (regular or (rule.get('version') == 'sg-scope-1' and rule.get('extra_time') == 'none'))
                            and _soccer_stamp(research['event']['start']) == _soccer_stamp(o['start'])
                            and 0 <= now - _soccer_stamp(research['checked_at']) < PUBLICATION_FRESH_S
                            and _soccer_stamp(f['made_at']) <= published <= now
                            and f['model_version'] in (reliability.COUNT, reliability.COMPONENTS)
                            and f['side'] == 'over' and f['p_push'] == 0 and f['p_side'] == f['p_over'] == r['scout']['p_over']
                            and not f.get('px_no_signal') and not f.get('population_model')
                            and r['history']['l20']['n'] >= 5):
                        end = min(_soccer_stamp(o['observed_at']) + 300, _soccer_stamp(r['event']['lock_utc']),
                                  _soccer_stamp(o['start']), published + PUBLICATION_FRESH_S,
                                  _soccer_stamp(research['checked_at']) + PUBLICATION_FRESH_S)
                        checked = max(_soccer_stamp(o['observed_at']), _soccer_stamp(research['checked_at']), published)
                        grade_every.bind_offered(r, f['sample'], checked, end)
                except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError):
                    pass
            if (sport == 'soccer' and forecast and forecast.get('sample') == 0 and research.get('point')
                    and not (bench or view_only or pending_point or special or schedule) and not quote_only):
                import grade_every
                if grade_every.enabled():
                    import soccer_form
                    soccer_form.bind(r, o, research, forecast, member_games(research), doc.get('forecasts_at'),
                                     now, PUBLICATION_FRESH_S)
            k = (o['platform'], r['offer']['offer_id'])
            item = {'rec': r, 'research': research, 'offer': o, 'forecast': forecast,
                    'events': (doc.get('research_events') or {}).get(research['identity'].get('event_id')) or []}
            if sport == 'soccer' and o.get('scope') == 'first_half' and isinstance(doc.get('soccer_first_half'), dict):
                proof = doc['soccer_first_half'].get(_key(o))
                if proof:
                    item['first_half_log'] = proof
            if (sport == 'tennis' and view_only == 'unlinked' and facts.get('athlete_log')
                    and not facts.get('draw_withdrawn') and not facts.get('error')):
                # Card research only. Never put an unlinked match into the
                # forecast, member grade, book comparisons or slip checks.
                item['athlete_log'] = facts['athlete_log']
            lu = None if schedule or bench else _line_usual(o, doc.get('research_line_usual'), forecast)
            if lu:
                item['lu'] = lu
            pk = (r['event']['id'], r['player']['key'], r['market']['stat'], r['market']['period'])
            props.setdefault(pk, []).append(k)
            index[k] = item
            records.append(r)
            if view_only:
                shown_view += 1
        except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, IndexError):
            # An invalid research block is neither a withdrawal nor a tradeable line.
            damaged += 1
            pending.add((o['platform'], 'e-' + hashlib.sha256(o['offer_id'].encode()).hexdigest()[:24]))
            if view_only_on():
                refreshing[o['platform'], o['offer_id']] = o
    # Report current inventory even if the simultaneous research read
    # was interrupted. No old line, grade, player linkage or slip validity
    # crosses this boundary. A withdrawal is still removed immediately.
    cards = {}
    for o in refreshing.values():
        try:
            item = _waiting(o)
        except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, IndexError):
            rejected += 1
            continue
        r = item["rec"]
        if (o["platform"], o["offer_id"]) in clocks:
            r['event']['start_utc'], r['event']['lock_utc'] = clocks[o["platform"], o["offer_id"]]
        if quote_only or o['platform'] in carried:
            r.update(inventory_only=True,
                     inventory_until=datetime.fromisoformat(o['observed_at'].replace('Z','+00:00')).timestamp()+300)
            log = retry_logs.get((o['platform'], o['offer_id']))
            if log:
                until, _, games, settles = log
                item['retry_log'] = log
                item['research']['scope'] = 'regulation'
                r['inventory_until'] = min(r['inventory_until'], until)
                # The all-prop adapter excludes prior_only windows from
                # projections, one-sided rates and automatic stakes.
                r['history'].update(prior_only=True, scope='regulation', scope_label=PERIODS['regulation'],
                                    avg=sum(g['value'] for g in games[:10])/len(games[:10]),
                                    **{f'l{n}': _tally(games, o['line'], n) for n in (5, 10, 20)},
                                    **({'settles_line': True} if settles else {}))
            if o['platform'] in carried:
                reason = ("The last price checked for this line, for research only." if remote.no_status_labels_on() else
                          "The app is reconnecting. This is the last price checked, for research only.")
                r["scout"]["hold"].update(reason=reason)
                r["scout"]["validation"].update(detail=reason)
        k = (o["platform"], r["offer"]["offer_id"])
        if k not in index:
            cards[k] = item
            records.append(r)
            shown_view += 1
    extras, pages = ladder.add(doc, now, index, cards, records) if not quote_only else ([], None)
    if quote_only:
        for k, item, r in _kept_extras(prev, doc, kept, now):
            if k not in index and k not in cards:
                cards[k] = item
                records.append(r)
                extras.append(item['offer'])
        pages = prev.get('ladder_pages') if extras else None        # its own clock (five minutes from the read) is checked on every use
    spellings = one_spelling(records) if sport == 'tennis' else {}
    if sport == "soccer" and not quote_only:
        records = _soccer_board_games(records, index, cards, sources, now)
    sample_due = min((v[0] for v in retry_logs.values()), default=float('inf'))
    if not quote_only:
        if sport == "tennis" and extras:
            from offer_contracts import tennis_score_log
            tennis_score_log.attach(doc, index, cards, _key, now)
        records, sample_due = _board_samples(records, index, sources, now, cards)
    eligible += len(extras)
    shown_view += len(extras)
    # remembered only while the offer is current (bounded by the board itself)
    if boot_doc is None:
        _LINKED[sport] = {k for k in _LINKED.get(sport, set()) | linked_now if k in current}
    feeds = {k: {'state': 'ok' if v.get('ok') else 'failed', 'at': v.get('checked_at'),
                 'error': None if v.get('ok') else 'Source unavailable'} for k, v in (doc.get('sources') or {}).items() if isinstance(v, dict)}
    body = json.dumps({'sport': sport, 'records': records, 'feeds': feeds,
        # bc-1212: with_history / pending_history keep their meaning (lines with a saved history or forecast); view_only = the
        # pending lines now shown without a forecast
        'coverage': {'current_offers': eligible, 'with_history': len(records)-shown_view, 'pending_history': eligible-len(records)+shown_view,
                     **({'quote_only': True} if quote_only else {}),
                     **({'refreshing_sources': sorted(carried)} if carried else {}),
                     **({'invalid_rows': doc['invalid_rows']} if doc.get('invalid_rows') else {}),
                     **({'malformed_offers': rejected} if rejected else {}),
                     **({'research_retry': damaged} if damaged else {}),
                     **({'view_only': shown_view} if shown_view else {}),     # absent when none: the answer is as before
                     **({'ladder_only': len(extras)} if extras else {}),
                     **({'ladder_more': len(pages['all'])} if pages else {}),
                     # when results were last stored, not when research.json was rebuilt (2026-11-18)
                     'history_at': doc.get('results_at') if 'results_at' in doc else doc.get('research_at')},
        'platforms': {k: {'label': v, 'kind': 'pickem'} for k, v in remote.LABEL.items()}}, separators=(',', ':')).encode()
    # v3 card pictures (img_index.py): the sports service's per-player PrizePicks picture map, kept beside the board (never in it)
    images = doc.get('images') if isinstance(doc.get('images'), dict) else {}
    import spent                              # mem-1223: one player's games and match lie on dozens of lines; kept once from here on
    held = [*index.values(), *cards.values()]
    for part in ('rec', 'research', 'offer', 'forecast'):
        spent.equal([x[part] for x in held if part in x])
    spent.equal(held, (), ('research', 'forecast', 'events', 'lu'))
    if prev and prev['body'] == body:
        body = prev['body']                     # the same bytes = the same object: nothing is graded or compressed again
    # The sports service can refresh one book between the full worker passes.
    # Keep that book's original expiry through every cache, even without an ETag.
    deadline = _quote_deadline(extras + kept_offers + [o for o in doc.get('offers', []) if isinstance(o, dict)
                               and (o.get('platform'), o.get('offer_id')) in current], clocks)
    deadline = min(deadline, sample_due, prev['price_due'] if kept_offers or quote_only and extras else float('inf'))
    if boot_doc is not None:
        if not records or now >= deadline:
            return None, None
        return body, {'saved_at': saved_at, 'until': deadline}
    import publication_watch
    gap = publication_watch.advance(prev, records, now)
    if sport == "soccer" and ladder.enabled():
        publication_watch.alternates(gap, prev, doc if not quote_only else {}, now,
                                     index, extras, pages, view_only_on())
    _SNAP[sport] = {'etag': etag if isinstance(etag, str) else None,
                    **({'retry_locks': retry_locks} if retry_locks else {}),
                    **({'quote_only': True, 'retry_research': not (prev or {}).get('quote_only')}
                       if quote_only else {}),
                    **({'kept_from': prev.get('kept_from', prev['at'])} if kept_offers or quote_only and extras else {}),
                    'publication_watch': gap, 'hold_rev': publication_watch.hold_revision(prev, index, body),
                    'primary_parity': primary_offer_parity.check(
                        doc, records, index, now, admitted=admitted, cards=cards, clocks=clocks,
                        pending=pending, show_pending=view_only_on(), invalid=invalid, closed=closed),
                    'good_until': min(deadline, now + SAME_S) if etag else 0,
                    'price_due': deadline if deadline < float("inf") else None,
                    **({'spellings': spellings} if spellings else {}),
                    'body': body, 'index': index, 'props': props, 'at': now, 'images': images, 'feeds': feeds,   # feeds: slip pool + recheck
                    'ua': units_all.key(), 'pending': pending, 'pending_cards': cards, 'ladder_pages': pages,
                    'ladder_links': ladder.siblings(index, cards),
                    'research_at': doc.get('research_at')}
    _watch(sport, {'current_offers': eligible, 'with_history': len(records)-shown_view, 'no_identity': no_identity,
                   'no_history': no_history}, now)
    if not quote_only and records:
        try:
            import boot_boards
            boot_boards.save_expansion(sport, doc, now)
        except Exception:
            pass
    return 200, body


def research_due(sport, previous, now):
    """Both the direct read and the compressed board respect the same research cooldown."""
    return (previous.get('retry_research') and now >= previous['at'] + remote.BREAK_S
            and now >= remote._hold('/api/sports/expansion/board', {'sport': sport, 'research': '1'})['until'])


def _refresh_required(snap, policy, now):
    return snap is not None and (snap.get("ua") != policy or
                                 (snap.get("price_due") is not None and now >= snap["price_due"]))


OUTAGE_MAX_AGE_S = 180   # G8: match workspace_newsports.SNAPSHOT_MAX_AGE_S; still strictly capped by price_due


def restart_boards_on():
    """G8 (SCOUT_RESTART_BOARDS_0101, default on; "0" = prior behavior): during a sports service
    restart/outage, keep the last verified full soccer/tennis snapshot strictly inside its own
    existing price_due and OUTAGE_MAX_AGE_S/KEEP_S deadlines (never extends any deadline, never
    reuses a quote-only fallback snapshot)."""
    return os.environ.get("SCOUT_RESTART_BOARDS_0101", "1").strip().lower() not in ("0", "false", "off", "no")


def snapshot(srv, sport):
    if sport not in SPORTS:
        return None
    try:
        # Do not cache an initial price-only answer for a full board cycle.
        # One demand-driven retry uses the same shared key and service hold.
        # A second failure returns to ordinary pacing. No background poll.
        policy, now = units_all.key(), time.time()
        key = ('ws_expansion', sport, policy)
        current = _SNAP.get(sport)
        if not _refresh_required(current, policy, now):
            retry = research_due(sport, current or {}, now)
            srv.shared(key, lambda: _build(srv, sport),
                       **({'ttl': remote.BREAK_S, 'stale': 0} if retry else {'ttl': 20}))
            current = _SNAP.get(sport)
        if _refresh_required(current, policy, time.time()):
            # An expired price cannot use the stale window. Join a refresh
            # already running on this same key, or take one foreground turn.
            # Zero bypasses the old entry only. Keep a new success for 20s.
            srv.shared(key, lambda: (*_build(srv, sport), 20), ttl=0, stale=0)
            current = _SNAP.get(sport)
        if policy != units_all.key() or _refresh_required(current, policy, time.time()):
            return None
        return current
    except Exception:
        if restart_boards_on():
            now = time.time()
            policy = units_all.key()
            current = _SNAP.get(sport)
            max_age = OUTAGE_MAX_AGE_S if (current or {}).get("price_due") is not None else KEEP_S
            if (current is not None and current.get("body") is not None
                    and not current.get("quote_only")
                    and current.get("ua") == policy
                    and not _refresh_required(current, policy, now)
                    and 0 <= now - current.get("at", 0) <= max_age):
                return current
        # A failed read must not keep a once-fresh quote tradable or silently current.
        return None


PRICE_FRESH_S = 15 * 60


def _event_rows(rows, now):
    """Research-only match rows (exchange prices, tennis context, soccer team form) as drawer context rows, weight 0.
    A price is shown only while its own check is under 15 minutes old, with its age; older prices are left out."""
    out = []
    for row in rows or []:
        if not isinstance(row, dict) or not row.get('label') or row.get('value') in (None, ''):
            continue
        item = {'label': row['label'], 'value': row['value'], 'group': row.get('group') or 'Match'}
        if row.get('checked_at') is not None:
            try:
                age = now - datetime.fromisoformat(str(row['checked_at']).replace('Z', '+00:00')).timestamp()
            except ValueError:
                continue
            if not 0 <= age < PRICE_FRESH_S:
                continue
            item['value'] = f"{row['value']} \u00b7 checked {max(1, round(age / 60))} min ago"
        out.append(item)
    return out


# ar-1130 (scout W9): the member line doc carries only these forecast fields. The published forecast also holds its admin text
# (grade_reason, stake_reason, grade_policy, letter_basis), identity and distribution: those stay in the store and the logs, never
# in a member's JSON. Readers: web/v3/player.js modelSample (sample, side, line), web/upgrade-hub.js / upgrade.js / workspace.js
# (id, model_version, made_at), the hub's grade line (grade). The stored forecast and its id are unchanged.
MEMBER_FORECAST = ('id', 'made_at', 'model_version', 'sample', 'side', 'line', 'p_side', 'projection', 'range80', 'grade')


def member_forecast(f):
    return {k: f[k] for k in MEMBER_FORECAST if k in f} if isinstance(f, dict) else None


def _soccer_stamp(t):
    d = datetime.fromisoformat(t.replace('Z', '+00:00'))
    if d.tzinfo is None:
        raise ValueError
    return d.timestamp()


def _soccer_log_binding(item, now):
    o, q, r = item['offer'], item['research'], item['rec']
    i, p = q['identity'], r['player']
    if (o['scope'] != 'full_game' or q['scope'] != 'regulation'
            or o['stat'] not in {'passes_attempted', 'shots', 'shots_on_target', 'saves',
                                 'goals', 'assists', 'tackles', 'clearances', 'fouls'}
            or not _eligible(o, 'soccer', now) or not q.get('event') or not _fixture_clock(o, q, now)
            or q.get('stats_complete') is not True or any(q.get(k) for k in
                ('error', 'ingest_ramp', 'component_model', 'gated_link'))
            or r['event']['id_kind'] != 'canonical' or r['event']['id'] != i['event_id']
            or not i['event_id'].startswith('soccer:espn:' + i['competition'] + ':')
            or not i['player_id'].startswith('soccer:player:espn:')
            or not i['player_id'].split(':')[-1].isdigit() or p['id'] != i['player_id']
            or not all(p.get(k) for k in ('team', 'opponent', 'role', 'name'))
            or p['team'] != o['team'] or _soccer_stamp(q['event']['start']) != _soccer_stamp(o['start'])):
        raise ValueError
    return (i, q['event'], o['stat'], p['team'], p['opponent'], p['role'], p['name'])


def _soccer_log_games(q, ident, stat, earliest, latest):
    checked = _soccer_stamp(q['checked_at'])
    games = member_games(q)
    # Match the source's microsecond precision at the wall clock boundary,
    # as _eligible does. Keep the older publication cutoff exact.
    if (checked < earliest or round(checked - latest, 6) > 0
            or not _history_ok(q) or len(games) != len(q['games'])):
        raise ValueError
    seen = {ident['event_id']}
    previous = checked
    for g in games:
        date = _soccer_stamp(g['date'])
        if (g['event_id'] in seen or not g['event_id'].startswith('soccer:espn:' + ident['competition'] + ':')
                or not date < previous or not date < _soccer_stamp(g['known_at']) <= checked
                or g['source'] not in ('espn', 'fotmob') or g['value'] < 0 or g.get('zero_filled')
                or g.get('scope', 'regulation') != 'regulation' or g.get('stat', stat) != stat
                or g.get('player_id', ident['player_id']) != ident['player_id']):
            raise ValueError
        seen.add(g['event_id'])
        previous = date
    return games


def _keeper_context(snap, offer, now):
    """Separate regulation logs, never a combined line history or a prediction."""
    if offer.get("stat") != "goalie_saves_combo" or offer.get("platform") != "prizepicks":
        return []
    names = str(offer.get("player") or "").split(" + ")
    if (len(names) != 2 or len({n.strip().casefold() for n in names if n.strip()}) != 2
            or offer.get('scope') != 'full_game' or not _eligible(offer, 'soccer', now)):
        return []
    rows = [{"group": "Goalkeeper saves", "label": "Before comparing",
             "value": "Check that both keepers start. Individual results only. No combined forecast."}]
    try:
        teams = offer['teams']
        published = _soccer_stamp(snap['research_at'])
        if (not offer['event_id'] or len(teams) != 2 or len(set(teams)) != 2
                or not 0 <= now - published < PUBLICATION_FRESH_S):
            return rows
        matched = {}
        for item in snap['index'].values():
            o = item["offer"]
            if (o.get("stat") != "saves" or o.get("player") not in names
                    or any(o.get(k) != offer.get(k) for k in ("sport", "platform", "event_id", "start", "scope"))
                    or o.get("teams") != teams or not _eligible(o, "soccer", now)):
                continue
            ident, event, stat, _, opponent, role, name = _soccer_log_binding(item, now)
            # Resolve the other club from the provider's two team slots, including
            # verified aliases. A free-text opponent alone is not proof.
            if (role.casefold() not in ('goalkeeper', 'gk') or name != shown_name(o['player'])
                    or not o['player_id'] or o['player_id'] == offer['player_id']
                    or opponent != _display_opponent(dict(o, opponent=None)) or opponent not in teams):
                return rows
            games = _soccer_log_games(item['research'], ident, stat, now - PUBLICATION_FRESH_S, published)
            if not games or any(not float(g['value']).is_integer() for g in games):
                return rows
            hit = dict(ident=ident, event=event, provider_id=o['player_id'], opponent=opponent, games=games)
            if matched.setdefault(o['player'], hit) != hit:
                return rows
        if len(matched) != 2:
            return rows
        a, b = (matched[n] for n in names)
        if (a['event'] != b['event'] or a['ident']['competition'] != b['ident']['competition']
                or a['ident']['player_id'] == b['ident']['player_id'] or a['provider_id'] == b['provider_id']
                or a['opponent'] == b['opponent']):
            return rows
        for name in names:
            opponent, games = matched[name]['opponent'], matched[name]['games']
            recent = games[:10]
            mean = sum(g['value'] for g in recent) / len(recent)
            last = ', '.join(str(int(g['value'])) for g in recent[:5])
            count = f"{len(games)} regulation {'matches' if len(games) != 1 else 'match'}"
            rows.append({"label": f"{shown_name(name)} vs {opponent}", "group": "Goalkeeper saves",
                         "value": f"{mean:.2f} saves per match · last {len(recent)} of {count}"})
            rows.append({"label": f"{shown_name(name)} · saves, latest first", "group": "Goalkeeper saves",
                         "value": last})
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return rows[:1]
    return rows


def _soccer_card_log(snap, x, keys, now):
    """Read-only recovery when one platform's research refresh is behind.

    Only reuse whole matching logs from the current snapshot. Never copy a
    forecast, a book's tally, or a game rejected by the member-history gates.
    """
    try:
        if not 2 <= len(keys) <= 12:
            return []
        wanted = _soccer_log_binding(x, now)
        ident = wanted[0]
        target_at = _soccer_stamp(x['research']['checked_at'])
        log = []
        for k in keys:
            other = snap['index'][k]
            q = other['research']
            if not q.get('games') or _soccer_log_binding(other, now) != wanted:
                continue
            games = _soccer_log_games(q, ident, wanted[2], target_at, now)
            if log and log != games:
                return []
            log = games
        return log
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
        return []


def _soccer_prior(f):
    thin = f.get('thin_model') or {}
    if (f.get('sport') == 'soccer' and thin.get('version') in ('thin-1', 'thin-2')
            and _model_games(f) == 0 and f.get('sample') == 0 and f.get('projection') is not None):
        return {'M': 'midfielder', 'F': 'forward', 'D': 'defender', 'G': 'goalkeeper'}.get(thin.get('group'))


def _open_card(item, sport, now):
    """A cached card and each of its book comparisons honor their own earlier lock."""
    if not item:
        return False
    if item['rec'].get('price_ladder_only'):
        return bool(ladder.open_card(item, sport, now))
    if not _eligible(item['offer'], sport, now):
        return False
    if item.get('retry_log') and now >= item['retry_log'][0]:
        return False
    try:
        event = item['rec']['event']
        lock = event.get('lock_utc') or event['start_utc']
        return event.get("status") == "scheduled" and _soccer_stamp(lock) > now
    except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError):
        return False


def line_doc(srv, sport, book, rid, snap=None):
    snap = (_SNAP.get(sport) or {}) if snap is None else snap
    x = snap.get('index', {}).get((book, rid)) or snap.get('pending_cards', {}).get((book, rid))
    now = time.time()
    if x is None:
        x = ladder.item(snap, book, rid, now)
    if not _open_card(x, sport, now):
        return 404, {'error': 'offer_unavailable'}
    r, research = x['rec'], x['research']
    pk = (r['event']['id'], r['player']['key'], r['market']['stat'], r['market']['period'])
    recovered = (_soccer_card_log(snap, x, snap['props'].get(pk, []), time.time())
                 if sport == 'soccer' and not research.get('games') else [])
    if sport == 'soccer' and x.get('retry_log'):
        recovered = x['retry_log'][2]
    challenger = False
    if sport == 'tennis' and x.get('athlete_log') and not x.get('forecast') and not research.get('games'):
        from offer_contracts import tennis_player_log
        recovered = tennis_player_log.games(x['offer'], x['athlete_log'], now)
        challenger = bool(recovered) and x['athlete_log'].get('competition') == 'atp_challenger'
    elif sport == 'tennis' and x.get('score_log') and not x.get('forecast') and not research.get('games'):
        from offer_contracts import tennis_score_log
        recovered, _ = tennis_score_log.read(x, now)
    half = []
    if sport == 'soccer' and x.get('first_half_log') and not research.get('games'):
        from offer_contracts import soccer_first_half
        half = soccer_first_half.games(x['offer'], research, x['first_half_log'], now)
        if half:
            recovered = half
            research = dict(research, scope='first_half')
    games = [{**g, 'opponent': g.get('opponent') or '', 'date': g['date'][:10]}
             for g in recovered or member_games(research)]
    context = [{'label': 'History period', 'value': PERIODS.get(research['scope'], research['scope']), 'group': 'Game log'},
               {'label': 'Verified results', 'value': len(games), 'group': 'Game log'},
               {'label': 'Sources', 'value': ', '.join(sorted({g['source'] for g in games})), 'group': 'Game log'}]
    itf = False
    if sport == 'tennis' and r.get('view_only') and r['event'].get('id_kind') == 'underdog':
        from offer_contracts import tennis_challenger_log
        itf = tennis_challenger_log.listed(x['offer'])
        if itf:
            if not games:
                context.pop()  # No empty source label for a player without an eligible scorecard.
            context.append({'label': 'Competition', 'value': "Men's ITF singles", 'group': 'Match'})
            if challenger:
                context.append({'label': 'History competition', 'value': 'ATP Challenger', 'group': 'Game log'})
    if r['player']['role']:
        context.append({'label': 'Role', 'value': r['player']['role'], 'group': 'Player'})
    context.extend({k:v for k,v in row.items() if k not in ("starter", "player_id", "event_id")}
                   for row in research.get('context_rows') or [] if isinstance(row, dict))
    context.extend(_keeper_context(snap, x['offer'], time.time()))
    fields = dict(research.get("context") or {})
    if sport == "tennis":
        fields.pop("best_of", None)
        if r["event"].get("best_of"):
            fields["best_of"] = r["event"]["best_of"]
    for k, value in fields.items():
        if k in ('surface','best_of'):
            context.append({'label': 'Surface' if k=='surface' else 'Match format',
                            'value':value if k=='surface' else f'Best of {value} sets', 'group': 'Match'})
    context.extend(_event_rows(x.get('events'), time.time()))
    for stat in research.get('stats', []):
        context.append({'label': f"{stat['stat'].replace('_', ' ').title()} · last {stat['games']}",
                        'value': round(stat['average'], 2),
                        'group': PERIODS.get(stat['scope'], stat['scope']) + ' averages'})
    books = []
    for k in snap['props'].get(pk, []):
        sibling = snap['index'][k]
        if not _open_card(sibling, sport, now):
            continue
        item = sibling['rec']
        books.append({**item['offer'], 'row_id': item['offer']['offer_id'], 'key': item['key'],
                      'line_type': item['market']['line_type'], 'scout_side': item['scout']['side'],
                      'p_side': item['scout']['p_side'], 'grade': item['scout']['grade']})
    prior = _soccer_prior(x.get('forecast') or {}) if sport == 'soccer' else None
    prior_method = f'{prior} average' if prior else None
    # Use the marker on this exact forecast. The feature switch alone cannot
    # say whether this offer was eligible for the line adjustment.
    if prior_method and x['forecast'].get('px') == expansion_px.VERSION:
        prior_method += ' adjusted toward the offered line'
    # No chance is shown because the model read none of the player's games: the hold says that once, in one sentence.
    unused = bool(r['scout'].get('chance_withheld')) and elig_hold(x.get('forecast')) == 'zero'
    if x.get('forecast'):
        f=x['forecast']
        # the board record's own unit (tennis counts matches; sweep 2026-11-23 ST-3: the card said "games" for tennis)
        tennis = r['sport'] == 'tennis'
        method = (prior_method.capitalize() if prior_method else
                  ('Match-to-match' if tennis else 'Game-to-game')+' variation and historical scoring rate')
        context.extend([*([] if unused else [{'label':'Forecast sample','value':f"{f['sample']} completed {'matches' if tennis else 'games'}",'group':'Used in forecast'}]),
                        {'label':'Prediction method','value':method,'group':'Used in forecast'}])
        context.extend({'label':'Surface' if k=='surface' else 'Match format',
                        'value':v if k=='surface' else f'Best of {v} sets','group':'Used in forecast'}
                       for k,v in f.get('context_used',{}).items())
    hist = {'series': games, 'tally': r['history']['l10'], 'avg': r['history']['avg'], 'scope': research['scope']}
    if r['history'].get('settles_line') and hist['scope'] == 'regulation':
        hist['settles_line'] = True
    if itf and not games:
        hist["unavailable"] = "Men's ITF singles. No verified first-set results are on file for this player."
    if recovered:
        hist.update(tally=_tally(games, x['offer']['line'], 10),
                    avg=sum(g['value'] for g in games[:10]) / len(games[:10]),
                    research_note='Recent games are shown for research only.')
        if half:
            hist['research_note'] = "First-half goals in verified starts only. Some matches may be missing."
        if challenger:
            from offer_contracts import tennis_challenger_log
            hist.update(competition=tennis_challenger_log.LEVEL, research_note=tennis_challenger_log.NOTE)
        elif sport == 'tennis':
            hist['research_note'] = ("Past tour matches for this player. The upcoming match and format "
                                     "are unverified, so these results do not feed a projection.")
            if recovered and x.get("form_until") and now < x["form_until"] and not x.get("forecast"):
                import form_projection
                import grade_every
                if grade_every.enabled():
                    r = form_projection.attach(r, recovered, x["form_until"], now)
                    if "form_projection" in r:
                        hist["research_note"] = ("Recent form uses completed singles matches. "
                                                 "The upcoming matchup and format are unverified.")
    if games and prior_method and r['scout'].get('projection') is not None:
        hist['research_note'] = 'Recent games are shown for research.' + ('' if unused else f' The estimate uses the {prior_method}.')
    mt = card_sample.matching(games)                    # ar-1130: the research list is the whole read (newest first, 20 at most)
    if mt:
        hist['matching'] = mt
    fc = member_forecast(x.get('forecast'))
    if fc and fc.get('grade') and r['scout'].get('grade') == 'Lean' and elig_hold(x.get('forecast')) in ('zero', 'failed', 'ratio'):
        fc['grade'] = 'Lean'        # elig-1d: the card states the letter the board shows (a carried pre-elig letter is a Lean)
    if fc and r['scout'].get('reliability') == reliability.RULE:
        fc['grade'] = r['scout']['grade']
        fc['reliability'] = reliability.RULE
    if fc and r['scout'].get('chance_withheld'):
        fc.pop('p_side', None)      # ecw-1: the card prints no chance where the board withholds it
    doc = {'record': r, 'forecast': fc, 'history': hist, 'context': {'rows': context}, 'books': books,
        'market_books': {'same': [], 'other': []}, 'h2h': None,
        'market': {'available': False, 'reason': 'No verified price for this exact player market.'}}
    if x.get('ladder') and (active := ladder.current(x, now)):
        doc['price_ladder'] = active
        if x.get('primary'):
            doc['primary_offer_id'], doc['primary_line'], doc['primary_over'], doc['primary_under'] = x['primary']
    if x.get('lu'):
        doc['line_vs_usual'] = x['lu']                # lu-1 card block (block + headline), absent when there is none
        card_grade_inputs.attach_line_vs_usual(doc)   # the card contract: member-safe item (or none), pure - no read of its own
    return 200, doc


# ---------------------------------------------------------------------------------------------------------------- slips
# owner 2026-11-26 "add soccer & tennis to the auto builder": a soccer / tennis line with a saved forecast goes on a slip like an
# NBA / NFL one - rechecked against this snapshot (exact offer revision, line, offered side, both sides offered, the forecast the
# member saw), tracked with its forecast id, and settled from that forecast's own review on the sports service
# (sports/expansion_settle.py). Every stake stays 0U; no EV is rated (workspace_rules.EV_NOT_VALIDATED).

SETTLE_IDS = 40                         # forecast ids per settle read (64-hex each: a short GET)
SETTLE_CALLS = 6                        # reads per sport per settler pass: 6 x 40 covers a whole pass (2 tiers x workspace_api.LEG_PAGE)


def slip_team(rec):
    """The team the entry rules and the slip pool read: a tennis player is their own side of the match (the feed gives no team)."""
    p = rec.get('player') or {}
    if rec.get('sport') == 'tennis':
        return p.get('team') or p.get('name') or p.get('key') or ''
    return p.get('team') or ''


def _side_p(rec, side):
    sc = rec['scout']
    return sc.get('p_over') if side == 'over' else sc.get('p_under')


def check_leg(srv, leg, sport, now, *, open_market=False):
    """One soccer / tennis leg against the current snapshot. -> {ok, problems, current} plus what the entry needs."""
    from workspace_api import SIDE_WORD, _n, _pr, DISPLAY_MAX_GAP
    snap = snapshot(srv, sport)
    book, side = leg['book'], leg['side']
    if snap is None:
        return {'ok': False, 'problems': [_pr(1, 'retry', 'Grader could not check this line just now.', retry=True)], 'current': None}
    x = snap['index'].get((book, leg['row_id']))
    if x is None and (book, leg['row_id']) in (snap.get('pending') or ()):
        # soccer-collapse-1201: the offer is still current, only its research / history did not load: not confirmed, never
        # "gone" (the line is not actionable meanwhile - no record, no OK leg)
        return {'ok': False, 'problems': [_pr(1, 'retry', 'Grader could not check this line just now.', retry=True)], 'current': None}
    if x is None:
        return {'ok': False, 'problems': [_pr(1, 'gone', 'This line is no longer on the board.')], 'current': None}
    if book not in remote.PICKEM:
        return {'ok': False, 'problems': [_pr(1, 'gone', 'Slips cover PrizePicks and Underdog.')], 'current': None}
    r, f = x['rec'], x.get('forecast')
    o, sc, label = r['offer'], r['scout'], remote.LABEL.get(book, book)
    problems = []
    if (snap['feeds'].get(book) or {}).get('state') != 'ok' or now.timestamp() - snap['at'] > 120:
        problems.append(_pr(1, 'board_failed', f'Grader could not read the {sport} board just now.', retry=True))
    lock = remote._ts(r['event'].get('lock_utc') or r['event'].get('start_utc'))
    if lock is None:
        problems.append(_pr(0, 'start_unknown', 'No start time on the feed for this line.'))
    elif lock <= now:
        problems.append(_pr(0, 'locked', 'Match started.'))
    if o['revision'] != leg.get('rev') or float(leg['line']) != float(o['line']):
        moved = float(leg['line']) != float(o['line'])
        problems.append(_pr(1, 'moved', f"Line moved from {_n(leg['line'])} to {_n(o['line'])}." if moved else f'This offer changed on {label}.', swap=True))
    if not o[side]['offered']:
        problems.append(_pr(1, 'side', f'{SIDE_WORD[side]} is not offered on {label}.'))
    # Only the single-market endpoint can open a one-sided soccer offer.
    if open_market and sport == 'soccer' and book == 'underdog':
        if not _eligible(x['offer'], sport, now.timestamp()):
            problems.append(_pr(1, 'gone', 'Refresh this line before opening it.'))
    elif not (o['over']['offered'] and o['under']['offered']):       # owner 2026-11-06: one-sided lines are never on a slip
        only = 'Over only' if o['over']['offered'] else 'Under only'
        problems.append(_pr(1, 'not_gradable', f'{only}: Grader grades lines that offer both sides.'))
    now_p = _side_p(r, side)
    if sc.get('chance_withheld'):
        # ecw-1 (= the hub's cw-1204 refusal): a held line whose chance is withheld is never tracked or put on a slip
        problems.append(_pr(2, 'chance_withheld', 'Grader shows no chance on this line, so it cannot be tracked.'))
    elif not f or sc.get('read_rev') in (None, 'history-only') or now_p is None:
        problems.append(_pr(2, 'no_forecast', 'No saved forecast for this line, so it cannot be tracked.'))
    elif not r.get('slip_ok'):
        problems.append(_pr(1, 'not_gradable', 'Grader does not settle this stat on slips.'
                            if (f.get('component_model') in _unsettled_components() or
                                (r['sport'] == 'soccer' and f.get('history_scope') in UNSETTLED_SOCCER_SCOPES)) else
                            'Extra time may count on this line, so Grader cannot settle it like the app.'))
    else:
        shown_p = leg.get('shown_p')
        if leg.get('read_rev') != sc['read_rev'] or shown_p is None or abs(shown_p - now_p) > DISPLAY_MAX_GAP:
            problems.append(_pr(2, 'display_mismatch', f"Grader's read changed: now {SIDE_WORD[side]} {now_p * 100:.1f}%.", swap=True))
    team = slip_team(r)
    return {'ok': not problems, 'problems': problems,
            'current': {'row_id': o['offer_id'], 'line': o['line'], 'rev': o['revision'], 'read_rev': sc.get('read_rev'), 'scout_side': sc.get('side'),
                        'p_side': now_p, 'forecast_id': f['id'] if f else None, 'forecast_at': sc.get('forecast_at'),
                        'model_version': sc.get('model_version'), 'start_utc': r['event'].get('start_utc'), 'lock_utc': r['event'].get('lock_utc')},
            '_x': x,
            '_ident': {'nick': r['player']['key'], 'prop': r['market']['stat'], 'scope': r['market']['period'], 'match_slug': r['event']['id'],
                       'match_key': r['event']['id'], 'platform': book, 'line': o['line'], 'side': side},
            '_rule': {'sport': sport, 'book': book, 'team': f'{sport}:{team}' if team else '', 'nick': rule_name(r['player']), 'side': side,
                      'event': f"{sport}|{r['event']['id']}"},
            '_ev': {'name': rule_name(r['player']), 'sport': sport, 'match': r['event']['id'], 'line': o['line'], 'multiplier': o[side].get('payout'),
                    'on_side': side == sc.get('side'), 'p': now_p, 'tag': sc.get('model_version'), 'prop': r['market']['stat'],
                    'scope': r['market']['period']}}


def payload(x, leg, e):
    """What the member saw, frozen: the letter only on its published side, stakes 0."""
    r = x['rec']
    sc, side = r['scout'], leg['side']
    on = side == sc.get('side')
    grade = sc.get('grade') if on else None
    p = _side_p(r, side)
    return {'player': r['player']['name'], 'team': r['player']['team'], 'opponent': r['player']['opponent'], 'matchup': r['event']['label'],
            'competition': r['event'].get('competition_label') or r['event']['competition'], 'stat_label': r['market']['stat_label'],
            'period_label': r['market']['period_label'], 'platform_label': r['offer']['platform_label'], 'scout_side': sc.get('side'), 'on_side': on,
            'displayed_p': p, 'grade': grade, 'units': 0 if grade else None, 'stake_reason': sc.get('stake_reason') if grade else None,
            # ua-1: a new receipt keeps the stake the member saw on Grader's side (the stored forecast's own stays)
            **({'units': sc.get('units'), 'units_model': sc['units_model']} if grade and 'units_model' in sc else {}),
            'research': True, 'hold': None, 'projection': sc.get('projection'), 'forecast_p': p, 'forecast_at': sc.get('forecast_at'),
            'forecast_grade': grade, 'forecast_units': 0 if grade else None, 'l10': r['history']['l10'], 'feed_at': r['offer']['seen_at'],
            'rules_version': e.get('rules_version'), 'entry_type': e.get('entry_type'),
            # elig-1s / elig-1d (expansion-elig-1204): forecast_grade stays the letter shown (as CS2's held 'LEAN'); the marker
            # names the layer and the stored forecast's own letter, so forecast_id and the receipt never disagree unseen
            **({'elig': dict(sc['elig'])} if on and isinstance(sc.get('elig'), dict) else {})}


def receipt_fields(x, leg, sport, res, e):
    r, f = x['rec'], x['forecast']
    o, side = r['offer'], leg['side']
    proof = result_evidence(f, x['offer'], r)
    return {'sport': sport, 'row_id': o['offer_id'], 'offer_rev': o['revision'], 'side': side, 'line': o['line'],
            'line_type': r['market'].get('line_type') or 'standard', 'pick_id': None, 'forecast_id': f['id'], 'match_slug': r['event']['id'],
            'match_id': r['event']['id'], 'match_key': r['event']['id'], 'nick': r['player']['key'], 'prop': r['market']['stat'],
            'scope': r['market']['period'], 'start_utc': r['event'].get('lock_utc') or r['event'].get('start_utc'),
            'model_version': r['scout'].get('model_version'), 'payload': payload(x, leg, e),
            'settle_key': f"{sport}|{f['id']}|{side}|{o['line']}",
            'settle_ref': {'sport': sport, 'forecast_id': f['id'], 'platform': o['platform'], 'offer_id': x['offer']['offer_id'],
                           'side': side, 'line': o['line'], **({'result_evidence': proof} if proof else {})}}


def entry_link(x, side):
    """bc-1212: Underdog's link to this line's market screen (pplink.ud_link) from the ids the sports service read with the line
    (offer 'ud_ids' = [over_under_id, match_id, match_type], sports/expansion_offers). None when the feed carried none (a
    board written before the ids, or a PrizePicks row): no link is better than a wrong market. Before, always None, so every
    soccer / tennis "Open in Underdog" answered 409."""
    o = (x or {}).get('offer') or {}
    ids = o.get('ud_ids')
    if o.get('platform') != 'underdog' or not isinstance(ids, (list, tuple)) or len(ids) != 3:
        return None
    import pplink
    return pplink.ud_link(*ids)


def entry_projection(x, side):
    o = x['offer']
    if o.get('platform') != 'prizepicks':
        return None
    return {'book': 'prizepicks', 'projection_id': str(o.get('offer_id')), 'side': side, 'line': o.get('line'),
            'odds_type': o.get('variant') or 'standard'}


def leg_result(actual, side, line):
    if actual == line:
        return 'push'
    return 'hit' if (actual > line if side == 'over' else actual < line) else 'miss'


def _matches_result(sport, watch, answer, now):
    ref = watch['ref']
    proof = ref.get('result_evidence')
    if not isinstance(proof, dict) or proof != answer.get('result_evidence'):
        return False
    known = remote._ts(answer.get('known_at'))
    start = remote._ts(watch.get('start_utc'))
    expected = expansion_results.RULES.get(str(proof.get('rule')))
    return (expected is not None and (ref.get('platform'), sport, proof.get('stat'), proof.get('scope')) == expected[:4]
            and type(answer.get('line')) in (int, float) and math.isfinite(answer['line'])
            and sport == ref.get('sport') and all(proof.get(k) and proof[k] == ref.get(k)
                for k in ('sport', 'forecast_id', 'platform', 'offer_id'))
            and watch['settle_key'] == f"{sport}|{ref['forecast_id']}|{ref['side']}|{ref['line']}"
            and start == remote._ts(proof.get('start')) and known is not None and start < known <= now
            and bool(answer.get('review_id')) and type(answer.get('void')) is bool
            and ((answer['void'] and answer.get('actual') is None and sport == 'soccer')
                 or (not answer['void'] and math.isfinite(answer['actual']))))


def settle(srv, sport, rows, now=None):
    """Each due leg's result from its own forecast's latest review, at the leg's own line and side. No review or no actual (did not
    play, retired, conflicting sources) = no answer: the leg stays pending. remote.Down raises: every result stays as it was."""
    now = now or datetime.now(timezone.utc)
    due = {}
    for w in rows:
        t, ref = remote._ts(w.get('start_utc')), w.get('ref') or {}
        if t is not None and t <= now and ref.get('forecast_id') and ref.get('side') in ('over', 'under'):
            due.setdefault(ref['forecast_id'], []).append(w)
    out, ids = {}, list(due)               # page order: the open tier first (workspace_store._settle_sport)
    for i in range(0, min(len(ids), SETTLE_IDS * SETTLE_CALLS), SETTLE_IDS):
        part = ids[i:i + SETTLE_IDS]
        doc, _ = remote.call(srv, '/api/sports/expansion/settle', {'sport': sport, 'ids': ','.join(part)})
        got = doc.get('results') or {}
        for fid in part:
            a = got.get(fid)
            void = bool(a and a.get('void'))
            if not a or (not void and (isinstance(a.get('actual'), bool) or not isinstance(a.get('actual'), (int, float)))):
                continue
            for w in due[fid]:
                line, side = w['ref'].get('line'), w['ref']['side']
                if isinstance(line, bool) or not isinstance(line, (int, float)) or a.get('line') != line:
                    continue                     # the forecast was made at another line: never settle a leg at a line it did not hold
                if ('result_evidence' in w['ref'] or 'result_evidence' in a) and not _matches_result(sport, w, a, now):
                    continue
                res = 'void' if void else leg_result(a['actual'], side, line)   # void: every source says the player did not play
                out[w['settle_key']] = {'result': res, 'actual': a['actual'], 'source': 'grader-review', 'settled_at': a.get('known_at'),
                                        'final': True, 'mark': remote._hash(res, a['actual'], a.get('review_id'))}
    return out


def _ranking_bands(doc, sport):
    """Use the verified soccer starter subset for ranking only. Older workers
    and invalid secondary data retain the original published record."""
    published = doc.get("bands") or []
    scope, adjusted = doc.get("ranking_scope"), doc.get("ranking_bands")
    if (sport != "soccer" or doc.get("sport") != sport or doc.get("basis") != "unique_prop"
            or not isinstance(scope, dict) or scope.get("version") != "soccer-starter-1229"
            or scope.get("basis") != "unique_prop"
            or any(type(scope.get(k)) is not int or scope[k] <= 0 for k in ("games_verified", "excluded_nonstarters"))
            or not isinstance(adjusted, list)):
        return published
    from slip_quality import SPORT_BANDS
    if not len(published) == len(adjusted) == len(SPORT_BANDS):
        return published
    removed = 0
    for (lo, hi, name), old, new in zip(SPORT_BANDS, published, adjusted):
        if not all(isinstance(b, dict) and b.get("name") == name for b in (old, new)):
            return published
        for key in ("wins", "losses", "pushes"):
            a, b = old.get(key), new.get(key)
            if type(a) is not int or type(b) is not int or not 0 <= b <= a:
                return published
            removed += a - b
        value = new.get("printed")
        if new["wins"] + new["losses"]:
            if type(value) not in (int, float) or not lo <= value <= min(hi, 1.):
                return published
        elif value is not None:
            return published
    return adjusted if removed == scope["excluded_nonstarters"] else published


def _confirmed_empty_bands(doc, sport, selected):
    """Only a complete record with no ranking decisions retires the outage fallback.

    A missing store also returns HTTP 200, with no basis and an abbreviated empty list.
    A validated soccer correction can remove every decision from a nonempty record.
    """
    from slip_quality import SPORT_BANDS
    published = doc.get("bands")
    if (doc.get("sport") != sport or doc.get("basis") != "unique_prop" or doc.get("error") is not None
            or not isinstance(published, list) or len(published) != len(SPORT_BANDS)
            or not isinstance(selected, list) or len(selected) != len(SPORT_BANDS)):
        return False
    total = 0
    for (lo, hi, name), old, current in zip(SPORT_BANDS, published, selected):
        if (not isinstance(old, dict) or old.get("name") != name
                or any(type(old.get(k)) is not int or old[k] < 0 for k in ("wins", "losses", "pushes"))
                or current.get("wins") or current.get("losses") or current.get("printed", False) is not None):
            return False
        value = old.get("printed", False)
        decisions = old["wins"] + old["losses"]
        if decisions:
            if type(value) not in (int, float) or not lo <= value <= min(hi, 1.):
                return False
        elif value is not None:
            return False
        total += decisions + old["pushes"]
    # _ranking_bands checks all four pairs and reconciles the exclusion count.
    if "forecasts" not in doc:
        return selected is not published and selected is doc.get("ranking_bands")
    return type(doc["forecasts"]) is int and doc["forecasts"] == total


def record(srv, sport):
    """The sports service's settled chance bands for one sport, in the Results-file shape slip_quality.sport_bands_from_results reads."""
    doc, _ = remote.call(srv, '/api/sports/expansion/record', {'sport': sport})
    selected = _ranking_bands(doc, sport)
    result = {'groups': {'chance': [{'name': b.get('name'), 'wins': b.get('wins'), 'losses': b.get('losses'), 'printed': b.get('printed')}
                                   for b in selected]}}
    if _confirmed_empty_bands(doc, sport, selected):
        result["_confirmed_empty_bands"] = sport
    return result
