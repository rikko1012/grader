"""tour-1220 walkthrough + "What everything does" guide in a real browser, against the real Handler with fixture data only
(SCOUT_TOUR on, card layout 3 and the member flags production has on). Desktop: Chromium 1280x900, keyboard. Phone: WebKit 375x812
with touch and real taps (#hub-center / #hub-detail are the scrollers there).

- The tour opens by itself once on the plain board, walks every step present (a step whose element is missing is skipped), keeps focus
  in its card, closes on Esc / Skip / Finish and never opens by itself again (reload). It never opens over a deep link.
- More > Help holds "Take the tour" and "What everything does", built like every other More row; both work from there.
- The guide sits at #/tools?v3=guide over the hub's Tools section and goes away with the next section.
- Opening it makes no request of its own (it is part of /v3/member.js).
TOUR_SHOTS=<folder> keeps screenshots (desktop + phone, several steps and the guide)."""
import os
from pathlib import Path

import pytest

from tests.test_upgrade_browser import env, context, no_h_scroll, sync_api  # noqa: F401
from tests.test_ui_v3_org_browser import prod

SHOTS = Path(os.environ.get("TOUR_SHOTS") or "")
DESK = {"width": 1280, "height": 900}
PHONE = {"width": 375, "height": 812}
ROW = "#hub-rows>tr[data-record][data-sc='1']"


def flags(monkeypatch, on="1"):
    prod(monkeypatch)
    for k, v in (("SCOUT_UI_V3", "1"), ("SCOUT_WORKSPACE_V2", "1"), ("SCOUT_CARD_LAYOUT", "3"), ("SCOUT_POTD", "1"), ("SCOUT_GENIE", "1"),
                 ("SCOUT_PUBLIC_RECORD", "1"), ("SCOUT_TOUR", on),
                 ("SCOUT_LAUNCH_OFF", "tour5")):                 # the long tour; the one in five steps has test_tour5_1225_browser.py
        monkeypatch.setenv(k, v)


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(450)
        p.screenshot(path=str(SHOTS / f"{name}.png"))


@pytest.fixture(scope="module")
def pw():
    with sync_api.sync_playwright() as p:          # one driver for both engines (a second sync_playwright cannot start beside it)
        yield p


@pytest.fixture(scope="module")
def browser(pw):
    try:
        b = pw.chromium.launch()
    except sync_api.Error as e:
        pytest.skip(f"chromium missing: {e}")
    yield b
    b.close()


@pytest.fixture(scope="module")
def webkit(pw):
    try:
        b = pw.webkit.launch()
    except sync_api.Error as e:
        pytest.skip(f"webkit missing: {e}")
    yield b
    b.close()


def member(b, env, size, phone=False):
    import whop_auth
    if phone:
        c = b.new_context(viewport=size, has_touch=True, is_mobile=True, device_scale_factor=2)
        c.route("https://fonts.*/**", lambda r: r.abort())
        c.route("https://a.espncdn.com/**", lambda r: r.abort())
        c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-a-member", "url": env.url}])
    else:
        c = context(b, env, size, user="a-member")
    c.add_init_script("try{localStorage.setItem('scout-theme','dark')}catch(e){}")
    p = c.new_page()
    p.errors, p.urls = [], []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.on("request", lambda r: p.urls.append(r.url))
    return c, p


def board(p, env, path="/#all-sports"):
    p.goto(env.url + path)
    p.wait_for_selector(ROW, timeout=30000)
    p.wait_for_function("!!window.ScoutV3 && !!window.scoutTour")


def press(p, sel, tap):
    loc = p.locator(sel).first
    loc.wait_for(state="visible", timeout=10000)
    if tap:
        loc.tap()
    else:
        loc.click()


STATE = """(() => {
  const o = document.querySelector('.sc-tour'), c = document.querySelector('.sc-tour__card'), s = document.querySelector('.sc-tour__spot');
  if (!o || o.hidden) return null;
  const r = c.getBoundingClientRect(), sr = s.getBoundingClientRect();
  return {step: c.getAttribute('data-step'), busy: c.hasAttribute('aria-busy'), n: document.getElementById('sc-tour-n').textContent,
    title: document.getElementById('sc-tour-t').textContent, body: document.getElementById('sc-tour-b').textContent,
    card: [r.left, r.top, r.right, r.bottom], spot: s.hidden ? null : [sr.left, sr.top, sr.width, sr.height],
    inCard: c.contains(document.activeElement), live: document.querySelector('.sc-tour__live').textContent,
    small: [...c.querySelectorAll('button')].filter(b => b.offsetWidth && (b.offsetHeight < 44 || b.offsetWidth < 44)).map(b => b.textContent),
    vw: innerWidth, vh: innerHeight};
})()"""


def walk(p, tap, tag):
    """Every step to the last one with Next; -> the step ids seen."""
    seen = []
    for _ in range(16):
        p.wait_for_function("(() => { const c = document.querySelector('.sc-tour__card'); return c && !c.hasAttribute('aria-busy') && c.getAttribute('data-step'); })()", timeout=20000)
        p.wait_for_timeout(500)
        s = p.evaluate(STATE)
        assert s and s["step"] not in seen, (s, seen)
        seen.append(s["step"])
        assert s["n"] == f"Step {len(seen)} of " + s["n"].rsplit(" ", 1)[-1], s
        assert s["spot"] and s["spot"][2] > 8 and s["spot"][3] > 8, s                    # anchored to a real element
        assert s["card"][0] >= 0 and s["card"][1] >= 0 and s["card"][2] <= s["vw"] + 1 and s["card"][3] <= s["vh"] + 1, s
        assert not s["small"], s                                                         # 44 px targets
        assert s["live"].startswith(s["n"]), s                                           # announced
        assert s["inCard"], s
        if s["step"] in ("sports", "row", "tabs", "slip", "more"):
            shot(p, f"{tag}-step-{s['step']}")
        if s["step"] == "tabs":
            for t in ("Results", "Maps", "Evidence", "Lines", "Ask"):
                assert t in s["body"], s["body"]
        if s["step"] == "row":
            assert "Lean Over" in s["body"] and "Stake" in s["body"], s["body"]
            c0, sp = s["card"], s["spot"]                                                # the box leaves the row in view
            ox = max(0, min(c0[2], sp[0] + sp[2]) - max(c0[0], sp[0]))
            oy = max(0, min(c0[3], sp[1] + sp[3]) - max(c0[1], sp[1]))
            assert ox * oy / (sp[2] * sp[3]) < 0.05, (tag, s)
        if p.locator(".sc-tour__card [data-tour=next]").count() == 0:
            break
        press(p, ".sc-tour__card [data-tour=next]", tap)
    return seen


def test_desktop_tour_guide_and_more_rows(browser, env, monkeypatch):
    flags(monkeypatch)
    c, p = member(browser, env, DESK)
    try:
        board(p, env)
        p.wait_for_selector(".sc-tour:not([hidden])", timeout=15000)                      # opens by itself on the plain board
        assert p.evaluate("localStorage.getItem('scout-tour-v1')") == "seen"
        # keyboard: Tab stays inside the card; arrows step; Esc closes
        for _ in range(6):
            p.keyboard.press("Tab")
            assert p.evaluate("document.querySelector('.sc-tour__card').contains(document.activeElement)")
        seen = walk(p, False, "desktop")
        assert seen[:2] == ["sports", "row"] and "card" in seen and "tabs" in seen and seen[-1] == "more", seen
        for k in ("slip", "edge", "potd", "picks", "record"):
            assert k in seen, seen
        assert p.locator(".sc-tour__card [data-tour=guide]").is_visible()                # the last step links to the guide
        p.keyboard.press("ArrowLeft")
        p.wait_for_function("document.querySelector('.sc-tour__card').getAttribute('data-step') === 'record'")
        p.keyboard.press("Escape")
        p.wait_for_selector(".sc-tour", state="hidden")
        assert p.locator("#hub-card:not([hidden])").count() == 0                         # the card the tour opened is closed again
        assert not [u for u in p.urls if "tour" in u or "guide" in u], p.urls            # no request of its own
        # never again by itself
        p.reload()
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_timeout(3500)
        assert p.locator(".sc-tour:not([hidden])").count() == 0
        # More > Help: built like the other rows, before Legal
        press(p, ".sc-v3-bar [data-v3=more]", False)
        p.wait_for_selector(".sc-v3-more:not([hidden]) [data-v3-tour=tour]")
        heads = p.evaluate("[...document.querySelectorAll('.sc-v3-more .sc-more__g')].map(g => g.getAttribute('aria-label'))")
        assert heads[-2:] == ["Help", "Legal"], heads
        row = p.evaluate("(() => { const b = document.querySelector('.sc-v3-more [data-v3-tour=tour]'); return [b.tagName, b.className, b.children[0].tagName.toLowerCase(), b.children[1].tagName, b.textContent, b.closest('.sc-more__list') !== null]; })()")
        assert row == ["BUTTON", "sc-more__a", "svg", "SPAN", "Take the tour", True], row
        shot(p, "desktop-more-help")
        press(p, ".sc-v3-more [data-v3-tour=tour]", False)
        p.wait_for_selector(".sc-tour:not([hidden]) .sc-tour__card[data-step=sports]")
        assert p.locator(".sc-v3-more").is_hidden()
        press(p, ".sc-tour__card [data-tour=skip]", False)
        p.wait_for_selector(".sc-tour", state="hidden")
        assert p.evaluate("document.activeElement.getAttribute('data-v3')") == "more"   # focus back where it came from
        # from Pick of the Day (a view over the same Tools section): only the guide shows
        press(p, ".sc-v3-bar [data-potd-nav]", False)
        p.wait_for_selector("#potd-section:not([hidden])", timeout=15000)
        press(p, ".sc-v3-bar [data-v3=more]", False)
        press(p, ".sc-v3-more [data-v3-tour=guide]", False)
        p.wait_for_selector("#sc-guide:not([hidden])")
        p.wait_for_timeout(300)
        assert p.locator("#potd-section").is_hidden() and p.locator("#hub-tools-section").is_hidden()
        assert p.locator("#sc-guide").is_visible()
        press(p, ".sc-v3-bar .sc-nav [data-v3-nav=board]", False)
        p.wait_for_selector("#sc-guide", state="hidden")
        p.wait_for_selector("#hub-board-section:not([hidden])")
        # the guide
        press(p, ".sc-v3-bar [data-v3=more]", False)
        press(p, ".sc-v3-more [data-v3-tour=guide]", False)
        p.wait_for_selector("#sc-guide:not([hidden])")
        assert p.evaluate("location.hash") == "#/tools?v3=guide"
        assert p.locator("#hub-tools-section").is_hidden()
        hs = p.evaluate("[...document.querySelectorAll('#sc-guide h2')].map(h => h.textContent)")
        for h in ("Board", "Grades, chances, units and Lean", "Player card", "Slips", "Auto-build", "Edge tools", "Pick of the Day", "My picks",
                  "Public Record", "Genie", "More, account and help", "Head-to-head and map history (CS2)", "Sports covered"):
            assert h in hs, (h, hs)
        text = p.evaluate("document.getElementById('sc-guide').innerText")
        assert "Correlated" in text and "Team odds" in text and "Lean Over / Lean Under" in text
        no_h_scroll(p)
        shot(p, "desktop-guide")
        press(p, ".sc-v3-bar .sc-nav [data-v3-nav=board]", False)                         # the next section closes it
        p.wait_for_selector("#sc-guide", state="hidden")
        assert p.locator("#hub-board-section:not([hidden])").count() == 1
        p.go_back()                                                                       # history brings it back
        p.wait_for_selector("#sc-guide:not([hidden])", timeout=10000)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("path", ["/#/picks", "/#/slips", "/#/board?sport=cs2&open=cs2%7Cunderdog%7Cx", "/?token=nope#all-sports", "/#/tools?v3=guide",
                                  "/?sport=cs2&player=nobody&stat=kills&period=maps12&book=prizepicks&line=38.5",
                                  "/?sport=cs2&player=vargo&stat=kills&period=maps12&book=underdog&line=38.5"])
def test_never_opens_by_itself_over_a_deep_link(browser, env, monkeypatch, path):
    flags(monkeypatch)
    c, p = member(browser, env, DESK)
    try:
        p.goto(env.url + path)
        p.wait_for_function("!!window.scoutTour", timeout=30000)
        if "player=" in path:                                                            # a shared prop link: the hub rewrites the address to
            p.wait_for_selector(ROW, timeout=30000)                                      # the plain board; closing its card must not start it
            try:
                p.wait_for_selector("#hub-card:not([hidden]) [data-hub=card-close]", timeout=8000)
                p.locator("#hub-card [data-hub=card-close]").first.click()
                p.wait_for_selector("#hub-card", state="hidden")
            except sync_api.TimeoutError:
                pass                                                                     # no such prop now: the board with its notice
        p.wait_for_timeout(4000)
        assert p.locator(".sc-tour:not([hidden])").count() == 0
        assert p.evaluate("localStorage.getItem('scout-tour-v1')") is None
        if path.endswith("v3=guide"):                                                     # the guide's own link opens the guide
            p.wait_for_selector("#sc-guide:not([hidden])")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_phone_webkit_real_taps(webkit, env, monkeypatch):
    flags(monkeypatch)
    c, p = member(webkit, env, PHONE, phone=True)
    try:
        board(p, env)
        p.wait_for_selector(".sc-tour:not([hidden])", timeout=15000)
        seen = walk(p, True, "phone")
        assert seen[0] == "sports" and "tabs" in seen and seen[-1] == "more", seen
        assert "edge" in seen and "potd" in seen and "record" in seen, seen
        # phone anchors: the bottom bar / More
        press(p, ".sc-tour__card [data-tour=back]", True)
        p.wait_for_function("document.querySelector('.sc-tour__card').getAttribute('data-step') === 'record' && !document.querySelector('.sc-tour__card').hasAttribute('aria-busy')")
        press(p, ".sc-tour__card [data-tour=next]", True)
        p.wait_for_function("document.querySelector('.sc-tour__card').getAttribute('data-step') === 'more' && !document.querySelector('.sc-tour__card').hasAttribute('aria-busy')")
        p.wait_for_timeout(400)
        spot = p.evaluate("document.querySelector('.sc-tour__spot').getBoundingClientRect().toJSON()")
        more = p.evaluate("document.querySelector('.sc-v3-tabs [data-v3=more]').getBoundingClientRect().toJSON()")
        assert abs(spot["left"] - (more["left"] - 6)) < 3 and spot["top"] < more["top"], (spot, more)
        press(p, ".sc-tour__card [data-tour=guide]", True)                                # last step -> the guide
        p.wait_for_selector("#sc-guide:not([hidden])")
        p.wait_for_selector(".sc-tour", state="hidden")
        no_h_scroll(p)
        shot(p, "phone-guide")
        p.evaluate("document.getElementById('hub-center').scrollTop = 900")
        shot(p, "phone-guide-2")
        # reopen from More with real taps
        press(p, ".sc-v3-tabs [data-v3=more]", True)
        p.wait_for_selector(".sc-v3-more:not([hidden]) [data-v3-tour=tour]")
        p.locator(".sc-v3-more [data-v3-tour=tour]").scroll_into_view_if_needed()
        shot(p, "phone-more-help")
        press(p, ".sc-v3-more [data-v3-tour=tour]", True)
        p.wait_for_selector(".sc-tour:not([hidden]) .sc-tour__card[data-step=sports]")
        press(p, ".sc-tour__card .sc-tour__x", True)
        p.wait_for_selector(".sc-tour", state="hidden")
        p.reload()
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_timeout(3500)
        assert p.locator(".sc-tour:not([hidden])").count() == 0
        assert not p.errors, p.errors
    finally:
        c.close()


def test_flag_off_no_tour_no_rows(browser, env, monkeypatch):
    flags(monkeypatch, "0")
    c, p = member(browser, env, DESK)
    try:
        p.goto(env.url + "/#all-sports")
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_function("!!window.ScoutV3")
        p.wait_for_timeout(2500)
        assert p.evaluate("typeof window.scoutTour") == "undefined"
        assert p.evaluate("typeof window.GraderMe") == "undefined"                       # no hub getter either
        assert p.locator(".sc-tour").count() == 0
        p.locator(".sc-v3-bar [data-v3=more]").click()
        p.wait_for_selector(".sc-v3-more:not([hidden])")
        assert p.locator(".sc-v3-more [data-v3-tour]").count() == 0
        heads = p.evaluate("[...document.querySelectorAll('.sc-v3-more .sc-more__h')].map(e => e.textContent.trim())")
        assert heads == ["Edge", "Slips", "Community", "Research", "Grader", "Legal"], heads      # community-1223
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("path", ["/?view=classic#board", "/#matches"])
def test_classic_pages_offer_the_guide_only(browser, env, monkeypatch, path):
    """Classic keeps the hub hidden, so the tour cannot start there: More > Help holds "What everything does" only, and it works."""
    flags(monkeypatch)
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "0")            # the old tool pages; with the switch on /#matches opens inside the board's page
    c, p = member(browser, env, DESK)
    try:
        p.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}")
        p.goto(env.url + path)
        p.wait_for_function("!!window.scoutTour && !!document.querySelector('.sc-v3-bar [data-v3=more]') && !!document.getElementById('u-hub')", timeout=30000)
        p.wait_for_timeout(2500)
        assert p.evaluate("(() => { const h = document.getElementById('u-hub'); return !h || h.hidden; })()")
        press(p, ".sc-v3-bar [data-v3=more]", False)
        p.wait_for_selector(".sc-v3-more:not([hidden]) [data-v3-tour=guide]")
        assert p.locator(".sc-v3-more [data-v3-tour=tour]").count() == 0
        heads = p.evaluate("[...document.querySelectorAll('.sc-v3-more .sc-more__g')].map(g => g.getAttribute('aria-label'))")
        assert heads[-2:] == ["Help", "Legal"], heads
        press(p, ".sc-v3-more [data-v3-tour=guide]", False)
        p.wait_for_selector("#sc-guide:not([hidden])", timeout=30000)
        p.locator("#sc-guide [data-tour-start]").click()                                  # the guide's own button starts the tour
        p.wait_for_selector(".sc-tour:not([hidden]) .sc-tour__card[data-step=sports]", timeout=15000)
        press(p, ".sc-tour__card [data-tour=skip]", False)
        p.wait_for_selector(".sc-tour", state="hidden")
        press(p, ".sc-v3-bar [data-v3=more]", False)                                      # the hub is on screen now: both rows
        p.wait_for_selector(".sc-v3-more:not([hidden]) [data-v3-tour=tour]")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_browser_keys_pass_and_scroll_comes_back(browser, env, monkeypatch):
    flags(monkeypatch)
    c, p = member(browser, env, DESK)
    try:
        p.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}")
        board(p, env)
        before = p.evaluate("[document.getElementById('hub-center') ? document.getElementById('hub-center').scrollTop : 0, scrollY]")
        p.evaluate("window.scoutTour.start()")
        p.wait_for_selector(".sc-tour:not([hidden]) .sc-tour__card[data-step=sports]")
        p.mouse.click(5, 450)                                                            # the dimmed page: focus stays in the card
        assert p.evaluate("document.querySelector('.sc-tour__card').contains(document.activeElement)")
        got = p.evaluate("""(() => { const out = {};
          for (const [k, o] of [['F5', {key: 'F5'}], ['ctrlR', {key: 'r', ctrlKey: true}], ['space', {key: ' '}], ['down', {key: 'ArrowDown'}]]) {
            const e = new KeyboardEvent('keydown', Object.assign({bubbles: true, cancelable: true}, o));
            document.body.dispatchEvent(e); out[k] = e.defaultPrevented; }
          return out; })()""")
        assert got == {"F5": False, "ctrlR": False, "space": True, "down": True}, got
        press(p, ".sc-tour__card [data-tour=next]", False)                               # the row step: the card covers little of its row
        p.wait_for_function("(() => { const c = document.querySelector('.sc-tour__card'); return c.getAttribute('data-step') === 'row' && !c.hasAttribute('aria-busy'); })()")
        p.wait_for_timeout(700)
        cover = p.evaluate("""(() => { const c = document.querySelector('.sc-tour__card').getBoundingClientRect(), s = document.querySelector('.sc-tour__spot').getBoundingClientRect();
          const ox = Math.max(0, Math.min(c.right, s.right) - Math.max(c.left, s.left)), oy = Math.max(0, Math.min(c.bottom, s.bottom) - Math.max(c.top, s.top));
          return ox * oy / (s.width * s.height); })()""")
        assert cover < 0.05, cover
        under = p.evaluate("""(() => { const s = document.querySelector('.sc-tour__spot').getBoundingClientRect();
          const top = document.elementsFromPoint(s.left + s.width / 2, s.top + s.height / 2).find(e => !e.closest('.sc-tour'));
          return !!(top && top.closest('#hub-rows>tr[data-record]')); })()""")
        assert under, "the highlighted row is under something else (the board's sticky head)"
        p.keyboard.press("Escape")
        p.wait_for_selector(".sc-tour", state="hidden")
        p.wait_for_timeout(300)
        after = p.evaluate("[document.getElementById('hub-center') ? document.getElementById('hub-center').scrollTop : 0, scrollY]")
        assert after == before, (before, after)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_phone_scroll_comes_back_after_the_tour(webkit, env, monkeypatch):
    """WebKit, real taps: the tour scrolls #hub-center to its targets; closing it gives the board back where the member was."""
    flags(monkeypatch)
    c, p = member(webkit, env, PHONE, phone=True)
    try:
        p.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}")
        board(p, env)
        p.evaluate("document.getElementById('hub-center').scrollTop = 600")
        p.wait_for_timeout(400)
        before = p.evaluate("document.getElementById('hub-center').scrollTop")
        assert before > 100, before
        press(p, ".sc-v3-tabs [data-v3=more]", True)
        p.wait_for_selector(".sc-v3-more:not([hidden]) [data-v3-tour=tour]")
        p.locator(".sc-v3-more [data-v3-tour=tour]").scroll_into_view_if_needed()
        press(p, ".sc-v3-more [data-v3-tour=tour]", True)
        p.wait_for_selector(".sc-tour:not([hidden]) .sc-tour__card[data-step=sports]")
        for step in ("row", "chips"):
            press(p, ".sc-tour__card [data-tour=next]", True)
            p.wait_for_function("(() => { const c = document.querySelector('.sc-tour__card'); return !c.hasAttribute('aria-busy') && c.getAttribute('data-step') !== 'sports'; })()")
        p.wait_for_timeout(500)
        assert p.evaluate("document.getElementById('hub-center').scrollTop") != before       # the tour moved it
        press(p, ".sc-tour__card .sc-tour__x", True)
        p.wait_for_selector(".sc-tour", state="hidden")
        p.wait_for_timeout(400)
        assert abs(p.evaluate("document.getElementById('hub-center').scrollTop") - before) < 2
        assert not p.errors, p.errors
    finally:
        c.close()


def test_small_desktop_walk_and_getter_on_every_member_page(browser, env, monkeypatch):
    """1366x768: every step keeps its box on screen without covering the row; the /me getter exists on /, /lol and /sports."""
    flags(monkeypatch)
    c, p = member(browser, env, {"width": 1366, "height": 768})
    try:
        for path in ("/lol", "/sports#/board"):
            p.goto(env.url + path)
            p.wait_for_function("typeof window.GraderMe === 'function' && window.GraderMe().sports.length > 0", timeout=30000)
        p.evaluate("localStorage.removeItem('scout-tour-v1')")
        board(p, env)
        p.wait_for_selector(".sc-tour:not([hidden])", timeout=15000)
        assert p.evaluate("typeof window.GraderMe") == "function"
        seen = walk(p, False, "desktop768")
        assert seen[:2] == ["sports", "row"] and seen[-1] == "more", seen
        p.keyboard.press("Escape")
        p.wait_for_selector(".sc-tour", state="hidden")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_desktop_webkit_row_keeps_the_full_player_and_actions_visible(webkit, env, monkeypatch):
    """A 400px column of definitions used to cover the player's name and apps on a 768px-tall desktop."""
    flags(monkeypatch)
    c, p = member(webkit, env, {"width": 1366, "height": 768})
    try:
        board(p, env)
        p.wait_for_selector('.sc-tour__card[data-step="sports"]:not([aria-busy])', timeout=20000)
        press(p, ".sc-tour__card [data-tour=next]", False)
        p.wait_for_selector('.sc-tour__card[data-step="row"]:not([aria-busy])', timeout=15000)
        for width, height in ((1366, 768), (1024, 720)):
            p.set_viewport_size({"width": width, "height": height})
            p.wait_for_timeout(850)
            s = p.evaluate(STATE)
            assert s["step"] == "row" and s["spot"] and not s["small"], s
            x, y, right, bottom = s["card"]
            _, top, _, h = s["spot"]
            assert h >= 60, s  # only a sliver of the player row was visible after a resize
            assert p.evaluate('''() => {
                const links = document.querySelector(".sc-v3-bar .sc-nav");
                const user = document.querySelector(".sc-v3-bar .sc-appbar__end");
                return links.getBoundingClientRect().right <= user.getBoundingClientRect().left
                    && (links.scrollWidth <= links.clientWidth + 1 || getComputedStyle(links).overflowX === "auto");
            }''')
            assert 0 <= x < right <= width and 0 <= y < bottom <= height, s
            assert bottom <= top or y >= top + h, s
            copy = p.locator(".sc-tour__b")
            assert copy.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
            assert copy.evaluate("e => e.scrollHeight <= e.clientHeight + 2 || e.tabIndex === 0")
            assert p.locator(".sc-tour__card [data-tour=next]").is_visible()
            shot(p, f"webkit-row-{width}")
        p.keyboard.press("Escape")
        assert not p.errors, p.errors
    finally:
        c.close()
