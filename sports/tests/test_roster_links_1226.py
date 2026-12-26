"""Checked names still require a fresh, unique matching event and player."""
import pytest

from sports import expansion_history as soccer
from sports.new_sports import identity, settle


NOW = "2026-12-26T01:35:00Z"
START = "2026-12-26T15:00:00Z"
END = "2026-12-26T20:00:00Z"


@pytest.mark.parametrize("native,platform,tag,team,role,book,source,name", [
    ("260541", "prizepicks", "PITT", "221", "WR", "Blue Hicks", "5102556", "Cataurus Hicks"),
    ("3c612ba5-e59a-484a-a19d-fb50f4113d35", "underdog", "PITT", "221", "WR", "Blue Hicks", "5102556", "Cataurus Hicks"),
    ("342464", "prizepicks", "MINN", "135", "RB", "TJ Thomas Jr.", "5224792", "TJ Thomas"),
])
def test_college_provider_name_with_role_cache_ambiguity_and_settlement(native, platform, tag, team, role, book, source, name):
    # Synthetic fixture IDs exercise independent changes of opponent and time.
    o = dict(sport="cfb", platform=platform, event_id=f"cfb:{platform}:9001", player_id=f"cfb:{platform}:{native}",
             team=tag, teams=[tag, "RIV"], opponent="RIV", role=role, player=book, start=START, scope="full_game",
             offer_id="line", stat="rec_yds" if role == "WR" else "rush_yds", line=14.5, sides={"over": {}})
    event = dict(sport="cfb", id="cfb:espn:9002", source="espn", observed_at=NOW, start=START, status="scheduled",
                 teams=[dict(id=team, aliases=[tag]), dict(id="9", aliases=["RIV"])])
    p = dict(sport="cfb", id=f"cfb:espn:{source}", name=name, role=role, team_id=team, observed_at=NOW)
    events, players, memo = [event], [p], {}
    got = identity.resolve(o, events, players, now=NOW, memo=memo)
    assert got["resolved"] and got["player_id"] == p["id"]
    assert settle.identity_problem(o, got) is None
    result = dict(sport="cfb", event_id=event["id"], player_id=p["id"], source="espn", known_at=END, observed_at=END,
                  start=START, scope="full_game", stats={o["stat"]: 22}, context={})
    assert settle.settle(o, got, "over", [result], settled_at=END)["status"] == "win"
    assert settle.settle(o, got, "over", [dict(result, player_id="cfb:espn:999")], settled_at=END)["status"] == "pending"
    for bad in [dict(role="QB"), dict(player_id=f"cfb:{platform}:999"), dict(event_id="nhl:prizepicks:9001"),
                dict(platform="other"), dict(teams=[tag, "OTHER"], opponent="OTHER"), dict(start="2026-12-26T15:01:00Z")]:
        assert not identity.resolve(dict(o, **bad), events, players, now=NOW, memo=memo)["resolved"], bad
    twin = dict(p, id="cfb:espn:999", name=book)
    for roster in ([p, twin], [twin], [dict(p, role="QB")], [dict(p, team_id="9")],
                   [dict(p, observed_at=START)], [dict(p, observed_at="2026-12-24T15:00:00Z")]):
        assert not identity.resolve(o, events, roster, now=NOW)["resolved"]
    assert not identity.resolve(o, [dict(event, source="other")], players, now=NOW)["resolved"]
    assert not identity.resolve(o, [event, dict(event, id="cfb:espn:9003")], players, now=NOW)["resolved"]


@pytest.mark.parametrize("native,book,role,comp,club,club_name,label,official,expected", [
    ("underdog:60d243f6-af1a-4cf7-b0ec-eb84c1d15228", "Eli Junior Kroupi", "Forward",
     "eng.1", "349", "AFC Bournemouth", "AFC Bournemouth", "Junior Kroupi", "361809"),
    ("prizepicks:319385", "Vitalii Mykolenko", "Defender",
     "eng.1", "368", "Everton", "Everton", "Vitaliy Mykolenko", "262594"),
    ("prizepicks:334670", "Abdul Fatawu Issahaku", "Attacker",
     "eng.1", "373", "Ipswich Town", "Ipswich Town", "Fatawu Issahaku", "318680"),
    ("prizepicks:231667", "Ollie Scarles", "Defender",
     "eng.2", "371", "West Ham United", "West Ham United", "Oliver Scarles", "350502"),
    ("prizepicks:185021", "Ben Brereton", "Attacker",
     "eng.2", "398", "Sheffield United", "Sheff Utd", "Ben Brereton Díaz", "251701"),
    ("prizepicks:298529", "Sam Szmodics", "Attacker",
     "eng.2", "374", "Derby County", "Derby County", "Sammie Szmodics", "223547"),
])
def test_soccer_provider_and_roster_binding(monkeypatch, native, book, role, comp, club, club_name, label, official, expected):
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213", "1")
    platform = native.split(":")[0]
    own = dict(id=f"soccer:team:espn:{club}", name=club_name)
    other = dict(id="soccer:team:espn:123", name="Rivals")
    player = dict(id=f"soccer:player:espn:{expected}", name=official, team_id=own["id"])
    game = dict(competition=comp, event_id=f"soccer:espn:{comp}:20:20", participants=[own, other],
                players=[player], status="scheduled", start=START)
    o = dict(sport="soccer", platform=platform, event_id=f"soccer:{platform}:55", player_id=f"soccer:{native}",
             player=book, role=role, start=START, team=label, teams=[label, "Rivals"], stat="shots")
    assert soccer.resolve(o, [game]) == dict(event_id=game["event_id"], player_id=player["id"], competition=comp)
    assert soccer.resolve(dict(o, player=official), [game])["player_id"] == player["id"]
    for bad in [dict(platform="unknown"), dict(event_id="tennis:prizepicks:55"), dict(player_id="soccer:prizepicks:0"),
                dict(role="Goalkeeper"), dict(start="2026-12-26T15:01:00Z"), dict(team="Rivals"),
                dict(teams=[label, "Other"]), dict(stat="goalie_saves_combo"), dict(competition_code="fra.1")]:
        assert soccer.resolve(dict(o, **bad), [game]) is None, bad
    other_id = dict(player, id="soccer:player:espn:1", name=book)
    for roster in ([other_id], [player, other_id], [dict(player, team_id=other["id"])], [player, player]):
        assert soccer.resolve(o, [dict(game, players=roster)]) is None
    assert soccer.resolve(o, [game, dict(game, event_id=f"soccer:espn:{comp}:21:21")]) is None
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213", "0")
    assert soccer.resolve(o, [game]) is None


@pytest.mark.parametrize("team,club,short,label,book", [
    ("383", "West Bromwich Albion", "West Brom", "West Bromwich", "West Brom"),
    ("333", "Bristol City", "Bristol City", "Bristol City", "Bristol C"),
    ("398", "Sheffield United", "Sheffield Utd", "Sheff Utd", "Sheff Utd"),
])
def test_championship_club_codes_are_source_and_competition_specific(team, club, short, label, book):
    own = dict(id=f"soccer:team:espn:{team}", name=club, short_name=short)
    other = dict(id="soccer:team:espn:123", name="Other")
    offer = dict(sport="soccer", platform="prizepicks", team=book, teams=[label, "Other"], start=START)
    event = dict(competition="eng.2", participants=[own, other], start=START)
    assert soccer.soccer_teams(offer, event) == [own]
    assert not soccer.soccer_teams(dict(offer, platform="underdog"), event)
    assert not soccer.soccer_teams(offer, dict(event, competition="eng.1"))
    assert not soccer.soccer_teams(offer, dict(event, start="2026-12-26T15:01:00Z"))
