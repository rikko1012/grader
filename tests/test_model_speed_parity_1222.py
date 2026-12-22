"""Parity and cache-safety tests for Tier-2 model hot-path speedups (2026-12-22):
- perf.hs_pmf / hs_probs LRU cache isolation and exact numerical parity
- lol.lpf1_live.MixNB cached CDF reuse across probs() + quantile() calls
- sports.model.forward.pmf_from_row(fitted=...) bit-identical parity
"""
import numpy as np
import pytest

import perf
from lol import lpf1_live
from sports.model import forward, study


def test_hs_pmf_cache_hit_and_mutation_isolation():
    perf._hs_pmf_items.cache_clear()
    pmf1 = perf.hs_pmf(32.5, "12", 0.48)
    info1 = perf._hs_pmf_items.cache_info()
    assert info1.misses == 1 and info1.hits == 0

    # Mutating returned dict must not pollute the cache
    pmf1[0] = -999.0
    pmf2 = perf.hs_pmf(32.5, "12", 0.48)
    info2 = perf._hs_pmf_items.cache_info()
    assert info2.hits == 1
    assert pmf2[0] != -999.0
    assert abs(sum(pmf2.values()) - 1.0) < 1e-12

    # hs_probs reuses the same cached tuple
    o, u, p = perf.hs_probs(32.5, "12", 0.48, 15.5)
    info3 = perf._hs_pmf_items.cache_info()
    assert info3.hits == 2
    assert abs(o + u + p - 1.0) < 1e-12
    assert p == 0.0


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


def test_pmf_from_row_fitted_is_bit_identical():
    import json
    from pathlib import Path

    art = forward.load_artifact("nfl")
    if art is None:
        pytest.skip("nfl artifact not present")
    fixture = Path(__file__).resolve().parents[1] / "sports" / "tests" / "fixtures" / "nfl_fb_row_juszczyk.json"
    row = dict(json.loads(fixture.read_text(encoding="utf-8")), position="RB")
    mk = "rec_yds"
    am = art["markets"][mk]
    p_cold, mu_cold = forward.pmf_from_row(am, row, mk, "nfl")
    f = study.from_config(am)
    p_warm, mu_warm = forward.pmf_from_row(am, row, mk, "nfl", fitted=f)
    assert mu_cold == mu_warm
    assert np.array_equal(p_cold, p_warm)
