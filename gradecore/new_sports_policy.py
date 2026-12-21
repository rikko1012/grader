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


def status(sport, model_version, env=None, **cohort_kw):
    env = os.environ if env is None else env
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
    # auto-tune-1221 >>> the sports service's daily self-fitted map for this sport and line class (gradecore/autotune.py;
    # AUTO_TUNE=0 / AUTO_TUNE_<SPORT>=0 / no own table for this market = exactly as before). review 2 (A): it may change only
    # the SHOWN chance and letter. The stake, the slip / Auto-build eligibility, the chosen side and chance and the NHL tested
    # minimum read the LOWER of the raw and the tuned favoured chance under the shared policy's own stake ceiling, so it never
    # raises units above the raw grade, never turns a Lean or a withheld row into a pick and never lifts a hold. A withheld
    # row keeps its raw (checked) chances in "chances" - the member model band (member._model_band) compares them with the
    # forecast - and carries the tuned ones beside them ("auto_tune").
    tuned = None
    if po is not None:
        block = autotune.live(sport)
        three = autotune.adjust_three(sport, f"{stat}|{scope}", p_over, p_under, p_push, block=block, cls=variant) \
            if block is not None else None
        if three is not None and abs(sum(three) - 1) <= 1e-6:
            tpo, tpu = _decided(three[0], three[1], three[2])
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
    gpo, gpu = po, pu                                   # the gate pair: raw, or tuned when it lowers the favoured side
    if tuned is not None:
        tpo, tpu = tuned["chances"]["over"], tuned["chances"]["under"]
        if (tpo if po >= pu else tpu) < (po if po >= pu else pu):
            gpo, gpu = tpo, tpu
    g = policy.grade_offer(gpo, gpu, sides, book, variant=variant, flags=flags)
    gr = g["grade"]
    letter = gr.letter if gr is not None else None
    stake, label = (gr.stake_units if gr is not None else 0.0), g["label"]
    # grades-nhl-1220 >>> below the tested band of a passing NHL market: Lean, 0U (the chance and side are unchanged)
    if st.get("min_chance") is not None and letter not in (None, policy.LEAN) and (g["chosen_p"] or 0) < st["min_chance"]:
        letter, stake, label = policy.LEAN, 0.0, f"{policy.LEAN} {g['chosen_side'].capitalize()}"
    # <<< grades-nhl-1220
    out = {**base, "letters": True, "withheld": [], "chosen_side": g["chosen_side"], "chosen_p": g["chosen_p"],
           "letter": letter, "stake_units": stake, "slip_ok": letter is not None,
           "label": label if letter is not None else MEMBER_LABEL,
           "reasons": list(gr.reasons) if gr is not None else [], "shared_policy": g["policy"]}
    # auto-tune-1221 >>> a released row shows the tuned chances; a staked letter may show the tuned letter (a higher one keeps
    # the gate's stake, Lean stays Lean, no letter stays no letter)
    if tuned is not None:
        out["chances"] = dict(base["auto_tune"]["chances"])
        if letter not in (None, policy.LEAN) and stake > 0:
            show = policy.grade_offer(tuned["chances"]["over"], tuned["chances"]["under"], sides, book, variant=variant,
                                      flags=flags)
            sg = show["grade"]
            if (sg is not None and sg.letter not in (None, policy.LEAN) and show["chosen_side"] == g["chosen_side"]
                    and not (st.get("min_chance") is not None and (show["chosen_p"] or 0) < st["min_chance"])):
                out.update(letter=sg.letter, label=show["label"])
    # <<< auto-tune-1221
    return out
