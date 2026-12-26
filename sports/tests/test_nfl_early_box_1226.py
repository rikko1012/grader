"""Earlier NFL evidence survives one explained exception. No imputed result."""
import json
import pytest
from history_point.offer_stats import FIRST_RUSH
from sports import listed_stats as scores


def plays():
    def snap(i, q, kind, yards, **roles):
        return dict(seq=i, play_id=str(i), period=q, type=kind, yards=yards, athletes=json.dumps([
            dict(id=k, role=name) for name,k in roles.items()]))
    return [snap(1,1,"Rush",4,rusher="7"),
            snap(2,1,"Pass Reception",9,passer="3",receiver="9"),
            snap(3,2,"Rush",3,rusher="7"),
            dict(snap(4,2,"Rush",-10,rusher="7"),penalty=1),
            snap(5,3,"Rush",5,rusher="7"),
            snap(6,4,"Fumble Recovery (Opponent)",0,passer="3",receiver="9",fumbler="9")]


def final():
    return {"7":dict(rush_yds=14, rush_att=4, rush_td=0, longest_rush=5),
            "3":dict(pass_yds=17, pass_cmp=2, pass_att=2, pass_td=0),
            "9":dict(rec=2, rec_yds=17, rec_td=0, longest_reception=9)}


def test_retain_earlier_plays_but_never_return_a_subtracted_gain():
    game = scores.football(plays(),final())
    assert game["7"]["full_game"][FIRST_RUSH]==game["7"]["q1"]["rush_yds"]==4
    assert "rush_yds" not in game["7"]["first_half"]
    assert "rush_yds" not in game["7"]["q2"]
    assert "first_5_rush" not in game["7"]["full_game"]
    assert game["3"]["q1"]["pass_yds"] == game["9"]["first_half"]["rec_yds"]==9
    assert "pass_yds" not in game["3"]["q4"]
    assert "longest_completion" not in game["3"]["full_game"]
    assert "rec_yds" not in game["9"]["second_half"]


@pytest.mark.parametrize("failure",["first", "two", "no_flag", "order", "missing", "duplicate", "fraction",
                                    "wrong_long", "missing_long", "td", "attempts", "range", "flagged_td"])
def test_malformed_or_ambiguous_rush_history(failure):
    ps=plays()
    box=final()
    if failure=="first":
        ps[0]["penalty"]=1
        ps[3]["penalty"]=0
    if failure=="two": ps[2]["penalty"]=1
    if failure=="no_flag": ps[3]["penalty"]=0
    if failure=="order":ps[2]["seq"]=1
    if failure=="missing":ps[-1]["period"]=3
    if failure=="duplicate":ps[1]["play_id"]=ps[0]["play_id"]
    if failure=="fraction":box["7"]["rush_yds"]=14.9
    if failure=="wrong_long":box["7"]["longest_rush"]=9
    if failure=="missing_long":del box["7"]["longest_rush"]
    if failure=="td":box["7"]["rush_td"]=1
    if failure=="attempts":box["7"]["rush_att"]=3
    if failure=="range":box["7"].update(rush_yds=150,longest_rush=138)
    if failure=="flagged_td":
        ps[3]["type"]="Rushing Touchdown"
        box["7"]["rush_td"]=1
    assert FIRST_RUSH not in scores.football(ps,box)["7"]["full_game"]


def test_recovered_completion_reconciles_to_each_game_box():
    ps=plays()
    ps[-1].update(type="Fumble Recovery (Own)", yards=8)
    game=scores.football(ps,final())
    assert game["3"]["q4"]["pass_yds"] == game["9"]["q4"]["rec_yds"]==8
    assert game["9"]["q4"]["rec"]==1


@pytest.mark.parametrize("failure",["sack","invalid","lateral","unknown","mismatch","interference","offense","pass_att","missing_q"])
def test_fumbles_do_not_guess_the_participants(failure):
    ps=plays()
    box=final()
    event=ps[-1]
    roles=json.loads(event["athletes"])
    if failure=="sack":roles.pop(1)
    if failure=="invalid":roles.append(roles[1])
    if failure=="lateral":roles.append(dict(id="8",role="lateral"))
    if failure=="unknown":roles[2]["id"]="81"
    if failure=="mismatch":box["3"]["pass_cmp"]=1
    if failure=="interference":event["penalty"]=1
    if failure=="offense":roles.append(dict(id="5",role="rusher"))
    if failure=="pass_att":box["3"]["pass_att"]=3
    if failure=="missing_q":ps[4]["period"]=2
    event["athletes"]=json.dumps(roles)
    game=scores.football(ps,box)
    if failure not in ("mismatch","pass_att"):assert "rec" not in game["9"]["q1"]
    if failure != "invalid":assert "pass_yds" not in game["3"]["q1"]
