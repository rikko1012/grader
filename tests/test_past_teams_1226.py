import pytest
from workspace_newsports import _past_club


@pytest.mark.parametrize("sport,value,expected", [
    ("mlb",143,"PHI"), ("mlb","144","ATL"), ("nhl",20,"CGY"),
    ("nhl","68","UTA"), ("nhl","15","WSH"), ("mlb",10423,""),
    ("nhl","BOS","BOS"), ("valorant","100 Thieves","100 Thieves"),
    ("cfb","143","143"), ("mlb",None,""), ("mlb","108","LAA")])
def test_past_team_labels_do_not_turn_ids_into_opponents(sport,value,expected):
    assert _past_club(sport,value)==expected
