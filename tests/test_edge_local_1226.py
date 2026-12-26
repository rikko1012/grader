"""A single board must not hydrate other leagues or disturb the full EV sheet."""
import time

import pytest

import card_books
import workspace_books as wb
import workspace_ev as ev
import workspace_live_prices as live
import workspace_listings as listing
import workspace_market_edge as edge
from tests.test_market_edge import board, fixture_books_settle_like_the_app  # noqa: F401
from tests.test_research_prices_1220 import offer, snapshot


@pytest.mark.parametrize("sport", ["nba", "nfl"])
@pytest.mark.parametrize("app", ev.APPS)
@pytest.mark.parametrize("change", ["ready", "stale", "omitted", "old_quote", "moved", "closed", "other_stat", "payout"])
def test_price_only_the_board_that_was_opened(board, monkeypatch, sport, app, change):
    r = offer(sport, app)
    s = snapshot(r, old=3600 if change == "old_quote" else 80)
    key = app, r["offer"]["offer_id"]
    view = {}
    if change == "stale":
        s["feeds"][app] = {"state": "stale"}
    if change == "omitted":
        view["omit"] = {key}
    if change == "payout":
        view["payouts"] = {key: True}
    if change == "moved":
        s["index"][key]["rev"] = "old"
    if change == "other_stat":
        s["index"][key]["st"] = "other"
    if change == "closed":
        r["event"]["locked"] = True
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(listing, "enabled", lambda: True)
    monkeypatch.setattr(listing, "_now", lambda sp: view if sp == sport else None)
    monkeypatch.setattr(card_books, "on", lambda: False)
    monkeypatch.setattr(edge, "_extra_records", lambda *_: [])
    active, reads = [], []
    monkeypatch.setattr(live, "active", lambda _, sp, t: active.append(sp) or {})
    monkeypatch.setattr(wb, "records", lambda _, sp: (reads.append(sp), ([r], s) if sp == sport else (None, None))[1])
    monkeypatch.setattr(ev, "_FAIR", {})
    monkeypatch.setattr(ev, "_LEGS", {})
    expected = edge.edges(None, sport, [r], now)
    assert tuple(reads) == ev.MARKET_SPORTS + ev.MODEL_SPORTS
    # Full EV and slip callers must keep their original source token.
    before = ev._LEGS["v"]
    prices = dict(ev._FAIR)
    active.clear()
    reads.clear()
    status, data = edge.build(None, sport, now)
    assert (status, data["rows"]) == (200, expected)
    assert active == reads == [sport]
    assert ev._LEGS["v"] is before and ev._FAIR == prices
    if change == "ready":
        assert "fav" in data["rows"][app+"|row"]
    else:
        assert not any("fav" in row for row in data["rows"].values())


def test_one_sport_prices_do_not_use_prior_evidence_when_a_quote_leaves(board, monkeypatch):
    monkeypatch.setattr(live, "active", lambda *_: {})
    monkeypatch.setattr(listing, "enabled", lambda: False)
    r = offer()
    s = snapshot(r)
    now = time.time()
    first = edge.edges(None, "nba", [r], now, snapshot=s)
    assert "fav" in first["prizepicks|row"]
    s["index"]["prizepicks", "row"]["books"][0].pop()
    after = edge.edges(None, "nba", [r], now + 1, snapshot=s)
    assert "fav" not in after["prizepicks|row"] and "evidence" not in after["prizepicks|row"]
    assert ev._FAIR == ev._LEGS == {}


def test_unrelated_sports_do_not_trigger_market_pricing(board, monkeypatch):
    monkeypatch.setattr(live, "active", lambda *a: pytest.fail("unrelated provider read"))
    assert ev.prices_for_board(None, "cs2", [], {}, (), 123) == ((), {}, 123)


def test_no_supplemental_rows_means_no_second_grading_pass(board, monkeypatch):
    import grade_every
    monkeypatch.setattr(card_books, "on", lambda: False)
    monkeypatch.setattr(live, "active", lambda *_: {})
    monkeypatch.setattr(edge, "_extra_records", lambda *_: [])
    monkeypatch.setattr(grade_every, "for_slips", lambda *_: pytest.fail("unexpected sizing"))
    status, doc = edge.build(None, "nba")
    assert status == 200 and doc["props"] and "fav" in doc["rows"]["underdog|un-p1"]
