"""Display consensus must leave the target's pricing family out at its line."""

import pytest

from sports import board_view, market_view
from sports.tests import helpers as h
from sports.tests.test_market_view import EV, NOW, book, items


@pytest.mark.parametrize(
    "own,alias",
    [
        ("unibet_au", "betrivers"),
        ("unibet_au", "oddsapi:betrivers"),
        ("fanduel", "oddsapi:fanduel"),
        ("oddsapi:fanduel", "fanduel"),
    ],
)
def test_target_excludes_own_supplier_and_relay_but_allows_independent_book(own, alias):
    pp = h.offer()
    target = book(own, "one")
    twin = book(alias, "two")
    other = book("bovada", "three", over=2.25, under=1.75)
    rows = items(pp, target, twin, other)
    result = market_view.row_view([(rid, q) for rid, q, _ in rows], rows, EV, NOW, "nba", 0.0)
    for i in (1, 2):
        ref = board_view.market_at(result, rows[i][0], 20.5)
        assert ref["used"] == ["bovada"]
        assert ref["po"] == pytest.approx(1.75 / 4, abs=0.0001)
    assert alias in result["c"]["used"] and "bovada" in result["c"]["used"]
    assert {b["p"] for b in result["bk"]} == {own, alias, "bovada"}


def test_same_supplier_cannot_reappear_through_headline_or_stale_fallback():
    rows = items(h.offer(), book("unibet_au", "target"), book("betrivers", "other"))
    result = market_view.row_view([(rid, q) for rid, q, _ in rows], rows, EV, NOW, "nba", 0.0)
    assert result["c"]["used"] == ["betrivers"]
    assert board_view.market_at(result, rows[1][0], 20.5) is None
    assert rows[1][0] in result["at"]
    own = market_view.row_view([rows[1][:2]], rows[1:], EV, NOW, "nba", 0.0, fallback=True)
    assert own["c"] is None and "fb" not in own


@pytest.mark.parametrize("platform,mirror", [("unibet_au", "betrivers"), ("fanduel", "oddsapi:fanduel")])
def test_sibling_removal_cannot_promote_a_nonpositive_price_to_a_letter(platform, mirror, monkeypatch):
    from sports import snapshots

    monkeypatch.setattr(board_view, "calibrated", lambda *args: None)
    monkeypatch.setattr(board_view, "cal_unfitted", lambda *args: None)
    direct = book(platform, "first", over=1.54, under=2.56)
    same = book(mirror, "mirror", over=1.54, under=2.56)
    offers = items(direct, same)
    rid = offers[0][0]
    market = market_view.row_view([(r, o) for r, o, _ in offers], offers, EV, NOW, "nba", 0.0)
    assert board_view.market_at(market, rid, direct.line) is None
    q = dict(direct.to_dict(), record_id=rid, forecast_id="f1", last_seen_at=NOW)
    row = {
        "event_id": EV.event_id,
        "player_id": direct.player_id,
        "stat": "points",
        "key": "k",
        "market": market,
        "quotes": [q],
    }
    fc = {
        "f1": {
            "forecast_id": "f1",
            "model_version": "sm-1",
            "p_over": 0.605,
            "p_under": 0.395,
            "p_push": 0,
            "projection_mean": 22,
        }
    }
    logs = snapshots.guard_row("nba", row, fc, None, NOW)
    assert "gr" not in q["x"] and q["x"]["b"] == "own_family_only"
    assert logs[0]["rule"] == "price-family-1"
    assert q["x"]["hs"] == "over" and not q["x"].get("ln")
    assert fc["f1"]["p_over"] == 0.605
    assert "cal" not in q
    clean = items(direct, same, book("bovada", "other", over=1.9, under=1.9))
    row["market"] = market_view.row_view([(r, o) for r, o, _ in clean], clean, EV, NOW, "nba", 0.0)
    snapshots.guard_row("nba", row, fc, None, NOW)
    assert q["x"]["gr"] == "A" and "b" not in q["x"]
