"""At the narrowest phone width the painted Market Desk title must clear the selector."""
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest

import whop_auth
from tests.test_app_frame_1222_browser import APP, SAFARI, env, webkit  # noqa: F401
from tests.test_desk_hub_1231_browser import sample
from tests.test_upgrade_browser import OWNER


@pytest.mark.parametrize("shell", ["narrow", "safari", "app"])
def test_market_desk_header_spacing_and_last_tab(env, webkit, monkeypatch, shell):
    for key in ("SCOUT_APP_FEEL", "SCOUT_UI_V3", "SCOUT_TOOLS_NEW"):
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv("SCOUT_APP_SCALE", "0.75")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    monkeypatch.delenv("SCOUT_DFS_SLATE_DIR", raising=False)
    board, _ = sample(int(time.time()) - 1)

    def local(route):
        if not route.request.url.startswith(env.url + "/"):
            return route.abort()
        path = urlsplit(route.request.url).path
        if path == "/api/upgrade/board":
            return route.fulfill(body=board, content_type="application/json")
        if path == "/api/upgrade/desk-prices":
            return route.fulfill(json={"sport": "nba", "v": 1, "groups": []})
        if path == "/api/upgrade/game-books":
            return route.fulfill(json={"sport": "nba", "games": []})
        return route.continue_()

    options = {} if shell == "narrow" else dict(user_agent=APP if shell == "app" else SAFARI,
                                                is_mobile=True, device_scale_factor=2)
    c = webkit.new_context(viewport={"width": 320, "height": 884}, has_touch=True,
                           reduced_motion="reduce", **options)
    try:
        c.route("**/*", local)
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        c.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
        p = c.new_page()
        p.set_default_timeout(12000)
        p.goto(env.url + "/#/tools?v3=dfs&lg=nba")
        p.locator(".pgd-dfs-overview").wait_for()
        p.evaluate("()=>document.fonts.ready.then(()=>true)")
        if os.getenv("PG_DESK_SHOTS"):
            p.screenshot(path=str(Path(os.environ["PG_DESK_SHOTS"]) / f"header-{shell}.png"), scale="css")
        # Box widths alone miss text painted outside a flex/grid child's bounds.
        dims = p.locator(".pgd").first.evaluate("""root=>{
          const z=visualViewport.scale, title=root.querySelector('.pgd-title h1');
          const text=e=>{const r=document.createRange();r.selectNodeContents(e);return r.getBoundingClientRect()};
          const box=e=>e.getBoundingClientRect(), select=root.querySelector('.pgd-sport select');
          const tab=root.querySelector('.pgd-nav'), tabs=Array.from(tab.querySelectorAll('a'));
          const targets=[...root.querySelectorAll('.pgd-header button,.pgd-header select'),...tabs];
          const b=box(tabs[tabs.length-1]), x=b.x+b.width/2,y=b.y+b.height/2;
          return {z,gap:(box(select).left-text(title).right)*z,
            tabGap:Math.min(...tabs.slice(1).map((e,i)=>text(e).left-text(tabs[i]).right))*z,
            height:Math.min(...targets.map(e=>box(e).height))*z,
            width:Math.min(...targets.map(e=>box(e).width))*z,
            fits:root.scrollWidth<=root.clientWidth+1 && tab.scrollWidth<=tab.clientWidth+1,
            swipe:getComputedStyle(tab).overflowX, x:x*z,y:y*z,
            hit:tabs[tabs.length-1].contains(document.elementFromPoint(x,y))};
        }""")
        assert abs(dims["z"] - (.75 if shell == "app" else 1)) < .01, dims
        assert dims["gap"] >= 8 and dims["tabGap"] >= 3, dims
        assert min(dims["height"], dims["width"]) >= 44, dims
        assert dims["fits"] and dims["swipe"] in ("auto", "scroll") and dims["hit"], dims
        p.touchscreen.tap(dims["x"], dims["y"])
        p.locator(".pgd-nav a:last-child[aria-current]").wait_for()
    finally:
        c.close()
