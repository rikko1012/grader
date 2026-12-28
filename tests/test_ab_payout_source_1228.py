"""Native CS2 rows must carry the board's own payout proof into cards and Auto-build."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

import grade_every as ge
import workspace_api as api
from tests.test_autobuild_stages import _gen, _opts
from tests.workspace_fixture import iso, row


@pytest.fixture
def publish(monkeypatch):
    for key in ("SCOUT_GRADE_EVERY", "SCOUT_GRADE_EVERY_WAIT", "SCOUT_ONE_CHANCE", "SCOUT_STD_LINE",
                "SCOUT_GEN_BOARD_LETTERS", "SCOUT_EVERY_TRACK", "SCOUT_GEN_SOURCE_HOLDS", "SCOUT_PAYOUT_MODIFIERS",
                "SCOUT_GRADE_VALUE", "SCOUT_SELECTION_PRICE", "SLIP_QUALITY_V2", "SLIP_BOOK_CHECK"):
        monkeypatch.setenv(key, "1")
    for key in ("SCOUT_PRICE_GUARD", "SCOUT_CLOSING_LINES", "SCOUT_LINE_HISTORY", "SCOUT_LINE_USUAL"):
        monkeypatch.setenv(key, "0")
    monkeypatch.setattr(api, "_SNAP", dict(gen=0, at=0, body=None, index={}, props={}, last={}, feeds={}))
    monkeypatch.setattr(api, "_SLIP_POOL", {})
    monkeypatch.setattr(api, "_SLIP_RESERVE", {})
    monkeypatch.setattr(api, "_HITS_FILL", {"srv": None})
    monkeypatch.setattr(api, "_slip_table", lambda srv: None)
    monkeypatch.setattr(api, "snapshot", lambda srv: api._SNAP)
    monkeypatch.setattr(api, "_history", lambda srv, x, full=False: {} if full else [])
    monkeypatch.setattr(api, "forecast_for", lambda srv, x: {})
    monkeypatch.setattr(api.lc, "state", lambda sport: dict(contained=False, stats=[]))
    ge.reset()

    def run(**change):
        now = datetime.now(timezone.utc)
        rows = [row(f"offer-{i}", "underdog", f"player{i}", f"team{i}", f"opp{i}", 14.5, "Less", p, 100+i,
                    iso(now + timedelta(hours=3)), prop="hs", seen_at=iso(now), price_higher=1.90, price_lower=1.90,
                    model_outcomes=dict(over=1-p, under=p, push=0.0)) for i, p in enumerate((.615, .593))]
        rows[0].update(change)
        originals = deepcopy(rows)
        srv = SimpleNamespace(comparison=SimpleNamespace(STALE_MIN=15), shared=lambda key, fn, ttl: fn(),
                              graded_board=lambda book: dict(updated=now.timestamp(), rows=rows if book == "underdog" else []))
        status, body = api._build(srv)
        assert status == 200
        board = json.loads(api._member_body("cs2", body, api._SNAP))["records"]
        cards = [json.loads(api._line_answer(srv, "cs2", "underdog", x["id"])[1]) for x in rows]
        legs, _ = api._slip_pool_of(dict(api._SNAP), "cs2", None, srv=srv)
        result = _gen(_opts(sports=("cs2",), platform="underdog", entry_type="standard", size=2, count=1))
        assert rows == originals
        return board, cards, legs, result["slips"]

    yield run
    ge.reset()


@pytest.mark.parametrize("units_all", ["0", "1"])
def test_native_underdog_pair_reaches_card_and_generated_slip(publish, monkeypatch, units_all):
    monkeypatch.setenv("SCOUT_UNITS_ALL", units_all)
    board, cards, legs, slips = publish()
    assert len(board) == len(cards) == 2
    for r, card in zip(board, cards):
        assert r["scout"]["units"] == card["record"]["scout"]["units"] == .5
        assert r["payout"] == card["record"]["payout"]
        x = api._SNAP["index"]["underdog", r["offer"]["offer_id"]]
        assert api._leg_record("cs2", x)["payout"] == r["payout"] == api.record_of(x)["payout"]
        assert card["grade_reference"]["be"] == pytest.approx(3.5**-.5)
        assert card["grade_reference"]["revision"] == r["offer"]["revision"]
    assert len(legs) == 2 and all(leg["model_staked"] for leg in legs)
    assert len(slips) == 1
    assert {(leg["row_id"], leg["side"]) for leg in slips[0]["legs"]} == {("offer-0", "under"), ("offer-1", "under")}


@pytest.mark.parametrize("change", [
    {"higher": 1.18}, {"lower": .83}, {"higher": None}, {"under_available": False},
    {"units_model": 0.}, {"exposure_hold": "Exposure limit"}, {"p": .52},
])
def test_unverified_price_or_native_veto_cannot_take_the_other_rows_budget(publish, change):
    board, cards, legs, slips = publish(**change)
    assert not board[0]["scout"].get("units") and not cards[0]["record"]["scout"].get("units")
    assert [leg["row_id"] for leg in legs] == ["offer-1"]
    assert not slips


def test_decimal_quotes_alone_do_not_prove_the_entry_terms(publish, monkeypatch):
    monkeypatch.setenv("SCOUT_PAYOUT_MODIFIERS", "0")
    board, cards, legs, slips = publish()
    assert all("payout" not in r and not r["scout"].get("units") for r in board)
    assert all("grade_reference" not in c and not c["record"]["scout"].get("units") for c in cards)
    assert not legs and not slips
