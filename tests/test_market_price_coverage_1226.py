"""Worksheet coverage. Real server and client pricing, synthetic, open quotes."""
import pytest

import workspace_markets as wm
from tests.test_pricing_1220 import NOW, market, pricing_doc, scan


BOOKS = [("fanduel", 2.20, 1.77), ("betrivers", 1.95, 1.90), ("hardrockbet", 1.80, 2.08)]


def read(groups):
    return wm._pricing_view(dict(enumerate(groups)), "nba", NOW, {book for book, _, _ in BOOKS})


def prop(stat, player, age=20, size=3):
    return market(12.5, BOOKS[:size], player=player, name=player, stat=stat, age=age)


def test_busy_nba_keeps_the_best_real_market_per_stat_then_the_top_remaining_quotes():
    groups = [prop("assists", f"assist-{i}", age=i + 1) for i in range(250)]
    groups.extend((prop("points", "prior", 300), prop("rebounds", "rebound", 291),
                   prop("points", "points", 275), prop("threes", "threes", 340)))
    pane = read(groups)
    players = [m["player"] for m in pane["markets"]]
    assert pane["trimmed"] and len(players) == 250
    assert players == [f"assist-{i}" for i in range(247)] + ["points", "rebound", "threes"]
    assert all(len(m["quotes"]) == 3 for m in pane["markets"])


def test_quote_limit_skips_a_group_that_wont_fit_without_losing_a_later_complete_group(monkeypatch):
    monkeypatch.setattr(wm, "PRICING_QUOTES", 8)
    groups = [prop("assists", "a"), prop("points", "p"), prop("rebounds", "r", size=2),
              prop("assists", "more", age=22)]
    pane = read(groups)
    assert pane["trimmed"]
    assert [m["player"] for m in pane["markets"]] == ["a", "p", "r"]
    assert sum(len(m["quotes"]) for m in pane["markets"]) == 8


def test_one_stat_does_not_block_a_smaller_bucket_that_still_fits(monkeypatch):
    monkeypatch.setattr(wm, "PRICING_QUOTES", 5)
    groups = [prop("assists", "a"), prop("assists", "b"), prop("assists", "c", size=2)]
    assert [m["player"] for m in read(groups)["markets"]] == ["a", "c"]


@pytest.mark.parametrize("stat", ["points", "rebounds", "threes", "pra", "stocks"])
def test_the_selected_stat_survives_the_real_client_and_does_not_change_slip_eligibility(monkeypatch, stat):
    groups = [prop("assists", "a"), prop("assists", "b"), prop(stat, "target", 25)]
    original = pricing_doc(monkeypatch, groups)
    monkeypatch.setattr(wm, "PRICING_MARKETS", 2)
    current = pricing_doc(monkeypatch, groups)
    for key in ("ev", "arbitrage", "ev_model", "flagged", "excluded", "comparisons", "closest", "closest_pairs"):
        assert current["sports"]["nba"][key] == original["sports"]["nba"][key]
    filters = {"stat": stat.title()}
    assert scan(current, "ev", filters=filters)["rows"]
    assert scan(current, "arb", filters=filters)["rows"]


def test_thin_expired_and_incompatible_sources_cannot_displace_valid_pairs(monkeypatch):
    monkeypatch.setattr(wm, "PRICING_MARKETS", 2)
    groups = [prop("assists", "one"), prop("assists", "two", 8), prop("points", "thin", size=1),
              prop("rebounds", "old", 1900), prop("fantasy_score", "unsettled")]
    groups.append(prop("turnovers", "locked"))
    groups[-1]["recs"][0]["event"]["locked"] = True
    pane = read(groups)
    assert [m["player"] for m in pane["markets"]] == ["two", "one"]


def test_actual_quote_budget_leaves_room_for_non_assists_and_complete_ladders():
    groups = []
    for player in range(202):
        for n in (3.5, 4.5):
            groups.append(market(n, BOOKS, stat="assists", player=str(player), age=5))
    groups.append(prop("rebounds", "rebound", 55))
    groups.append(prop("turnovers", "turnover", 22))
    pane = read(groups)
    assert pane["trimmed"] and len(pane["markets"]) == 201
    assert sum(len(m["quotes"]) for m in pane["markets"]) == 1200
    assert [m["stat"] for m in pane["markets"][-2:]] == ["turnovers", "rebounds"]
    assert all(len(m["quotes"]) == 6 for m in pane["markets"][:-2])


def test_nfl_follows_the_same_selection_rule_and_keeps_quote_families(monkeypatch):
    monkeypatch.setattr(wm, "PRICING_MARKETS", 3)
    groups = [prop("rec", "a", 1), prop("rec", "b", 2), prop("rec", "c", 3),
              prop("rush_yds", "d", 25), prop("pass_yds", "e", 30)]
    prices = wm._pricing_view(dict(enumerate(groups)), "nfl", NOW, tuple(b[0] for b in BOOKS))
    assert [m["stat"] for m in prices["markets"]] == ["rec", "rush_yds", "pass_yds"]
    assert all(len(m["quotes"]) == 3 for m in prices["markets"])
