"""Member reliability decision for the archived expansion count forecasts.

The worker's raw probabilities must survive for settlement and calibration.
Release the history and point estimate without a recommended letter or chance
when the raw prediction is in a failed band or unverified extreme tail. Apply both
at publication and at read time so a carried board gets the same decision.
"""
import math
import os

RULE = "expansion-reliability-1"
SPORTS = ("tennis", "soccer")
COUNT = "expansion-count-predictive-v1.1"
COMPONENTS = "expansion-components-v1"
RAW_MODELS = (COUNT, COMPONENTS, "doubles-1")
# Existing expansion_settle.BANDS[-1] and expansion_elig.RATIO_P_MIN.
UPPER = .65
EXTREME = .85
# Exact, historical count-model cohorts. At least 60 distinct events and
# the upper endpoint of the match-clustered accuracy gap below zero.
# Containment only, never a reason to increase a grade. See the audit.
FAILED = frozenset({
    ("soccer", "prizepicks", "passes_attempted", "full_game"),
    ("soccer", "prizepicks", "saves", "full_game"),
    ("tennis", "underdog", "games_won", "set1"),
    ("tennis", "underdog", "games_played", "set1"),
    ("tennis", "underdog", "games_played", "full_game"),
    ("tennis", "underdog", "sets_played", "full_game"),
    ("tennis", "underdog", "sets_won", "full_game"),
})
# An allowlist avoids leaking probabilities or old letters via nested metadata.
FIELDS = ("id", "identity", "sport", "platform", "stat", "scope", "line", "side", "offer_id",
          "offer_revision", "start", "made_at", "model_version", "sample", "projection", "range80",
          "distribution", "history_scope", "settlement_scope", "context_used", "component_model")
PROBS = ("p_side", "p_push", "p_over", "p_under")


def enabled():
    return os.environ.get("EXPANSION_RELIABILITY", "1").strip().lower() not in ("0", "false", "off", "no")


def failed_band(sport, model, probability, platform=None, stat=None, scope=None):
    if (sport not in SPORTS or not isinstance(probability, (int, float))
            or isinstance(probability, bool) or not 0 <= probability <= 1):
        return False
    if probability >= EXTREME and model in RAW_MODELS:
        return True
    return model == COUNT and probability >= UPPER and (sport, platform, stat, scope) in FAILED


GA_MARK = "ga-1"                     # = gradecore.open_grades.MARK


def _ga_open():
    """= gradecore.open_grades.is_open("EXPANSION_OPEN") (this shared contract uses the standard library only)."""
    off = ("0", "false", "no", "off")
    return all(os.environ.get(k, "").strip().lower() not in off for k in ("GRADE_ALL_OPEN", "EXPANSION_OPEN"))


def _base_applies(f):
    if f.get("calibrated") is True or not enabled():
        return False
    # Non-extreme cohort evidence excluded population fits and unknown payouts.
    grouped = not (f.get("thin_model") or f.get("letter_basis") or f.get("lean_cap"))
    return failed_band(f.get("sport"), f.get("model_version"), f.get("p_side"),
                       f.get("platform") if grouped else None, f.get("stat"), f.get("scope"))


def ga_opened(f):
    """ga-1 (owner 2026-12-21, LETTERS ONLY; EXPANSION_OPEN / GRADE_ALL_OPEN, =0 restores): a forecast held ONLY by the
    failed-cohort arm (a test outcome) - not the >= 85% tail, which stays - keeps its letter and chance; the member layer
    shows it at 0U and never as a slip leg (workspace_expansion)."""
    if not isinstance(f, dict) or not _ga_open() or not _base_applies(f):
        return False
    p = f.get("p_side")
    return not (isinstance(p, (int, float)) and p >= EXTREME and f.get("model_version") in RAW_MODELS)


def applies(f):
    return _base_applies(f) and not ga_opened(f)


def _held_regulation(f):
    """One flat, closed contract for source-confirmed regular-season form.
    Never forward an arbitrary nested object through the reliability hold.
    """
    if (f.get("sport") != "soccer" or f.get("platform") != "prizepicks"
            or f.get("model_version") != COUNT or f.get("scope") != "full_game"
            or f.get("stat") not in ("passes_attempted", "shots", "clearances")
            or f.get("history_scope") != "regulation" or f.get("settlement_scope") != "regulation"
            or type(f.get("sample")) is not int or f["sample"] != 0):
        return None
    rule = f.get("scope_rule")
    code = rule.get("stage_type") if type(rule) is dict else None
    if not (type(code) is str and 0 < len(code) <= 10 and code.isascii() and code.isdigit()):
        return None
    allowed = {"version": "sg-scope-1", "extra_time": "none", "basis": "stage_draws",
               "stage": "regular-season", "stage_type": code}
    if rule == allowed:
        return allowed


def protected(f):
    """Only accept a withheld packet as research. Never trust it as a prediction."""
    return (f.get("reliability") == RULE and f.get("sport") in SPORTS
            and f.get("model_version") in RAW_MODELS
            and f.get("grade") in ("Lean", None) and f.get("units") == 0
            and all(k not in f for k in PROBS) and not f.get("calibrated")
            and bool(f.get("id")) and isinstance(f.get("sample"), int)
            and f["sample"] >= 0 and isinstance(f.get("projection"), (int, float))
            and math.isfinite(f["projection"]) and f["projection"] >= 0
            and ("scope_rule" not in f or _held_regulation(f) is not None)
            and set(f) <= set(FIELDS) | {"reliability", "grade", "units", "scope_rule"})


def member_copy(f):
    """Keep the original forecast ID linked to its review, never edit the log."""
    if not isinstance(f, dict) or not applies(f):
        return f
    rule = _held_regulation(f)
    return {**{k: f[k] for k in FIELDS if k in f}, **({"scope_rule": rule} if rule else {}), "reliability": RULE,
            "grade": "Lean" if f.get("grade") else None, "units": 0.0}


def inverse(f):
    """A low offered side does not license a percentage for its missing opposite."""
    if not isinstance(f, dict) or f.get("side") not in ("over", "under") or f.get("calibrated") is True:
        return None
    opposite = "over" if f["side"] == "under" else "under"
    if (f.get("px") or f.get("ct")) and f.get("px_withheld_inverse") == opposite:      # px-1 / cal-tier-1220 copies
        return opposite
    p = f.get("p_side")
    if (isinstance(p, (int, float)) and (enabled() or f.get("omitted_inverse") == RULE)
            and failed_band(f.get("sport"), f.get("model_version"), 1 - p)):
        return opposite
    return None


def _public(f):
    f = member_copy(f)
    missing = inverse(f)
    if missing and "p_" + missing in f:
        out = dict(f, omitted_inverse=RULE)
        del out["p_" + missing]
        return out
    return f


def publication(data):
    forecasts = data.get("forecasts")
    if not forecasts or not enabled():
        return data
    return {**data, "forecasts": {k: _public(f) for k, f in forecasts.items()}}
