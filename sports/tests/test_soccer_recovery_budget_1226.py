"""Spend only the unused part of the existing worker budget after verified loss."""
import pytest

from sports import expansion_history as hist


@pytest.mark.parametrize("remaining,expected", [(150, 50), (85, 50), (81, 46), (61, 26), (50, 15), (21, 15)])
def test_worker_leaves_existing_upkeep_and_exit_reserve(monkeypatch, remaining, expected):
    monkeypatch.setenv("SPORTS_SOCCER_RECOVERY_1226", "1")
    state = {"research": {"member_missing": 1276, "member_markets": 1330}}
    assert hist.research_budget("soccer", state, remaining) == expected
    assert expected == 15 or expected + hist.UPKEEP_S + 10 <= remaining
    assert hist.research_budget("tennis", state, remaining) == 15
    monkeypatch.setenv("SPORTS_SOCCER_RECOVERY_1226", "0")
    assert hist.research_budget("soccer", state, remaining) == min(30, expected)


@pytest.mark.parametrize("markets,missing", [(1000, 0), (500, 2), (200, 201), (None, 100),
                                              (True, 100), ("120", 110), (110, "100"), (117, 103.0)])
def test_bad_counters_and_small_losses_cannot_extend_the_window(markets, missing):
    assert hist.research_budget("soccer", {"research": dict(member_markets=markets, member_missing=missing)}, 150) <= 30
