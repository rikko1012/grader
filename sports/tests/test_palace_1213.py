"""Exact ESPN team identity survives changes to the PrizePicks game label."""
import pytest
from sports import expansion_history as history
from sports.expansion_research import _resolver

CRY = "soccer:team:espn:384"
MU = "soccer:team:espn:360"
AT = "2026-12-13T19:00:00Z"
D = "soccer:player:espn:234172"
E = "soccer:espn:eng.1:401879207:401879207"
MATCH = dict(event_id=E, competition="eng.1", start=AT, status="scheduled",
    participants=[dict(id=CRY, name="Crystal Palace", abbreviation="CRY", short_name="C Palace"),
                  dict(id=MU, name="Manchester United", abbreviation="MAN", short_name="Man Utd")],
    players=[dict(team_id=CRY,id=D,name="Dean Henderson"),
             dict(team_id=MU,id="soccer:player:espn:124091",name="Bruno Fernandes")])
SHORT = dict(sport="soccer", platform="prizepicks", event_id="soccer:prizepicks:204079",
             team="Palace",teams=["Man Utd","Palace"],team_aliases=[[],[]],
             stat="saves",player="Dean Henderson",player_id="soccer:prizepicks:336386",
             start=AT,competition_code="eng.1")


def test_same_keeper_regardless_of_which_label_arrives_first():
    long = dict(SHORT, teams=["Man Utd","Crystal Palace"],
                team_names=["Crystal Palace"], team_aliases=[["Manchester United"],["Crystal Palace"]])
    expected = dict(competition="eng.1",event_id=E,player_id=D)
    for pair in ((long,SHORT),(SHORT,long)):
        one = _resolver(history,"soccer",[MATCH],{})
        for o in pair:
            assert one(o) == expected
            assert [t["id"] for t in history.soccer_teams(o, MATCH)] == [CRY]
        other = dict(SHORT,player="Bruno Fernandes",player_id="soccer:prizepicks:another",team="Man Utd")
        assert one(other)["player_id"] == "soccer:player:espn:124091"


@pytest.mark.parametrize("change", [
    dict(teams=["Palace", "Newcastle"]), dict(team="Man Utd"),dict(stat="goalie_saves_combo"),
    dict(team="Palac"),dict(start="2026-12-14T19:00:00Z"),dict(competition_code="ita.1"),
])
def test_offers_still_require_unique_player_fixture_and_competition(change):
    assert history.resolve(dict(SHORT,**change),[MATCH]) is None


def test_no_match_on_wrong_club_or_with_opt_out(monkeypatch):
    altered = dict(MATCH,participants=[dict(MATCH["participants"][0],id="soccer:team:espn:999"),MATCH["participants"][1]])
    assert not history.soccer_teams(SHORT, altered)
    assert not history.resolve(SHORT,[MATCH,dict(MATCH,event_id=E+"b")])
    monkeypatch.setenv("SOCCER_VERIFIED_LINKS_1213","0")
    assert not history.resolve(SHORT,[MATCH])
