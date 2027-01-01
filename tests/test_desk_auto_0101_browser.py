"""Automatic price recovery is visible-view work only. Browser, no third-party network."""
import pytest

from tests.test_desk_game_refresh_1231_browser import PRICES, load, staged  # noqa: F401
from tests.test_desk_sports_1231_browser import browser, env, member, ready, TOOLS  # noqa: F401


def test_games_waits_for_a_settled_view_then_joins_the_card_queue(staged):
    p, _, rows, *_ = staged
    p.add_init_script("localStorage.removeItem('pgdesk.v1.refresh')")
    load(staged)
    p.locator(PRICES).wait_for(timeout=12000)
    assert len(rows)==1 and rows[0][0]=="nhl" and rows[0][1]
    assert "Polymarket" in p.locator(".pgd-prices").first.inner_text()


@pytest.mark.parametrize("action",["leave","manual","ended"])
def test_an_automatic_check_never_chases_a_closed_or_paused_screen(staged,action):
    p,url,rows,*_ = staged
    if action!="manual":
        p.add_init_script("localStorage.removeItem('pgdesk.v1.refresh')")
    load(staged)
    if action=="leave":
        p.locator(".pgd-nav [data-tab=dfs]").click()
        p.locator(".pgd-dfs-head").wait_for()
    if action=="ended":
        p.evaluate("document.dispatchEvent(new Event('scout:session-ended'))")
    p.wait_for_timeout(4500)
    assert not rows


def test_cold_sporadic_failures_recover_without_a_browser_reload(member):
    p,url,*_ = member
    p.add_init_script("localStorage.removeItem('pgdesk.v1.refresh')")
    p.goto(url+"/#/tools")
    p.locator(TOOLS).wait_for()
    p.evaluate("""()=>{
      const original=GraderBoard.desk;
      window.deskAttempts=0;
      GraderBoard.desk=async(...args)=>{
        if(++window.deskAttempts<5)throw Object.assign(Error('warming'),{status:503});
        return original(...args);
      };
    }""")
    p.goto(url+"/#/tools?v3=markets&lg=nba")
    p.get_by_text("Rechecking the board automatically.",exact=False).first.wait_for()
    # Apply elapsed time to the view and run the normal foreground handler.
    # The test does not wait on a network service or change server time.
    p.evaluate("""()=>{
       const actual=Date.now;window.added=0;
       Date.now=()=>actual()+window.added;
    }""")
    for n in range(2,6):
        p.evaluate("window.added+=25000;document.dispatchEvent(new Event('visibilitychange'))")
        p.wait_for_function("n=>window.deskAttempts===n",arg=n)
        p.locator(".pgd-header [data-desk=refresh]:enabled").wait_for()
    assert p.evaluate("window.deskAttempts")==5
    assert "Board unavailable" not in p.locator(".pgd").inner_text()


@pytest.mark.parametrize("panel",["dfs","pickem"])
def test_pickem_and_projections_open_before_the_optional_books_finish(member,panel):
    p,url,*_=member
    p.goto(url+"/#/tools")
    p.locator(TOOLS).wait_for()
    p.evaluate("""()=>{
       const old=GraderBoard.deskGames;
       GraderBoard.deskGames=(path)=>path.includes('desk-prices')?new Promise(resolve=>{
         window.returnBooks=()=>resolve({sport:'nba',v:1,groups:[]});
       }):old(path);
    }""")
    page="dfs" if panel=="dfs" else "markets&panel=pickem"
    p.goto(url+"/#/tools?v3="+page+"&lg=nba")
    p.wait_for_function("!!window.returnBooks")
    target=".pgd-dfs-overview" if panel=="dfs" else ".pgd-controls"
    p.locator(target).first.wait_for()
    assert p.locator(".pgd-header [data-desk=refresh]").is_disabled()
    p.evaluate("window.returnBooks()")
    p.locator(".pgd-header [data-desk=refresh]:enabled").wait_for()
    assert p.locator(target).first.is_visible()



def test_live_game_comparison_joins_then_withdraws_the_exact_price(member):
    import time
    from datetime import datetime
    from zoneinfo import ZoneInfo
    p,url,calls,_=member
    start=int(time.time())-600
    eid="KXNBAGAME-"+datetime.fromtimestamp(start,ZoneInfo("America/New_York")).strftime("%y%b%d").upper()+"FOXOWL"
    def response(route):
        assert 'sport=nba' in route.request.url
        calls.append(('nba',bool(route.request.headers.get("x-upgrade-member"))))
        now=int(time.time()*1000)
        def provider(poly):
            src="polymarket" if poly else "kalshi"
            name="Foxes vs. Owls" if poly else "Foxes at Owls"
            def side(n,price):
                return {"label":n,"ask":price,"bid":price-.02,"size":100}
            market={"id":"3145" if poly else eid,"title":name if poly else "Game winner","scope":"moneyline",
                    "kind":"winner","seen":now-300,"until":now+(20000 if poly else 3300),
                    "sides":[side("Foxes",.48 if poly else .49),side("Owls",.53 if poly else .52)]}
            game={"id":"111" if poly else eid,"source":src,"title":name,"period":"Q2","clock":"02:31",
                  "stamp":now-1700,"start":start*1000,"until":now+42000,"score":"37-34","markets":[market]}
            return {"source":src,"state":"ready","games":[game],"checked":now,"retry":now+58000,"pages":1,"after":None}
        return route.fulfill(json={"v":1,"sport":"nba","offset":0,"batch":0,"now":now,
                                  "sources":[provider(True),provider(False)]})
    p.route("**/api/upgrade/desk?*desk_mode=live*",response)
    p.goto(url+"/#/tools?v3=markets&panel=live&lg=nba")
    p.set_viewport_size({"width":320,"height":825})
    pair=p.locator(".pgl-matched")
    pair.wait_for()
    assert pair.locator(".pgl-cheaper").all_inner_texts()==["48¢","52¢"]
    assert pair.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    pair.wait_for(state="detached",timeout=6200)
    assert p.locator(".pgl-card").count()==1
    assert "Polymarket" in p.locator(".pgl-card").inner_text()
