"""One rule for every grading update, in place of waiting periods (owner 2026-12-22: "whatever release gates you have up i need
you to GET RID OF THEM ALL"; the versions that did better on past results go on, the ones that did worse stay off).

A small sample counts for little; it no longer counts for nothing until a fixed number is reached:
    shrink(value, n, k)     value moved toward 0 (= what is live now) by n / (n + k)
    choose(on, gain, n)     on when the shrunk gain over the live version clears MARGIN, off again when it falls below 0
    widen(mean, ci, n)      an interval over n matches widened for a small n (Student t, and one unseen match the other way):
                            a few good matches are not an edge
gain is always "better is positive", per settled pick, against what members were shown. Standard library only.
"""
import math

VERSION = "auto-1"
K = 100                 # results that weigh as much as the version already live
MARGIN = 0.001          # a shrunk gain under this (log loss per pick) is no difference: stay with what is live
_T975 = (0.0, 12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228)


def _finite(*v):
    return all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in v)


def shrink(value, n, k=K):
    n = max(0.0, float(n))
    return float(value) * n / (n + k) if n else 0.0


def choose(on, gain, n, k=K, margin=MARGIN):
    """Is the update on after these results? on = it is live now. No usable result changes nothing."""
    if not _finite(gain, n) or n <= 0:
        return bool(on)
    g = shrink(gain, n, k)
    return g >= 0 if on else g > margin


def t975(df):
    """97.5% point of Student's t (within 0.1% from 3 up)."""
    df = int(df)
    if df < 1:
        return math.inf
    return _T975[df] if df < len(_T975) else 1.96 + 2.372 / df + 2.82 / df ** 2


def widen(mean, ci, n):
    """A match-clustered 95% bootstrap interval over n matches -> the same interval with the small-n correction, or None
    when there is none to correct (no interval, or a single match). mean is a difference from what is live (0 = no better).
    A run of nothing but wins has no spread to widen, so the interval also reaches at least as far as if one more match had
    gone the other way: three perfect matches do not pass, six can."""
    if not ci or len(ci) != 2 or not _finite(mean, n, *ci) or n < 2:
        return None
    f = t975(n - 1) / 1.96 * math.sqrt(n / (n - 1))
    unseen = t975(n - 1) * 2 * abs(mean) / (n + 1)
    lo, hi = sorted(mean + (x - mean) * f for x in ci)
    return [min(lo, mean - unseen), max(hi, mean + unseen)]
