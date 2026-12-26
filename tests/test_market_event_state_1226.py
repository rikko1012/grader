"""Event status can close a market before its listed kickoff."""
import pytest

import workspace_books as wb
import workspace_markets as markets
from tests.test_pricing_1220 import NOW, pricing_doc, sample


@pytest.mark.parametrize("patch", [
    {"status": "cancelled"}, {"status": "postponed"}, {"status": "live"}, {"status": "finished"},
    {"locked": True}, {"started": True},
    {"start_utc": None, "lock_utc": wb._iso(NOW + 300)},
    {"start_utc": float("nan")}, {"lock_utc": float("inf")}, {"lock_utc": wb._iso(NOW)},
])
def test_closed_events_cannot_supply_prices_pairs_or_member_comparisons(monkeypatch, patch):
    group = sample()[0]
    group["recs"][0]["event"].update(patch)
    page = pricing_doc(monkeypatch, [group])["sports"]["nba"]
    for key in ("ev", "ev_model", "arbitrage", "flagged", "comparisons", "closest", "closest_pairs", "arb_books"):
        assert not page[key], key
    assert page["pricing"]["markets"] == []
    assert page["quotes_checked"] == 3 and sum(page["excluded"].values()) == 3


@pytest.mark.parametrize("status", [None, "scheduled", "pregame", "upcoming"])
def test_open_markets_still_return_verified_prices_and_pairs(monkeypatch, status):
    group = sample()[0]
    group["recs"][0]["event"].update(status=status, lock_utc=wb._iso(NOW + 300))
    page = pricing_doc(monkeypatch, [group])["sports"]["nba"]
    assert page["arbitrage"] and page["comparisons"] and page["pricing"]["markets"]
    assert markets.start_of(group) == NOW + 300
