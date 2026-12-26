"""A same-game member link is a constraint, never two-player proof."""
from copy import deepcopy
import pytest

from offer_contracts import cfb_pairs as contract
from sports.new_sports import cfb_pairs, discover, member_research, store
from sports.tests.test_cfb_pairs_1226 import ASOF, sample


def test_inherited_game_link_keeps_exact_pair_history(tmp_path, monkeypatch):
    row, event, players, games = sample()
    linked = dict(deepcopy(row), link={"event_id": event["id"]})
    original_offer = deepcopy(linked["offer"])
    directory = tmp_path / "cfb"
    store.append(directory / "history.db", games)
    monkeypatch.setattr(discover, "load", lambda *a: ([event], players))
    for current in (row, linked):
        member_research.attach(directory, "cfb", [current], ASOF, 50000, 3)
        assert contract.verified(current)
    assert row == linked
    assert linked["offer"] == original_offer
    assert linked["link"] == {"event_id": event["id"]}
    assert not linked.keys() & {"forecast", "policy", "research_log"}
    card = contract.card(linked, lambda t, s: t[:10])
    assert card["common"][0]["parts"] == [194, 255]


@pytest.mark.parametrize("change", [
    {"link": {"event_id": "cfb:espn:9002"}},
    {"link": {"event_id": "cfb:espn:9001", "player_id": "cfb:espn:4870906"}},
    {"link": {"event_id": "cfb:espn:9001", "other": None}},
    {"link": {"player_id": "cfb:espn:4870906"}},
    {"link": None}, {"link": {}}, {"link": []}, {"pair_log": []}, {"forecast": {}},
])
def test_existing_conflicts_held_before_any_history_read(change):
    row, event, players, _ = sample()
    row["link"] = {"event_id": event["id"]}
    row.update(change)
    before = deepcopy(row)
    assert not cfb_pairs.attach(row, [event], players, ASOF, {}, lambda _: pytest.fail("read"), 50000)
    assert row == before


@pytest.mark.parametrize("problem", ["role", "player", "time", "event", "budget"])
def test_matching_event_alone_never_supplies_a_player_or_box(problem):
    row, event, players, games = sample()
    row["link"] = {"event_id": event["id"]}
    if problem == "role":
        players[0]["role"] = "WR"
    if problem == "player":
        players.pop()
    if problem == "time":
        event["start"] = "2026-12-27T01:59:00Z"
    if problem == "event":
        event["id"] = "cfb:espn:9002"
    before = deepcopy(row)
    budget = 1 if problem == "budget" else 50000
    prior = lambda pid: [g for g in games if g["player_id"] == pid]
    assert not cfb_pairs.attach(row, [event], players, ASOF, {}, prior, budget)
    assert row == before and not contract.verified(row)
