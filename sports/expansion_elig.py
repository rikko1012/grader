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

# ga-1 (owner 2026-12-21: "grade any sport, any prop ... no minimum games, sample-size requirements, data thresholds"):
#   EXPANSION_OPEN (default open; rollback EXPANSION_OPEN=0 or GRADE_ALL_OPEN=0 = every hold below exactly as before)
#     - undoes make_forecast's thin-3 (soccer 0-game) and doubles-1 (failed population tier) Lean caps: the letter is the
#       model letter the cap recorded (lean_cap.model_letter), from the same chance
#     - elig-1 (0 player games), hc-1 coverage (B2) and elig-1f (failed thin tier) no longer hold a letter. hc-1 B3 (the
#       research read of the player's facts did not finish or errored) STAYS: that is a failed read, not an evidence gate
#     - xrg-1 (the ratio plausibility guard, rg-1203 constants) is ON in its place: a >= 85% letter whose projection is over
#       2x / under half the line is still held
#   EXPANSION_STAKE_OPEN (default open): a soccer / tennis PrizePicks standard letter gets the shared policy's quarter-Kelly
#     stake against the published standard break-even (gradecore.policy.stake_for), instead of the walk-forward tier's 0U. A
#     line whose payout is not published (letter_basis chance_payout_unknown) stays 0U with that factual reason; an Underdog
#     line keeps its 0U (its per-side multiplier is not in the forecast result, so the break-even is not exact here).
# tt-cap-1 (TENNIS_THIN_LEAN_CAP, default OFF) and the owner's own switches are untouched. This module stays a post-layer of
# the frozen expansion_forecasts.make_forecast (that file is not edited); new forecast ids follow from the new payloads.
GA_VERSION = 'ga-1'
UNCAP_VERSIONS = ('thin-3-lean-cap',)          # expansion_forecasts.LEAN_CAP_VERSION (thin-3 and doubles-1 share it)
UNCAP_REASONS = ('Lean: no past games at this stat.', 'Lean: population model missed its test.')
GA_STAKE_PLATFORMS = ('prizepicks',)          # fixed standard payout (no per-side multiplier): the break-even is exact
GA_STAKE_REASON = 'Stake from the shared policy: quarter Kelly on the model chance against the published break-even.'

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


def ga_open():
    """ga-1: the expansion holds are open (EXPANSION_OPEN / GRADE_ALL_OPEN, default open; =0 restores them)."""
    from gradecore.open_grades import is_open
    return is_open('EXPANSION_OPEN')


def ga_stake_open():
    from gradecore.open_grades import is_open
    return is_open('EXPANSION_STAKE_OPEN')


def _opt_in(name):
    """A default-OFF switch: on only for an explicit 1 / true / on / yes (an empty or blank value stays OFF)."""
    return os.environ.get(name, '').strip().lower() in ('1', 'true', 'on', 'yes')


def zero_on():
    return _on('EXPANSION_ELIG_1') and not ga_open()


def coverage_on():
    """hc-1 B2 (coverage gap). ga-1 open: off (B3, an incomplete read, is checked separately: incomplete_on)."""
    return _on('EXPANSION_COVERAGE_HOLD') and not ga_open()


def incomplete_on():
    """hc-1 B3: the player's facts read did not finish / errored -> held (a failed read; kept under ga-1)."""
    return _on('EXPANSION_COVERAGE_HOLD')


def failed_on():
    return _on('EXPANSION_ELIG_FAILED_THIN') and not ga_open()


def unpassed_on():
    """elig-1f's 'close' / 'untested' / missing-tier arm: default OFF (no failed registered test behind it)."""
    return _opt_in('EXPANSION_ELIG_UNPASSED_THIN')


def ratio_on():
    """xrg-1: default OFF (no tested basis; combined-1204 POLICY_EVIDENCE.md). EXPANSION_RATIO_GUARD=1 turns it on.
    ga-1: ON while EXPANSION_OPEN is open (the plausibility guard that replaces the removed evidence holds); an explicit
    EXPANSION_RATIO_GUARD=0 still turns it off."""
    v = os.environ.get('EXPANSION_RATIO_GUARD', '').strip().lower()
    if v in ('0', 'false', 'off', 'no'):
        return False
    return _opt_in('EXPANSION_RATIO_GUARD') or ga_open()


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
    if not ((coverage_on() or incomplete_on()) and thin and not fitted.get('doubles_model') and
            isinstance(thin.get('games'), int) and thin['games'] < min_games):
        return result
    if facts_incomplete(facts):
        return _held(result, {'version': COVERAGE_VERSION, 'model_letter': grade, 'games': thin['games'],
                              'base_games': None, 'facts': 'incomplete'}, INCOMPLETE_REASON)
    if not coverage_on():
        return result
    base = base_appearances(facts, inputs)
    if base >= min_games and stored_input_rows(facts, result.get('stat'), inputs) < min_games:
        return _held(result, {'version': COVERAGE_VERSION, 'model_letter': grade, 'games': thin['games'],
                              'base_games': base}, COVERAGE_REASON)
    return result


def apply(result, fitted, facts, inputs, min_games):
    """The held forecast dict (a new dict) or `result` itself when no hold applies. elig-1, hc-1 (step 4, unchanged), then
    elig-1f and xrg-1 (round 2) on a row still lettered: rows the step-4 holds take keep their bytes and ids.
    ga-1 (open): the thin-3 / doubles-1 caps are undone first and the stake comes from the shared policy last."""
    if ga_open():
        result = uncap(result)
    out = _apply_step4(result, fitted, facts, inputs, min_games)
    if ga_stake_open():
        return _ga_stake(_apply_round2(out, fitted, min_games))
    return _apply_round2(out, fitted, min_games)


def uncap(result):
    """ga-1: a letter make_forecast capped at Lean for evidence (thin-3 0-game soccer, doubles-1 failed tier) gets back the
    model letter it recorded. The chance and side were never changed by the cap."""
    cap = result.get('lean_cap') or {}
    if result.get('grade') != LEAN or cap.get('version') not in UNCAP_VERSIONS or not cap.get('model_letter'):
        return result
    out = {k: v for k, v in result.items() if k != 'lean_cap'}
    out['grade'] = cap['model_letter']
    out['grade_reason'] = [r for r in result.get('grade_reason', []) if r not in UNCAP_REASONS]
    out['ga'] = GA_VERSION
    return out


def _ga_stake(result):
    """ga-1 stake: quarter Kelly on the side's chance against the platform's published standard break-even (the shared
    gradecore.policy rule; Lean 0U). A payout-unknown line, a held row or an unknown break-even keeps its 0U and reason."""
    grade = result.get('grade')
    if grade in (None, LEAN) or result.get('lean_cap') or result.get('letter_basis') == 'chance_payout_unknown':
        return result
    if result.get('platform') not in GA_STAKE_PLATFORMS:
        # Underdog prices each side with its own multiplier; make_forecast graded with it but the result does not carry it, so
        # this layer cannot size that stake exactly: the row keeps its letter and its tier's 0U.
        return result
    from gradecore import payouts, policy
    try:
        p = float(result['p_side'])
        be = payouts.break_even(result.get('platform'), None, 2, payouts.STANDARD_VARIANT)
    except (KeyError, TypeError, ValueError):
        return result
    if be is None:
        return result
    units = policy.stake_for(p, be, grade)
    if units == result.get('units'):
        return result
    return {**result, 'units': units, 'stake_reason': GA_STAKE_REASON, 'ga_stake': GA_VERSION}


def _apply_round2(out, fitted, min_games):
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
    ga-1 (open): an entry held by a cap or hold ga-1 opened is never carried (it is re-made on the next run with its letter)."""
    if ga_open() and isinstance(entry, dict):
        cap = entry.get('lean_cap') or {}
        if cap.get('version') in UNCAP_VERSIONS + (ZERO_VERSION, FAILED_VERSION) or (
                cap.get('version') == COVERAGE_VERSION and cap.get('facts') != 'incomplete'):
            return False
    if (not isinstance(entry, dict) or entry.get('grade') in (None, LEAN) or
            not (zero_on() or coverage_on() or failed_on() or ratio_on())):
        return True
    probe = {'grade': entry['grade'], 'stat': entry.get('stat'), 'grade_reason': [],
             **{k: entry.get(k) for k in ('p_side', 'projection', 'line', 'side')}}
    return apply(probe, entry, facts if isinstance(facts, dict) else None, inputs, min_games)['grade'] == entry['grade']
