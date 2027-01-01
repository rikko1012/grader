"""Local member shell and gateway. Every clock and quote here is a test fixture."""
import os
from pathlib import Path
import time
from urllib.parse import urlsplit, parse_qs

import pytest
import whop_auth
import workspace_desk_live as live
from tests.test_app_frame_1222_browser import APP, SAFARI, env  # noqa: F401
from tests.test_desk_hub_1231_browser import sample
from tests.test_upgrade_browser import OWNER, sync_api


def fixture(now,sport="nba",offset=0,batch=0,price_after=10500,state="ready",price=.53,fail=False):
    game=dict(id="23",source="polymarket",title="Denver vs. Minnesota",score="84-86",
              start=now-550000,stamp=now-8000,until=now+57000,period="Q3",clock="04:30",markets=[])
    for i,kind in enumerate(("winner","total","player")):
        game["markets"].append(dict(id=f"m{i}",kind=kind,title=["Game winner","Game total O/U 226.5","Test Guard: Points O/U 23.5"][i],
             sides=[dict(label=["Denver","Over","Yes"][i],ask=price,bid=price-.02,size=237),
                    dict(label=["Minnesota","Under","No"][i],ask=1.02-price,bid=1-price,size=301.4)],
             seen=now-1100,until=now+price_after))
    return {"v":1,"sport":sport,"offset":offset,"batch":batch,"now":now,"sources":[
        {"source":"polymarket","state":state,"retry":now+(790 if state=="checking" else 60000),
         "games":[] if fail or state=="checking" else [game],"checked":now-50,"pages":2,"after":10 if offset==0 else None},
        {"source":"kalshi","state":"failed","retry":now+60000,"games":[],"checked":now-100,"pages":1,"after":None}]}


def exercise(env,monkeypatch,engine,width,scale,desktop=None):
    for k in ("SCOUT_UI_V3","SCOUT_TOOLS_NEW","SCOUT_APP_FEEL"):
        monkeypatch.setenv(k,"1")
    monkeypatch.setenv("SCOUT_APP_SCALE",str(scale))
    monkeypatch.setenv("SCOUT_BOARD_FIRST","0")
    received=[]
    names=[]
    scenario=dict(state="checking")
    scheduled=int(time.time()*1000)-550000
    def given(sport,q):
        received.append(dict(q))
        doc=fixture(int(time.time()*1000),sport,int(q["offset"]),int(q["batch"]),**scenario)
        for source in doc["sources"]:
            for game in source["games"]:
                game["start"]=scheduled
        return 200,doc
    monkeypatch.setattr(live,"read",given)
    board,_=sample(int(time.time())-1)
    def local(route):
        r=route.request
        if not r.url.startswith(env.url+"/"):
            return route.abort()
        u=urlsplit(r.url)
        if u.path.startswith("/api/upgrade/"):
            names.append((u.path,parse_qs(u.query)))
        if u.path=="/api/upgrade/board":
            return route.fulfill(body=board,content_type="application/json")
        if u.path=="/api/upgrade/desk-prices":
            return route.fulfill(json={"sport":"nba","v":1,"groups":[]})
        return route.continue_()
    ctx=engine.new_context(user_agent=APP if scale<1 else SAFARI,viewport={"width":width,"height":870},
                           has_touch=True,device_scale_factor=1, is_mobile=not desktop)
    try:
        ctx.route("**/*",local)
        ctx.add_cookies([{"name":whop_auth.COOKIE,"value":f"good-{OWNER}","url":env.url}])
        ctx.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
        p=ctx.new_page()
        p.set_default_timeout(16000)
        errors=[]
        p.on("pageerror",lambda e:errors.append(str(e)))
        p.goto(env.url+"/#/tools?v3=markets&panel=live&lg=nba",wait_until="domcontentloaded")
        loc=p.locator
        def tap(target):
            target.wait_for()
            if desktop:
                target.click()
                return
            if scale==1.:
                target.tap()
                return
            # In the native shell WebKit applies a viewport scale. Tap
            # physical viewport coordinates after checking the hit target.
            target.evaluate("e=>e.scrollIntoView({block:'center',inline:'center',behavior:'instant'})")
            x,y,hit=target.evaluate("""e=>{
                const s=visualViewport.scale,b=e.getBoundingClientRect(),x=b.left+b.width/2,y=b.top+b.height/2;
                return [x*s,y*s,e.contains(document.elementFromPoint(x,y))];
            }""")
            assert hit and 0<x<width and 0<y<870
            p.touchscreen.tap(x,y)
        loc(".pgl-status").wait_for()
        scenario.update(state="ready")
        loc(".pgl-card").first.wait_for()
        assert len(received)>=2
        assert all(q.get("desk_mode")=="live" and q.get("sport")=="nba" for q in received)
        # The surrounding hub may warm a league in parallel. A live check
        # must not initiate a desk-price scan or a pregame settings read.
        assert not [x for x in names if x[0].endswith(("/desk-prices","/team-odds")) or
                    x[0].endswith("/desk") and x[1].get("desk_mode")!=["live"]],names
        assert loc(".pgl-score").count()==1 and loc(".pgl-card").count()==3
        assert loc(".pgl-source").count()==2 and 'Check failed' in loc(".pgl-status").inner_text()
        assert loc(".pgd").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        def screenshot(tag):
            folder=os.getenv("PG_DESK_SHOTS")
            if folder:
                p.screenshot(path=str(Path(folder)/f'live-{width}-{scale}-{tag}.png'))
        screenshot("overview")
        loc("[data-field=live-category]").select_option("player")
        assert loc(".pgl-card").count()==1 and "Test Guard" in loc(".pgl-card").inner_text()
        tap(loc(".pgl-quote"))
        assert '237' in loc(".pgl-detail").inner_text()
        assert loc(".pgl-card").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        screenshot("depth")
        tap(loc("[data-desk=live-clear]"))
        loc("[data-field=live-find]").fill("Minnesota")
        assert loc(".pgl-card").count()==3
        loc("[data-field=live-find]").fill("Test Guard")
        assert loc(".pgl-card").count()==1
        tap(loc("[data-desk=live-clear]"))
        loc("[data-field=live-batch]").select_option("1")
        p.wait_for_function("()=>document.querySelector('[data-field=live-batch]')?.value==='1'")
        assert received[-1]["batch"]=="1"
        tap(loc("[data-desk=live-next]"))
        loc("[data-desk=live-back]").wait_for()
        assert received[-1]["offset"]=="10" and received[-1]["batch"]=="0"
        tap(loc("[data-desk=live-home]"))
        loc("[data-desk=live-next]").wait_for()
        assert received[-1]["offset"]=="0"
        tap(loc("[data-desk=live-auto]"))
        scenario.update(price_after=1800,price=.55)
        tap(loc("[data-desk=refresh]").first)
        loc(".pgl-delta").first.wait_for()
        loc(".pgl-card").first.wait_for(state="detached",timeout=6000)
        assert loc(".pgl-score").count()==1 and loc(".pgl-detail").count()==0
        scenario.update(fail=True)
        tap(loc("[data-desk=refresh]").first)
        loc(".pgl-score").first.wait_for(state="detached")
        assert loc(".pgl-card").count()==0
        tap(loc("[data-desk=timing][data-key=odds]").first)
        loc(".pgd-market-row").first.wait_for()
        assert not loc(".pgl").count()
        scenario.update(fail=False,price_after=10000)
        tap(loc("[data-desk=timing][data-key=live]"))
        loc(".pgl-card").first.wait_for()
        p.evaluate("document.dispatchEvent(new Event('scout:session-ended'))")
        assert not loc(".pgl").count()
        assert not errors
    finally:
        ctx.close()


@pytest.mark.parametrize("width,scale",[(320,.75),(390,1.)])
def test_live_member_uses_quotes_until_the_earliest_deadline(env,width,scale,monkeypatch):
    with sync_api.sync_playwright() as pw:
        with pw.webkit.launch() as engine:
            exercise(env,monkeypatch,engine,width,scale)


def test_live_desktop_markets(env,monkeypatch):
    with sync_api.sync_playwright() as pw:
        with pw.chromium.launch() as engine:
            exercise(env,monkeypatch,engine,1430,1.,True)
