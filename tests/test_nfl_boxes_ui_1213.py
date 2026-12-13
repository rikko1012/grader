"""Component histories never gain the ability to price, grade or join an NFL slip."""
import json
import time
import pytest
import workspace_listings as lists


def source(now, role="QB"):
    r = ["offer", now+1200, "match", "local", "Sam Game", "SEA", "DAL", role,
         "ud_7540d786231be34e", "Fantasy Points", "full_game", 18.45, 1, 1, 0]
    rows = [["2026-11-23","DAL",[28,200,2,0,20,None]],["2026-11-13","ATL",[32,311,1,None,-2,0]]]
    for i, game in enumerate(rows,1):
        game[0]=time.strftime("%Y-%m-%d",time.gmtime(now-86400*7*i))
    key = lists._binding("nfl",r)
    proof = dict(league="nfl",at=now,v=1,series={},supporting={key:["34","passer","match","local",rows]})
    return dict(books=[dict(v=1,league="nfl",at=now,book="underdog",rows=[r])],research=proof)


def card(now, src):
    view = lists.build("nfl",None,src,now)
    k = next(iter(view["cards"]))
    status, data = lists.line(view,*k)
    assert status==200
    doc=json.loads(data)
    rec=doc["record"]
    assert not rec["slip_ok"] and rec["research_only"] and rec["inventory_only"]
    assert all(rec["scout"][k] is None for k in ("side","units","grade","projection","p_side"))
    assert not rec.get("point_estimate") and not doc["history"]["series"] and not doc["h2h"]
    assert not rec["history"]["l10"] and not rec["history"]["avg"]
    return doc


def test_nfl_context_independent_of_quote_projections(monkeypatch):
    now=1809000000
    monkeypatch.setattr(time, "time", lambda:now)
    doc=card(now,source(now))
    assert len(doc["related_boxes"]["games"])==2
    facts=doc["context"]["rows"]
    assert any(r["value"]==255.5 and "Pass yds" in r["label"] for r in facts)
    assert any(r["label"]=="Games vs DAL" and r["value"]==1 for r in facts)
    assert any(r["label"].startswith("INT thrown") and r["value"]==0 for r in facts)


@pytest.mark.parametrize("fault", ["book","league","event","app_id","empty","team","old","unordered","value","badshape","wrongrole","mismatch","off"])
def test_bad_box_cannot_hide_an_offer(monkeypatch,fault):
    now=1809000000
    monkeypatch.setattr(time, "time", lambda:now)
    src=source(now)
    identity=next(iter(src["research"]["supporting"].values()))
    if fault=="book":src["books"][0]["book"]="prizepicks"
    if fault=="league":src["research"]["league"]="nba"
    if fault=="event":identity[2]="other"
    if fault=="app_id":identity[3]="other"
    if fault=="empty":identity[4]=[]
    if fault=="team":identity[4][0][1]="<b>"
    if fault=="old":src["research"]["at"]-=2400
    if fault=="unordered":identity[4].reverse()
    if fault=="value":identity[4][0][2][0]=True
    if fault=="badshape":identity[4][0][2].append(3)
    if fault=="wrongrole":identity[1]="receiver"
    if fault=="mismatch":src["books"][0]["rows"][0][10]="q1"
    if fault=="off":monkeypatch.setenv("SPORTS_LISTED_NFL_BOXES","0")
    doc=card(now,src)
    assert not doc.get("related_boxes")
