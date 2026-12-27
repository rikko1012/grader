"""Slip selection respects each independent event, price and allocation clock."""
from copy import deepcopy
from datetime import timedelta, timezone
import json

import pytest

import slip_quality as sq
from tests.test_slip_quality import NOW, rec


def iso(delta):
    return (NOW + timedelta(seconds=delta)).isoformat()


def row(**kw):
    return rec("Alpha", "e1", .64, **kw)


def blocked(r):
    before = deepcopy(r)
    for relaxed in (False, True):
        assert sq.exclusion(r, NOW, research_ok=True, relaxed=relaxed)
    reserve = []
    assert not sq.pool([r], now=NOW, research_ok=True, reserve=reserve)[0]
    assert not reserve and r == before


@pytest.mark.parametrize("change", [
    {"cancelled": True}, {"canceled": True}, {"locked": True}, {"started": True}, {"status": "cancelled"}, {"status": "postponed"},
    {"status": "live"}, {"status": "final"}, {"status": "suspended"}, {"status": "unknown"},
    {"start_utc": iso(-1)}, {"start_utc": iso(0)}, {"start_utc": iso(sq.LEAD_S-.001)},
    {"lock_utc": iso(0)}, {"lock_utc": iso(sq.LEAD_S-.001)}, {"start_utc": None, "lock_utc": None},
])
def test_earlier_event_end_or_hard_close_wins_over_a_positive_letter(change):
    r = row()
    r["event"].update(change)
    blocked(r)


@pytest.mark.parametrize("change", [
    {"status": "withdrawn"}, {"status": "suspended"}, {"closed": True}, {"suspended": True}, {"locked": True}, {"started": True}, {"available": False},
    {"stale": True}, {"seen_at": iso(.001)}, {"expires_at": iso(0)}, {"expires_at": NOW.timestamp()-.001},
])
def test_offer_withdrawals_apply_to_main_and_fallback_pools(change):
    for grade in ("A", "C"):
        r = row(sport="nba", grade=grade)
        r["offer"].update(change)
        blocked(r)


@pytest.mark.parametrize("field", ["start_utc", "lock_utc", "expires_at", "seen_at", "inventory_until"])
@pytest.mark.parametrize("bad", ["wrong", "", False, float("inf"), float("nan"), 10**400, 253402300800])
def test_invalid_declared_clock_does_not_fall_through_to_the_later_one(field, bad):
    r = row()
    dest = r if field == "inventory_until" else r["event" if field.endswith("_utc") else "offer"]
    dest[field] = bad
    blocked(r)


@pytest.mark.parametrize("status", [None, "scheduled", "pregame", "upcoming"])
@pytest.mark.parametrize("early", ["start_utc", "lock_utc"])
def test_whichever_event_time_is_first_preserves_the_exact_entry_lead_and_clock(status, early):
    r = row()
    r["event"]["status"] = status
    t = (NOW + timedelta(seconds=sq.LEAD_S)).astimezone(timezone(timedelta(hours=-5))).isoformat()
    r["event"][early] = t
    r["offer"].update(seen_at=iso(0), expires_at=iso(1))
    leg, = sq.pool([r], now=NOW)[0]
    assert leg["start"] == t and "quote_until" not in leg
    assert sq.exclusion(r, NOW + timedelta(milliseconds=1)) == "started"


@pytest.mark.parametrize("field", ["expires_at", "inventory_until", "stake_until"])
def test_short_price_is_usable_to_its_own_boundary_without_borrowing_the_entry_lead(field):
    r = row()
    expiry = NOW.timestamp() + 1.125
    r["offer"].update(expires_at=iso(300), seen_at=iso(-10))
    r["inventory_until"] = NOW.timestamp() + 200
    r["scout"].update(stake_basis="board", stake_until=NOW.timestamp()+100)
    if field == "expires_at":
        r["offer"][field] = iso(1.125)
    elif field == "inventory_until":
        r[field] = expiry
    else:
        r["scout"][field] = expiry
    before = deepcopy(r)
    leg, = sq.pool([r], now=NOW+timedelta(seconds=1.124))[0]
    assert leg["quote_until"] == expiry and leg["start"] == r["event"]["start_utc"]
    assert not sq.pool([r], now=NOW+timedelta(seconds=1.125))[0]
    assert r == before


def test_no_synthetic_offer_age_and_preserve_single_valid_event_clock():
    for key in ("start_utc", "lock_utc"):
        r = row()
        del r["event"][key]
        leg, = sq.pool([r], now=NOW)[0]
        assert leg["start"] == iso(10800) and "quote_until" not in leg
    r["event"]["start_utc"] = NOW.timestamp() + 180
    leg, = sq.pool([r], now=NOW)[0]
    assert leg["start"] == iso(180)


def test_private_price_end_stays_off_both_wire_formats_and_does_not_change_ranking():
    import workspace_api as api
    rows = [row(), rec("Bravo", "e2", .63)]
    before = sq.pool(rows, now=NOW)[0]
    for r in rows:
        r["offer"]["expires_at"] = iso(18.25)
    legs = sq.pool(rows, now=NOW)[0]
    assert all(x["quote_until"] == NOW.timestamp()+18.25 for x in legs)
    assert [{k:v for k,v in x.items() if k != "quote_until"} for x in legs] == before
    chosen, = sq.build(legs, {"platform": "prizepicks", "entry_type": "power", "count": 1, "size": 2})["slips"]
    assert all(x["quote_until"] for x in chosen["legs"])
    doc = api._wire_slip(dict(chosen, payout=None), None, NOW)
    assert "quote_until" not in json.dumps(doc) and "quote_until" not in sq._brief(legs[0])


@pytest.mark.parametrize("until", [10**400, True, float("nan"), float("inf"), iso(300), NOW.timestamp()])
def test_stale_or_malformed_board_allocation_cannot_mask_a_valid_price(until):
    r = row()
    r["scout"].update(stake_basis="board", stake_until=until)
    r["offer"]["expires_at"] = iso(360)
    assert sq.exclusion(r, NOW) == "no_stake"


def test_equal_utc_clocks_keep_the_previous_wire_text():
    r = row()
    r["event"]["start_utc"] = r["event"]["lock_utc"].replace("+00:00", "Z")
    leg, = sq.pool([r], now=NOW)[0]
    assert leg["start"] == r["event"]["lock_utc"]
