"""Exercise exact joins, source controls and abstentions with synthetic pregame captures."""
from copy import deepcopy
import json

import pytest

from sports.model import edge_signals as edge, universal_projector as projector


def at(hm):
    return "2026-12-22T" + hm + ":00Z"


@pytest.fixture
def receipt(monkeypatch):
    for k in ("SPORTS_UNIVERSAL_PROJECTOR", "SPORTS_EDGE_SIGNALS"):
        monkeypatch.setenv(k, "1")
    market = dict(sport="nba", stat="points", event_id="nba:espn:10", player_id="nba:player:espn:4",
                  scope="full_game", line=20.5, start_utc=at("12:30"))
    key = dict(market, platform="prizepicks", variant="standard", offer_id="102", revision="r1")
    terms = dict(availability="open", status="scheduled", sides=["over", "under"], promotional=False,
                 lock_utc=at("12:20"), expires_at=at("12:09"))
    forecast = dict(key, model_version="sm-1", forecast_id="f", input_asof=at("11:58"),
                    forecast_at=at("12:01"), captured_at=at("12:02"), projection_mean=17.,
                    p_over=.35, p_under=.65, p_push=0.)
    books = [dict(market, **terms, platform=book, variant="main", offer_id=book+"123", revision="v",
                  observed_at=at(t), over_odds=130, under_odds=-165)
             for book, t in (("fanduel", "12:03"), ("betrivers", "12:04"))]
    return dict(as_of=at("12:05"), target=dict(key, **terms, observed_at=at("12:00")),
                forecast=forecast, references=books)


def read(ctx, **kwargs):
    out = projector.project_prop("nba","points",20.5,context=ctx,**kwargs)
    assert out["research_only"] and not out["projected"]
    assert not any(out[k] for k in ("stake_allowed","autobuild_eligible","display_gradable","edge_tags"))
    assert all(out[k] is None for k in ("recommended_tier","edge_score","p_over","p_under","p_push",
                                       "best_side","best_chance","projection_mean","adjusted_mean"))
    json.dumps(out, allow_nan=False)
    return out


def test_exact_pair_preserves_incumbent(receipt):
    before = deepcopy(receipt)
    out = read(receipt, base_mean=17)
    assert receipt == before
    assert out["available"] and out["reason"] == "comparison_only"
    comparison = out["comparison"]
    assert comparison["incumbent_over"] == .35
    assert comparison["relation"] == "same_direction"
    assert set(comparison["family_over"]) == {"fanduel", "kambi"}
    assert all(.4 < p < .5 for p in comparison["family_over"].values())


def test_preserve_disagreement_and_no_invented_side(receipt):
    for i, reason in enumerate(("books_disagree", "incumbent_disagrees")):
        receipt["references"][i].update(over_odds=-165, under_odds=130)
        assert read(receipt)["comparison"]["relation"] == reason
    receipt["forecast"].update(p_over=.5, p_under=.5)
    assert read(receipt)["comparison"]["relation"] == "neutral"


@pytest.mark.parametrize("flag", ["SPORTS_EDGE_SIGNALS","SPORTS_UNIVERSAL_PROJECTOR"])
def test_flag_off_is_empty(receipt,monkeypatch,flag):
    monkeypatch.delenv(flag)
    assert not read(receipt)["available"]


@pytest.mark.parametrize("which,change", [
    ("target",dict(player_id="unlinked")), ("target",dict(event_id="nba:espn:")),
    ("target",dict(variant="demon")), ("target",dict(scope="quarter_1")),
    ("target",dict(observed_at=at("12:02"))), ("target",dict(observed_at=at("11:55"))),
    ("target",dict(promotional="false")), ("target",dict(status="started")),
    ("target",dict(expires_at=at("12:05"))), ("target",dict(sides=["over"])),
    ("target",dict(lock_utc=at("12:05"))), ("target",dict(availability="closed")),
    ("forecast",dict(model_version="sm-2")), ("forecast",dict(revision="old")),
    ("forecast",dict(player_id="nba:player:espn:3")), ("forecast",dict(stat="rebounds")),
    ("forecast",dict(offer_id="9")), ("forecast",dict(scope="half")),
    ("forecast",dict(rule="unverified")), ("forecast",dict(input_asof=at("12:02"))),
    ("forecast",dict(forecast_at=at("12:03"))), ("forecast",dict(captured_at=at("12:03"))),
    ("forecast",dict(p_push=.01)), ("forecast",dict(p_under=True)), ("forecast",dict(p_over=.1)),
    ("forecast",dict(projection_mean=float("inf"))), ("forecast",dict(actual_minutes=13)),
    ("forecast",dict(projection_mean=-1.)), ("forecast",dict(p_over=.5000001,p_under=.5000001)),
    ("forecast",dict(actual=9)), ("forecast",dict(features={"final_score":121})),
    ("book",dict(platform="unibet_au")), ("book",dict(platform="oddsapi:betrivers")),
    ("book",dict(platform="draftkings")), ("book",dict(platform="prizepicks")),
    ("book",dict(platform="kalshi")), ("book",dict(player_id="nba:player:espn:8")),
    ("book",dict(line=21.5)), ("book",dict(sides=["over"])), ("book",dict(line=True)),
    ("book",dict(expiry=at("12:01"))), ("book",dict(lock_utc=at("12:05"))),
    ("book",dict(observed_at=at("12:06"))), ("book",dict(observed_at=at("12:02"))),
    ("book",dict(over_odds=0)), ("book",dict(under_odds=float("nan"))),
    ("book",dict(stat="assists")), ("book",dict(start_utc=at("12:29"))),
    ("book",dict(status="cancelled")), ("book",dict(settled_at=at("12:30"))),
])
def test_reject_bad_receipt(receipt,which,change):
    row = receipt["references"][0] if which == "book" else receipt[which]
    row.update(change)
    out = read(receipt)
    assert not out["available"] and out["reason"] and out["comparison"] is None


def test_no_undated_or_conflicting_claims(receipt):
    for key, val in (("sharp_p_over",.9), ("teammate_absence_confirmed","false"), ("actual_value",7)):
        assert not read(dict(receipt, **{key:val}))["available"]
    assert not read(receipt,base_mean=20.5)["available"]
    assert not read(dict(receipt,as_of=at("12:05")[:-1]))["available"]
    assert not read(dict(receipt,references=receipt["references"][:1]))["available"]
    assert not edge.evaluate_edge("nba","points",20.5,17,.65,"over",receipt)["available"]


@pytest.mark.parametrize("odds", [(True,-110), (1.95,-110), (125,125), (-180,-180),
                                  (float("inf"),-110), ("-110",-110)])
def test_no_bad_prices(odds):
    with pytest.raises(ValueError):
        edge.novig_two_way(*odds)


def test_optional_stat_cannot_masquerade_as_incumbent(receipt, monkeypatch):
    monkeypatch.setenv("NBA_STATS8", "1")
    for row in [receipt["forecast"], receipt["target"], *receipt["references"]]:
        row["stat"] = "steals"
    out = projector.project_prop("nba", "steals", 20.5, context=receipt)
    assert not out["available"] and out["reason"] == "native_market_required"


def test_book_clock_spread_exceeds_window(receipt):
    receipt["references"][1]["observed_at"] = at("12:06")
    receipt["as_of"] = at("12:06")
    assert read(receipt)["reason"] == "reference_chronology"
