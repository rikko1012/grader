"""Evidence that a moved or replaced participant cannot reuse a price-free history."""
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from offer_contracts import expansion_context as ctx
from sports import expansion_research as research, expansion_board as boards, store
from sports import expansion_soccer, player_research_lineups
from sports.expansion import isolated_database
from sports.expansion_history import atomic_json
from sports.tests.test_expansion_learning import setup


@pytest.fixture
def tennis(setup, monkeypatch):
    root, path, event, offer = setup
    offer.update(player_id="tennis:underdog:1", event_id="tennis:underdog:12", variant="balanced")
    atomic_json(path.parent / "matches.json", {event["event_id"]: event})
    offers = [offer]
    monkeypatch.setattr(boards, "board", lambda req: (200, {"offers": offers}))
    assert research.publish("tennis")["with_history"] == 1
    return offers, research.key(offer)


@pytest.mark.parametrize("field,change", [
    ("start", "2026-11-18T13:00:00Z"), ("opponent", "A New Opponent"), ("tour", "wta"),
    ("competition", "An unrelated competition"), ("player", "A New Player"),
])
def test_even_a_budget_cut_cannot_carry_stale_facts(tennis, field, change):
    offers, k = tennis
    offer = offers[0]
    assert k in research.attach("tennis", {"offers": offers})["research"]
    offer[field] = change
    assert research.key(offer) == k
    assert k not in research.attach("tennis", {"offers": offers})["research"]
    research.publish("tennis", budget_s=0)
    assert k not in research.saved("tennis")["players"]


def test_moving_price_reuses_the_exact_fixture_but_opposing_ids_must_be_unique(tennis):
    offers, k = tennis
    offers[0].update(line=9.5, revision="new")
    assert k in research.attach("tennis", {"offers": offers})["research"]
    offers.append(dict(offers[0], offer_id="2", opponent="Another Opponent"))
    assert k not in research.attach("tennis", {"offers": offers})["research"]
    research.publish("tennis")
    assert k not in research.saved("tennis")["players"]


@pytest.mark.parametrize("lineup_panel", [True, False])
def test_pregame_lineup_is_linked_to_one_event_and_player_in_the_actual_store(tmp_path, monkeypatch, lineup_panel):
    monkeypatch.setenv("SCOUT_EXPANSION_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(player_research_lineups, "enabled", lambda: lineup_panel)
    now = datetime.now(timezone.utc)
    before = (now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    later = (now + timedelta(minutes=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
    offer = dict(sport="soccer", platform="prizepicks", player="Player 99", role="Forward",
                 team="Team 2", teams=["Team 1", "Team 2"], competition_code="eng.1",
                 player_id="soccer:prizepicks:1", event_id="soccer:prizepicks:2", offer_id="1",
                 start=later, scope="full_game", stat="shots", variant="standard", line=1.5)
    ident = dict(competition="eng.1", event_id="soccer:espn:eng.1:1:1", player_id="soccer:player:espn:99")
    root = tmp_path / "soccer"
    root.mkdir()
    match = dict(event_id=ident["event_id"], start=later, competition="eng.1", status="scheduled",
                 players=[], participants=[])
    body = dict(header=dict(league=dict(slug="eng.1"), id="1"), rosters=[])
    # Both teams list 11 starters and 9 substitutes, each with a role.
    # Ordering all role facts first leaves the last 16 starters outside a 64-row read.
    for t, offset in (("1", 10), ("2", 80)):
        tid = "soccer:team:espn:" + t
        match["participants"].append(dict(id=tid, name="Team " + t))
        roster = []
        for i in range(20):
            pid = str(offset+i)
            roster.append(dict(athlete=dict(id=pid), starter=i < 11, position=dict(displayName="Forward")))
            match["players"].append(dict(id="soccer:player:espn:"+pid, team_id=tid, name="Player "+pid))
        body["rosters"].append(dict(team=dict(id=t), roster=roster))
    atomic_json(root / "current-matches.json", [match])
    monkeypatch.setattr(boards, "board", lambda req: (200, {"offers": [offer]}))
    with closing(store.connect(isolated_database(tmp_path, "eng.1"))) as db:
        rows = expansion_soccer.parse_context(body, match, before).records
        assert store.put_many(db, rows)["inserted"] == 80
    research.publish("soccer")
    facts = research.saved("soccer")["players"][research.key(offer)]
    assert facts["identity"] == ident
    assert ctx.substitute(offer, facts, datetime.now(timezone.utc).timestamp())
    assert facts["context_rows"][0]["value"] == "Listed substitute"
    assert not ctx.substitute(dict(offer, scope="second_half"), facts, now.timestamp())
