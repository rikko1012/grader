"""Acute pressure cannot hide behind an otherwise healthy rolling median."""
from collections import deque

import pytest
import membudget as mb
import site_watch as sw

NOW = 1_798_316_000


@pytest.mark.parametrize("ordinary", [0, 6, 10])
@pytest.mark.parametrize("mb_held,expected", [(4079, None), (4081, "look"), (4200, "look"), (4210, "wrong"), (4280, "wrong")])
def test_first_peak_visible_even_in_startup(mb_held, expected, ordinary):
    samples = [(NOW - (k + 1) * 60, 1800) for k in range(ordinary)]
    doc = {"limit_mb": 4295, "samples": samples + [(NOW, mb_held)]}
    seen = sw.read_memory(doc, NOW)
    assert seen.level == (expected or ("unknown" if ordinary < 7 else "good"))
    if expected:
        assert "highest" in seen.note
    assert sw.read_memory(doc, NOW + 700) == sw.UNKNOWN


def test_acute_reading_does_not_downgrade_a_sustained_problem():
    doc = {"limit_mb": 4295, "samples": [(NOW - k * 60, 3500) for k in range(1, 11)] + [(NOW, 4200)]}
    assert sw.read_memory(doc, NOW).level == "look"
    assert sw.read_memory(doc, NOW, was_wrong=True).level == "wrong"


def test_shared_memory_uses_same_basis_as_admission_and_accepts_old_samples(monkeypatch):
    monkeypatch.setattr(mb, "process_memory", lambda: {"container_limit_mb": 4295})
    monkeypatch.setattr(mb, "HISTORY", deque([{"t": NOW-60, "anon": 3000},
                                              {"t": NOW, "anon": 3900, "held": 4230}]))
    assert sw._memory()["samples"] == [(NOW-60, 3000), (NOW, 4230)]
    assert sw.read_memory(sw._memory(), NOW).level == "wrong"
