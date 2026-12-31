"""The installed phone shell scales page pixels. Test physical taps, including the rightmost columns."""
import time
from urllib.parse import urlsplit

import pytest

import whop_auth
from tests.test_app_frame_1222_browser import APP, SAFARI, env, webkit  # noqa: F401
from tests.test_desk_hub_1231_browser import sample
from tests.test_upgrade_browser import OWNER


@pytest.mark.parametrize("width,scale", [(320, .75), (390, .75), (440, .74), (320, 1)])
def test_compact_member_taps_hit_the_quoted_row_and_closing_control(env, webkit, width, scale, monkeypatch):
    for key in ("SCOUT_APP_FEEL", "SCOUT_UI_V3", "SCOUT_BOARD_FIRST", "SCOUT_TOOLS_NEW"):
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv("SCOUT_APP_SCALE", str(scale))
    board, _ = sample(int(time.time()) - 1)

    def local(route):
        req = route.request
        if not req.url.startswith(env.url + "/"):
            return route.abort()
        path = urlsplit(req.url).path
        if path == "/api/upgrade/board":
            return route.fulfill(body=board, content_type="application/json")
        if path == "/api/upgrade/desk-prices":
            return route.fulfill(json={"sport": "nba", "v": 1, "groups": []})
        return route.continue_()

    c = webkit.new_context(user_agent=APP if scale < 1 else SAFARI, viewport={"width": width, "height": 765}, has_touch=True,
                           device_scale_factor=2, is_mobile=True)
    try:
        c.route("**/*", local)
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        c.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
        p = c.new_page()
        p.set_default_timeout(12000)
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.goto(env.url + "/#/tools?v3=markets&lg=nba")
        p.locator(".pgd-market-row").first.wait_for()
        assert bool(p.locator("html[data-fe-fit]").count()) == (scale < 1)
        assert abs(p.evaluate("visualViewport.scale") - scale) < .01

        def legible():
            lowest = p.locator(".pgd *").evaluate_all("""els=>{
                const visible = els.filter(el=>el.getBoundingClientRect().height>0 &&
                 getComputedStyle(el).visibility!=='hidden');
                const text=visible.filter(el=>el.matches('input,select') ||
                  [...el.childNodes].some(n=>n.nodeType===3 && n.nodeValue.trim()));
                const keys=visible.filter(el=>el.matches('input,button,a,select,summary'));
                return [Math.min(...text.map(el=>parseFloat(getComputedStyle(el).fontSize))),
                        Math.min(...keys.map(el=>el.getBoundingClientRect().height))];
            }""")
            assert lowest[0] >= (15 if scale < 1 else 11), lowest
            assert lowest[1] >= (59 if scale < 1 else 44), lowest

        def tap(selector):
            el = p.locator(selector).first
            el.wait_for()
            el.scroll_into_view_if_needed()
            el.evaluate("()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))")
            x, y, w, h, hit = el.evaluate("""el=>{
                const z=visualViewport.scale, b=el.getBoundingClientRect(), x=b.x+b.width/2, y=b.y+b.height/2;
                return [x*z,y*z,b.width*z,b.height*z,el.contains(document.elementFromPoint(x,y))];
            }""")
            assert hit and w >= 44 and h >= 44 and 0 < x < width, (selector, x, y, w, h, hit)
            p.touchscreen.tap(x, y)

        assert p.locator(".pgd-nav").evaluate("e=>e.scrollWidth <= e.clientWidth+1")
        assert p.locator(".pgd-header :is(select,button),.pgd-nav a,.pgd-controls button").evaluate_all(
            "els=>els.length>=12 && els.every(e=>e.getBoundingClientRect().height*visualViewport.scale>=44)")
        assert p.locator(".pgd-nav a").evaluate_all(
            "els=>els.every(e=>e.getBoundingClientRect().width*visualViewport.scale>=44)")
        tap(".pgd-controls [data-desk=filter]")
        tap(".pgd-settings [data-desk=reset]")
        if p.locator(".pgd-settings [data-desk=filter]").is_visible():
            tap(".pgd-settings [data-desk=filter]")
        for panel in ("odds", "arbs"):
            if panel != "odds":
                tap(".pgd-nav [data-tab=arbs]")
            row = f".pgd-{panel} .pgd-market-row [data-desk=row]"
            p.locator(row).first.wait_for()
            assert p.locator(row).first.evaluate("""e=>{
              const cols=[...e.children].map(x=>x.getBoundingClientRect()).filter(r=>r.width>0);
              return cols.length>=4 && cols.every(r=>r.right<=e.getBoundingClientRect().right+1) &&
                cols.every((a,i)=>cols.slice(i+1).every(b=>Math.min(a.right,b.right)-Math.max(a.left,b.left)<=1 ||
                  Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)<=1));
            }""")
            legible()
            tap(row)
            p.locator(".pgd-overlay").wait_for()
            legible()
            tap(".pgd-sheet-top [data-desk=hide]")
            p.locator(".pgd-overlay").wait_for(state="detached")
        tap(".pgd-nav [data-tab=dfs]")
        tap(".pgd-dfs-head [data-desk=import]")
        p.locator("[type=file]").first.wait_for(state="attached")
        legible()
        assert not errors
    finally:
        c.close()
