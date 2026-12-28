"""An Auto-build leg cannot outlive the quote or evidence for its own offer."""
from copy import deepcopy
from datetime import timedelta

import pytest

import grade_every as ge
import offer_sizing
import slip_quality as sq
import workspace_api as api
from tests.test_grade_donor_clock_1228 import clock, generate, offer  # noqa: F401


@pytest.fixture(autouse=True)
def value_mode(monkeypatch):
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "1")
    monkeypatch.setenv("SLIP_DROP_C", "1")


@pytest.mark.parametrize("field", [
    "event.closed", "event.stale", "event.suspended", "offer.canceled", "offer.cancelled",
    "offer.disabled", "offer.withdrawn", "offer.available", "offer.stale",
    "expires_at", "history_until", "offer.seen_at", "offer.age_s",
])
def test_native_hold_stops_generation_even_with_a_positive_forecast(clock, monkeypatch, field):
    r = offer(clock, p=.74)
    if field in ("expires_at", "history_until"):
        r[field] = clock.at.isoformat()
    elif field == "offer.seen_at":
        r["offer"]["seen_at"] = (clock.at - timedelta(seconds=1800)).isoformat()
    elif field == "offer.age_s":
        r["offer"]["age_s"] = 1800
    else:
        key, flag = field.split(".")
        r[key][flag] = flag != "available"
    before = deepcopy(r)
    doc = generate([r, offer(clock, name="live", p=.74)], monkeypatch)
    assert not doc["slips"] and doc["pool"]["legs"] == 1
    assert r == before


@pytest.mark.parametrize("field", ["expires_at", "history_until", "exchange_until", "alternate_until", "seen_at"])
@pytest.mark.parametrize("grade", ["A", "C"])
def test_pool_reserve_and_generated_cache_share_exact_cutoff(clock, monkeypatch, grade, field):
    r = offer(clock, p=.74)
    r["scout"]["grade"] = grade
    end = clock.at + timedelta(seconds=1.125)
    if field == "seen_at":
        r["offer"][field] = (end - timedelta(seconds=1800)).isoformat()
    elif field in ("exchange_until", "alternate_until"):
        r["scout"][field] = end.timestamp()
    else:
        r[field] = end.isoformat()
    r = offer_sizing.for_selection(r)
    assert ge._donor_until(r, clock.at.timestamp()) == end.timestamp()
    clock.at = end - timedelta(milliseconds=1)
    reserve = []
    legs, _ = sq.pool([r], research_ok=True, reserve=reserve)
    assert bool(reserve) == (grade == "C")
    leg, = legs + reserve
    assert sq.quote_end(leg) == end.timestamp()
    monkeypatch.setattr(api, "_gen_publication", lambda *a: b"same")
    batch = api._gen_batch({"slips": [{"legs": [leg]}]}, ("nba",), {})
    assert batch.receipt[1] == end.timestamp() and api._gen_current(batch, ("nba",))
    clock.at = end
    assert not api._gen_current(batch, ("nba",))
    assert not api._held_legs("nba", [leg])
    assert not sq.pool([r], research_ok=True, reserve=(spare := []))[0] and not spare


@pytest.mark.parametrize("sport,limit", [("nba", 1800), ("nfl", 1800), ("cs2", 1800), ("soccer", 300), ("tennis", 300)])
@pytest.mark.parametrize("enabled", ["0", "1"])
def test_real_quote_age_is_a_hard_stop_even_without_selection_pricing(clock, monkeypatch, sport, limit, enabled):
    for flag in ("SCOUT_GRADE_VALUE", "SCOUT_SELECTION_PRICE"):
        monkeypatch.setenv(flag, enabled)
    r = offer(clock, sport=sport, p=.74)
    r["offer"].pop("expires_at")
    r["offer"]["seen_at"] = (clock.at - timedelta(seconds=limit-1)).isoformat()
    assert sq.exclusion(r, clock.at, research_ok=True) is None
    assert sq.exclusion(r, clock.at + timedelta(seconds=1), research_ok=True) == "feed"
    r["offer"].pop("seen_at")
    assert sq.exclusion(r, clock.at, research_ok=True) is None


@pytest.mark.parametrize("early", ["start_utc", "lock_utc"])
def test_earliest_event_keeps_its_entry_lead_and_legacy_utc(clock, early):
    r = offer(clock, p=.74)
    end = clock.at + timedelta(seconds=sq.LEAD_S+1)
    r["event"][early] = end.replace(tzinfo=None).isoformat()
    r["offer"]["seen_at"] = clock.at.replace(tzinfo=None).isoformat()
    leg, = sq.pool([r], research_ok=True)[0]
    assert leg["start"] == r["event"][early] and "quote_until" not in leg
    assert sq.exclusion(r, clock.at + timedelta(seconds=1.001), research_ok=True) == "started"


@pytest.mark.parametrize("field", ["expires_at", "history_until"])
@pytest.mark.parametrize("bad", ["bad", False, float("inf"), float("nan"), 10**400])
def test_malformed_deadlines_never_hide_behind_a_live_quote(clock, field, bad):
    r = offer(clock, p=.74)
    r[field] = bad
    assert sq.exclusion(r, clock.at, research_ok=True) == "feed"


@pytest.mark.parametrize("units_all", ["0", "1"])
def test_active_research_is_opt_in_and_cannot_override_a_veto(clock, monkeypatch, units_all):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units_all)
    r = offer(clock, p=.74)
    priced = offer_sizing.for_selection(r)
    assert priced["scout"]["sizing"]["reason"] == "research" and priced["scout"]["units"] == 0
    assert sq.exclusion(priced, clock.at, research_ok=False) == "research"
    leg, = sq.pool([priced], research_ok=True)[0]
    assert leg["research"] and not leg["model_staked"]
    assert generate([r, offer(clock, name="live", p=.74)], monkeypatch)["slips"]
    for veto in (dict(no_stake="model_zero"), dict(pe=False), dict(pb=True), dict(validation={"kind":"live"})):
        denied = dict(r, scout=dict(r["scout"], **veto))
        assert not sq.pool([offer_sizing.for_selection(denied)], research_ok=True)[0]
    assert not sq.pool([offer_sizing.for_selection(offer(clock, p=.53))], research_ok=True)[0]
