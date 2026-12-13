"""PP abbreviates the club differently before and after the lineups are announced."""

from sports import expansion_history as h


def test_forest_requires_exact_team_opponent_and_one_player(monkeypatch):
    player = {"id": "soccer:player:espn:179497", "name": "Matz Sels", "team_id": "soccer:team:espn:393"}
    team = {
        "id": player["team_id"],
        "name": "Nottingham Forest",
        "abbreviation": "NFO",
        "short_name": "Nottm Forest",
    }
    rival = {"id": "soccer:team:espn:366", "name": "Sunderland"}
    offer = dict(
        sport="soccer",
        platform="prizepicks",
        teams=["Forest", "Sunderland"],
        team_aliases=[[], []],
        start="2026-12-13T14:00:00Z",
        player=player["name"],
        team="Forest",
        stat="fantasy_goalie",
        competition_code="eng.1",
    )
    match = dict(
        competition="eng.1",
        start=offer["start"],
        event_id="soccer:espn:eng.1:401878741:401878741",
        participants=[rival, team],
        players=[player],
    )
    assert h.resolve(offer, [match]) == {
        "competition": "eng.1",
        "event_id": match["event_id"],
        "player_id": player["id"],
    }
    for bad in [
        dict(offer, teams=["Forest", "Southampton"]),
        dict(offer, competition_code="eng.2"),
        dict(offer, team="Sunderland"),
        dict(offer, player="M Sels"),
        dict(offer, stat="goalie_saves_combo"),
    ]:
        assert not h.resolve(bad, [match])
    assert not h.resolve(offer, [dict(match, players=[player, dict(player, id="extra")])])
    assert not h.resolve(offer, [match, dict(match, event_id="second")])
    assert not h.resolve(offer, [dict(match, participants=[dict(team, id="unknown"), rival])])
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213", "0")
    assert not h.resolve(offer, [match])
