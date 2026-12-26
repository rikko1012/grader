"""px-1: tennis / soccer estimates corrected with how far the model's own gap from the line has actually held up.

    projection' = line + w x (projection - line)        logit P'(Over | no push) = v x logit P(Over | no push)

No intercept: the favoured side never changes. One (w, v) per sport | stat | scope, and only the groups that passed the frozen
day-by-day test on settled PrizePicks / Underdog props (cs2_scout_ops/logs/props_1202/conf1216/PROTOCOL_PX1.md, 2026-11-18 .. 12-16):
miss or log loss better with a match-clustered 95% interval, and neither worse. Every other group, alternate lines whose payout
is not published, and every other model keep their numbers. v at or under NO_SIGNAL: Lean, no stake.

px-2 (Dec 23, 2026): the chance alone (w = 1) of two soccer stats of the component model, on PrizePicks' standard lines with both sides
offered: outfield fantasy score and shots assisted. Lines members see (under 85%): 370 before Dec 1 fitted v = 0.06, so 0.44 is a mild
choice; Dec 1-20, 638 lines in 132 games: said 61.0%, won 54.4%, prints 55.1%, log loss better by 17.1 +-8.4 thousandths. The two were
picked after December was seen by stat; the same v for four more stats was refused. EXPANSION_PX2=0 turns this part off.

Read by the member app only. The stored forecast, its id, its review and the PG-04F control stay raw, and the expansion-reliability-1
holds are decided on the raw chance. EXPANSION_PX1=0 turns it off.
"""
import math
import os

from . import expansion_reliability as reliability

VERSION = "px-1"
NO_SIGNAL = 0.05
V_MIN = 0.02
CLIP = 1e-3
WV = {
    ("tennis", "games_won", "set1"): (0.17, 0.28),
    ("tennis", "sets_won", "full_game"): (0.56, 0.27),
    ("tennis", "games_played", "full_game"): (0.15, 0.00),
    ("tennis", "games_played", "set1"): (0.58, 0.59),
    ("soccer", "passes_attempted", "full_game"): (0.29, 0.22),
    ("soccer", "saves", "full_game"): (0.09, 0.19),
    ("soccer", "tackles", "full_game"): (0.77, 0.83),
    ("soccer", "attempted_dribbles", "full_game"): (0.63, 0.58),
}
VERSION_PARTS = "px-2"
WV_PARTS = {
    ("soccer", "fantasy_outfield", "full_game"): (1.0, 0.44),
    ("soccer", "shots_assisted", "full_game"): (1.0, 0.44),
}
NO_SIGNAL_TEXT = "Stake 0U · Grader has no edge on this stat"


def enabled():
    return os.environ.get("EXPANSION_PX1", "1").strip().lower() not in ("0", "false", "off", "no")


def parts_enabled():
    return enabled() and os.environ.get("EXPANSION_PX2", "1").strip().lower() not in ("0", "false", "off", "no")


def _rule(f, line_type, two_sided):
    """(w, v, version) of the correction that fits this forecast's model, stat, period and line, or None."""
    key, model = (f.get("sport"), f.get("stat"), f.get("scope")), f.get("model_version")
    if key in WV and model == reliability.COUNT:
        return (*WV[key], VERSION)
    if (key in WV_PARTS and model == reliability.COMPONENTS and parts_enabled() and f.get("platform") == "prizepicks"
            and line_type == "standard" and two_sided):
        return (*WV_PARTS[key], VERSION_PARTS)
    return None


def correct(f, regrade, line_type=None, two_sided=False):
    """A corrected copy of one validated forecast, or f itself. regrade(p_side) -> the policy's letter at the corrected chance;
    the letter only ever goes down. line_type, two_sided: the offer's own, needed by px-2 only."""
    rule = _rule(f, line_type, two_sided) if enabled() else None
    if (rule is None or f.get("px")
            or f.get("letter_basis") == "chance_payout_unknown" or reliability.protected(f) or reliability.applies(f)):
        return f
    w, v, version = rule
    push, live = f["p_push"], f["p_over"] + f["p_under"]
    ps = min(max(f["p_over"] / live, CLIP), 1 - CLIP)
    q = 1 / (1 + math.exp(-max(v, V_MIN) * math.log(ps / (1 - ps))))
    side = q if f["side"] == "over" else 1 - q
    line, mean = float(f["line"]), float(f["projection"])
    new = f["projection"] if w == 1 else max(0.0, line + w * (mean - line))
    out = {**f, "p_over": live * q, "p_under": live * (1 - q), "p_side": side, "projection": new, "px": version}
    # Preserve the pre-correction decision on this transient copy. Rechecking
    # only the compressed probability can expose the unavailable side again.
    missing = reliability.inverse(f)
    if missing:
        out["px_withheld_inverse"] = missing
    if w != 1 and isinstance(f.get("range80"), (list, tuple)):
        out["range80"] = [round(max(0.0, x + new - mean), 1) for x in f["range80"]]
    if f.get("grade"):
        # the side's chance only moves toward 50%: a Lean stays a Lean, and a letter is re-read at the lower chance
        from .expansion_cal_tier import _rank
        candidate = "Lean" if f["grade"] == "Lean" or v <= NO_SIGNAL or side >= f["p_side"] else regrade(side) or "Lean"
        out["grade"] = candidate if _rank(candidate) >= _rank(f["grade"]) else f["grade"]
        if v <= NO_SIGNAL:
            out["px_no_signal"] = True
    return out
