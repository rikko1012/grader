"""A soccer or tennis evidence hold can release a letter without releasing a stake."""
import json
import time

import pytest

import gen_sports as gen
import grade_every as ge
import slip_quality as sq
import workspace_expansion as we
from tests.test_expansion_elig_1204_web import setup
from tests.test_grade_every_1223 import body


@pytest.fixture(autouse=True)
def grades(monkeypatch):
    for k in ("SCOUT_GRADE_EVERY", "SCOUT_GRADE_VALUE", "SCOUT_SELECTION_PRICE",
              "SCOUT_GEN_BOARD_LETTERS", "SCOUT_GEN_SOURCE_HOLDS", "SCOUT_EVERY_TRACK",
              "EXPANSION_OPEN", "GRADE_ALL_OPEN", "EXPANSION_ELIG_FAILED_THIN", "SLIP_QUALITY_V2"):
        monkeypatch.setenv(k, "1")
    ge.reset()
    yield
    ge.reset()


@pytest.mark.parametrize("sport", ["soccer", "tennis"])
@pytest.mark.parametrize("floor", ["0", "1"])
@pytest.mark.parametrize("price_guard", ["0", "1"])
def test_four_game_hold_survives_board_card_receipt_and_old_pool(monkeypatch, sport, floor, price_guard):
    monkeypatch.setenv("SCOUT_UNITS_ALL", floor)
    monkeypatch.setenv("SCOUT_PRICE_GUARD", price_guard)
    offer, facts, f = setup(sport, grade="A+", sample=4, thin_model=dict(version="thin-1", games=4, tier="failed"),
                            stake_tier="failed", p_side=.75, p_over=.75, p_under=.25)
    facts["games"] = facts["games"][:4]
    raw = we._record(offer, facts, f)
    assert we.elig_hold(f) == "failed"
    src = raw["scout"]
    assert src["ga"] == "ga-1" and src["units"] == 0 and raw["slip_ok"] is False
    book, rid = "prizepicks", raw["offer"]["offer_id"]
    x = dict(rec=raw, offer=offer, forecast=f)
    now = time.time()
    snap = dict(at=now, index={(book, rid): x}, feeds={book: {"state": "ok"}})
    monkeypatch.setattr(we, "_SNAP", {sport: snap})
    row = ge.view(raw, now=now)
    assert row["scout"]["units"] == 0
    board = json.loads(ge.board_body(sport, body(raw, sport=sport), wait=True))["records"][0]
    card = json.loads(ge.card_body(sport, book, rid, json.dumps({
        "record": raw, "forecast": {"units": 3},
        "books": [{"platform": book, "row_id": rid, "units": 3}]}).encode()))
    for record in (row, board, ge.member_row(sport, raw), card["record"]):
        sc = record["scout"]
        assert sc["units"] == 0 and not sc.get("stake_basis") and not sc.get("stake_until")
        assert (sc["grade"], sc["side"], sc["p_side"]) == ("A+", src["side"], .75)
        assert sc.get("projection") == src.get("projection")
    assert card["forecast"]["units"] == card["books"][0]["units"] == 0
    receipt = ge.receipt(sport, dict(scout_side=src["side"], on_side=True, units=3., grade="A+"), raw)
    assert receipt["units"] == 0
    assert gen.board_row(sport, x, raw, snap) == (None, "no_stake")
    stale = dict(raw, gen_board=True, slip_ok=True, scout=dict(src, units=3))
    for rec in raw, stale:
        assert sq.stake_denied(rec)
        assert sq.source_exclusion(rec, x) == "no_stake"


@pytest.mark.parametrize("sport,scout", [
    ("soccer", {"ga": "ga-1", "ap": "ap-1"}),
    ("tennis", {"units": 1.}),
    ("nba", {"ga": "ga-1"}),
    ("cfb", {"ga": "ga-1"}),
])
def test_distinct_forecast_paths_keep_their_existing_eligibility_checks(sport, scout):
    # Passing this one veto is not sufficient to fund an allocation.
    assert not sq.stake_denied(dict(sport=sport, scout=scout))
