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

Called from expansion_forecasts.make_forecast after its own caps (thin-3, tt-cap-1, doubles-1), so a row those already
took to Lean keeps its bytes and id, and from expansion_forecasts.publish's carry paths (carry_ok). The member stake layer
(elig-1s / elig-1d) is units_all / workspace_expansion's. This file is frozen with expansion_forecasts.py
(tests/test_offer_sides_1201.py pins its blob).
"""
import os

ZERO_VERSION = 'elig-1'
COVERAGE_VERSION = 'hc-1'
HOLD_VERSIONS = (ZERO_VERSION, COVERAGE_VERSION)
LEAN = 'Lean'
SOURCES = ('espn', 'fotmob', 'thescore', '365scores')
ZERO_REASON = 'Lean: no player games in the model at this stat.'
COVERAGE_REASON = 'Lean: under 5 player games in the model at this stat while the player has 5 or more stored games.'
INCOMPLETE_REASON = 'Lean: under 5 player games in the model at this stat; the player history read was not complete.'


def _on(name):
    return os.environ.get(name, '1').strip().lower() not in ('0', 'false', 'off', 'no')


def zero_on():
    return _on('EXPANSION_ELIG_1')


def coverage_on():
    return _on('EXPANSION_COVERAGE_HOLD')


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


def apply(result, fitted, facts, inputs, min_games):
    """The held forecast dict (a new dict) or `result` itself when no hold applies."""
    grade = result.get('grade')
    if grade in (None, LEAN):
        return result
    if zero_on() and zero_history(fitted):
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


def carry_ok(entry, facts, inputs, min_games):
    """Addendum 2 section 5: may publish() carry this previous publication? False when it holds a letter the holds above
    would now take to Lean (facts: the offer's current research entry, or None when the offer is not on the board - then
    only elig-1 can decline it). Both flags off: always True (main's carry)."""
    if not isinstance(entry, dict) or entry.get('grade') in (None, LEAN) or not (zero_on() or coverage_on()):
        return True
    probe = {'grade': entry['grade'], 'stat': entry.get('stat'), 'grade_reason': []}
    return apply(probe, entry, facts if isinstance(facts, dict) else None, inputs, min_games)['grade'] == entry['grade']
