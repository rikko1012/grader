import pytest
from workspace_h2h import enrich, h2h


@pytest.mark.parametrize("sport","cs2 lol nba nfl dota soccer tennis wnba nhl mlb cbb cfb cod valorant".split())
def test_meetings_change_comparison_only(sport):
    rec = dict(sport=sport,player=dict(opponent="Rivals"),offer=dict(line=14),
               scout=dict(projection=10,grade="B",units=.5))
    history = [dict(opponent="Rivals",value=21),dict(opponent="Rivals Academy",value=50)]
    d = dict(record=rec,history=dict(series=history))
    if sport not in ("soccer","tennis","dota"):
        d["h2h"] = h2h(history,"Rivals",14)
    out = enrich(d)
    assert out["matchup_estimate"]==11 and out["h2h"]["n"]==1
    assert "matchup_estimate" not in d and rec["scout"]==dict(projection=10,grade="B",units=.5)
    rec["scout"]["chance_withheld"]=True
    assert "matchup_estimate" not in enrich(d)
    rec["scout"]={}
    assert "matchup_estimate" not in enrich(d)


def test_maps_must_cover_entire_market():
    rec = dict(sport="cod",player=dict(opponent="M8"),offer=dict(line=38),
               market=dict(period="maps1_2"),scout=dict(projection=40))
    slot = dict(position=1, choices=[dict(weight=.5,mean=16),dict(weight=.5,mean=20)])
    assert "map_estimate" not in enrich(dict(record=rec,map_mix=[slot]))
    assert enrich(dict(record=rec,map_mix=[slot,dict(slot,position=2)]))["map_estimate"]==36


def test_dota_member_estimate_and_unknown_opponent():
    rec = dict(sport="dota",player=dict(opponent="Team A"),offer=dict(line=14),
               scout={},dota_estimate=dict(projection=10))
    d = dict(record=rec, history=dict(series=[dict(opponent="Team A",value=21)]))
    assert enrich(d)["matchup_estimate"]==11
    rec["player"]["opponent"]="TBD"
    assert "matchup_estimate" not in enrich(d)
