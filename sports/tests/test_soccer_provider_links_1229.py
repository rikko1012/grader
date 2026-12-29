"""Official roster identities remain bound to the exact scheduled matchup."""
import pytest

from sports import expansion_history as history


@pytest.mark.parametrize("native,book,role,comp,club,club_name,label,official,expected", [
    ("underdog:72dbed1d-278e-412b-b5de-fd60f7f545e8", "Jorgen Strand Larsen", "Forward",
     "eng.1", "384", "Crystal Palace", "Crystal Palace", "Jørgen Strand Larsen", "252747"),
    ("underdog:36fd666e-37e4-46f7-940f-28da1530a571", "Treymaurice Nyoni", "Midfielder",
     "eng.1", "364", "Liverpool", "Liverpool FC", "Trey Nyoni", "356075"),
    ("prizepicks:354639", "Luke Mitchell", "Midfielder",
     "aus.1", "8352", "Wellington Phoenix", "Wellington", "Luke James Mitchell", "5323864"),
    ("prizepicks:354637", "Dylan Gardiner", "Defender",
     "aus.1", "8352", "Wellington Phoenix", "Wellington", "Dylan Richard Gardiner", "5323863"),
    ("prizepicks:353956", "Tze-Xuan Loke", "Attacker",
     "aus.1", "8352", "Wellington Phoenix", "Wellington", "Xuan Loke", "388502"),
    ("prizepicks:332933", "Tom Hamer", "Defender",
     "eng.2", "314", "Lincoln City", "Lincoln", "Thomas Hamer", "263103"),
    ("prizepicks:206058", "Mattie Pollock", "Defender",
     "eng.2", "395", "Watford", "Watford", "Matthew Pollock", "281721"),
    ("prizepicks:331363", "Aune Heggebø", "Attacker",
     "eng.2", "383", "West Bromwich Albion", "West Brom", "Aune Heggebo", "272749"),
    ("prizepicks:332942", "Felix Myhre", "Midfielder",
     "eng.2", "383", "West Bromwich Albion", "West Brom", "Felix Horn Myhre", "251618"),
    ("prizepicks:331173", "Chris Forino", "Defender",
     "eng.2", "358", "Bolton Wanderers", "Bolton", "Christian Forino Joseph", "326207"),
    ("prizepicks:331579", "Dom Ballard", "Attacker",
     "eng.2", "333", "Bristol City", "Bristol C", "Dominic Ballard", "328040"),
    ("prizepicks:331118", "Rob Atkinson", "Defender",
     "eng.2", "333", "Bristol City", "Bristol C", "Robert Atkinson", "41966"),
])
def test_verified_scheduled_squad(monkeypatch, native, book, role, comp, club, club_name, label, official, expected):
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213", "1")
    platform = native.split(":")[0]
    own = dict(id=f"soccer:team:espn:{club}", name=club_name,
               short_name={"8352": "Wellington", "358": "Bolton", "383": "West Brom"}.get(club, club_name))
    other = dict(id="soccer:team:espn:98765", name="Rivals")
    player = dict(id=f"soccer:player:espn:{expected}", name=official, team_id=own["id"])
    start = "2026-12-29T19:45:00Z"
    game = dict(competition=comp, event_id=f"soccer:espn:{comp}:20:20", participants=[own, other],
                players=[player], status="scheduled", start=start)
    offer = dict(sport="soccer", platform=platform, event_id=f"soccer:{platform}:55",
                 player_id=f"soccer:{native}", player=book, role=role, start=start, team=label,
                 teams=[label, "Rivals"], stat="shots")
    if platform == "underdog":
        offer["team_aliases"] = [[club_name], ["Rivals"]]
    assert history.resolve(offer, [game]) == dict(event_id=game["event_id"], player_id=player["id"], competition=comp)
    assert history.resolve(dict(offer, player=official), [game])["player_id"] == player["id"]
    for bad in (dict(start="2026-12-29T19:46:00Z"), dict(role="Goalkeeper"), dict(player=book.split()[-1]),
                dict(platform="other"), dict(player_id=f"soccer:{platform}:0"),
                dict(teams=[label, "Other"], team_aliases=[[club_name], ["Other"]]),
                dict(team="Rivals"), dict(stat="goalie_saves_combo"), dict(competition_code="fra.1"),
                dict(event_id="tennis:prizepicks:55")):
        assert history.resolve(dict(offer, **bad), [game]) is None, bad
    other_id = dict(player, id="soccer:player:espn:1", name=book)
    transfer = dict(player, team_id=other["id"])
    for roster in ([], [player, other_id], [other_id], [transfer], [player, transfer], [player, player],
                   [dict(player, name="Unknown")]):
        assert history.resolve(offer, [dict(game, players=roster)]) is None
    assert history.resolve(offer, [game, dict(game, event_id=f"soccer:espn:{comp}:21:21")]) is None
    assert history.resolve(offer, [dict(game, status="in_progress")]) is None
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213", "0")
    assert history.resolve(offer, [game]) is None
