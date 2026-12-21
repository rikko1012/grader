"""Eligibility holds for soccer / tennis forecasts (lane B, expansion-elig-1204).

Containment holds, not model changes: they never move a side or a chance. They only take a letter to Lean (stake 0) where
the model used no player game (elig-1) or fewer player games at this stat than the player's stored appearances show
(hc-1, a coverage gap: a source that has not read his matches at this stat yet, e.g. Clara Burel's 14 ESPN matches and 0
theScore rows), or where research could not finish reading the player's stat facts (hc-1 B3, fail-closed). Frozen
definitions: cs2_scout_ops/logs/expansion_elig_1204/PREREG.md (written before any live row was matched) and
PREREG_ADDENDUM_2.md (review fixes, written before the step-4 preview). Neither is a tested result; the chronological test
plan is in that folder (INVESTIGATION.md section 5).

  elig-1  EXPANSION_ELIG_1           default ON (containment), rollback =0
  hc-1    EXPANSION_COVERAGE_HOLD    default ON (containment), rollback =0
  elig-1f EXPANSION_ELIG_FAILED_THIN default ON (containment), rollback =0 - a thin row with 1-4 player games whose walk-forward
          tier FAILED its registered test (thin1 / thin2 / thin_t1 / thin_t2 walk-forward, holdout 2026-09-01..11-19) carries no
          letter (PREREG_ADDENDUM_3 section 1)
          EXPANSION_ELIG_UNPASSED_THIN default OFF (combined-1204 policy pass: no tested basis) - the same hold for the tiers that
          did not fail: 'close', 'untested' or a missing tier. A proposal; it needs its own registered test before it is on.
  xrg-1   EXPANSION_RATIO_GUARD      default OFF (combined-1204 policy pass: no tested basis - 4 settled ratio rows, 3 at
          p >= .85, all hit; the band evidence is not ratio-specific) - a letter printed at >= 85% whose projection is over
          2x the line (Over) or under half of it (Under), line >= 1 (extreme_check / rg-1203 constants; PREREG_ADDENDUM_3 s.3).
          A proposal: =1 turns it on; it needs a registered test (cs2_scout_ops/logs/combined_1204/POLICY_EVIDENCE.md).
          EXPANSION_ELIG_DOUBLES_ZERO default OFF (combined-1204 review): elig-1 skips a doubles row whose population tier PASSED
          its walk-forward (0 player games by design, not a data defect); =1 on both services holds it again.
          The default-OFF switches are opt-in: only 1 / true / on / yes turns them on (an empty value stays OFF).

Called from expansion_forecasts.make_forecast after its own caps (thin-3, tt-cap-1, doubles-1), so a row those already
took to Lean keeps its bytes and id, and from expansion_forecasts.publish's carry paths (carry_ok). The member stake layer
(elig-1s / elig-1d) is units_all / workspace_expansion's. This file is frozen with expansion_forecasts.py
(tests/test_offer_sides_1201.py pins its blob).
"""
import os

# ga-1 (gradecore/open_grades EXPANSION_OPEN, owner 2026-12-21 "grade any sport, any prop ... no minimum games", LETTERS
# ONLY): a letter that hc-1 B2 (stored-input coverage) or elig-1f (failed thin tier) alone would take to Lean is published
# with its letter and chance, units 0.0 and 'ga': 'ga-1' (the member layer: never a stake or slip leg). Every other hold is
# exactly as below: elig-1 (no player game: a role / population prior is never lettered), hc-1 B3 (the facts read did not
# finish), thin-3 / doubles-1 / tt-cap-1 (make_forecast's own caps), and xrg-1 - which an opened letter ALWAYS meets (the
# >= 85% ratio guard, extreme_check rule (a)). A row these rules lettered before keeps its bytes, id and stake.
# Rollback EXPANSION_OPEN=0 or GRADE_ALL_OPEN=0: this module exactly as a93eb42b.
GA_VERSION = 'ga-1'

ZERO_VERSION = 'elig-1'
COVERAGE_VERSION = 'hc-1'
FAILED_VERSION = 'elig-1f'
RATIO_VERSION = 'xrg-1'
HOLD_VERSIONS = (ZERO_VERSION, COVERAGE_VERSION, FAILED_VERSION, RATIO_VERSION)
PASSED_TIER = 'passed'
FAILED_TIER = 'failed'
# xrg-1: extreme_check.py rule (a) / sports board_view rg-1203 constants (not tuned here)
RATIO_P_MIN, RATIO_LOW, RATIO_HIGH, RATIO_MIN_LINE = 0.85, 0.5, 2.0, 1.0
LEAN = 'Lean'
SOURCES = ('espn', 'fotmob', 'thescore', '365scores')
ZERO_REASON = 'Lean: no player games in the model at this stat.'
COVERAGE_REASON = 'Lean: under 5 player games in the model at this stat while the player has 5 or more stored games.'
INCOMPLETE_REASON = 'Lean: under 5 player games in the model at this stat; the player history read was not complete.'
FAILED_REASON = 'Lean: under 5 player games in the model at this stat and the few-games model did not pass its walk-forward test.'
RATIO_REASON = 'Lean: printed chance of 85% or more with the projection over twice or under half the line.'


def _on(name, default='1'):
    return os.environ.get(name, default).strip().lower() not in ('0', 'false', 'off', 'no')


def _opt_in(name):
    """A default-OFF switch: on only for an explicit 1 / true / on / yes (an empty or blank value stays OFF)."""
    return os.environ.get(name, '').strip().lower() in ('1', 'true', 'on', 'yes')


def zero_on():
    return _on('EXPANSION_ELIG_1')


def coverage_on():
    return _on('EXPANSION_COVERAGE_HOLD')


def failed_on():
    return _on('EXPANSION_ELIG_FAILED_THIN')


def unpassed_on():
    """elig-1f's 'close' / 'untested' / missing-tier arm: default OFF (no failed registered test behind it)."""
    return _opt_in('EXPANSION_ELIG_UNPASSED_THIN')


def ratio_on():
    """xrg-1: default OFF (no tested basis; combined-1204 POLICY_EVIDENCE.md). EXPANSION_RATIO_GUARD=1 turns it on."""
    return _opt_in('EXPANSION_RATIO_GUARD')


def doubles_zero_on():
    """elig-1 on a doubles row whose population tier PASSED its walk-forward: default OFF (combined-1204 review). Doubles rows
    carry 0 player games by design (no pair input), so 0 games is not a data defect there and the tier passed its test
    (POLICY_EVIDENCE.md). EXPANSION_ELIG_DOUBLES_ZERO=1 on BOTH services holds them again."""
    return _opt_in('EXPANSION_ELIG_DOUBLES_ZERO')


def doubles_passed(fitted):
    """A doubles population row whose walk-forward tier passed (no player input by design)."""
    return bool((fitted or {}).get('doubles_model')) and (fitted or {}).get('stake_tier') == PASSED_TIER


def failed_thin(fitted, min_games=5):
    """elig-1f: a thin, non-doubles row with 1 to min_games-1 player games whose walk-forward tier FAILED its registered test;
    with EXPANSION_ELIG_UNPASSED_THIN=1 (default OFF) also any other tier that is not 'passed' (close, untested or missing)."""
    thin = (fitted or {}).get('thin_model') or {}
    games = thin.get('games')
    tier = thin.get('tier')
    return (bool(thin) and (fitted or {}).get('doubles_model') is None and isinstance(games, int) and not isinstance(games, bool)
            and 1 <= games < min_games and (tier == FAILED_TIER or (tier != PASSED_TIER and unpassed_on())))


def ratio_extreme(result):
    """xrg-1: the printed side chance is >= 85% and the projection is over 2x the line (Over) / under half of it (Under)."""
    try:
        p, proj, line, side = float(result['p_side']), float(result['projection']), float(result['line']), result['side']
    except (KeyError, TypeError, ValueError):
        return False
    if p < RATIO_P_MIN or line < RATIO_MIN_LINE:
        return False
    return (side == 'over' and proj > RATIO_HIGH * line) or (side == 'under' and proj < RATIO_LOW * line)


def zero_history(fitted):
    """True when the fitted line used no player game (population prior alone)."""
    thin = (fitted or {}).get('thin_model') or {}
    return thin.get('games') == 0 or (fitted or {}).get('sample') == 0


def base_appearances(facts, inputs):
    """The player's stored games in the fixture's competition: the largest per-stat game count of research's stat facts
    (capped at 10 there) whose stat is a forecast input row of that competition under any source. 0 when unknown."""
    comp = ((facts or {}).get('identity') or {}).get('competition')
    best = 0
    for s in (facts or {}).get('stats') or ():
        try:
            stat, n = s.get('stat'), int(s.get('games') or 0)
        except (AttributeError, TypeError, ValueError):
            continue
        if any((comp, src, stat) in inputs for src in SOURCES):
            best = max(best, n)
    return best


def stored_input_rows(facts, stat, inputs):
    """hc-1 B2 (addendum 2 section 1): the offered stat's stored input rows BEFORE the tennis best-of / surface / support
    filters - research's games, history_extra and model_games, the fixture's own event left out, each event once, whose
    (game competition, source, stat) is a forecast input row; a component row (packed 'sources') counts as one."""
    ident = (facts or {}).get('identity') or {}
    comp, own = ident.get('competition'), ident.get('event_id')
    seen = set()
    for key in ('games', 'history_extra', 'model_games'):
        for g in (facts or {}).get(key) or ():
            if not isinstance(g, dict) or g.get('event_id') == own or g.get('event_id') in seen:
                continue
            if g.get('sources') or ((g.get('competition') or comp, g.get('source'), stat) in inputs):
                seen.add(g.get('event_id'))
    return len(seen)


def facts_incomplete(facts):
    """hc-1 B3: research says its stat-facts read did not finish (deadline cut) or errored. An entry from before this
    release (no 'stats_complete' key, no error) is not judged here (legacy: B2 alone)."""
    return isinstance(facts, dict) and (facts.get('stats_complete') is False or bool(facts.get('error')))


def _held(result, cap, reason):
    return {**result, 'grade': LEAN, 'units': 0.0, 'lean_cap': cap,
            'grade_reason': [*result.get('grade_reason', []), reason]}


def _apply_step4(result, fitted, facts, inputs, min_games):
    """elig-1 / hc-1 exactly as step 4 (PREREG.md, PREREG_ADDENDUM_2.md)."""
    grade = result.get('grade')
    if grade in (None, LEAN):
        return result
    if zero_on() and zero_history(fitted) and (doubles_zero_on() or not doubles_passed(fitted)):
        return _held(result, {'version': ZERO_VERSION, 'model_letter': grade}, ZERO_REASON)
    thin = fitted.get('thin_model') or {}
    if not (coverage_on() and thin and not fitted.get('doubles_model') and isinstance(thin.get('games'), int) and
            thin['games'] < min_games):
        return result
    if facts_incomplete(facts):
        return _held(result, {'version': COVERAGE_VERSION, 'model_letter': grade, 'games': thin['games'],
                              'base_games': None, 'facts': 'incomplete'}, INCOMPLETE_REASON)
    base = base_appearances(facts, inputs)
    if base >= min_games and stored_input_rows(facts, result.get('stat'), inputs) < min_games:
        return _held(result, {'version': COVERAGE_VERSION, 'model_letter': grade, 'games': thin['games'],
                              'base_games': base}, COVERAGE_REASON)
    return result


def ga_open():
    """ga-1: EXPANSION_OPEN / GRADE_ALL_OPEN (default open; =0 restores a93eb42b exactly)."""
    from gradecore.open_grades import is_open
    return is_open('EXPANSION_OPEN')


def _ga_opens(cap):
    """The evidence-only holds ga-1 opens: elig-1f, and hc-1's coverage arm (B2) - never B3 (an incomplete facts read)."""
    v = (cap or {}).get('version')
    return v == FAILED_VERSION or (v == COVERAGE_VERSION and cap.get('facts') != 'incomplete')


def apply(result, fitted, facts, inputs, min_games):
    """_apply_base, then ga-1: a letter only elig-1f / hc-1 B2 took to Lean is published with its letter at 0.0 units and the
    'ga' marker (xrg-1's ratio guard still holds it). Every other row is _apply_base's, byte for byte."""
    out = _apply_base(result, fitted, facts, inputs, min_games)
    if (out is result or not ga_open() or out.get('grade') != LEAN or result.get('grade') in (None, LEAN)
            or not _ga_opens(out.get('lean_cap')) or ratio_extreme(result)):
        return out
    # the base holds after B2 on the unheld letter: elig-1f (opened as well) and xrg-1 (always on an opened row, above)
    return {**result, 'units': 0.0, 'ga': GA_VERSION, 'ga_hold': out['lean_cap']['version']}


def _apply_base(result, fitted, facts, inputs, min_games):
    """The held forecast dict (a new dict) or `result` itself when no hold applies. elig-1, hc-1 (step 4, unchanged), then
    elig-1f and xrg-1 (round 2) on a row still lettered: rows the step-4 holds take keep their bytes and ids."""
    out = _apply_step4(result, fitted, facts, inputs, min_games)
    grade = out.get('grade')
    if grade in (None, LEAN):
        return out
    if failed_on() and failed_thin(fitted, min_games):
        thin = fitted['thin_model']
        return _held(out, {'version': FAILED_VERSION, 'model_letter': grade, 'games': thin['games'],
                           'tier': thin.get('tier')}, FAILED_REASON)
    if ratio_on() and ratio_extreme(out):
        return _held(out, {'version': RATIO_VERSION, 'model_letter': grade, 'projection': out.get('projection'),
                           'line': out.get('line')}, RATIO_REASON)
    return out


def carry_ok(entry, facts, inputs, min_games):
    """Addendum 2 section 5: may publish() carry this previous publication? False when it holds a letter the holds above
    would now take to Lean (facts: the offer's current research entry, or None when the offer is not on the board - then
    elig-1, elig-1f and xrg-1 can decline it from the stored entry alone). Every flag off: always True (main's carry).
    ga-1: judged on the base rules (a carried letter keeps its old stake only where they keep it); an opened letter is never
    carried, and while EXPANSION_OPEN is open an entry elig-1f / hc-1 B2 held at Lean is re-made (with its opened letter)."""
    if ga_open() and isinstance(entry, dict) and entry.get('grade') == LEAN and _ga_opens(entry.get('lean_cap')):
        return False
    if isinstance(entry, dict) and entry.get('ga') == GA_VERSION:
        return False                                # an opened letter is never carried: re-made from current inputs
    if (not isinstance(entry, dict) or entry.get('grade') in (None, LEAN) or
            not (zero_on() or coverage_on() or failed_on() or ratio_on())):
        return True
    probe = {'grade': entry['grade'], 'stat': entry.get('stat'), 'grade_reason': [],
             **{k: entry.get(k) for k in ('p_side', 'projection', 'line', 'side')}}
    return _apply_base(probe, entry, facts if isinstance(facts, dict) else None, inputs, min_games)['grade'] == entry['grade']
