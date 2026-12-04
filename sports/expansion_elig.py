"""Eligibility holds for soccer / tennis forecasts (lane B, expansion-elig-1204).

Containment holds, not model changes: they never move a side or a chance. They only take a letter to Lean (stake 0) where
the model used no player game (elig-1) or fewer player games at this stat than the player's stored appearances show
(hc-1, a coverage gap: a source that has not read his matches at this stat yet, e.g. Clara Burel's 14 ESPN matches and 0
theScore rows). Frozen definitions: cs2_scout_ops/logs/expansion_elig_1204/PREREG.md (written before any live row was
matched). Neither is a tested result; the chronological test plan is in that folder (INVESTIGATION.md section 5).

  elig-1  EXPANSION_ELIG_1           default ON (containment), rollback =0
  hc-1    EXPANSION_COVERAGE_HOLD    default ON (containment), rollback =0

Called from expansion_forecasts.make_forecast after its own caps (thin-3, tt-cap-1, doubles-1), so a row those already
took to Lean keeps its bytes and id. The member stake layer (elig-1s) is units_all / workspace_expansion's.
"""
import os

ZERO_VERSION = 'elig-1'
COVERAGE_VERSION = 'hc-1'
HOLD_VERSIONS = (ZERO_VERSION, COVERAGE_VERSION)
LEAN = 'Lean'
SOURCES = ('espn', 'fotmob', 'thescore', '365scores')
ZERO_REASON = 'Lean: no player games in the model at this stat.'
COVERAGE_REASON = 'Lean: under 5 player games in the model at this stat while the player has 5 or more stored games.'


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


def apply(result, fitted, facts, inputs, min_games):
    """The held forecast dict (a new dict) or `result` itself when no hold applies."""
    grade = result.get('grade')
    if grade in (None, LEAN):
        return result
    if zero_on() and zero_history(fitted):
        return {**result, 'grade': LEAN, 'units': 0.0,
                'lean_cap': {'version': ZERO_VERSION, 'model_letter': grade},
                'grade_reason': [*result.get('grade_reason', []), ZERO_REASON]}
    thin = fitted.get('thin_model') or {}
    if (coverage_on() and thin and not fitted.get('doubles_model') and isinstance(thin.get('games'), int) and
            thin['games'] < min_games and base_appearances(facts, inputs) >= min_games):
        return {**result, 'grade': LEAN, 'units': 0.0,
                'lean_cap': {'version': COVERAGE_VERSION, 'model_letter': grade, 'games': thin['games'],
                             'base_games': base_appearances(facts, inputs)},
                'grade_reason': [*result.get('grade_reason', []), COVERAGE_REASON]}
    return result
