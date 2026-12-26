"""Provider-shaped prospective fixtures, real prior ESPN box scores."""
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from offer_contracts import cfb_pairs as contract
from sports import results_values as rv
from sports.new_sports import cfb_pairs, discover, member, member_research, offers, store
from sports.new_sports import current_quotes
from sports.tests.test_pp_final_1226 import boxes, START, ASOF, NOW


FIX = Path(__file__).parent / "fixtures" / "new_sports_1210"


def data():
    b=json.loads((FIX/"pp_cfb.json").read_text("utf8"))
    b["data"] = b["data"][:2]
    for row in b["data"]:
        a=row["attributes"]
        a.update(start_time=START,description={"MTST":"TEX","MER":"UGA"}[a["description"]])
    for ref in b["included"]:
        a=ref["attributes"]
        if ref["type"]=="game":
            a.update(start_time=START)
            a["metadata"]["game_info"]["teams"]=dict(home={"abbreviation":"TEX"},away={"abbreviation":"UGA"})
        if ref["type"]=="new_player":
            team,name=("TEX","Arch Manning")if a["team"]=="MTST"else ("UGA","Gunner Stockton")
            a.update(display_name=name,name=name,team=team,team_name=team,market=team)
    duo=deepcopy(b["data"][0])
    duo["id"]="44001"
    duo["attributes"].update(line_score=448.5,description="UGA/TEX",stat_type="Pass Yards (Combo)")
    duo["relationships"]["stat_type"]["data"]["id"]="81"
    duo["relationships"]["new_player"]["data"]["id"]="993"
    b["data"].append(duo)
    b["included"].append(dict(type="stat_type",id="81",attributes={"name":"Pass Yards (Combo)"}))
    b["included"].append(dict(type="new_player",id="993",attributes={
        "league_id":15,"display_name":"Arch Manning + Gunner Stockton","team":"TEX/UGA","combo":True,"position":"QB"}))
    return b


def sample(body=None):
    parsed=offers.prizepicks(body or data(),"cfb",ASOF)
    o,=[x for x in parsed["offers"] if x.get("pair")]
    games=[r for r in boxes("cfb") if r["player_id"] in ("cfb:espn:4870906","cfb:espn:4685578")]
    event=dict(sport="cfb",id="cfb:espn:9001",observed_at=ASOF,source="espn",status="scheduled",start=START,
               teams=[dict(id="251",aliases=["TEX"]),dict(id="61",aliases=["UGA"])])
    players=[dict(sport="cfb",id=g["player_id"],role="QB",team_id="251" if g["team"]=="TEX" else "61",
                  name=g["name"],observed_at=ASOF) for g in games]
    row=member._bare_row("cfb",member.row_id("cfb","prizepicks",o["offer_id"]),o,NOW)
    return row,event,players,games


def test_exact_two_participant_cards_and_result(tmp_path,monkeypatch):
    row,event,players,games=sample()
    path=tmp_path/"cfb"
    store.append(path/"history.db",games)
    monkeypatch.setattr(discover,"load",lambda *a:([event],players))
    member_research.attach(path,"cfb",[row],ASOF,50_000,3)
    assert "forecast" not in row and "research_log" not in row
    proof=contract.verified(row)
    assert proof and proof[0]==event["id"] and proof[1]=="cfb:espn-pair:4870906-61+4685578-251"
    card=contract.card(row,lambda t,sport:t[:10])
    assert [p["games"][0]["value"] for p in card["players"]] == [194,255]
    assert card["stat"]=="pass_yds" and card["common"][0]["value"]==449 and card["over"]==1
    assert card["common"][0]["parts"]==[194,255] and card["period"]=="full_game"
    # The historical event is the completed target for the result replay.
    q=["prizepicks",games[0]["event_id"],proof[1],"combo_pass_yds","full_game",games[0]["start"]]
    serve=rv.answers
    monkeypatch.setattr(rv,"answers",lambda s,qs:serve(s,qs,root=tmp_path,now=NOW.timestamp()))
    status,doc=rv.values(SimpleNamespace(query={"sport":"cfb","items":json.dumps([q])}))
    assert status==200 and doc["values"]==[dict(status="final",value=449,at=games[0]["known_at"],source=q)]
    for n,x in ((0,"underdog"),(1,event["id"]),(2,proof[1].replace("-61","-62")),(3,"pass_yds"),
                (4,"first_half"),(5,START)):
        other=q[:]
        other[n]=x
        assert rv.answers("cfb",[other])==[rv.OPEN]
    for bad in (games[:1], games+[games[0]], [dict(games[0],stats={"pass_yds":194}),games[1]],
                [dict(games[0],event_id="cfb:espn:1"),games[1]]):
        assert not cfb_pairs.result(bad,q[1],q[2],q[3],q[5],ASOF)
    row["offer"]["line"]=445
    assert not contract.verified(row)


def test_unchanged_quote_can_renew_but_a_new_pair_must_be_resolved_again(tmp_path,monkeypatch):
    row,event,players,games=sample()
    path=tmp_path/"cfb"
    store.append(path/"history.db",games)
    monkeypatch.setattr(discover,"load",lambda *a:([event],players))
    member_research.attach(path,"cfb",[row],ASOF,50_000,3)
    now=NOW+timedelta(seconds=15)
    o=dict(deepcopy(row["offer"]),observed_at=now.isoformat())
    def fresh():
        return current_quotes._reconcile("cfb",row["row_id"],o,row,None,now)
    assert contract.verified(fresh())
    o["pair"][1][0]="cfb:prizepicks:99991"
    changed=fresh()
    assert not contract.verified(changed) and "pair_log" not in changed and "link" not in changed


@pytest.mark.parametrize("fault",["no_slot","duplicate","wrong_team","wrong_time","other_stat","reordered","non_combo"])
def test_wrong_or_unbound_provider_player_is_held(fault):
    b=data()
    if fault=="no_slot":
        b["data"].pop(0)
    elif fault=="duplicate":
        b["data"].append(b["data"][0])
    elif fault=="wrong_team":
        b["included"][-1]["attributes"]["team"]="UGA/TEX"
    elif fault=="wrong_time":
        b["data"][0]["attributes"]["start_time"]="2026-12-27T03:00:00Z"
    elif fault=="other_stat":
        b["data"][0]["attributes"]["stat_type"]="Rush Yards"
    elif fault=="reordered":
        b["included"][-1]["attributes"]["display_name"]="Gunner Stockton + Arch Manning"
    else:
        b["included"][-1]["attributes"]["combo"]=False
    parsed=offers.prizepicks(b,"cfb",ASOF)
    assert all(x["stat"] not in contract.LABELS for x in parsed["offers"])


def test_individual_histories_stay_independent_until_an_exact_meeting():
    row,event,players,games=sample()
    games[0]["event_id"]="cfb:espn:9010"
    prior=lambda pid:[g for g in games if g["player_id"]==pid]
    assert cfb_pairs.attach(row,[event],players,ASOF,{},prior,20000)>0
    card=contract.card(row,lambda t,s:t[:10])
    assert card["common"]==[] and len(card["players"])==2 and not card["over"]
    row,event,players,games=sample()
    players[0]["role"]="WR"
    assert not cfb_pairs.attach(row,[event],players,ASOF,{},prior,20000)
    assert not contract.verified(row)
    row,event,players,games=sample()
    event["start"]="2026-12-27T01:59:00Z"
    assert not cfb_pairs.attach(row,[event],players,ASOF,{},prior,20000)
