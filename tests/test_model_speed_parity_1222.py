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
