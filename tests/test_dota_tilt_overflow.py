"""tilt_to_mean: exponents normalised by their maximum (log-sum-exp). FACTS 2026-12-03 section F: the old form raised
OverflowError for t < 0 on a support wider than ~35 counts (synthetic-line path, DEV-1 E-S distributions)."""
import math

from dota_projection_fit import tilt_to_mean


def _old(pmf, target):
    """The pre-fix implementation, kept here only as the reference for narrow supports."""
    keys = sorted(pmf)
    def mean(t):
        w = [pmf[k]*math.exp(t*(k-keys[-1])) for k in keys]
        return sum(k*x for k, x in zip(keys, w))/sum(w), w
    if target <= keys[0] or target >= keys[-1]:
        return pmf
    lo, hi = -20.0, 20.0
    for _ in range(100):
        mid = (lo+hi)/2
        if mean(mid)[0] < target: lo = mid
        else: hi = mid
    w = mean((lo+hi)/2)[1]; total = sum(w)
    return {k: x/total for k, x in zip(keys, w) if x/total > 0}


def test_wide_support_no_longer_overflows():
    pmf = {k: 1/100 for k in range(100)}
    try:
        _old(pmf, 5.0)
        raise AssertionError('reference should overflow on this support')
    except OverflowError:
        pass
    out = tilt_to_mean(pmf, 5.0)
    assert abs(sum(out.values())-1) < 1e-9
    assert abs(sum(k*p for k, p in out.items())-5.0) < 1e-6


def test_narrow_support_matches_previous_output():
    pmfs = [{k: math.exp(-6)*6**k/math.factorial(k) for k in range(25)},
            {0: .1, 1: .2, 2: .4, 3: .2, 4: .1},
            {k: (k+1)/sum(range(1, 31)) for k in range(30)}]
    for pmf in pmfs:
        total = sum(pmf.values()); pmf = {k: p/total for k, p in pmf.items()}
        mu = sum(k*p for k, p in pmf.items())
        for target in (mu*.6, mu*.95, mu, mu*1.2):
            a, b = _old(pmf, target), tilt_to_mean(pmf, target)
            assert a.keys() == b.keys()
            assert max(abs(a[k]-b[k]) for k in a) < 1e-12


def test_target_outside_support_returns_pmf_unchanged():
    pmf = {2: .5, 3: .5}
    assert tilt_to_mean(pmf, 1) is pmf and tilt_to_mean(pmf, 3) is pmf
