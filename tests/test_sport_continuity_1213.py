"""A failed or delayed result for one sport never empties another."""
import io
import json
import urllib.error
from datetime import datetime, timezone, timedelta
from contextlib import contextmanager

import pytest

import workspace_api as api
import workspace_sports as ws
import workspace_expansion as we
from tests.test_board_coverage_1212 import boards, _Srv


@pytest.fixture
def down(monkeypatch):
    failures, reads = set(), []
    @contextmanager
    def routed(base, path, headers, timeout):
        reads.append(path)
        if any(tag in path for tag in failures):
            raise urllib.error.HTTPError("https://example.invalid/",503,"busy",{},io.BytesIO(b"{}"))
        f = io.BytesIO(b'{"ok":true}')
        f.headers = {}
        yield f

    ws.reset()
    monkeypatch.setattr(ws, "_hook",lambda *a:(404,{"error":"not_here"},None,{}))
    monkeypatch.setattr(ws, "_token",lambda *a:("token","test"))
    monkeypatch.setattr(ws, "_open_routed",routed)
    yield failures, reads
    ws.reset()


@pytest.mark.parametrize("path,key,broken,healthy",[
    ("newsports/board","sport","valorant","cod"),
    ("expansion/board","sport","soccer","tennis"),
    ("board","league","nfl","nba"),
])
def test_failed_board_holds_only_itself(down,path,key,broken,healthy):
    bad,reads=down
    bad.add(broken)
    url="/api/sports/"+path
    for _ in range(2):
        with pytest.raises(ws.Down):
            ws.call(None,url,{key:broken})
    assert len(reads)==1
    assert ws.call(None,url,{key:healthy})[0]["ok"]
    assert len(reads)==2
    bad.clear()
    with pytest.raises(ws.Down):
        ws.call(None,url,{key:broken})
    ws.reset()
    assert ws.call(None,url,{key:broken})[0]["ok"]


def test_failing_secondary_and_nonboard_do_not_break_primary_or_validation(down):
    bad,reads=down
    bad.add("part=more")
    with pytest.raises(ws.Down):
        ws.call(None,"/api/sports/board",{"league":"nfl","part":"more"})
    assert ws.call(None,"/api/sports/board",{"league":"nfl","part":"primary"})[0]["ok"]
    assert ws.call(None,"/api/sports/picks/check")[0]["ok"]
    bad.add("moves")
    with pytest.raises(ws.Down):
        ws.call(None,"/api/sports/offers/moves")
    assert ws.call(None,"/api/sports/newsports/board",{"sport":"nhl"})[0]["ok"]
    assert ws.call(None,"/api/sports/board",{"league":"nba","part":"view"})[0]["ok"]


@pytest.mark.parametrize("sport",["soccer","tennis"])
@pytest.mark.parametrize("missing",["identity","games"])
def test_fresh_offer_survives_lost_research_without_old_grade_or_slip(boards,sport,missing,monkeypatch):
    data,srv=boards[sport],_Srv()
    offer=data["offers"][0]
    data["offers"]=[offer]
    prior=we.snapshot(srv,sport)
    book,rid=next(iter(prior["index"]))
    before=api._line_for(srv,sport,book,rid)
    assert before[0]==200 and json.loads(before[1])["history"]["series"]
    key=we._key(offer)
    original=data["research"][key]
    data["research"][key]=dict(original,**{missing:None if missing=="identity" else []})
    offer["line"]=4.5
    offer["revision"]="changed"
    current=we.snapshot(srv,sport)
    body=json.loads(current["body"])
    assert body["coverage"]["current_offers"]==len(body["records"])==1
    assert body["coverage"]["pending_history"]==body["coverage"]["view_only"]==1
    row=body["records"][0]
    assert (book,rid) not in current["index"] and (book,rid) in current["pending"]
    assert row["offer"]["line"]==4.5
    assert row["view_only"] and not row["slip_ok"] and row["research_only"]
    assert row["scout"]["hold"]["short"]=="Updating"
    assert all(row["scout"][k] is None for k in ("grade","side","units","p_side","projection"))
    assert "point_estimate" not in row
    code,doc=api._line_for(srv,sport,book,rid)
    assert code==200 and json.loads(doc)["record"]["offer"]["line"]==4.5
    assert not json.loads(doc)["history"]["series"]
    monkeypatch.setattr(api,"_sport_q",lambda *a:sport)
    class H:
        def send(self,status,obj):
            return status,obj
    assert api.get_sport_lines(H(),srv,{},None,None,None)[1]["books"]==[book]
    leg={"book":book,"row_id":rid,"side":"over","rev":offer["revision"],"line":offer["line"]}
    check=we.check_leg(srv,leg,sport,datetime.now(timezone.utc))
    assert not check["ok"] and check["problems"][0]["code"]=="retry"
    data["research"][key]=original
    fresh=we.snapshot(srv,sport)
    assert (book,rid) in fresh["index"] and not fresh["pending"]
    assert json.loads(api._line_for(srv,sport,book,rid)[1])["history"]["series"]
    offer["observed_at"]=(datetime.now(timezone.utc)-timedelta(minutes=6)).isoformat()
    gone=we.snapshot(srv,sport)
    assert not json.loads(gone["body"])["records"]
    assert api._line_for(srv,sport,book,rid) is None


@pytest.mark.parametrize("sport",("soccer","tennis"))
@pytest.mark.parametrize("problem",("junk","partial","not_finite","invalid_date","empty_side"))
def test_malformed_row_does_not_erase_another_card(boards, sport, problem):
    d=boards[sport]
    good,other=d["offers"][0],d["offers"][-1]
    bad=dict(other,offer_id="broken")
    if problem=="junk":
        bad=None
    elif problem=="partial":
        del bad["player_id"]
    elif problem=="invalid_date":
        bad["start"]=42
    elif problem=="empty_side":
        bad["sides"]={}
    else:
        bad["line"]=float("nan")
    d["offers"]=[bad,good]
    snap=we.snapshot(_Srv(),sport)
    assert snap is not None
    result=json.loads(snap["body"])
    assert result["coverage"]["current_offers"]==len(result["records"])==1
    assert result["records"][0]["player"]["name"]==good["player"]


@pytest.mark.parametrize("sport",("soccer","tennis"))
@pytest.mark.parametrize("problem",("junk","game","not_finite","missing_date","identity"))
def test_unreadable_research_preserves_fresh_price_and_independent_player(boards,sport,problem):
    d,srv=boards[sport],_Srv()
    bad,healthy=d["offers"][0],d["offers"][-1]
    d["offers"]=[bad,healthy]
    key=we._key(bad)
    broken=d["research"][key]
    broken["games"]=[dict(game) for game in broken["games"]]  # independent players in this fixture
    if problem=="junk":
        d["research"][key]="x"
    elif problem=="game":
        broken["games"]=[None]
    elif problem=="missing_date":
        del broken["games"][0]["date"]
    elif problem=="identity":
        broken["identity"]=True
    else:
        broken["games"][0]["value"]=float("inf")
    snap=we.snapshot(srv,sport)
    assert snap is not None
    result=json.loads(snap["body"])
    assert result["coverage"]["current_offers"]==len(result["records"])==2
    assert result["coverage"]["with_history"]==1
    assert len(snap["pending"])==1
    (k,rec),=snap["index"].items()
    assert rec["offer"]==healthy
    code,card=we.line_doc(srv,sport,*k)
    assert code==200 and card["history"]["series"]
    code,card=we.line_doc(srv,sport,*next(iter(snap["pending"])))
    assert code==200 and card["record"]["scout"]["hold"]["short"]=="Updating"
    assert not card["record"]["slip_ok"]


def test_comparing_same_microsecond_does_not_flicker_or_relax_quote_expiry():
    import math
    now = datetime(2026, 12, 13, 1, 0, 0, 152402, tzinfo=timezone.utc)
    stamp = math.nextafter(now.timestamp(), -math.inf)
    o = {"sport": "soccer", "observed_at": now.isoformat(), "start": (now+timedelta(hours=1)).isoformat()}
    assert we._eligible(o, "soccer", stamp)
    assert not we._eligible(o, "soccer", now.timestamp()-0.000001)
    assert not we._eligible(o, "soccer", now.timestamp()+300)
