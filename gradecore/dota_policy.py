"""dota-gp-1: the registered Dota grade policy. Fail closed: no letter, no stake, slip_ok False, label "Model estimate".

A Dota letter / stake / slip eligibility exists ONLY when BOTH hold:
  1. a release-evaluation artifact (gradecore.dota_release, protocol DOTA-REL-1, EVAL_PROTOCOL.md sha256 below) for the
     EXACT model version of the forecast, intact (its digest re-checks), evaluated on the wall clock (never a supplied
     --now), whose verdict is "eligible_for_owner_review" and whose threshold table passes every row; and
  2. the owner's explicit promotion flag names that same cohort: SCOUT_DOTA_GRADES_PROMOTED=<cohort id>. "1", "true" or
     any other value is not a promotion. Promotion is the owner's decision; nothing here sets the flag.
Anything else (no artifact, a corrupt or edited file, another model version, a failed or not-yet-evaluable verdict, the
flag alone, the artifact alone) gives the withheld answer below. Once both hold, the letter, stake and side come from the
shared policy.grade_offer, unchanged: the same cuts, break-evens and caps as every other sport.

The four live sports never read this module. It changes no shared number, so GRADE_POLICY_VERSION (stamped into every
Grade and into shadow-capture keys) is not bumped; Dota output carries its own POLICY id.
"""
import hashlib
import json
import math
import os
import time
from pathlib import Path

from . import payouts, policy

POLICY = "dota-gp-1"
PROTOCOL = "DOTA-REL-1"
PROTOCOL_SHA256 = "4e73480b22bbf935e904bb01712f739ed2ef309ec1633c66ef92b9be13c80c57"
ARTIFACT_SCHEMA = "dota-release-eval-1"
ELIGIBLE = "eligible_for_owner_review"
THRESHOLD_IDS = (1, 2, 3, 4, 5, 6)          # EVAL_PROTOCOL section 7: a look must carry all six, each passed
PROMOTE_ENV = "SCOUT_DOTA_GRADES_PROMOTED"
# Owner order 2026-12-11 ("Turn on grades"), after the DOTA-REL-1 look of 2026-12-11 04:34Z did NOT pass (rules 4 and 5): an
# explicit owner override. SCOUT_DOTA_GRADES_OWNER_ON=<the forecast's exact model_version> gives letters for that cohort with no
# release artifact; the decision is marked "override": "owner". Unset, empty or any other value: exactly the gate above.
OWNER_ENV = "SCOUT_DOTA_GRADES_OWNER_ON"
# The same model under a later name: {running version: the version the owner named}. The name hashes the engine's source text, so
# the memory-only change 030de81b2 (2026-12-12: digest streamed, feature keys shared, fit matrix filled in place) renamed the model
# and the letters the owner had ordered on ended on 2026-12-13 without a decision. Both versions give identical numbers (1,818
# artifacts, fits and distributions over six random histories, tests/test_dota_same_model_1217.py); owner 2026-12-17: "Dota is
# graded". Only a version proven number-identical may be added; a real model change needs the owner's own new switch value.
SAME_MODEL = {"dota-lane-2+f66c4a53a572": "dota-lane-2+9338c51d5391"}
MEMBER_LABEL = "Model estimate"
CARD_EXPLANATION = ("Dota predictions are being evaluated against upcoming match results. "
                    "Letter grades and stakes are not available yet.")
CHECK_S = 30.0
DISPLAY_MIN, DISPLAY_MAX = 0.001, 0.999     # a member chance is shown between 0.1% and 99.9% (never 0% / 100%)

# Amendment A1 (EVAL_AMENDMENT_C2.md): cohort c2 is evaluated per cell (platform, stat, scope, scored side). A letter for a c2
# forecast needs an intact A1 look artifact for the exact model version whose cell is the forecast's own cell (with the side
# the shared policy chose) and verdict eligible_for_owner_review, plus the same owner promotion flag. Other cells: withheld.
PROTOCOL_A1 = "DOTA-REL-1-A1"
A1_SHA256 = "99455890e218a2a87afd971190d4510dbf27e975fba8cdb5f4ddbf0632403c27"   # revision 2 (revision 1: bb95e05e...7105)
SETTLEMENT_SHA256 = "5d80b03646f7f0eb4a9117a379e84f5a7754406438eea524344abd925b7ef3ee"   # with A1 revision 2 (was 1f3c94cb...afc)
A1_SCHEMA = "dota-release-eval-a1"
A1_THRESHOLD_IDS = ("A3", "A4", "A5", "A6")
A1_MINIMUM_IDS = ("M1", "M2", "M3", "M4", "M5")

_cache = {"key": None, "doc": None, "t": 0.0}


def a1_digest(doc):
    body = {k: v for k, v in doc.items() if k != "digest"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str).encode()).hexdigest()


def cell_key(platform, stat, scope, side):
    return "|".join(str(x) for x in (platform, stat, scope, side))


def a1_problems(doc, model_version, cell):
    """-> [] when an A1 look artifact authorises a letter for this model version AND this exact cell, else the reasons."""
    if not isinstance(doc, dict):
        return ["no release evaluation"]
    out = []
    if doc.get("schema") != A1_SCHEMA or doc.get("protocol") != PROTOCOL_A1 or doc.get("protocol_sha256") != A1_SHA256             or doc.get("settlement_sha256") != SETTLEMENT_SHA256:
        out.append("evaluated under another protocol")
    try:
        if doc.get("digest") != a1_digest(doc):
            out.append("artifact digest does not match its contents")
    except (TypeError, ValueError):
        out.append("artifact digest does not match its contents")
    if doc.get("now_source") != "wall_clock":
        out.append("evaluated with a supplied clock")
    if not model_version or (doc.get("cohort") or {}).get("model_version") != model_version:
        out.append("evaluated model version differs from the forecast's")
    if not cell or doc.get("cell") != cell:
        out.append("release evaluation is for another platform / stat / scope / side")
    rows = doc.get("thresholds")
    mins = doc.get("coverage_minimums")
    if doc.get("kind") != "look" or doc.get("verdict") != ELIGIBLE or not isinstance(rows, list) or not isinstance(mins, list)             or sorted(r.get("id") for r in rows if isinstance(r, dict)) != list(A1_THRESHOLD_IDS)             or sorted(r.get("id") for r in mins if isinstance(r, dict)) != list(A1_MINIMUM_IDS)             or not all(isinstance(r, dict) and r.get("pass") is True for r in rows + mins):
        out.append("release evaluation has not passed")
    return list(dict.fromkeys(out))


def body_digest(doc):
    """sha256 of the artifact without its own "digest" field (sorted keys, compact): an edit anywhere breaks it."""
    body = {k: v for k, v in doc.items() if k != "digest"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def artifact_problems(doc, model_version):
    """-> [] when the artifact authorises a letter for model_version, else the reasons (owner tools only)."""
    if not isinstance(doc, dict):
        return ["no release evaluation"]
    out = []
    if doc.get("schema") != ARTIFACT_SCHEMA:
        out.append("not a Dota release evaluation")
    if doc.get("protocol") != PROTOCOL or doc.get("protocol_sha256") != PROTOCOL_SHA256:
        out.append("evaluated under another protocol")
    try:
        if doc.get("digest") != body_digest(doc):
            out.append("artifact digest does not match its contents")
    except (TypeError, ValueError):
        out.append("artifact digest does not match its contents")
    if doc.get("now_source") != "wall_clock":
        out.append("evaluated with a supplied clock")
    cohort = doc.get("cohort") or {}
    if not model_version or cohort.get("model_version") != model_version:
        out.append("evaluated model version differs from the forecast's")
    rows = doc.get("thresholds")
    if doc.get("kind") != "look" or doc.get("verdict") != ELIGIBLE or not isinstance(rows, list)             or sorted(r.get("id") for r in rows if isinstance(r, dict)) != list(THRESHOLD_IDS)             or not all(isinstance(r, dict) and r.get("pass") is True for r in rows):
        out.append("release evaluation has not passed")
    return list(dict.fromkeys(out))


def promotion_problems(doc, env=None):
    flag = (os.environ if env is None else env).get(PROMOTE_ENV, "").strip()
    cohort = ((doc or {}).get("cohort") or {}).get("id") if isinstance(doc, dict) else None
    if not flag:
        return ["owner has not promoted Dota letters"]
    if not cohort or flag != cohort:
        return ["owner promotion names another cohort"]
    return []


def owner_override(model_version, env=None):
    """True only when SCOUT_DOTA_GRADES_OWNER_ON names this exact, non-empty model version, or the version this one is proven
    number-identical to (SAME_MODEL)."""
    flag = (os.environ if env is None else env).get(OWNER_ENV, "").strip()
    return bool(flag) and bool(model_version) and flag in (str(model_version), SAME_MODEL.get(str(model_version)))


GA_OVERRIDE = "ga-1"


def ga_open(env=None):
    """ga-1 (owner 2026-12-21 "grade any sport, any prop ... nothing is locked", LETTERS ONLY): a Dota letter for ANY model
    version and any cell the base policy (owner override, DOTA-REL-1 / A1 artifact) does not letter - at 0U and never
    slip_ok. SCOUT_DOTA_GRADES_OPEN=0 (or GRADE_ALL_OPEN=0) restores dota-gp-1 exactly. The letter comes from the shared policy
    on the model's own chance; a row the base policy letters keeps its letter, stake and slip_ok unchanged."""
    from .open_grades import is_open
    return is_open("SCOUT_DOTA_GRADES_OPEN", env)


def status(doc, model_version, env=None):
    """{"letters": bool, "reasons": [...]} - both the artifact and the owner flag are required (or the owner override). ga-1:
    only when that base answer is no letter, an open SCOUT_DOTA_GRADES_OPEN letters it (override "ga-1": 0U, no slip)."""
    st = _base_status(doc, model_version, env)
    if not st["letters"] and model_version and ga_open(env):
        return {"policy": POLICY, "letters": True, "reasons": [], "override": GA_OVERRIDE}
    return st


def _base_status(doc, model_version, env=None):
    if owner_override(model_version, env):
        return {"policy": POLICY, "letters": True, "reasons": [], "override": "owner"}
    reasons = artifact_problems(doc, model_version) + promotion_problems(doc, env)
    return {"policy": POLICY, "letters": not reasons, "reasons": reasons}


def load(path):
    """The release artifact at `path` (supplied by the caller: this package knows no data folder), or None when missing or
    unreadable. Re-read when the file changes; checked at most every CHECK_S seconds."""
    if not path:
        return None
    now = time.time()
    p = Path(path)
    try:
        key = (str(p), p.stat().st_mtime_ns, p.stat().st_size)
    except OSError:
        key = (str(p), None, None)
    if key == _cache["key"] and now - _cache["t"] < CHECK_S:
        return _cache["doc"]
    doc = None
    if key[1] is not None and key[2] <= 8 * 1024 * 1024:
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = None
    _cache.update(key=key, doc=doc if isinstance(doc, dict) else None, t=now)
    return _cache["doc"]


def display_chance(p):
    """The chance a member sees (0.1%..99.9%). Display only: release scoring and the letter path use the unclamped value."""
    return min(DISPLAY_MAX, max(DISPLAY_MIN, float(p)))


def _decided(p_over, p_under, p_push):
    for v in (p_over, p_under, p_push):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1:
            raise ValueError("chances must be finite numbers between 0 and 1")
    if abs(p_over + p_under + p_push - 1) > 1e-6:
        raise ValueError("chances must sum to 1")
    d = p_over + p_under
    return (None, None) if d <= 0 else (p_over / d, p_under / d)


def grade(p_over, p_under, p_push, offered_sides, book, model_version, artifact=None, env=None,
          variant=payouts.STANDARD_VARIANT, flags=(), cell=None):
    """One Dota offer. p_* are the engine's chances conditional on every scoped map being played (P(void) is separate).

    The shown chance of a side is P(side) / (P(over) + P(under)), the chance given a decided result, for OFFERED sides
    only: an unoffered side has no chance at all. Withheld: no letter, no stake, no chosen side (a one-sided line's chance
    is information, never a pick), slip_ok False, label "Model estimate"."""
    sides = tuple(s for s in ("over", "under") if s in (offered_sides or ()))
    po, pu = _decided(p_over, p_under, p_push)
    chances = {s: (po if s == "over" else pu) for s in sides}
    if owner_override(model_version, env):
        st = {"policy": POLICY, "letters": True, "reasons": [], "override": "owner"}
    elif isinstance(artifact, dict) and artifact.get("schema") == A1_SCHEMA:
        # cohort c2 (amendment A1): the cell is (platform, stat, scope) of the offer plus the side the shared policy chooses
        st = {"policy": POLICY, "letters": False, "reasons": []}
        if sides and po is not None and cell:
            chosen = policy.grade_offer(po, pu, sides, book, variant=variant, flags=flags)["chosen_side"]
            reasons = a1_problems(artifact, model_version, cell_key(*cell, chosen)) + promotion_problems(artifact, env)
            st = {"policy": POLICY, "letters": not reasons, "reasons": reasons}
        else:
            st["reasons"] = ["no cell for an amendment A1 evaluation"]
    else:
        st = status(artifact, model_version, env)       # base first, the ga-1 fallback inside (one seam for both)
    if not st["letters"] and model_version and ga_open(env):
        st = {"policy": POLICY, "letters": True, "reasons": [], "override": GA_OVERRIDE}   # ga-1: letter only (below)
    base = {"policy": POLICY, "model_version": model_version, "offered_sides": list(sides), "chances": chances,
            "label": MEMBER_LABEL, "explanation": CARD_EXPLANATION, "letter": None, "stake_units": 0.0,
            "slip_ok": False, "chosen_side": None, "chosen_p": None, "letters": False}
    if not st["letters"] or not sides or po is None:
        return {**base, "withheld": st["reasons"] or ["no decided chance"]}
    g = policy.grade_offer(po, pu, sides, book, variant=variant, flags=flags)
    gr = g["grade"]
    letter = gr.letter if gr is not None else None
    ga = st.get("override") == GA_OVERRIDE        # ga-1 opened: the letter and chance only - 0U, never a slip leg
    return {**base, **({"override": st["override"]} if st.get("override") else {}), **({"ga": GA_OVERRIDE} if ga else {}),
            "letters": True, "withheld": [], "chosen_side": g["chosen_side"], "chosen_p": g["chosen_p"],
            "letter": letter, "stake_units": 0.0 if ga else gr.stake_units if gr is not None else 0.0,
            "slip_ok": letter is not None and not ga, "label": g["label"] if letter is not None else MEMBER_LABEL,
            "reasons": list(gr.reasons) if gr is not None else [], "shared_policy": g["policy"]}


def settlement_status(platform, **kw):
    """dota-grades-on-1211: one Dota slip leg's settlement by the release check's own rules (gradecore.dota_settlement.status,
    unchanged), so member code reaches it through this policy boundary (dota_estimates) and never imports gradecore core itself."""
    from . import dota_settlement
    return dota_settlement.status(platform, **kw)
