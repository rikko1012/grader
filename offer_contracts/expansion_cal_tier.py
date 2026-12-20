"""cal-tier-1220 on tennis / soccer member rows: the shown chance per grade tier from the walk-forward-tested map
(gradecore/cal_tier.py; owner PDF 2026-12-20 "calibration comes first").

Applied AFTER px-1 (workspace_expansion._forecast): the map was fitted on the chance members saw - px-1's for its 8 groups, the raw
chance otherwise - on STANDARD lines only, so alternates / goblins / demons keep their numbers. Only a sport whose test passed is
served (tennis on 2026-12-20; soccer failed and prints as before). The favoured side never changes; the push mass is kept; the letter
is re-read by the policy's own rule at the shown chance and never goes above the stored letter (the stake follows the letter, so
it is never raised). The stored forecast, its id, its review and the PG-04F control stay raw; the reliability holds are decided
on the raw chance. Off: CAL_TIER_1220 unset / "0", or CAL_TIER_1220_TENNIS=0 / CAL_TIER_1220_SOCCER=0 -> f itself.
"""
from gradecore import cal_tier

from . import expansion_reliability as reliability

LETTERS = ("A+", "A", "A-", "B+", "B")
STANDARD = (None, "", "standard")


def _rank(g):
    return LETTERS.index(g) if g in LETTERS else len(LETTERS)


def correct(f, regrade, variant=None):
    """A copy of one validated forecast with the shown chance, or f itself. regrade(p_side) -> the policy letter at that chance."""
    sport = f.get("sport")
    block = cal_tier.live(sport)
    if (block is None or f.get("ct") or variant not in STANDARD or f.get("letter_basis") == "chance_payout_unknown"
            or reliability.protected(f) or reliability.applies(f)):
        return f
    try:
        po, pu = float(f["p_over"]), float(f["p_under"])
    except (KeyError, TypeError, ValueError):
        return f
    live = po + pu
    if live <= 0:
        return f
    c_over = cal_tier.side_chance(sport, f"{f.get('stat')}|{f.get('scope')}", po / live, block=block)
    if c_over is None:
        return f
    side = c_over if f.get("side") == "over" else 1 - c_over
    out = {**f, "p_over": live * c_over, "p_under": live * (1 - c_over), "p_side": side, "ct": cal_tier.tag(),
           "ct_raw_p_side": f.get("p_side")}
    missing = reliability.inverse(f)
    if missing and "px_withheld_inverse" not in out:
        out["px_withheld_inverse"] = missing           # the pre-correction decision on an unavailable side stays (as px-1)
    g = f.get("grade")
    if g:
        new = regrade(side) or "Lean"
        out["grade"] = "Lean" if g == "Lean" else (new if _rank(new) >= _rank(g) else g)
    return out
