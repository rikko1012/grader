"""A fixture filter can group price-only rows without changing data used by any pick."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import shutil
import subprocess

import pytest

import workspace_expansion as we


NOW = 1798256000


def iso(seconds):
    return datetime.fromtimestamp(NOW + seconds, timezone.utc).isoformat()


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("SCOUT_SOCCER_BOARD_GAMES", "1")


def sample(book="prizepicks"):
    source = "soccer:" + book + ":701"
    confirmed = "soccer:espn:eng.1:123:123"
    index, records = {}, []
    for i, club in enumerate(("Oak", "Red", "Oak", "Red/Oak")):
        key = str(i+10)
        rid = "e-" + hashlib.sha256(key.encode()).hexdigest()[:24]
        raw = dict(sport="soccer", platform=book, offer_id=key, revision="price"+key, event_id=source,
                   player_id="soccer:"+book+":"+key, teams=["Oak", "Red City"], team=club, observed_at=iso(-10),
                   stat="goalie_saves_combo" if i==3 else "shots", scope="full_game", line=2.5, start=iso(4000))
        if club=="Red":
            raw["team_names"]=["Red City"]
        event = dict(id=confirmed if i<2 else source, id_kind="canonical" if i<2 else book, competition="eng.1",
                     status="scheduled", start_utc=raw["start"], lock_utc=raw["start"])
        rec = dict(sport="soccer", key=key, event=event,
                   player=dict(id=("soccer:player:espn:"+key) if i<2 else raw["player_id"], team=club),
                   offer=dict(platform=book, offer_id=rid, revision=raw["revision"], line=raw["line"]),
                   market=dict(stat=raw["stat"],period=raw["scope"]), scout=dict(grade="A" if i<2 else None),
                   history=dict(l10=[1,2,3] if i<2 else None), view_only=i>=2, slip_ok=i<2)
        records.append(rec)
        index[book,rid]=dict(rec=rec, offer=raw, forecast=dict(id=key,stat=raw["stat"]) if i<2 else None)
    return records,index,{},{book:{"ok":True}}


@pytest.mark.parametrize("book", ["prizepicks", "underdog"])
def test_only_display_hint_changes(book, monkeypatch):
    args = sample(book)
    before = deepcopy(args)
    out = we._soccer_board_games(*args, NOW)
    assert args==before
    assert out[0] is args[0][0] and out[1] is args[0][1]
    for old, new in zip(args[0],out):
        assert old=={k:v for k,v in new.items() if k!="board_game"}
    assert [r.get("board_game") for r in out]==[None,None,out[0]["event"]["id"],out[0]["event"]["id"]]
    assert [r["slip_ok"] for r in out]==[True,True,False,False]
    monkeypatch.setenv("SCOUT_SOCCER_BOARD_GAMES","0")
    assert we._soccer_board_games(*args,NOW)==args[0]


@pytest.mark.parametrize("code,field,bad", [
    ("target","event_id","soccer:prizepicks:702"), ("target","platform","underdog"), ("target","player_id","wrong"),
    ("target","observed_at",iso(-11)), ("target","team","Stags"), ("target","start",iso(3999)),
    ("target","teams",["Oak","Red"]), ("target","revision","foreign"), ("target","scope","first_half"),
    ("target","line",4.5), ("target","stat","tackles"), ("target","offer_id","111"), ("target","sport","tennis"),
    ("target_rec","slip_ok",True), ("target_rec","view_only",False), ("target_event","id_kind","canonical"),
    ("anchor","team_names",["Red other"]), ("anchor","event_id","soccer:prizepicks:732"),
    ("anchor","teams",["Oak","One"]), ("anchor","observed_at",iso(-300)), ("anchor","start",iso(3900)),
    ("anchor","competition_code","eng.2"), ("anchor","revision","unknown"),
    ("match","id","soccer:espn:eng.1:222:222"), ("match","competition","eng.2"), ("match","status","started"),
    ("match","lock_utc",iso(-30)), ("match","start_utc",iso(4100)), ("match","id_kind","provider"),
    ("feed","ok",False), ("feed","carried",True),
])
def test_conflicting_offer_or_unproven_game(code,field,bad):
    args=sample()
    records,index,cards,sources=args
    anchor, target = list(index.values())[1:3]
    nodes=dict(target=target["offer"], target_rec=records[2], target_event=records[2]["event"], anchor=anchor["offer"],
               match=records[1]["event"],feed=sources["prizepicks"])
    nodes[code][field]=bad
    assert "board_game" not in we._soccer_board_games(*args, NOW)[2]


def test_unavailable_player_or_mismatched_keepership_is_not_canonicalized():
    args=sample()
    records,index,cards,_=args
    combo=list(index.values())[3]
    combo["offer"]["team"]=combo["rec"]["player"]["team"]="Oak/Oak"
    out=we._soccer_board_games(*args,NOW)
    assert "board_game" not in out[3] and out[2]["board_game"]
    assert we._soccer_board_games(*args,NOW+290)==records
    for key in list(index)[2:]:
        cards[key]=index.pop(key)
    assert we._soccer_board_games(*args,NOW)==records


@pytest.mark.skipif(not shutil.which("node"),reason="Requires Node for board filtering")
def test_filter_only_for_proved_nonselectable_soccer_rows():
    rows=we._soccer_board_games(*sample(),NOW)
    hub=Path(__file__).resolve().parents[1]/"web"/"upgrade-hub.js"
    declaration=next(line for line in hub.read_text(encoding="utf-8").splitlines() if line.lstrip().startswith("const gameKey ="))
    code=f"""
     let early=false;
     const firstOf=()=>early;
     {declaration}
     const rows={json.dumps(rows)}, id=gameKey(rows[0]), r=rows[3];
     if(rows.filter(x=>gameKey(x)===id).length!==4)process.exit(1);
     if(gameKey({{...r,slip_ok:true}})===id || gameKey({{...r,view_only:false}})===id)process.exit(1);
     early=true;
     if(gameKey(r)===id)process.exit(1);
    """
    subprocess.run(["node","-e",code],check=True,timeout=8)
