"""A priced native hold binds soccer and tennis even on a selection rollback."""
from copy import deepcopy
from datetime import datetime, timezone

import pytest

import grade_every as ge
import workspace_api as wa
import workspace_expansion as we
from tests.test_expansion_elig_1204_web import setup
from tests.test_grade_every_1223 import body


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for key in ("SCOUT_GRADE_EVERY", "SCOUT_GRADE_VALUE", "SCOUT_GEN_BOARD_LETTERS",
                "SCOUT_EVERY_TRACK", "SCOUT_GEN_SOURCE_HOLDS", "SLIP_QUALITY_V2"):
        monkeypatch.setenv(key, "1")
    for key in ("SCOUT_PRICE_GUARD", "SCOUT_SELECTION_PRICE", "SCOUT_UNITS_ALL"):
        monkeypatch.setenv(key, "0")
    for key in ("_SLIP_POOL", "_SLIP_RESERVE", "POOL_TIMES"):
        monkeypatch.setattr(wa, key, {})
    ge.reset()
    yield
    ge.reset()


def probe(monkeypatch, sport, *, funded=False, explicit=False):
    offer, history, forecast = setup(sport)
    raw = we._record(offer, history, forecast)
    sc = raw["scout"]
    assert sc["grade"] == "A" and raw["slip_ok"]
    if funded:  # A control with real positive authority on the same side.
        sc.update(units=1., units_model=1., stake_reason="Stake 1U")
    if explicit:
        sc.update(no_stake="model_hold")
    before = deepcopy(raw)
    o = raw["offer"]
    book, rid = o["platform"], o["offer_id"]
    leg = dict(book=book, row_id=rid, sport=sport, line=o["line"], side=sc["side"],
               rev=o["revision"], read_rev=sc["read_rev"], shown_p=sc["p_side"])
    now = datetime.now(timezone.utc)
    x = dict(rec=raw, forecast=forecast, offer=offer)
    snap = dict(at=now.timestamp(), index={(book, rid): x}, feeds={book: {"state": "ok"}},
                body=body(raw, sport=sport))
    monkeypatch.setattr(we, "_SNAP", {sport: snap})
    monkeypatch.setattr(we, "snapshot", lambda srv, name: snap)
    monkeypatch.setattr(wa, "_sport_snap", lambda srv, name: snap)
    ge.board_body(sport, snap["body"], wait=True)
    shown = ge.member_row(sport, raw)["scout"]
    legs, why = wa._slip_pool_of(snap, sport, None)
    # Recheck even if the pool rejected the leg. A saved draft can predate the hold.
    review = wa._check_one(None, leg, None, None, now, None, automated=True, generated=True)
    personal = wa._check_one(None, leg, None, None, now, None)
    assert personal["ok"] and raw == before
    return shown, len(legs), why, review["ok"]


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("floor", ["0", "1"])
@pytest.mark.parametrize("selection,price", [("0", "0"), ("1", "0"), ("0", "1"), ("1", "1")])
def test_member_model_hold_binds_both_stages(monkeypatch, sport, floor, selection, price):
    monkeypatch.setenv("SCOUT_UNITS_ALL", floor)
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", selection)
    monkeypatch.setenv("SCOUT_PRICE_GUARD", price)
    shown, count, why, ok = probe(monkeypatch, sport)
    assert shown["units"] == 0 and shown["no_stake"] == "model_hold"
    assert (count, why, ok) == (0, {"no_stake": 1}, False)


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("selection", ["0", "1"])
def test_funded_native_letter_keeps_both_paths(monkeypatch, sport, selection):
    monkeypatch.setenv("SCOUT_SELECTION_PRICE", selection)
    shown, count, why, ok = probe(monkeypatch, sport, funded=True)
    assert shown["units"] > 0 and not shown.get("no_stake")
    assert (count, why, ok) == (1, {}, True)


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_explicit_hold_survives_full_rollback_and_positive_cached_amount(monkeypatch, sport):
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "0")
    _, count, why, ok = probe(monkeypatch, sport, funded=True, explicit=True)
    assert (count, why, ok) == (0, {"no_stake": 1}, False)


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
def test_plain_unfunded_letter_keeps_legacy_policy_without_a_hold(monkeypatch, sport):
    monkeypatch.setenv("SCOUT_GRADE_VALUE", "0")
    shown, count, why, ok = probe(monkeypatch, sport)
    assert not shown.get("no_stake")
    assert (count, why, ok) == (1, {}, True)
