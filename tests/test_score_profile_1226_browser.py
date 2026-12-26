"""A grade and a signed game outcome have separate sources. Touch in WebKit."""
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit, parse_qs
import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_ui_v3_board_browser import ROW


def open_history(phone, monkeypatch, width, values, ln=.5, projection=-.75, mutate=None):
    monkeypatch.setenv("SCOUT_CARD_LAYOUT","3")
    now=time.time()
    r=line(4,now,book="prizepicks",player__name="Sky Carter",ln=ln,
           stat="pp_3667b89283deb190",period="full_game",offer__revision="rev4",
           market__stat_label="Fantasy Score",market__period_label="Full game",
           scout__projection=projection,scout__units=0,side="under",
           scout__grade="B",scout__p_over=.4,scout__p_under=.6)
    games=[dict(date=f"2026-12-{15-i:02d}",opponent="TOR",value=x,event_id=f"evt{i}") for i,x in enumerate(values)]
    doc=dict(record=r,books=[],market_books=[],context=[],history={"series":games})
    if mutate:
        mutate(doc,r)
    sport=r["sport"]
    body=board_of([r],sport=sport,board_at=stamp(now))

    def setup(p):
        def serve(route):
            url=urlsplit(route.request.url)
            if parse_qs(url.query).get("sport")!=[sport]:
                return route.fallback()
            if url.path.endswith("/board"):
                return route.fulfill(status=200,body=body,content_type="application/json")
            route.fulfill(status=200,json=doc)
        p.route(re.compile(r"/api/upgrade/(?:line|board)[?]"),serve)
    p=phone(w=width,h=844,theme="light" if width==320 else "dark",path="/#/board?sport="+sport,setup=setup)
    p.locator(ROW+" .h-player").first.click()
    p.locator("#hub-detail .v3p-top2 .v3p-c2__plot:visible").first.wait_for(state="visible",timeout=8000)
    p.wait_for_function("""()=>{const p=document.querySelector('#hub-detail .v3p-top2 .v3p-c2__plot');
        return p && p.querySelectorAll('[data-v3p-bar]').length>=3 && !p.closest('[aria-busy=true]')}""",timeout=8000)
    p.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
    return p


def save(p, name):
    folder=os.getenv("SCORE_RENDER_DIR")
    if folder:
        root=Path(folder)
        root.mkdir(exist_ok=True,parents=True)
        p.locator("#hub-detail .v3p-top2 .v3p-c2:visible").first.screenshot(path=root/(name+".png"))


@pytest.mark.parametrize("w,cut",[(320,.5),(390,-.5),(1200,.5)])
def test_signed_zero_and_direction(phone,monkeypatch,w,cut):
    p=open_history(phone,monkeypatch,w,[2,-1,-3,1,0],ln=cut)
    plot=p.locator("#hub-detail .v3p-top2 .v3p-c2__plot:visible").first
    plot.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
    save(p,f"signed-{w}")
    result=plot.evaluate("""plot=>{
        const rect=s=>plot.querySelector(s).getBoundingClientRect(),zero=rect('.v3p-c2__axis span:nth-child(2)').bottom;
        const vals=[...plot.querySelectorAll('button[data-v3p-bar]')].map(e=>{
          const v=Number(e.querySelector('b').textContent), bar=e.querySelector('i').getBoundingClientRect();
          return [v,bar.top-zero,bar.bottom-zero,bar.height]
        });
        const proj=plot.querySelector('.v3p-c2__proj i')?.getBoundingClientRect();
        return {vals,zero,proj:proj?proj.top-zero:null,line:rect('.v3p-c2__line').bottom-zero}
    }""")
    assert len(result["vals"])==5
    heights={}
    for val,top,bottom,height in result["vals"]:
        if val<0: assert abs(top)<2 and bottom>3, result
        if val>0: assert top<-3 and abs(bottom)<2, result
        if val==0: assert abs(bottom)<2 and height<=3, result
        heights[val]=height
    assert heights[-3]==pytest.approx(3*heights[-1],abs=2)
    assert result["line"]*cut < 0, result
    if w>=390: assert result["proj"] is not None and abs(result["proj"])<=2,result
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not p.errors


@pytest.mark.parametrize("position",["skater","goalie"])
def test_pp_nhl_scoring_profile_only_for_skaters(phone,monkeypatch,position):
    import workspace_newsports
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_NHL","1")
    monkeypatch.setattr(workspace_newsports,"inventory",lambda *_a,**_kw: ({"nhl"}, False))
    def enable(doc, r):
        r["sport"]="nhl"
        r["market"].update(stat="pp_skater_fantasy", stat_label="Skater Fantasy Score")
        for g in doc["history"]["series"]:
            g["parts"]=[1, 0, 1, g["value"]-6.5, 0, 0]
        doc["history"]["fantasy"]=dict(book="prizepicks",sport="nhl",scope="full_game",
            stat=r["market"]["stat"],player_id=r["player"]["id"],event_id=r["event"]["id"],
            n=len(doc["history"]["series"]),source="NHL final box scores and scoring logs",role=position,
            components=[dict(stat=stat,label=stat,weight=w) for stat,w in zip(
                ("Goals","Assists","Power-play points","Shots on goal","Hits","Blocked shots"),(6,4,.5,1,.5,1))])
    p=open_history(phone,monkeypatch,390,[8.5,7.5,9.5],ln=8,projection=8.5,mutate=enable)
    profile=p.locator("#hub-detail .v3p-top2 .v3p-fantasy:visible")
    if position=="goalie":
        assert not profile.count()
    else:
        assert profile.first.locator("li b").all_text_contents()==["+6","0","+0.5","+2","0","0"]
        assert "Shootouts excluded" in profile.first.inner_text()
    assert not p.errors


@pytest.mark.parametrize("sport,role,stat,ok",[
    ("wnba","player","pp_fantasy",True),
    ("cbb","player","pp_fantasy",True),
    ("mlb","hitter","pp_hitter_fantasy",True),
    ("mlb","pitcher","pp_pitcher_fantasy",True),
    ("mlb","pitcher","pp_hitter_fantasy",False),
    ("cbb","hitter","pp_fantasy",False),
])
def test_expansion_role_uses_own_scoring_contract(phone,monkeypatch,sport,role,stat,ok):
    import workspace_newsports
    monkeypatch.setenv("SCOUT_NEWSPORT_MEMBER_"+sport.upper(),"1")
    monkeypatch.setattr(workspace_newsports,"inventory",lambda *_a,**_kw: ({sport}, False))
    def enable(doc,r):
        r["sport"]=sport
        r["market"]["stat"]=stat
        attach_profile(doc,r)
        doc["history"]["fantasy"].update(sport=sport,role=role)
    page=open_history(phone,monkeypatch,390,[17,10,14,8,11],ln=13.5,projection=12.4,mutate=enable)
    profile=page.locator("#hub-detail .v3p-top2 .v3p-fantasy:visible")
    assert bool(profile.count()) is ok
    if ok:
        assert profile.first.locator("li b").all_text_contents()==["+14","-2"]
    assert not page.errors


def attach_profile(doc,r):
    h=doc["history"]
    for g in h["series"]:
        g["parts"]=[g["value"]+2,2]
    h["fantasy"]=dict(book=r["offer"]["platform"],sport="nba",scope="full_game",
        stat=r["market"]["stat"],player_id=r["player"]["id"],event_id=r["event"]["id"],
        n=len(h["series"]),source="Final box scores",model="history-p1",projection=12.4,
        components=[dict(stat="points",label="Points",weight=1,mean=14.4,points=14.4),
                    dict(stat="turnovers",label="Turnovers",weight=-1,mean=2,points=-2)])


@pytest.mark.parametrize("w",[320,390,1152])
def test_fantasy_reconciles_and_updates_on_touch(phone,monkeypatch,w):
    p=open_history(phone,monkeypatch,w,[17,10,14,8,11],ln=13.5,projection=12.4,mutate=attach_profile)
    box=p.locator("#hub-detail .v3p-top2")
    profile=box.locator(".v3p-fantasy:visible").first
    profile.wait_for(state="visible",timeout=4000)
    profile.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
    head=profile.locator(".v3p-fantasy__head b")
    assert head.inner_text()=="12"
    assert profile.locator("li b").all_text_contents()==["+14","-2"]
    assert "12.4 weighted average" in profile.inner_text()
    assert "PrizePicks" in profile.inner_text()
    assert profile.evaluate("el=>[el,...el.querySelectorAll('li')].every(n=>n.scrollWidth<=n.clientWidth+1)")
    folder=os.getenv("SCORE_RENDER_DIR")
    if folder:
        profile.screenshot(path=Path(folder)/f"fantasy-{w}.png")
    bar=box.locator('[data-v3p-bar="0"]:visible').first
    bar.click()
    p.wait_for_function("()=>document.querySelector('.v3p-fantasy__head b')?.textContent==='17'")
    assert profile.locator("li b").all_text_contents()==["+19","-2"]
    assert "weighted average" not in profile.inner_text()
    assert "TOR" in profile.locator("select option:checked").text_content()
    bar.click()
    p.wait_for_function("()=>document.querySelector('.v3p-fantasy__head b')?.textContent==='12'")
    assert bar.get_attribute("aria-pressed")=="false"
    picker=profile.locator("select[data-fantasy-game]")
    picker.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
    y=picker.bounding_box()["y"]
    picker.select_option("3")
    assert head.inner_text()=="8" and profile.locator("li b").all_text_contents()==["+10","-2"]
    assert box.locator('[data-v3p-bar="3"]:visible').first.get_attribute("aria-pressed")=="true"
    assert picker.bounding_box()["y"]==pytest.approx(y,abs=3)
    nav = box.locator(".v3s-browse")
    newer = nav.locator('[data-split-action="newer"]')
    assert newer.get_attribute("aria-label") == "Newer result"
    newer.click()
    assert picker.input_value() == "2" and head.inner_text() == "14"
    assert nav.locator("[data-split-action=older]").get_attribute("aria-disabled") == "false"
    picker.select_option("-1")
    assert head.inner_text()=="12"
    assert newer.get_attribute("aria-label") == "Newest result"
    newer.click()
    assert picker.input_value() == "0" and head.inner_text() == "17"
    assert newer.get_attribute("aria-disabled") == "true"
    assert not p.errors


@pytest.mark.parametrize("fault",["other-book","wrong-player","bad-total","duplicate-game"])
def test_no_unproven_fantasy_detail(phone,monkeypatch,fault):
    def corrupt(doc,r):
        attach_profile(doc,r)
        fs=doc["history"]["fantasy"]
        games=doc["history"]["series"]
        if fault=="other-book": fs["book"]="underdog"
        if fault=="wrong-player": fs["player_id"]="not-the-player"
        if fault=="bad-total": games[3]["parts"][0]+=1
        if fault=="duplicate-game": games[2]["event_id"]=games[3]["event_id"]
    p=open_history(phone,monkeypatch,390,[17,10,14,8,11],ln=13.5,projection=12.4,mutate=corrupt)
    assert p.locator(".v3p-fantasy").count()==0
    assert not p.errors
