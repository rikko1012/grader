"""feeds-noblock-1221: DraftKings (via ESPN) sides.

The recorded NFL board (fixtures/games/espn_propbets_nfl_401873011.json, 2026-10-23) carries no odds at all: those thresholds stay
line-only (no side, no price). An "N+" milestone rung is one item per rung; when ESPN does attach odds.american to it, that price is
the Over at N - 0.5 by definition. No recorded body has a priced milestone item, so the priced cases below are the RECORDED NFL
milestone items with an odds.american field added; the Over/Under pair and equal-price cases are the existing hand-built shape of
test_draftkings_reported_odds.py."""
import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

from sports import game_books
from sports.games import espn_props, store
from sports.tests.conftest import fixture

EVENT = "401873011"
T = datetime(2026, 10, 23, 12, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.delenv("SPORTS_DK_MILESTONE_OVER", raising=False)


def _recorded():
    return fixture("games/espn_propbets_nfl_401873011.json")


def _parse(items):
    return espn_props.parse({"items": items}, "nfl", "football", EVENT, "100", "DraftKings")


def test_recorded_nfl_board_has_no_odds_and_stays_line_only():
    rows = _parse(_recorded()["items"])
    assert rows and all(r["reported_prices"] is None and r["price_over"] is None and r["price_under"] is None for r in rows)


def test_a_priced_milestone_rung_is_the_over_at_n_minus_half():
    items = [i for i in _recorded()["items"] if "Milestone" in i["type"]["name"]]
    rung = copy.deepcopy(items[0])
    rung["odds"] = {"american": {"value": "-150"}}
    r, = _parse([rung])
    assert r["kind"] == "milestone" and r["line"] == rung["current"]["target"]["value"] - 0.5
    assert r["price_over"] == -150 and r["price_under"] is None and json.loads(r["reported_prices"]) == [-150]


def test_rung_listed_twice_or_a_total_pair_gets_no_side():
    items = [i for i in _recorded()["items"] if "Milestone" in i["type"]["name"]]
    a, b = copy.deepcopy(items[0]), copy.deepcopy(items[0])
    a["odds"], b["odds"] = {"american": {"value": "-110"}}, {"american": {"value": "-110"}}
    r, = _parse([a, b])                                   # equal prices collapse to one value but two items: still no side
    assert r["price_over"] is None and json.loads(r["reported_prices"]) == [-110]
    totals = [i for i in _recorded()["items"] if i["type"]["name"].startswith("Total")]
    x, y = copy.deepcopy(totals[0]), copy.deepcopy(totals[0])
    x["odds"], y["odds"] = {"american": {"value": "-120"}}, {"american": {"value": "100"}}
    r, = _parse([x, y])
    assert r["kind"] == "line" and r["price_over"] is r["price_under"] is None
    z = copy.deepcopy(totals[0])
    z["odds"] = {"american": {"value": "-120"}}
    r, = _parse([z])                                      # a lone total price is still not a side
    assert r["price_over"] is None


def test_rollback_keeps_rungs_unordered(monkeypatch):
    monkeypatch.setenv("SPORTS_DK_MILESTONE_OVER", "0")
    rung = copy.deepcopy(next(i for i in _recorded()["items"] if "Milestone" in i["type"]["name"]))
    rung["odds"] = {"american": {"value": "+120"}}
    r, = _parse([rung])
    assert r["price_over"] is None and json.loads(r["reported_prices"]) == [120]


def test_side_reaches_the_reference_read_as_known(tmp_path):
    rung = copy.deepcopy(next(i for i in _recorded()["items"] if "Milestone" in i["type"]["name"]))
    rung["odds"] = {"american": {"value": "-150"}}
    rows = espn_props.parse({"items": [rung]}, "nfl", "football", EVENT, "100", "DraftKings",
                            {espn_props.ref_id(rung["athlete"]): {"player": "Example QB", "player_key": "exampleqb"}})
    db = store.connect(tmp_path / "g.db", dsn="")
    try:
        assert store.save_prop_lines(db, rows, T) == 1
        out = game_books.reference_props(db, "nfl", EVENT, T + timedelta(minutes=1))
        assert out and out[0]["price_side_known"] is True and out[0]["price_over"] == -150 and out[0]["kind"] == "milestone"
    finally:
        db.close()


def test_one_rung_split_by_opening_line_gets_no_side():
    """Review: the signature includes the opening line, so one rung listed twice with different `open` values makes two rows
    of one item each. Neither may be labelled Over: both write the same revision key, so the existing DK rule drops both."""
    items = [i for i in _recorded()["items"] if "Milestone" in i["type"]["name"]]
    a, b = copy.deepcopy(items[0]), copy.deepcopy(items[0])
    a["odds"], b["odds"] = {"american": {"value": "-150"}}, {"american": {"value": "+120"}}
    b["open"] = copy.deepcopy(a.get("open") or a["current"])
    b["open"]["target"]["value"] = a["current"]["target"]["value"] + 1
    a["open"] = copy.deepcopy(a["current"])
    rows = _parse([a, b])
    assert rows == []
