"""pa-1b: NFL projections and chances corrected with how far sm-1's own gap from the line has actually held up.

sm-1 projects from a player's own past games. At real PrizePicks / Underdog lines (2026-10-25 .. 12-14, 4,889 settled props, 114 games) it missed
by more than the line itself on every yardage and rushing stat, because the line already knows this week's role. Per stat:

    projection' = line + w x (sm-1 projection - line)
    logit P'(Over | no push) = v x logit P(Over | no push)     both without an intercept: the favoured side never changes at a quote

w, v: fitted on those props, shrunk toward 0.5 (50 props / precision 10), kept in [0, 1]; v at least V_MIN so a stat with no signal still reads
as a Lean just above 50%. Week-by-week replay (4,288 props, 101 games): average miss 12.96 -> 12.08 (line 11.94), log loss 0.779 -> 0.693;
pass_yds 69.2 -> 58.2 yards, rush_yds 19.7 -> 18.0, rush_att 3.32 -> 2.90, rec 1.39 -> 1.34, rec_yds 18.7 -> 18.4. The no-intercept form was
chosen after a first version (with an intercept) changed sides and lost them: a second look at the same games, so it needs forward
confirmation. Protocol and scripts: cs2_scout_ops/logs/props_1202/conf1216 (PROTOCOL_PA1.md, pa.py, pb.py).

The stored sm-1 forecast never changes. Every safety hold (board_view.quote_x: ratio, role, certain) still reads the RAW projection and chance.
Switch: on (owner 2026-12-16); SPORTS_NFL_PA1=0 turns it off and every output is byte-identical to before.
"""
import math
import os

VERSION = "pa-1b"
FITTED_THROUGH = "2026-12-14"
V_MIN = 0.02                                             # never a flat 50.0%: the side stays readable
CLIP = 1e-3                                              # as tested
W = {"pass_yds": 0.01, "rec": 0.43, "rec_yds": 0.57, "rush_att": 0.13, "rush_yds": 0.30}
V = {"pass_yds": 0.00, "rec": 0.27, "rec_yds": 0.15, "rush_att": 0.02, "rush_yds": 0.00}
BOARDS = ("prizepicks", "underdog")
MAIN_VARIANTS = (None, "", "standard", "balanced", "main")


def on(league, stat=None, model="sm-1"):
    return (league == "nfl" and model == "sm-1" and (stat is None or stat in W)
            and os.environ.get("SPORTS_NFL_PA1", "1").strip().lower() not in ("0", "false", "no", "off"))


def order_on():
    """SPORTS service: SCOUT_LINE_ORDER_1231=1 (off until the owner decides: it moves printed chances). A line BETWEEN two main lines is
    scaled like the main lines themselves, v x its own log-odds. Tied to the nearest main line it kept its whole raw step from there, so
    next to the other main line Under 50.5 could print less than Under 49.5. Scaled, the corrected chances follow the raw ones: Over never
    rises and Under never falls as the line goes up, and at each main line both rules give the same number. Outside the main lines
    nothing changes."""
    return os.environ.get("SCOUT_LINE_ORDER_1231", "0").strip() == "1"


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _logit(po, pu):
    if not all(_num(x) and 0 <= x <= 1 for x in (po, pu)) or po + pu <= 0:
        return None
    ps = min(max(po / (po + pu), CLIP), 1 - CLIP)
    return math.log(ps / (1 - ps))


def is_main(q):
    """The lines the replay scored: a standard PrizePicks / Underdog line."""
    return q.get("platform") in BOARDS and q.get("variant") in MAIN_VARIANTS


def refs(stat, quotes, view):
    """[(line, raw logit)] of the row's main lines. view(q) -> (po, pu, mu, model, ...) or None (snapshots.scout_view)."""
    out = []
    for q in quotes:
        v = view(q) if is_main(q) and _num(q.get("line")) else None
        lg = _logit(v[0], v[1]) if v and on("nfl", stat, v[3] or "sm-1") else None
        if lg is not None:
            out.append((float(q["line"]), lg))
    return sorted(set(out))


def adjust(stat, po, pu, pp, mu, line, main, ref):
    """The corrected chance dict (cal.adjust's shape, plus "mu" / "mu0") at one quote, or None when an input is missing.
    A main line is corrected exactly as tested. Any other line (alternate, rung, book) moves with its nearest main line - the
    same log-odds shift and the same projection - and carries "calfb": it was not tested, so it keeps no letter. A stat whose
    chances carried no signal (V below V_MIN) carries "calfb" too: side and projection stay, no letter and no stake."""
    lg = _logit(po, pu) if stat in W else None
    if lg is None or not _num(line):
        return None
    pp = float(pp) if _num(pp) and 0 <= pp < 1 else 0.0
    v, a, why = max(V[stat], V_MIN), float(line), None
    main = main or any(r[0] == a for r in ref)            # any app or book at a main line's number: the same tested prop
    if not main:
        why = "not-a-main-line"
        near = min(ref, key=lambda r: (abs(r[0] - a), r[0])) if ref else None
        if near and not (order_on() and min(r[0] for r in ref) < a < max(r[0] for r in ref)):
            a, lg = near[0], lg - (1 - v) * near[1]
        else:
            lg *= v
    else:
        lg *= v
    if V[stat] <= V_MIN:
        why = "no-signal"
    q = 1 / (1 + math.exp(-lg))
    out = {"po": round((1 - pp) * q, 6), "pu": round((1 - pp) * (1 - q), 6), "pp": round(pp, 6),
           "raw": [round(float(po), 6), round(float(pu), 6), round(pp, 6)], "v": f"{VERSION}:{FITTED_THROUGH}", "mode": "L", "src": "default"}
    if why:
        out["calfb"] = f"{VERSION}:{why}"
    if _num(mu):
        out["mu"], out["mu0"] = round(max(0.0, a + W[stat] * (mu - a)), 4), round(float(mu), 4)
    return out


def contradicts(ca, side, line):
    """True when the corrected projection is not on `side` of this line: no side there (never true on a main line)."""
    mu = (ca or {}).get("mu")
    return mu is not None and (mu <= line if side == "over" else mu >= line if side == "under" else False)
