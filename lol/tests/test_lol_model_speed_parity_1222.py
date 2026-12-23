import numpy as np
import pytest
from lol import lpf1_live


def test_mixnb_caches_cdf_across_probs_and_quantiles(monkeypatch):
    calls = []
    orig = lpf1_live._nb_pmf_upto

    def spy(kmax, mu, size):
        calls.append(kmax)
        return orig(kmax, mu, size)

    monkeypatch.setattr(lpf1_live, "_nb_pmf_upto", spy)

    W = [0.6, 0.4]
    M = [5.2, 8.7]
    S = [4.0, 6.5]
    mix = lpf1_live.MixNB(W, M, S)

    # Whole line calls cdf(6) then cdf(5) -> should compute NB recursion only once (2 components)
    o, u, p = mix.probs(6.0)
    assert len(calls) == 2
    assert abs(o + u + p - 1.0) < 1e-12
    assert p > 0.0

    # Both quantiles (0.1 and 0.9) share one top-range computation (2 more calls, not 4)
    q10 = mix.quantile(0.1)
    q90 = mix.quantile(0.9)
    assert len(calls) == 4
    assert q10 <= q90

    # Subsequent cdf / probs within cached range trigger zero new NB recursions
    o2, u2, p2 = mix.probs(6.0)
    assert len(calls) == 4
    assert o2 == pytest.approx(o, abs=1e-12)
    assert u2 == pytest.approx(u, abs=1e-12)
    assert p2 == pytest.approx(p, abs=1e-12)
