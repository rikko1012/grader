"""Pregame, full-game, US BetRivers player pairs. No network or credentials."""
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace

import pytest

from sports import config
from sports.books import base, betrivers, bridge, live_prices

SEEN = "2026-12-26T02:34:02Z"
START = "2026-12-26T21:30:00Z"
NFL = config.league("nfl")
GAME = base.Event("101", "nfl", "Cincinnati at Indianapolis", "Indianapolis", "Cincinnati", START)
PLAYER = "nfl:player:espn:720000"
# Exact criterion strings observed in the US feed. All identifiers, people and
# test prices below are local fixtures.
MARKETS = (
    ("Total Interceptions Thrown by the Player - Including Overtime", "pass_int", .5),
    ("Total Pass Attempts", "pass_att", 28.5),
    ("Total Passing & Rushing Yards by the Player - Including Overtime", "pass_rush_yds", 234.5),
    ("Total Touchdown Passes Thrown by the Player - Including Overtime", "pass_td", 1.5),
)


def sample(label=MARKETS[0][0], line=.5, mid=122):
    return {"id": mid, "eventId": int(GAME.provider_event_id), "closed": START,
            "tags": ["OFFERED_PREMATCH", "BET_BUILDER"],
            "criterion": {"label": label, "lifetime": "FULL_TIME_OVERTIME"},
            "betOfferType": {"name": "Player Occurrence Line"},
            "outcomes": [
                {"betOfferId": mid, "id": mid * 10 + i, "participant": "Taylor Jones", "participantId": 110,
                 "type": "OT_" + side.upper(), "label": side, "line": int(line * 1000), "odds": odds,
                 "oddsAmerican": am, "changedDate": "2026-12-26T02:00:00Z", "status": "OPEN"}
                for i, (side, odds, am) in enumerate([("Over", 1880, "-114"), ("Under", 1950, "-105")])
            ]}


@pytest.fixture(autouse=True)
def provider_clock(monkeypatch):
    monkeypatch.setenv("SPORTS_BETRIVERS_OPERATOR", "rsiusoh")
    monkeypatch.setattr(betrivers, "time", SimpleNamespace(time=lambda: datetime.fromisoformat(SEEN).timestamp()))


def parse(*offers, **opts):
    return betrivers.parse_props(dict(betOffers=offers), NFL, GAME, **opts)


@pytest.mark.parametrize("label,stat,line", MARKETS)
def test_passing_pair_reaches_its_exact_live_group(label, stat, line):
    rows = parse(sample(label, line))
    assert [(r["side"], r["line"], r["price_decimal"]) for r in rows] == [("over", line, 1.88), ("under", line, 1.95)]
    assert all(r["jurisdiction"] == "oh" and r["market"] == stat and r["market_type"] == "standard"
               and r["provider_player_id"] == 110 and r["stat_label"] == label for r in rows)
    assert len({r["provider_selection_id"] for r in rows}) == 2
    resolver = SimpleNamespace(player=lambda name, team, eid: (PLAYER, None) if name == "Taylor Jones" and eid == "nfl:espn:2" else (None, "unknown"))
    batch = bridge.to_offers(rows, NFL, "espn:2", SEEN, resolver)
    assert not batch.quarantine
    assert live_prices._rows("nfl", "betrivers", "nfl:espn:2", SEEN, rows, batch.records) == [
        [PLAYER, stat, "full_game", line, 1.88, 1.95, "main"]]


@pytest.mark.parametrize("change", ["scope", "early", "live", "event", "kind", "promo", "prematch", "suspended",
                                    "missing", "side", "threshold", "selection", "name", "player", "market",
                                    "future", "odds", "team", "defense", "half", "ladder"])
def test_bad_revision_cannot_create_a_direct_price(change):
    row = sample()
    a, b = row["outcomes"]
    if change == "scope":
        row["criterion"]["lifetime"] = "FULL_TIME"
    elif change == "early":
        row["closed"] = "2026-12-26T21:00:00Z"
    elif change == "live":
        row["live"] = True
    elif change == "event":
        row["eventId"] += 1
    elif change == "kind":
        row["betOfferType"]["name"] = "Team Total"
    elif change == "promo":
        row["tags"].append("ODDS_BOOST")
    elif change == "prematch":
        row["tags"] = []
    elif change == "suspended":
        b["status"] = "SUSPENDED"
    elif change == "missing":
        row["outcomes"] = [a]
    elif change == "side":
        b["type"] = a["type"]
    elif change == "threshold":
        b["line"] += 1
    elif change == "selection":
        b["id"] = a["id"]
    elif change == "name":
        b["participant"] = "Another Person"
    elif change == "player":
        b["participantId"] += 1
    elif change == "market":
        b["betOfferId"] += 1
    elif change == "future":
        b["changedDate"] = "2026-12-26T02:35:00Z"
    elif change == "odds":
        b["oddsAmerican"] = "+150"
    elif change == "team":
        row["criterion"]["label"] = "Total Pass Attempts by the Team"
    elif change == "defense":
        row["criterion"]["label"] = "Total Interceptions by the Player - Including Overtime"
    elif change == "half":
        row["criterion"]["label"] = "Total Pass Attempts - First Half"
    elif change == "ladder":
        row["criterion"]["label"] = "2+ Touchdown Passes Thrown By The Player - Including Overtime"
    assert not parse(row)


def test_repeated_identity_and_provider_isolation():
    a = sample()
    b = sample(mid=123)
    assert len(parse(a, deepcopy(a))) == 2
    assert not parse(a, b)
    assert len(parse(a, sample(line=1.5))) == 4
    assert not parse(a, provider="unibet_au", book="unibet_au", region="au")
    assert not parse(a, region="unknown")


def yardage(name="Rushing Yards", level=50):
    standard = sample(f"Total {name} by the Player - Including Overtime", level - .5)
    milestone = sample(f"{level}+ {name} By The Player - Including Overtime", level, mid=123)
    milestone.pop("closed")
    milestone["outcomes"] = [dict(milestone["outcomes"][0], label="Yes", type="OT_YES",
                                  odds=1890, oddsAmerican="-113")]
    return standard, milestone


def handoff(rows):
    resolver = SimpleNamespace(player=lambda *_: (PLAYER, None))
    batch = bridge.to_offers(rows, NFL, "espn:2", SEEN, resolver)
    assert not batch.quarantine
    return live_prices._rows("nfl", "betrivers", "nfl:espn:2", SEEN, rows, batch.records)


@pytest.mark.parametrize("name,level,stat", [
    ("Receiving Yards", 10, "rec_yds"), ("Rushing Yards", 50, "rush_yds"), ("Passing Yards", 300, "pass_yds"),
])
def test_nfl_yardage_only_the_complete_standard_is_one_price_source(name, level, stat):
    pair, milestone = yardage(name, level)
    rows = parse(pair, milestone)
    assert len(rows) == 3 and all(o["_checked_yards"] for o in rows)
    assert handoff(rows) == handoff(parse(milestone, pair)) == [
        [PLAYER, stat, "full_game", level - .5, 1.88, 1.95, "main"]]
    # Keep the archive's real one-sided product. Do not source either side from it.
    assert handoff(parse(milestone)) == [[PLAYER, stat, "full_game", level - .5, 1.89, None, "alternate"]]
    assert handoff([rows[0], rows[-1]]) == handoff([rows[1], rows[-1]]) == []
    assert handoff(rows + [rows[-1]]) == []
    assert handoff(parse(pair, milestone, region="au")) == []


@pytest.mark.parametrize("field", [
    "marker", "participant", "selection", "offer", "market", "side", "deadline", "wrong_label",
    "missing_start", "changed", "line", "decimal", "kind", "live", "tags", "provider", "duplicate",
])
def test_nfl_yardage_overlapping_different_prices_require_original_product_proof(field):
    pair, milestone = yardage()
    yes = milestone["outcomes"][0]
    if field == "participant":
        yes["participantId"] += 10
    elif field == "selection":
        yes["id"] = pair["outcomes"][0]["id"]
    elif field == "offer":
        yes["betOfferId"] += 1
    elif field == "market":
        milestone["id"] = yes["betOfferId"] = pair["id"]
    elif field == "side":
        yes["type"] = "OT_OVER"
    elif field == "deadline":
        pair["closed"] = "2026-12-26T21:00:00Z"
    elif field == "wrong_label":
        pair["criterion"]["label"] = "Rushing Yards by the Player - Including Overtime"
    elif field == "missing_start":
        pair.pop("closed")
    elif field == "changed":
        yes.pop("changedDate")
    elif field == "line":
        yes["line"] = 49000
    elif field == "decimal":
        yes["oddsAmerican"] = "+140"
    elif field == "kind":
        milestone["betOfferType"]["name"] = "Team Total"
    elif field == "live":
        pair["live"] = True
    elif field == "tags":
        milestone["tags"] = []
    elif field == "duplicate":
        milestone["outcomes"].append(dict(yes, id=yes["id"] + 10))
    rows = parse(pair, milestone)
    assert len(rows) >= 3
    if field == "marker":
        rows[1].pop("_checked_yards")
    if field == "provider":
        rows[-1]["provider_player_id"] += 1
    assert handoff(rows) == handoff(rows[::-1]) == []
