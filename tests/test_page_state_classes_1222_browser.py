"""speed-1222: page states are classes on <html> (web/v3/shell.css), not html:has(...) / body:has(...) tests.

In Chromium one page-wide :has() rule makes any small change restyle the whole page (about 3,600 elements each time on a phone board).
Here every replaced test is asked again in the browser: in each state of the app the old selector and the new one match exactly the
same elements, and each state really occurs in this file. The rules themselves (declarations, order, weight) are unchanged."""
import re
from pathlib import Path

import pytest

import whop_auth
from tests.test_plans_browser import member_page
from tests.test_app_speed_1222_open_browser import UA
from tests.test_ui_v3_player_browser import setup
from tests.test_upgrade_browser import env  # noqa: F401

WEB = Path(__file__).resolve().parents[1] / "web"
PHONE, DESKTOP = {"width": 402, "height": 874}, {"width": 1440, "height": 900}
V = "html[data-ui-v3]"
PAIRS = {
    "gate": (f"{V} body.locked:has(#gate:not([hidden]))", f"{V}.sc-gate-on body.locked:not(#_)"),
    "gate page": (f"{V}:has(body.locked #gate:not([hidden]))", f"{V}.sc-gate-on.sc-gate-on:not(#_):not(_)"),
    "tray": (f"{V}:not(.hub-open):has(#u-tray-btn:not([hidden])) body.sc-v3-shell [data-v3-count=slip]",
             f"{V}.sc-tray-on:not(.hub-open):not(#_) body.sc-v3-shell [data-v3-count=slip]"),
    "tray classic": ("html:has(#u-tray-btn:not([hidden]))", "html.sc-tray-on:not(#_)"),
    "nav": (f"{V}:has(body.sc-v3-shell>.wrap>.modes)", f"{V}.sc-modes.sc-modes.sc-modes:not(_)"),
    "nav tray": (f"{V} body.sc-v3-shell:has(>.wrap>.modes) .u-tray-btn", f"{V}.sc-modes.sc-modes body.sc-v3-shell .u-tray-btn"),
    "slips toast": (f"{V}:has(#hub-studio-section:not([hidden]) .sb-rail) .u-toast", f"{V}.sc-studio.sc-rail:not(#_) .u-toast"),
}
SAME = """(pairs)=>Object.entries(pairs).map(([k,[a,b]])=>{const x=[...document.querySelectorAll(a)],y=[...document.querySelectorAll(b)];
 return [k,x.length,y.length,x.length===y.length&&x.every((e,i)=>e===y[i])]})"""


def test_no_member_sheet_asks_the_whole_page():
    page_wide = re.compile(r"(?:^|[\s,}{])(?:html|body|:root)[^\s,>+~{}]*:has\(")
    import ui_v3
    css = re.sub(r"/\*.*?\*/", "", ui_v3.bundle("member.css").decode(), flags=re.S)
    html = "".join(re.findall(r"<style[^>]*>(.*?)</style>", (WEB / "index.html").read_text(encoding="utf-8"), re.S))
    found = [m.group(0).strip() for m in page_wide.finditer(css)] + [m.group(0).strip() for m in page_wide.finditer(re.sub(r"/\*.*?\*/", "", html, flags=re.S))]
    assert [x for x in found if "v3p-dock-on" not in x] == []          # the card's own dock rules (web/v3/player.css) are not of this change


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("size,app", [(PHONE, False), (PHONE, True), (DESKTOP, False)], ids=["phone", "phone-app", "desktop"])
def test_each_state_class_is_the_state_it_stands_for(env, monkeypatch, engine, size, app):  # noqa: F811
    from playwright.sync_api import sync_playwright
    setup(env, monkeypatch, "dark")
    monkeypatch.setenv("UI_NEXT", "0")
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    seen, phone = set(), size is PHONE

    def same(p, where):
        p.wait_for_timeout(300)
        for k, a, b, ok in p.evaluate(SAME, PAIRS):
            assert ok, (where, k, a, b)
            if a:
                seen.add(k)
    with sync_playwright() as pw:
        br = getattr(pw, engine).launch(proxy={"server": "http://127.0.0.1:9", "bypass": "127.0.0.1"})
        c, p = member_page(br, env, monkeypatch, "/", size, "dark", "#gate:not([hidden]) h3", member=False)
        same(p, "gate")
        c.close()
        monkeypatch.setattr(whop_auth, "session", lambda v: {"user": v[5:], "name": "Tester", "ok": True} if v and v.startswith("good-") else None)
        c = br.new_context(viewport=size, has_touch=phone, is_mobile=phone, **({"user_agent": UA} if app else {}))
        c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-state1", "url": env.url}])
        p = c.new_page()
        p.goto(env.url + "/#scout/board?sport=cs2")
        p.wait_for_selector("#hub-rows tr[data-record]", state="attached", timeout=60000)
        assert p.evaluate("document.documentElement.hasAttribute('data-pg-iphone')") is app
        same(p, "board")
        for where in ("slips", "board", "slips", "picks"):
            p.evaluate("h=>{location.hash=h}", "#/" + where)
            p.wait_for_function("n=>!document.getElementById('hub-'+n+'-section').hidden", arg={"slips": "studio"}.get(where, where), timeout=20000)
            same(p, where)
        row = "#hub-rows tr[data-record] .h-c-player"
        p.evaluate("location.hash='#/board'")
        p.wait_for_selector(row, timeout=20000)
        p.locator(row).first.tap() if phone else p.locator(row).first.click()
        p.wait_for_selector("#hub-detail .h-card-head", timeout=30000)
        same(p, "card")
        p.goto("about:blank")
        p.goto(env.url + "/#scout/board?sport=cs2")                    # the classic page, built only now, without a new load
        p.wait_for_selector("#hub-rows tr[data-record]", state="attached", timeout=60000)
        assert p.evaluate("!document.querySelector('body>.wrap>.modes')")
        p.evaluate("location.hash='#matches'")
        p.wait_for_selector("body>.wrap>.modes", state="attached", timeout=20000)
        same(p, "classic built later")
        assert p.evaluate(SAME, {"nav": PAIRS["nav"]})[0][1] == 1
        p.goto("about:blank")
        p.goto(env.url + "/?view=classic#board")
        p.wait_for_selector("#u-tray-btn", state="attached", timeout=30000)
        same(p, "classic")
        c.route("**/api/upgrade/me", lambda r: r.fulfill(status=403, body="{}"))      # a refusal; a busy server is asked again (qol-1223)
        p.goto("about:blank")
        p.goto(env.url + "/?view=classic#board")
        p.wait_for_function("()=>document.getElementById('u-tray-btn')?.hidden===true", timeout=60000)
        same(p, "tray hidden")
        br.close()
    assert seen == set(PAIRS), set(PAIRS) - seen
