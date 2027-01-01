"""Measure actual glyph boxes on the signed-in Desk, including the fitted iPhone viewport."""
import json
import time
from datetime import datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
import whop_auth
from tests.test_app_frame_1222_browser import APP, SAFARI, env, webkit  # noqa: F401
from tests.test_desk_hub_1231_browser import sample
from tests.test_desk_shopping_0101_browser import sheet_data
from tests.test_upgrade_browser import OWNER


def both_exchanges():
    now = int(time.time() * 1000)
    start = now - 550000
    day = datetime.fromtimestamp(start / 1000, ZoneInfo("America/New_York"))
    ticker = f"KXNBAGAME-{day:%y}{'JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC'.split()[day.month-1]}{day:%d}USCMIS"
    sources = []
    for poly, source in [(True, "polymarket"), (False, "kalshi")]:
        title = "USC vs. Ole Miss" if poly else "USC at Ole Miss"
        sides = [dict(label="USC", ask=.48, bid=.46, size=10),
                 dict(label="Ole Miss", ask=.53, bid=.51, size=11)]
        winner = dict(id="22202" if poly else ticker, kind="winner", title=title if poly else "Game winner",
                      seen=now-200, until=now+11000, sides=sides)
        if poly:
            winner["scope"] = "moneyline"
        game = dict(id="10001" if poly else ticker, source=source, title=title, score="17-14", period="Q2",
                    start=start, stamp=now-2000, until=now+40000, clock="02:13", markets=[winner])
        sources.append(dict(source=source, state="ready", retry=now+60000, games=[game], checked=now,
                            pages=1, after=None))
    return dict(v=1, sport="nba", offset=0, batch=0, now=now, sources=sources)


def check(p, selectors, expected_scale):
    p.locator(selectors[0]).first.wait_for()
    result = p.evaluate("""async selectors=>{
      await document.fonts.ready;
      const z=visualViewport.scale, sizes={}, problems=[];
      const root=document.querySelector('.pgd');
      if(root.scrollWidth>root.clientWidth+1)problems.push('desk overflow');
      for(const selector of selectors){
        const rows=[...root.querySelectorAll(selector)].filter(n=>n.getClientRects().length);
        if(!rows.length)problems.push('missing '+selector);
        for(const node of rows){
          const size=parseFloat(getComputedStyle(node).fontSize)*z;
          sizes[selector]=Math.min(sizes[selector]||Infinity,size);
          const range=document.createRange();range.selectNodeContents(node);
          const rects=[...range.getClientRects()].filter(r=>r.width>0);
          const row=node.closest('button,.pgl-compare-row')||root;
          for(let el=node;el&&el!==row.parentElement;el=el.parentElement){
            const r=el.getBoundingClientRect();
            if(rects.some(t=>t.left<r.left-1||t.right>r.right+1||t.top<r.top-2||t.bottom>r.bottom+2))
              problems.push([selector,el.className,'clipped']);
            for(const sib of el.parentElement.children){
              if(sib===el)continue;
              const b=sib.getBoundingClientRect();
              if(b.width&&b.height&&rects.some(t=>Math.min(t.right,b.right)-Math.max(t.left,b.left)>1&&
                   Math.min(t.bottom,b.bottom)-Math.max(t.top,b.top)>2))problems.push([selector,sib.className,'overlap']);
            }
          }
        }
      }
      return {z,sizes,problems:problems.slice(0,5)};
    }""", selectors)
    assert abs(result["z"] - expected_scale) < .01, result
    assert not result["problems"] and min(result["sizes"].values()) >= 14.99, result


@pytest.mark.parametrize("width,ua", [(320, SAFARI), (390, SAFARI), (320, APP), (390, APP), (1440, None)])
def test_desk_names_remain_readable(env, webkit, monkeypatch, width, ua):
    for key in ("SCOUT_APP_FEEL", "SCOUT_UI_V3", "SCOUT_TOOLS_NEW"):
        monkeypatch.setenv(key, "1")
    monkeypatch.setenv("SCOUT_APP_SCALE", "0.75")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    monkeypatch.delenv("SCOUT_DFS_SLATE_DIR", raising=False)
    now = int(time.time()) - 1
    board = json.loads(sample(now)[0])
    board["records"].extend(sheet_data(now)["records"])
    for row in board["records"]:
        row["player"]["name"] = "Alexandre López-Washington " + row["player"]["key"]

    def local(route):
        if not route.request.url.startswith(env.url + "/"):
            return route.abort()
        u = urlsplit(route.request.url)
        if u.path == "/api/upgrade/board":
            return route.fulfill(json=board)
        if u.path == "/api/upgrade/desk-prices":
            return route.fulfill(json={"sport": "nba", "v": 1, "groups": []})
        if u.path == "/api/upgrade/desk" and "desk_mode=live" in u.query:
            return route.fulfill(json=both_exchanges())
        return route.continue_()

    scale = .75 if ua == APP else 1
    options = dict(user_agent=ua, is_mobile=True, device_scale_factor=2, has_touch=True) if ua else {}
    ctx = webkit.new_context(viewport=dict(width=width, height=885), reduced_motion="reduce", **options)
    try:
        ctx.route("**/*", local)
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        ctx.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
        p = ctx.new_page()
        p.set_default_timeout(9000)
        url = env.url + "/#/tools?v3="
        p.goto(url + "dfs&lg=nba")
        check(p, [".pgq-identity strong", ".pgd-pool-data .pgd-person b"], scale)
        # Exercise the site's slot vocabulary and multi-position leaders in
        # the same real player row, keeping the avatar, name and score in place.
        bad = p.locator(".pgq-role").first.evaluate("""role=>{
          const original=role.textContent, row=role.closest('button');
          const errors=[], name=row.querySelector('.pgq-identity strong');
          for(const code of ['CPT','MVP','UTIL','FLEX','SFLX','DST','PG/SG','WR/RB/TE']){
            role.textContent=code;
            const r=document.createRange();r.selectNodeContents(role);
            const label=role.getBoundingClientRect(), ink=r.getBoundingClientRect();
            const face=role.nextElementSibling.getBoundingClientRect();
            const box=name.getBoundingClientRect(), points=row.lastElementChild.getBoundingClientRect();
            r.selectNodeContents(name);
            if(ink.height>label.height+2||label.height>parseFloat(getComputedStyle(role).lineHeight)+1||
               ink.left<label.left-1||ink.right>label.right+1||ink.right>face.left-2||
               box.width*visualViewport.scale<110||box.left<face.right-1||
               [...r.getClientRects()].some(t=>t.left<box.left-1||t.right>box.right+1||t.right>points.left-2)||
               row.scrollWidth>row.clientWidth+1)errors.push([code,ink.width,label.width,label.height,box.width]);
          }
          role.textContent=original;
          return errors;
        }""")
        assert not bad, bad
        p.goto(url + "markets&panel=pickem&lg=nba")
        check(p, [".pgd-pickem .pgd-person b", ".pgd-spot-label b"], scale)
        p.goto(url + "markets&panel=live&lg=nba")
        check(p, [".pgl-compare-row>span", ".pgl-outcome>span:first-child", ".pgl-score strong"], scale)
        assert p.locator(".pgl-compare-row>span").all_text_contents() == ["USC", "Ole Miss"]
    finally:
        ctx.close()
