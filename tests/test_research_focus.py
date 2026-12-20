"""Cross-source alignment, no invented results, and no writer on the card read path."""
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
import json
import sqlite3
import sys

import pytest

import research_focus as f

NOW = datetime(2026, 12, 19, tzinfo=timezone.utc)
PICK = {"id": 8, "scope": "12", "prop": "kills", "match_slug": "hltv-123", "player_id": 55,
        "player": "R", "opponent": "T", "team": "U", "book": "prizepicks", "line_type": "standard",
        "lambda": 25.5, "line": 26.5, "actual": 24, "status": "settled",
        "test": 2, "on_board": 1, "result": json.dumps(dict(source="hltv", identity="hltv id", hltv_match=123,
                                                           maps_used=[1,2], per_map=[[11,4],[13,6]])),
        "logged_at": "2026-12-17T17:00:00Z", "match_start": "2026-12-17T18:00:00Z"}
SERIES = dict(id=123, team="U", player_id=55, date="2026-12-17", player="R", maps=[11,13])
R = SimpleNamespace(_norm=str.lower, _same_team=lambda a,b: a == b, scope_value=lambda maps,*args:sum(maps))


@pytest.mark.parametrize("mod", [
    {"match_slug": "123"}, {"match_slug":"bo3-123"}, {"prop":"hs"}, {"player_id":56}, {"team":"T"},
    {"opponent":"U"}, {"book":None}, {"line_type":"demon"}, {"status":"cancelled"}, {"actual":23},
    {"logged_at":PICK["match_start"]}, {"logged_at":"2026-12-17T18:01:00Z"}, {"logged_at":None},
    {"scope":None}, {"scope":"1"}, {"lambda":float("nan")}, {"line":False}, {"match_start":"2026-12-16T18:00:00Z"}
])
def test_strict_cs2_pregame_only(mod):
    doc=dict(series=[SERIES])
    assert f._verified(R,PICK,doc,[{**PICK,**mod}],NOW)=={}


def test_freshest_exact_offer_one_per_player_series():
    early=dict(PICK,id=7,book="underdog",logged_at="2026-12-17T16:00:00Z")
    assert list(f._verified(R,PICK,dict(series=[SERIES]),[PICK,early],NOW).values()) == [PICK]
    assert not f._verified(R,PICK,dict(series=[SERIES,dict(SERIES,player_id=500)]),[PICK],NOW)


@pytest.mark.parametrize("test,board,allowed", [
    (2,1,True), (2,0,True), (0,1,True), (0,2,False), (0,0,False), (1,1,False), (None,1,False),
])
def test_only_proven_public_board_cohorts(test,board,allowed):
    row = dict(PICK,test=test,on_board=board)
    assert bool(f._verified(R,PICK,dict(series=[SERIES]),[row],NOW)) is allowed


@pytest.mark.parametrize("change",[
    {"source":"other"}, {"identity":"date window"}, {"hltv_match":124}, {"rule_pending":True},
    {"forfeited_maps":1}, {"maps_used":[1]}, {"per_map":[[11,3],[13,14]]}, {"per_map":[[11,3],[12,10]]},
    {"per_map":[[11,3]]}, {"per_map":[]}, {"per_map":[[True,0],[23,10]]},
])
def test_hltv_settlement_must_prove_the_same_scoped_result(change):
    detail = dict(json.loads(PICK["result"]), **change)
    bad = dict(PICK,result=json.dumps(detail))
    assert not f._verified(R,PICK,dict(series=[SERIES]),[bad],NOW)


@pytest.mark.parametrize("scope,stat,actual", [
    ("1","kills",11), ("12","kills",24), ("123","kills",43),
    ("1","hs",4), ("12","hs",10), ("123","hs",13)
])
def test_post_switch_verified_scope_and_map_numbers(scope,stat,actual):
    import research_cs2 as reader
    detail = dict(json.loads(PICK["result"]), per_map=[[11,4],[13,6],[19,3]], maps_used=list(map(int,scope)))
    series = dict(SERIES, maps=[[1,"a",11,0,0,4],[2,"b",13,0,0,6],[3,"c",19,0,0,3]])
    row = dict(PICK,actual=actual,line=actual,status="push",scope=scope,prop=stat,result=json.dumps(detail),
               logged_at="2026-12-17T17:30:00Z")
    assert f._verified(reader,row,dict(series=[series]),[row],NOW)
    assert not f._verified(reader,row,dict(series=[series]),[dict(row,result=json.dumps(dict(detail,maps_used=[])))],NOW)


@pytest.mark.parametrize("patch",[
    {"logged_at":"2026-12-04T23:59:59Z"}, {"logged_at":"2026-12-17T17:30:01Z"},
    {"status":"push"}, {"line":24}, {"line":0}, {"result":"{"}, {"result":None}, {"book":"unknown"},
])
def test_private_legacy_or_inconsistent_board_grade_is_omitted(patch):
    assert not f._verified(R,PICK,dict(series=[SERIES]),[dict(PICK,**patch)],NOW)


def test_read_only_lookup_has_a_hard_deadline_and_refuses_a_clipped_response(tmp_path,monkeypatch):
    path = tmp_path / "synthetic archive #1"
    path.write_text("fixture")
    monkeypatch.setitem(sys.modules,"picklog",SimpleNamespace(DB=path))
    calls = []
    def execute(sql,args=()):
        calls.append((sql,args))
        return (PICK for _ in range(5001)) if args else ()
    connection = SimpleNamespace(execute=execute,set_progress_handler=lambda fn,n: calls.append(("guard",n)),
                                 close=lambda: calls.append(("close",())))
    def connect(database, **kw):
        assert database==path.resolve().as_uri()+"?mode=ro" and kw["uri"] and kw["timeout"]<=.1
        return connection
    monkeypatch.setattr(f.sqlite3,"connect",connect)
    assert not f._picks({"123","-1","000","x","2"*16})
    assert calls[0][0]=="PRAGMA query_only=ON" and calls[1][0]=="guard" and calls[-1][0]=="close"
    sql,keys=calls[2]
    assert "INDEXED BY picks_match" in sql and "LIMIT 5001" in sql and keys==["hltv-123"]


def test_cold_database_read_never_creates_database(tmp_path,monkeypatch):
    path = tmp_path / "two & one #1.db"
    monkeypatch.setitem(sys.modules,"picklog",SimpleNamespace(DB=path))
    assert f._picks({"123"})==[]
    assert not path.exists()
    db=sqlite3.connect(path)
    try:
        cols=list(PICK)
        db.execute("CREATE TABLE picks ("+",".join(cols)+")")
        db.execute("CREATE INDEX picks_match ON picks(match_slug)")
        for test,board in ((0,0),(0,2),(1,1),(2,1),(0,1)):
            item=dict(PICK,test=test,on_board=board)
            db.execute("INSERT INTO picks VALUES ("+",".join(["?"]*len(cols))+")",tuple(item.values()))
        db.commit()
    finally:
        db.close()
    stamp=path.stat().st_mtime_ns
    assert sorted(f._picks({"123"}),key=lambda p:p["test"])==[dict(PICK,test=0),PICK]
    assert path.stat().st_mtime_ns==stamp


def test_community_data_omits_internal_ids():
    x=f._public(dict(sport="lol",rows=[dict(player="A",value=3,id="internal",pid=42,date="2026-01-01")]),"lol","similar",{})
    assert x["data"]["rows"]==[dict(player="A",value=3,date="2026-01-01")]


def test_match_price_proof_before_derived_results():
    now=datetime.now(timezone.utc)
    m=dict(teams=["A","B"], source="Test", p_team=.47,
           seen_at=(now-timedelta(seconds=10)).isoformat(),expires_at=(now+timedelta(seconds=10)).isoformat())
    def public(m):
        return f._public(dict(sport="cs2", moneyline=m),"cs2","matchup",dict(team="A",opponent="B"))
    assert public(m)
    for patch in (dict(teams=["A","C"]),dict(source=""),dict(seen_at=m["expires_at"]),dict(expires_at=m["seen_at"])):
        assert public(dict(m,**patch)) is None


def test_ungrouped_sports_and_dota_share_their_exact_window(monkeypatch):
    import workspace_newsports as ns
    import workspace_dota as dota
    games = [{"value":v} for v in (4,4,3,1,0)*4]
    rec = {"player":{"source_id":"X"}, "market":{"stat":"kills"},"offer":{"line":3, "offer_id":"r", "platform":"prizepicks"},
           "history":{"l10":{"n":10, "under":4, "over":4}}}
    monkeypatch.setenv("SCOUT_RESEARCH_1220","1")
    h=ns._past_tally(games,dict(line=3,scope="full_game"))
    dota._recent_trends([rec], {"r": games})
    assert h["trend"]==rec["history"].pop("trend")==[2.4,6,6,15,2]
    rec["market"]["stat"]="fantasy_score"
    dota._recent_trends([rec], {"r": games})
    assert "trend" not in rec["history"]
    rec["market"]["stat"]="kills"
    monkeypatch.setenv("SCOUT_RESEARCH_1220","0")
    dota._recent_trends([rec], {"r": games})
    assert "trend" not in rec["history"]
    assert "trend" not in ns._past_tally(games,dict(line=3,scope="full_game"))
