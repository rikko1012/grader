"""Prove full-game scoreboard and athlete identity before period research."""
from datetime import datetime
import json
import pytest

from sports.new_sports import splits, split_collect, store, identity
from sports.tests.test_verified_splits_1213 import _cfb, _role, ASOF, AT


def test_reconciles_unique_period_marker_only_as_half_boundary():
    a,b,c=_cfb()
    b["items"][4]["type"]["text"]="End Period"
    assert splits.football(a,b,c,ASOF)[1]["stats"]["first_half:rec_td"]==1
    b["items"][4]["type"]["text"]="Timeout"
    assert not splits.football(a,b,c,ASOF)
    b["items"][4]["type"]["text"]="End Period"
    b["items"][-1]["homeScore"]=0
    assert not splits.football(a,b,c,ASOF)


def test_missing_non_scoring_role_only_for_athlete_absent_from_boxes():
    a,b,c=_cfb()
    role=_role("rusher","9")
    role.pop("statistics")
    b["items"][0]["participants"].append(role)
    assert len(splits.football(a,b,c,ASOF))==2
    role["statistics"]={"$ref":"bad"}
    with pytest.raises(ValueError):
        splits.football(a,b,c,ASOF)
    role.pop("statistics")
    role["athlete"]=_role("rusher","4")["athlete"]
    with pytest.raises(ValueError):
        splits.football(a,b,c,ASOF)


def test_scoring_roles_still_require_full_proof():
    a,b,c=_cfb()
    p=_role("rusher","9")
    p.pop("statistics")
    b["items"][3]["participants"].append(p)
    with pytest.raises(ValueError):
        splits.football(a,b,c,ASOF)


def test_score_ledger_and_box_can_agree_on_tds_even_when_sack_yards_are_bad():
    a,b,c=_cfb()
    b["items"][0]["statYardage"]=49
    s=splits.football(a,b,c,ASOF)[0]["stats"]
    assert s["first_half:rush_td"]==0 and "first_half:rush_yds" not in s
    assert "q1:rush_yds" not in s
    c[0]["stats"]["rush_td"]=1
    assert not any(k.endswith("rush_td") for k in splits.football(a,b,c,ASOF)[0]["stats"])
    del c[0]["stats"]["rush_td"]
    assert not any(k.endswith("rush_td") for k in splits.football(a,b,c,ASOF)[0]["stats"])


@pytest.mark.parametrize("pid,name", [("4565355","Dexter Williams II"),("5157287","David Wells Jr.")])
def test_exact_espn_alias_only(pid,name):
    x={"sport":"cfb","id":"cfb:espn:"+pid,"name":name}
    book=identity.key(name.rsplit(" ",1)[0])
    assert book in identity.player_keys(x,espn=True)
    assert book not in identity.player_keys(x,espn=False)
    assert book not in identity.player_keys(dict(x,id="cfb:espn:7"),espn=True)
    assert book not in identity.player_keys(dict(x,name="different"),espn=True)


@pytest.mark.parametrize("prior_verified",[0,2])
def test_one_parser_revisit_without_overwriting_source(tmp_path,prior_verified):
    a,b,c=_cfb()
    b["items"][4]["type"]["text"]="End Period"
    d=tmp_path/"cfb"
    store.append(d/"history.db",c)
    before=(d/"history.db").read_bytes()
    progress=d/"splits"/"progress.json"
    progress.parent.mkdir()
    progress.write_text(json.dumps({c[0]["event_id"]:dict(
        revision=AT,next=9999999999,verified=prior_verified,checked_longest=True)}))

    class Fake:
        def get(self,url):
            return json.dumps(b if "/plays" in url else a)
    def run():
        return split_collect.batch("cfb",None,tmp_path,client=Fake(),
                                   clock=lambda:datetime.fromisoformat(ASOF))
    assert run()["new_rows"]==2
    assert run()["pages"]==0
    assert (d/"history.db").read_bytes()==before
