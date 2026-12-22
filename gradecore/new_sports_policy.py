"""ns-gp-1: the grade gate for the seven hidden new sports (WNBA, CBB, CFB, MLB, NHL, Valorant, CoD). Fail closed.

Every new-sport offer gets: letter None, stake 0, slip_ok False, chosen side None, label "Model estimate" - UNLESS the
environment variable SCOUT_NEWSPORTS_EVAL_ARTIFACT names a release-evaluation artifact that
  1. names the registered protocol NS-REL-3 with its exact sha256 (gradecore/new_sports_protocol.py, frozen before any
     forward data is scored);
  2. is intact (its digest re-checks over the whole body), evaluated on the wall clock;
  3. names this offer's EXACT cohort - sport, platform, payout variant, stat (market) and scope (period) - and the exact
     model version AND model ARTIFACT_SHA256 the forecast was made with. One passing cohort never unlocks another;
  4. passes when re-derived: all threshold ids present and passed, at least 300 settled offers across at least 60 events
     (from the artifact's own counts), the event-clustered Brier-difference CI upper bound below 0, calibration in the
     >= 57% region within 5 points as the protocol defines it, Over and Under reported separately.
Anything malformed fails closed to withheld (never raises). Then the letter, stake and side come from the shared
policy.grade_offer, unchanged. There is no owner-override switch here (unlike dota_policy): member visibility is decided
separately by the owner through the per-sport board flags. Nothing in this module imports sports code.
grades-nhl-1220: NHL has a second path - gradecore/nhl_grades.py (switch SPORTS_NHL_GRADES) letters only the exact cohorts
in its walk-forward pass table (empty on 2026-12-20); anything else still needs NS-REL-3 above.
"""
import json
import math
import os
import time
from pathlib import Path

from . import autotune
from . import new_sports_protocol as protocol
from . import payouts, policy

POLICY = "ns-gp-1"
SPORTS = ("wnba", "cbb", "cfb", "mlb", "nhl", "valorant", "cod")
ARTIFACT_ENV = "SCOUT_NEWSPORTS_EVAL_ARTIFACT"
ARTIFACT_SCHEMA = protocol.ARTIFACT_SCHEMA
ELIGIBLE = protocol.ELIGIBLE
# protocol id -> sha256 of its frozen protocol. Registering one is a reviewed code change made BEFORE any scoring.
REGISTERED_PROTOCOLS = {protocol.PROTOCOL: protocol.PROTOCOL_SHA256}
MEMBER_LABEL = "Model estimate"
CARD_EXPLANATION = ("Predictions for this sport are being evaluated against upcoming results. "
                    "Letter grades and stakes are not available yet.")
CHECK_S = 30.0

_cache = {"key": None, "doc": None, "t": 0.0}
_by_path = {}                                           # str(path) -> (stat key, doc, read time); valcod-1220
body_digest = protocol.body_digest


def cohort(sport, platform, variant, stat, scope, model_version, model_artifact_sha256):
    return {"sport": sport, "platform": platform, "variant": variant, "stat": stat, "scope": scope,
            "model_version": model_version, "model_artifact_sha256": model_artifact_sha256}


def artifact_problems(doc, sport, model_version, *, platform=None, variant=payouts.STANDARD_VARIANT, stat=None, scope=None,
                      model_artifact_sha256=None):
    """-> [] when the artifact authorises letters for exactly this cohort, else the reasons. Never raises."""
    try:
        want = cohort(sport, platform, variant, stat, scope, model_version, model_artifact_sha256)
        out = []
        if sport not in SPORTS:
            out.append("evaluated cohort differs from the offer's")
        if isinstance(doc, dict) and isinstance(doc.get("protocol"), str) \
                and REGISTERED_PROTOCOLS.get(doc["protocol"]) != doc.get("protocol_sha256"):
            out.append("evaluation protocol is not registered")
        return list(dict.fromkeys(out + protocol.artifact_problems(doc, want)))
    except Exception:                                   # noqa: BLE001 - malformed input fails closed
        return ["malformed release evaluation"]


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
    # valcod-1220: one slot per path (Valorant / CoD name one artifact per cohort) and the caller gets its OWN read, never
    # whatever another thread just put in the shared slot. _cache keeps the last read for member.board's cache key; resetting
    # _cache (t=0.0, as tests do) still forces a re-read.
    hit = _by_path.get(str(p))
    if hit is not None and hit[0] == key and now - hit[2] < CHECK_S and _cache["t"]:
        _cache.update(key=key, doc=hit[1], t=hit[2])     # _cache always names the path just loaded
        return hit[1]
    doc = None
    if key[1] is not None and key[2] <= 8 * 1024 * 1024:
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = None
    doc = doc if isinstance(doc, dict) else None
    if len(_by_path) >= 64:
        _by_path.clear()
    _by_path[str(p)] = (key, doc, now)
    _cache.update(key=key, doc=doc, t=now)
    return doc


def nhl_board_key(env=None):
    """Member-board cache dependency for the NHL path of status()."""
    from . import nhl_grades
    return nhl_grades.board_key(env)


OPEN_REASON = "ga-1"


def status(sport, model_version, env=None, **cohort_kw):
    """The cohort's release decision. ga-1 (owner 2026-12-21 "grade any sport, any prop ... no ... thresholds", LETTERS
    ONLY): only when this base decision gives no letters, an open SCOUT_NEWSPORTS_OPEN letters the cohort with "open": "ga-1"
    - grade() then gives the shared policy's letter and chance at 0U, never slip_ok. A cohort the base decision letters is
    unchanged (its stake, slip_ok and NHL minimum). Rollback SCOUT_NEWSPORTS_OPEN=0 (or GRADE_ALL_OPEN=0) = fail closed."""
    env = os.environ if env is None else env
    st = _base_status(sport, model_version, env, **cohort_kw)
    if not st["letters"] and sport in SPORTS:
        from .open_grades import is_open
        if is_open("SCOUT_NEWSPORTS_OPEN", env):
            return {"policy": POLICY, "letters": True, "reasons": [], "open": OPEN_REASON}
    return st


def _base_status(sport, model_version, env, **cohort_kw):
    # grades-nhl-1220 >>> NHL: letters for markets that passed nhl-g-1220 (gradecore/nhl_grades.py; SPORTS_NHL_GRADES=0 = off)
    if sport == "nhl":
        from . import nhl_grades
        nhl = nhl_grades.status(model_version, env, **cohort_kw)
        if nhl is not None:
            return nhl
    # <<< grades-nhl-1220
    path = (env.get(ARTIFACT_ENV) or "").strip()
    if not path:
        return {"policy": POLICY, "letters": False, "reasons": ["no registered evaluation named"]}
    reasons = artifact_problems(load(path), sport, model_version, **cohort_kw)
    return {"policy": POLICY, "letters": not reasons, "reasons": reasons}


def _decided(p_over, p_under, p_push):
    for v in (p_over, p_under, p_push):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1:
            raise ValueError("chances must be finite numbers between 0 and 1")
    if abs(p_over + p_under + p_push - 1) > 1e-6:
        raise ValueError("chances must sum to 1")
    d = p_over + p_under
    return (None, None) if d <= 0 else (p_over / d, p_under / d)


def estimate_band(chance):
    """Describe an already checked forecast. No offer, release, stake or slip decision."""
    if type(chance) not in (int, float) or not 0.5 < chance < 1.0:
        return None
    return policy.letter_for(chance)


def grade(sport, p_over, p_under, p_push, offered_sides, book, model_version, env=None,
          variant=payouts.STANDARD_VARIANT, flags=(), *, stat=None, scope=None, model_artifact_sha256=None):
    """One new-sport offer. Chances shown are conditional on a decided result, for offered sides only. `book` is the
    platform; stat, scope and the forecast's model_artifact_sha256 complete the cohort (missing -> withheld)."""
    sides = tuple(s for s in ("over", "under") if s in (offered_sides or ()))
    po, pu = _decided(p_over, p_under, p_push)
    # auto-tune-1221 >>> the sports service's daily self-fitted map for this sport, line class AND this forecast's model
    # version / artifact (gradecore/autotune.py ns_key; AUTO_TUNE=0 / AUTO_TUNE_<SPORT>=0 / no own table = exactly as
    # before). review 3: it can only LOWER a grade. The policy grades the raw pair and the tuned pair; the tuned grade is used
    # only on the same side at a strictly LOWER chosen chance, with no larger stake, no letter where the raw grade had none
    # and no staked letter where it had a Lean, and never for a raw chosen chance at or above autotune.KEEP_ABOVE (single-
    # side offers included: the comparison is on the CHOSEN side). A higher tuned chance changes nothing members see: the
    # letter always matches the chosen chance members are shown (chosen_p), and "chances" stays the raw checked pair
    # (member._model_band compares it with the forecast, also after regate). The tuned pair and version ride in "auto_tune".
    tuned = None
    if po is not None:
        block = autotune.live(sport)
        three = autotune.adjust_three(sport, autotune.ns_key(stat, scope, model_version, model_artifact_sha256), p_over,
                                      p_under, p_push, block=block, cls=variant) if block is not None else None
        if three is not None and abs(sum(three) - 1) <= 1e-6:
            tpo, tpu = _decided(three[0], three[1], three[2])
            if tpo is not None:
                tuned = {"v": autotune.tag(block), "chances": {"over": tpo, "under": tpu},
                         "raw_chances": {"over": po, "under": pu}}
    # <<< auto-tune-1221
    chances = {s: (po if s == "over" else pu) for s in sides} if po is not None else {}
    st = status(sport, model_version, env, platform=book, variant=variant, stat=stat, scope=scope,
                model_artifact_sha256=model_artifact_sha256)
    base = {"policy": POLICY, "sport": sport, "model_version": model_version, "stat": stat, "scope": scope,
            "platform": book, "variant": variant, "offered_sides": list(sides),
            "chances": chances, "label": MEMBER_LABEL, "explanation": CARD_EXPLANATION, "letter": None,
            "stake_units": 0.0, "slip_ok": False, "chosen_side": None, "chosen_p": None, "letters": False}
    if tuned is not None:
        base["auto_tune"] = dict(tuned, chances={s: tuned["chances"][s] for s in sides},
                                 raw_chances={s: tuned["raw_chances"][s] for s in sides})
    if not st["letters"] or not sides or po is None:
        return {**base, "withheld": st["reasons"] or ["no decided chance"]}
    g = policy.grade_offer(po, pu, sides, book, variant=variant, flags=flags)
    if tuned is not None:                               # auto-tune-1221 review 3: the tuned grade only where it is LOWER
        gt = policy.grade_offer(tuned["chances"]["over"], tuned["chances"]["under"], sides, book, variant=variant,
                                flags=flags)
        if _lower_grade(g, gt):
            g = gt
    gr = g["grade"]
    letter = gr.letter if gr is not None else None
    stake, label = (gr.stake_units if gr is not None else 0.0), g["label"]
    # grades-nhl-1220 >>> below the tested band of a passing NHL market: Lean, 0U (the chance and side are unchanged)
    if st.get("min_chance") is not None and letter not in (None, policy.LEAN) and (g["chosen_p"] or 0) < st["min_chance"]:
        letter, stake, label = policy.LEAN, 0.0, f"{policy.LEAN} {g['chosen_side'].capitalize()}"
    # <<< grades-nhl-1220
    if st.get("open"):                  # ga-1 opened cohort: the letter and chance only - 0U, never a slip leg
        stake = 0.0
    return {**base, "letters": True, "withheld": [], "chosen_side": g["chosen_side"], "chosen_p": g["chosen_p"],
            **({"ga": st["open"]} if st.get("open") else {}),
            "letter": letter, "stake_units": stake, "slip_ok": letter is not None and not st.get("open"),
            "label": label if letter is not None else MEMBER_LABEL,
            "reasons": list(gr.reasons) if gr is not None else [], "shared_policy": g["policy"]}


def _lower_grade(g, gt):
    """auto-tune-1221 review 3: True when the tuned grade gt may replace the raw grade g - same chosen side, a strictly lower
    chosen chance, a raw chosen chance under autotune.KEEP_ABOVE, no larger stake, no letter where g had none and no
    staked letter where g had a Lean."""
    pr, pt = g.get("chosen_p"), gt.get("chosen_p")
    if g.get("chosen_side") is None or gt.get("chosen_side") != g.get("chosen_side") or pr is None or pt is None:
        return False
    if not pt < pr or pr >= autotune.KEEP_ABOVE - 1e-12:
        return False
    gr, grt = g.get("grade"), gt.get("grade")
    lr, lt = (gr.letter if gr is not None else None), (grt.letter if grt is not None else None)
    sr, stt = (gr.stake_units if gr is not None else 0.0), (grt.stake_units if grt is not None else 0.0)
    if stt > sr or (lr is None and lt is not None) or (lr == policy.LEAN and lt not in (None, policy.LEAN)):
        return False
    return True


def fit_revision(sport):
    """Opaque revision for member cache invalidation and validation races."""
    return autotune.tag(autotune.policy_block(sport))


def saved_fit_checker(sport):
    """Freeze one policy revision for a snapshot. Only withdraw stale decisions.
    No tables or adjusted probabilities are returned to the member service.
    """
    block = autotune.policy_block(sport)
    revision = autotune.tag(block)

    def current(policy_record, offer, forecast):
        saved = policy_record.get("auto_tune")
        if saved is not None:
            return bool(block and isinstance(saved, dict) and saved.get("v") == revision)
        if not block:
            return True
        key = autotune.ns_key(offer["stat"], offer["scope"], forecast["version"], forecast["artifact_sha256"])
        return autotune.adjust_three(sport, key, forecast.get("p_over"), forecast.get("p_under"),
                                     forecast.get("p_push"), block=block, cls=offer["variant"]) is None

    return current
