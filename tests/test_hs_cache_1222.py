"""hs_cache: the same headshot numbers bit for bit, computed once, with the CS2 model tag unchanged."""
import perf
import picklog
import pytest

import hs_cache

CASES = [(lam, scope, hsr, c) for lam in (6.3, 14.9, 33.25) for scope in ("1", "12", "123") for hsr in (0.31, 0.52) for c in (None, 1.44)]


@pytest.fixture
def raw(monkeypatch):
    original = getattr(perf.hs_pmf, "original", perf.hs_pmf)
    monkeypatch.setattr(perf, "hs_pmf", original)
    monkeypatch.delenv("SCOUT_HS_CACHE", raising=False)
    return original


def test_same_numbers_same_order_and_same_tag(raw):
    tag = picklog._model_version({})
    before = [(list(perf.hs_pmf(a, s, h, c=c).items()), perf.hs_probs(a, s, h, 7.5, c=c)) for a, s, h, c in CASES]
    assert hs_cache.install(perf) and hs_cache.install(perf)                    # twice = one wrapper
    assert perf.hs_pmf.original is raw
    for _ in range(2):
        assert [(list(perf.hs_pmf(a, s, h, c=c).items()), perf.hs_probs(a, s, h, 7.5, c=c)) for a, s, h, c in CASES] == before
    assert picklog._model_version({}) == tag
    assert perf.hs_pmf.hs_cache.cache_info().misses == len(CASES)


def test_a_caller_cannot_change_what_the_next_one_reads(raw):
    hs_cache.install(perf)
    one = perf.hs_pmf(20.0, "12", 0.5)
    want = dict(one)
    one.clear()
    assert perf.hs_pmf(20.0, "12", 0.5) == want


def test_switch_off_leaves_perf_alone(raw, monkeypatch):
    monkeypatch.setenv("SCOUT_HS_CACHE", "0")
    assert hs_cache.install(perf) is False and perf.hs_pmf is raw
