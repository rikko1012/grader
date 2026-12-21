"""cal-tier-1220 on tennis / soccer member rows: the shown chance per grade tier from the walk-forward-tested map
(gradecore/cal_tier.py; owner PDF 2026-12-20 "calibration comes first").

Applied AFTER px-1 (workspace_expansion._forecast): the map was fitted on the chance members saw - px-1's for its 8 groups, the raw
chance otherwise - on STANDARD lines only, so alternates / goblins / demons keep their numbers, and only on rows the reliability
hold shows (protocol v3). Only a sport whose test passed is served: on 2026-12-20 tennis and soccer both FAILED (v3, member-visible
rows), so both print as before unless the owner names them in CAL_TIER_1220_OWNER_ON. The favoured side never changes; the push mass is kept; the letter
is re-read by the policy's own rule at the shown chance and never goes above the stored letter (the stake follows the letter, so
it is never raised). The stored forecast, its id, its review and the PG-04F control stay raw; the reliability holds are decided
on the raw chance: a row the hold would withhold is skipped, and a mapped chance that would itself trip a hold (member_copy /
inverse read the shown copy) keeps the unmapped forecast, so the layer never creates a hold (review 2026-12-20 MAJOR 2: two
Underdog sets_played Unders 64.3% -> 65.9% were newly withheld). Off: CAL_TIER_1220 unset / "0", or CAL_TIER_1220_TENNIS=0 / CAL_TIER_1220_SOCCER=0 -> f itself.
auto-tune-1221 (gradecore/autotune.py): while the sports service's daily soccer / tennis version is live (AUTO_TUNE, pulled into
this process's auto_tune/remote.json every 10 min by auto_tune_web; a failed pull keeps the last good copy), it is the map used
here instead of cal-tier, with every guard above unchanged. Off (AUTO_TUNE=0 / AUTO_TUNE_SOCCER=0 / _TENNIS=0) -> as before.
"""
from gradecore import autotune, cal_tier

from . import expansion_reliability as reliability

LETTERS = ("A+", "A", "A-", "B+", "B")
STANDARD = (None, "", "standard")


def _rank(g):
    return LETTERS.index(g) if g in LETTERS else len(LETTERS)


def correct(f, regrade, variant=None):
    """A copy of one validated forecast with the shown chance, or f itself. regrade(p_side) -> the policy letter at that chance."""
    sport = f.get("sport")
    auto = autotune.live(sport)                         # auto-tune-1221: the daily self-fitted map (fitted on the post-px-1
    block = auto if auto is not None else cal_tier.live(sport)   # chance, standard lines) replaces cal-tier while live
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
    key = f"{f.get('stat')}|{f.get('scope')}"
    c_over = autotune.side_chance(sport, key, "over", po / live, block=auto) if auto is not None else None
    if c_over is not None:
        # review 2 (A): the shown chance here is also what later stake / hold code reads, so the daily map may only LOWER
        # the favoured side against the layer below it (cal-tier, else the forecast's own chance)
        ctb = cal_tier.live(sport)
        b_over = cal_tier.side_chance(sport, key, po / live, block=ctb) if ctb is not None else None
        b_over = po / live if b_over is None else b_over
        if autotune.no_higher((c_over, 1 - c_over, 0.0), (b_over, 1 - b_over, 0.0)) is None:
            c_over = None
    if c_over is None and auto is not None:
        # review 2: a market the daily map has no own table for keeps the layer below it (cal-tier, else the forecast)
        auto, block = None, cal_tier.live(sport)
        if block is None:
            return f
    if auto is None:
        c_over = cal_tier.side_chance(sport, key, po / live, block=block)
    if c_over is None:
        return f
    side = c_over if f.get("side") == "over" else 1 - c_over
    out = {**f, "p_over": live * c_over, "p_under": live * (1 - c_over), "p_side": side,
           "ct": autotune.tag(auto) if auto is not None else cal_tier.tag(),
           "ct_raw_p_side": f.get("p_side")}
    missing = reliability.inverse(f)
    if missing and "px_withheld_inverse" not in out:
        out["px_withheld_inverse"] = missing           # the pre-correction decision on an unavailable side stays (as px-1)
    if reliability.applies(out) or reliability.inverse(out) != missing:
        return f                                        # the map never creates a reliability hold the raw chance did not
    g = f.get("grade")
    if g:
        new = regrade(side) or "Lean"
        out["grade"] = "Lean" if g == "Lean" else (new if _rank(new) >= _rank(g) else g)
    return out
