"""Parity and cache-safety tests for Tier-2 model hot-path speedups (2026-12-22):
- perf.hs_pmf / hs_probs: the 2026-12-22 LRU cache was REMOVED again the same day (repair-1222). perf.py is one of the files
  hashed into the CS2 model tag (picklog._model_version), so the cache edit silently moved the live tag from 3983c08dbc to
  c6bc5b6cd7. perf.py is back to the reviewed bytes; the test below keeps only the behaviour checks (no cache to inspect).
- lol.lpf1_live.MixNB cached CDF reuse across probs() + quantile() calls
- sports.model.forward.pmf_from_row(fitted=...) bit-identical parity
"""
import numpy as np
import pytest

import perf
from lol import lpf1_live
from sports.model import forward, study


def test_hs_pmf_returns_an_independent_distribution_each_call():
    assert not hasattr(perf, "_hs_pmf_items")          # no process-wide cache inside a model-tag file
    pmf1 = perf.hs_pmf(32.5, "12", 0.48)
    assert abs(sum(pmf1.values()) - 1.0) < 1e-12

    # Changing a returned dict must not change the next answer
    pmf1[0] = -999.0
    pmf2 = perf.hs_pmf(32.5, "12", 0.48)
    assert pmf2[0] != -999.0
    assert abs(sum(pmf2.values()) - 1.0) < 1e-12

    # hs_probs is the same distribution split at the line; an x.5 line has no push
    o, u, p = perf.hs_probs(32.5, "12", 0.48, 15.5)
    assert abs(o + u + p - 1.0) < 1e-12
    assert p == 0.0
    assert o == sum(v for y, v in pmf2.items() if y > 15.5)
    assert u == sum(v for y, v in pmf2.items() if y < 15.5)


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
