"""ns-gp-1: the grade gate for the seven hidden new sports (WNBA, CBB, CFB, MLB, NHL, Valorant, CoD). Fail closed.

Every new-sport offer gets: letter None, stake 0, slip_ok False, chosen side None, label "Model estimate" - UNLESS the
environment variable SCOUT_NEWSPORTS_EVAL_ARTIFACT names a release-evaluation artifact that
  1. is a registered protocol: its (protocol, protocol_sha256) is listed in REGISTERED_PROTOCOLS below. The list is EMPTY:
     no new-sport evaluation protocol has been frozen yet, so no artifact can pass today;
  2. is intact (its digest re-checks over the whole body), evaluated on the wall clock;
  3. names this exact sport AND this exact model version (one version string such as ns-base-1 spans seven sports, so the
     gate is keyed on the pair);
  4. carries verdict "eligible_for_owner_review" with a non-empty threshold table where every row passed.
Then the letter, stake and side come from the shared policy.grade_offer, unchanged. There is no owner-override switch here
(unlike dota_policy): member visibility is decided separately by the owner through the per-sport board flags.
Nothing in this module imports sports code; the live sports never read it.
"""
import hashlib
import json
import math
import os
import time
from pathlib import Path

from . import payouts, policy

POLICY = "ns-gp-1"
SPORTS = ("wnba", "cbb", "cfb", "mlb", "nhl", "valorant", "cod")
ARTIFACT_ENV = "SCOUT_NEWSPORTS_EVAL_ARTIFACT"
ARTIFACT_SCHEMA = "ns-release-eval-1"
ELIGIBLE = "eligible_for_owner_review"
# protocol id -> sha256 of its frozen protocol text. Registering one is a reviewed code change made BEFORE any scoring.
REGISTERED_PROTOCOLS = {}
MEMBER_LABEL = "Model estimate"
CARD_EXPLANATION = ("Predictions for this sport are being evaluated against upcoming results. "
                    "Letter grades and stakes are not available yet.")
CHECK_S = 30.0

_cache = {"key": None, "doc": None, "t": 0.0}


def body_digest(doc):
    body = {k: v for k, v in doc.items() if k != "digest"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def artifact_problems(doc, sport, model_version):
    """-> [] when the artifact authorises letters for (sport, model_version), else the reasons."""
    if not isinstance(doc, dict):
        return ["no release evaluation"]
    out = []
    if doc.get("schema") != ARTIFACT_SCHEMA:
        out.append("not a new-sports release evaluation")
    proto = doc.get("protocol")
    if not proto or proto not in REGISTERED_PROTOCOLS or REGISTERED_PROTOCOLS[proto] != doc.get("protocol_sha256"):
        out.append("evaluation protocol is not registered")
    try:
        if doc.get("digest") != body_digest(doc):
            out.append("artifact digest does not match its contents")
    except (TypeError, ValueError):
        out.append("artifact digest does not match its contents")
    if doc.get("now_source") != "wall_clock":
        out.append("evaluated with a supplied clock")
    cohort = doc.get("cohort") or {}
    if sport not in SPORTS or cohort.get("sport") != sport:
        out.append("evaluated sport differs from the offer's")
    if not model_version or cohort.get("model_version") != model_version:
        out.append("evaluated model version differs from the forecast's")
    rows = doc.get("thresholds")
    if doc.get("kind") != "look" or doc.get("verdict") != ELIGIBLE or not isinstance(rows, list) or not rows \
            or not all(isinstance(r, dict) and r.get("pass") is True for r in rows):
        out.append("release evaluation has not passed")
    return list(dict.fromkeys(out))


def load(path):
    """The artifact at `path`, or None when missing / unreadable / over 8 MB. Re-read at most every CHECK_S seconds."""
    if not path:
        return None
    now = time.time()
    p = Path(path)
    try:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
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


def status(sport, model_version, env=None):
    env = os.environ if env is None else env
    path = (env.get(ARTIFACT_ENV) or "").strip()
    if not path:
        return {"policy": POLICY, "letters": False, "reasons": ["no registered evaluation named"]}
    reasons = artifact_problems(load(path), sport, model_version)
    return {"policy": POLICY, "letters": not reasons, "reasons": reasons}


def _decided(p_over, p_under, p_push):
    for v in (p_over, p_under, p_push):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1:
            raise ValueError("chances must be finite numbers between 0 and 1")
    if abs(p_over + p_under + p_push - 1) > 1e-6:
        raise ValueError("chances must sum to 1")
    d = p_over + p_under
    return (None, None) if d <= 0 else (p_over / d, p_under / d)


def grade(sport, p_over, p_under, p_push, offered_sides, book, model_version, env=None,
          variant=payouts.STANDARD_VARIANT, flags=()):
    """One new-sport offer. Chances shown are conditional on a decided result, for offered sides only."""
    sides = tuple(s for s in ("over", "under") if s in (offered_sides or ()))
    po, pu = _decided(p_over, p_under, p_push)
    chances = {s: (po if s == "over" else pu) for s in sides} if po is not None else {}
    st = status(sport, model_version, env)
    base = {"policy": POLICY, "sport": sport, "model_version": model_version, "offered_sides": list(sides),
            "chances": chances, "label": MEMBER_LABEL, "explanation": CARD_EXPLANATION, "letter": None,
            "stake_units": 0.0, "slip_ok": False, "chosen_side": None, "chosen_p": None, "letters": False}
    if not st["letters"] or not sides or po is None:
        return {**base, "withheld": st["reasons"] or ["no decided chance"]}
    g = policy.grade_offer(po, pu, sides, book, variant=variant, flags=flags)
    gr = g["grade"]
    letter = gr.letter if gr is not None else None
    return {**base, "letters": True, "withheld": [], "chosen_side": g["chosen_side"], "chosen_p": g["chosen_p"],
            "letter": letter, "stake_units": gr.stake_units if gr is not None else 0.0, "slip_ok": letter is not None,
            "label": g["label"] if letter is not None else MEMBER_LABEL,
            "reasons": list(gr.reasons) if gr is not None else [], "shared_policy": g["policy"]}
