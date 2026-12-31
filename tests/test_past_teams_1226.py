import pytest
from workspace_newsports import _past_club


@pytest.mark.parametrize("sport,value,expected", [
    ("mlb",143,"PHI"), ("mlb","144","ATL"), ("nhl",20,"CGY"),
    ("nhl","68","UTA"), ("nhl","15","WSH"), ("mlb",10423,""),
    ("nhl","BOS","BOS"), ("valorant","100 Thieves","100 Thieves"),
    ("cfb","143","143"), ("mlb",None,""), ("mlb","108","LAA")])
def test_past_team_labels_do_not_turn_ids_into_opponents(sport,value,expected):
    assert _past_club(sport,value)==expected


@pytest.mark.parametrize("value,expected", [("14","TB"), (26,"LA"), ("1","NJ"), ("28","SJ"), ("TBL","TB"), ("TB","TB"), ("68","UTA")])
def test_hockey_opponents_read_like_the_board(value, expected):
    assert _past_club("nhl", value) == expected


def test_every_hockey_club_has_the_boards_code():
    """The 32 clubs as PrizePicks and Underdog print them on the board; the league's own codes differ for four."""
    board = set("ANA BOS BUF CAR CBJ CGY CHI COL DAL DET EDM FLA LA MIN MTL NJ NSH NYI NYR OTT PHI PIT SEA SJ STL TB TOR UTA VAN VGK WPG WSH".split())
    ids = [n for n in range(1, 31) if n != 11 and n != 27] + [52, 54, 55, 68]
    assert len(board) == 32 and {_past_club("nhl", n) for n in ids} == board
