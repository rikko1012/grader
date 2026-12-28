"""A front-only keeper may use a spare roster slot on one exact schedule."""
from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from sports import expansion_history as h, expansion_ladder as ladder
from sports.tests.test_soccer_front_history_1228 import rung

SEEN = "2026-12-28T07:33:00.528405Z"
NOW = datetime.fromisoformat(SEEN) + timedelta(seconds=60)
START = "2026-12-30T19:30:00Z"


@pytest.fixture
def match(tmp_path, monkeypatch):
    monkeypatch.setenv("SCOUT_EXPANSION_PP_LADDER", "1")
    monkeypatch.setenv("SOCCER_KEEPER_ROSTERS_1228", "1")
    monkeypatch.setattr(h, "now_utc", lambda: NOW.isoformat())
    game = dict(competition="eng.1", event_id="soccer:espn:eng.1:400:400", start=START, status="scheduled",
                participants=[dict(id="soccer:team:espn:366", name="Sunderland"),
                              dict(id="soccer:team:espn:360", name="Manchester United")])
    offer = dict(sport="soccer", platform="prizepicks", player="Robin Roefs", role="Goalkeeper",
                 player_id="soccer:prizepicks:319222", event_id="soccer:prizepicks:207710",
                 competition_code="eng.1", pp_league="EPL", team="Sunderland", teams=["Sunderland", "Man Utd"],
                 team_aliases=[["Sunderland", "Sunderland AFC"], ["Manchester United", "Manchester United FC"]],
                 match="Sunderland · Man Utd", label="Goalie Saves", stat="saves", scope="full_game", start=START)
    return game, offer


def publish(path, offer, primary=(), bad=False):
    raw = dict(sport="soccer", observed_at=SEEN, groups=[[offer, [rung(offer)]]])
    if bad:
        raw["groups"][0][1][0][1] += 1
    h.atomic_json(path / ladder.FILE, raw)
    source = dict(ok=True, combined=True, checked_at=SEEN, ladder=ladder._receipt(raw))
    h.atomic_json(path / "board.json", dict(sport="soccer", offers=primary, sources={"prizepicks": source}))


def roster(calls, error=False):
    def read(url, _):
        assert url.endswith("/roster")
        team = url.split("/")[-2]
        calls.append(team)
        return dict(team=dict(id="999" if error else team), athletes=[dict(id="440", displayName="Robin Roefs")])
    return read


def test_no_primary_offer_or_cached_match_roster(tmp_path, match, monkeypatch):
    game, offer = match
    publish(tmp_path, offer)
    calls, catalog = [], {"eng.1": {"400":game}}
    assert not h.offered_team_slate(catalog, tmp_path)
    h.first_rosters(catalog, roster(calls), tmp_path, now=NOW)
    assert calls == ["366"]
    assert h.resolve(offer, [game]) == dict(event_id=game["event_id"], competition="eng.1", player_id="soccer:player:espn:440")
    game.pop("players")
    h.first_rosters(catalog, roster(calls), tmp_path, slots=0, now=NOW + timedelta(seconds=20))
    assert calls == ["366"] and h.resolve(offer, [game])
    game.pop("players")
    monkeypatch.setenv("SOCCER_KEEPER_ROSTERS_1228", "0")
    h.first_rosters(catalog, roster(calls), tmp_path, now=NOW + timedelta(seconds=21))
    assert not h.resolve(offer, [game])


def test_primary_and_tab_slots_win_even_when_later(tmp_path, match):
    game, offer = match
    later = dict(game, event_id="soccer:espn:eng.1:404:404", start="2026-12-30T22:00:00Z",
                 participants=[dict(id="soccer:team:espn:1", name="AAA"),dict(id="soccer:team:espn:2", name="BBB")])
    primary = dict(offer, team="AAA", teams=["AAA","BBB"], start=later["start"], team_aliases=[[],[]],
                   event_id="soccer:prizepicks:404", variant="standard", offer_id="551")
    publish(tmp_path, offer, [primary])
    h.atomic_json(tmp_path / "pp-soccer-state.json", {"per":{"1":{"rows":[dict(primary, team="BBB")]}}})
    catalog = {"eng.1":{"400":game,"404":later}}
    calls = []
    h.first_rosters(catalog, roster(calls), tmp_path, slots=2, now=NOW)
    assert calls == ["1","2"] and not h.resolve(offer, [game])
    h.first_rosters(catalog, roster(calls), tmp_path, slots=1, now=NOW)
    assert calls == ["1","2","366"] and h.resolve(offer, [game])


@pytest.mark.parametrize("age", [-1, 21600, 21601])
def test_stale_or_future_roster_cannot_supply_a_player(tmp_path, match, age):
    game, offer = match
    publish(tmp_path, offer)
    player = dict(id="soccer:player:espn:440", name=offer["player"], team_id="soccer:team:espn:366",
                  identity_source="espn_team_roster")
    saved = dict(checked_at=(NOW - timedelta(seconds=age)).isoformat(), players=[player])
    h.atomic_json(tmp_path / "team-history-state.json", {"eng.1:soccer:team:espn:366":saved})
    calls = []
    h.first_rosters({"eng.1":{"400":game}}, roster(calls), tmp_path, slots=0, now=NOW)
    assert not calls and not h.resolve(offer, [game])


@pytest.mark.parametrize("fault", ["revision","expiry","kickoff","duplicate","opponent","competition","role","status","team"])
def test_absent_or_ambiguous_proof_never_resolves(tmp_path, match, fault):
    game, offer = match
    catalog = {"eng.1":{"400": game}}
    if fault == "kickoff":
        game["start"] = "2026-12-30T19:31:00Z"
    if fault == "duplicate":
        catalog["eng.1"]["401"] = dict(deepcopy(game), event_id="soccer:espn:eng.1:401:401")
    if fault == "opponent":
        game["participants"][1]["name"] = "Nottingham Forest"
    if fault == "competition":
        offer["competition_code"] = "eng.2"
    if fault == "role":
        offer["role"] = "Attacker"
    if fault == "status":
        game["status"] = "cancelled"
    publish(tmp_path, offer, bad=fault == "revision")
    calls = []
    at = NOW + timedelta(seconds=240) if fault == "expiry" else NOW
    h.first_rosters(catalog, roster(calls, error=fault == "team"), tmp_path, now=at)
    assert not h.resolve(offer, [game])
    assert calls == (["366"] if fault == "team" else [])
