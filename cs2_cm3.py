"""cm-3 (Gemini, 2026-12-22): a last step on cm-2's CS2 chance for Maps 1-2. cm-2 makes the projection and the distribution; cm-3
changes only the printed chance, so letter and stake follow it.

    log-odds of the shown Over chance = a x (log-odds of cm-2's Over chance) + b

    headshots  a = 0.72538, b = 0              pulled toward 50%, never another side
    kills      a = 0.27042, b = -0.03991 + 0.34209 x (team's match win chance - 0.5)

LIVE is the table of what is on. Kills is off: on the 373 matches after its test window it won 3,457 of 6,446 lines where cm-2 alone
won 3,498 (MODEL_VERSIONS.md). Its numbers stay here; do not turn it on without a new fit, and with no match price its constant must
not apply. CS2_CM3=0 turns the whole step off, CS2_CM3_KILLS=1 would add kills. Both are read when a line is graded.

The grade's saved "dist" carries (a, b) as "log_odds", so every reader of that distribution at another line (line_chance, comparison,
research_cs2) prints the chance the card would print there. Standard library only."""
import math
import os

CM2, CM3 = "perf-cm2", "perf-cm3"
VERSIONS = (CM2, CM3)                            # the same projection and distribution: a reader of those accepts either name
SWITCH = "CS2_CM3"
LIVE = {"hs": True, "kills": False}
KILLS_SWITCH = "CS2_CM3_KILLS"
COEF = {"hs": (0.72538, 0.0, 0.0), "kills": (0.27042, -0.03991, 0.34209)}     # pull, constant, match price


def on(prop):
    if os.environ.get(SWITCH, "1").strip() == "0":
        return False
    if prop == "kills":
        return os.environ.get(KILLS_SWITCH, "1" if LIVE["kills"] else "0").strip() == "1"
    return LIVE.get(prop, False)


def version(prop):
    """The name a Maps 1-2 cm-2 projection of this stat is graded under."""
    return CM3 if on(prop) else CM2


def step(prop, price=None):
    """(a, b) for this stat. price: the team's match win chance, None without one."""
    a, b, w = COEF[prop]
    return a, b + w * ((float(price) - 0.5) if price is not None else 0.0)


def _logit(p):
    p = min(max(p, 1e-4), 1.0 - 1e-4)
    return math.log(p / (1.0 - p))


def _expit(z):
    return 1.0 / (1.0 + math.exp(-max(min(z, 20.0), -20.0)))


def apply(p_over, ab):
    """The shown Over chance from cm-2's (push left out)."""
    return p_over if not ab else _expit(ab[0] * _logit(p_over) + ab[1])


def undo(p_over, ab):
    """cm-2's Over chance that is shown as p_over."""
    return p_over if not ab else _expit((_logit(p_over) - ab[1]) / ab[0])


def shown(over, under, push, dist):
    """(over, under, push) of a saved distribution at a line, with that grade's own step on the part that is not a push."""
    ab, decided = (dist or {}).get("log_odds"), over + under
    if not ab or decided <= 0:
        return over, under, push
    o = decided * apply(over / decided, ab)
    return o, decided - o, push
