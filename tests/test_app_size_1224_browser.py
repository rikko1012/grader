"""app-size-1224 (owner 2026-12-24, a picture of the site in Safari at 75 %: "Make the in app feel & look like this"): the iPhone app at the size it is
shown at. A phone of 402 x 778 lays the page out 536 wide; a finger on the screen presses what is drawn under it. Real touches, both engines."""
import pytest

from tests.test_app_feel_1222_browser import APP, CARD, SAFARI, SEEN, SPY, STATE, WHERE, Finger, one_pixel_is_one_pixel  # noqa: F401
from tests.test_launch_feel_browser import engines  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_ui_qol_1216_browser import member_flags, ROW  # noqa: F401
from tests.test_upgrade_browser import env, OWNER  # noqa: F401
import whop_auth

MORE = '.sc-v3-tabs [data-v3="more"]'
SHEET = "document.querySelector('#sc-v3-more:not([hidden])')"


@pytest.fixture(autouse=True)
def three_quarters(monkeypatch, one_pixel_is_one_pixel):  # noqa: F811
    monkeypatch.delenv("SCOUT_APP_SCALE", raising=False)


def opened(engine, env, w=402, h=778, ua=APP, theme="dark"):  # noqa: F811
    c = engine.new_context(viewport={"width": w, "height": h}, has_touch=True, is_mobile=True, color_scheme=theme, user_agent=ua)
    c.route("https://**/*", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    c.add_init_script("try{localStorage.setItem('scout-theme','%s');localStorage.setItem('scout-tour-v1','seen')}catch(e){}" % theme + SPY)
    p = c.new_page()
    p.set_default_timeout(25000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
    p.goto(env.url + "/#all-sports")
    p.wait_for_selector(ROW, timeout=30000)
    p.wait_for_timeout(1500)
    return c, p


@pytest.mark.parametrize("w,h,page", [(402, 778, 536), (375, 667, 500), (430, 860, 573), (440, 868, 587), (320, 568, 427)])
@pytest.mark.parametrize("which", ["chromium", "webkit"])
def test_the_page_is_a_third_wider_and_nothing_sticks_out(engines, env, expansion, which, w, h, page):  # noqa: F811
    c, p = opened(engines(which), env, w, h)
    try:
        for hash_ in (None, "#/slips?tab=build", "#/ev", "#/picks", "#/games"):
            if hash_:
                p.evaluate("h => { location.hash = h; }", hash_)
                p.wait_for_timeout(1200)
            s = p.evaluate("""() => { const b = document.querySelector('.sc-v3-tabs').getBoundingClientRect(), t = document.querySelector('.sc-v3-bar').getBoundingClientRect();
              return {wide: document.documentElement.clientWidth, all: document.documentElement.scrollWidth, scale: visualViewport.scale, seen: visualViewport.height, low: b.bottom, right: b.right, top: t.top}; }""")
            assert abs(s["wide"] - page) <= 1 and s["all"] <= s["wide"] and abs(s["scale"] - .75) < .01, (hash_, s)
            assert s["top"] == 0 and abs(s["low"] - s["seen"]) <= 1.5 and abs(s["right"] - s["wide"]) <= 1, (hash_, s)      # the bottom bar stands on the bottom edge
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("w,h", [(402, 778), (430, 860), (440, 868)])
@pytest.mark.parametrize("which", ["chromium", "webkit"])
def test_every_iphone_has_its_sheets_from_the_bottom_edge_to_edge(engines, env, expansion, which, w, h):  # noqa: F811
    """440 / 0.75 is a page of 587: past the 560 and 580 px where two kinds of sheet became a panel of the desktop"""
    c, p = opened(engines(which), env, w, h)
    where = """() => { const d = [...document.querySelectorAll('dialog[open]')].pop(), b = d.getBoundingClientRect();
      return [b.left, document.documentElement.clientWidth - b.right, visualViewport.height - b.bottom, b.top, d.classList.contains('fe-low') || d.classList.contains('fe-grab')]; }"""

    def low(name):
        p.wait_for_function("document.querySelector('dialog[open]')")
        p.wait_for_timeout(700)
        left, right, under, top, held = p.evaluate(where)
        assert max(abs(left), abs(right), abs(under)) <= 1.5 and top > 20 and held, (name, left, right, under, top, held)
        p.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
        p.wait_for_function("!document.querySelector('dialog[open]')")
        p.wait_for_timeout(400)
    try:
        for name, sel in (("filters", ".rx-actions>button[data-rx=filters]"), ("sports", ".rx-sport-list")):
            p.evaluate("s => document.querySelector('#hub-board-section ' + s).click()", sel)
            low(name)
        assert not p.errors
    finally:
        c.close()


def test_the_site_keeps_its_own_size(engines, env, expansion):  # noqa: F811
    c, p = opened(engines("chromium"), env, ua=SAFARI)
    try:
        assert p.evaluate("[document.documentElement.clientWidth, visualViewport.scale]") == [402, 1]
    finally:
        c.close()


def test_a_finger_on_the_list_a_sheet_and_a_card(engines, env, expansion):  # noqa: F811
    c, p = opened(engines("chromium"), env)
    f = Finger(c, p)          # DevTools takes the page's own pixels
    try:
        s0 = p.evaluate(STATE)
        f.drag(260, 400, 260, 480, up=False)                                           # a pull: the list follows, the bars stay
        s = p.evaluate(STATE)
        f.put("touchEnd")
        assert s["ring"] and s["list"] > s0["list"] + 10 and (s["bar"], s["tabs"]) == (s0["bar"], s0["tabs"]), s
        p.wait_for_function("document.querySelector('.fe-pull').hidden")
        f.on(MORE)
        p.wait_for_function("!!" + SHEET)
        p.wait_for_timeout(500)
        top = p.evaluate(STATE)["more"]
        f.drag(260, top + 12, 260, top + 90, up=False)                                 # the sheet follows, and springs back
        p.wait_for_timeout(60)
        now = p.evaluate(STATE)["more"]
        assert 40 < now - top < 90, (top, now)
        p.wait_for_timeout(150)
        f.put("touchEnd")
        p.wait_for_timeout(450)
        assert p.evaluate(STATE)["more"] == top
        f.drag(260, top + 12, 260, top + 12 + (1037 - top) * .5, ms=300)               # half way: it goes
        p.wait_for_function("document.querySelector('#sc-v3-more').hidden")
        p.wait_for_timeout(400)
        k = p.evaluate(CARD)
        f.tap(k["x"], k["y"])
        p.wait_for_function("!document.querySelector('#hub-card').hidden")
        p.wait_for_selector("#hub-detail .h-back", state="visible")
        p.wait_for_timeout(900)
        f.on("#hub-detail .h-back")
        p.wait_for_function("document.querySelector('#hub-card').hidden")
        p.wait_for_timeout(500)
        assert abs(p.evaluate(WHERE, k["id"]) - k["top"]) <= 1 and p.evaluate(STATE)["page"] == [0, 0] and not p.errors
    finally:
        c.close()


def test_a_finger_presses_what_it_is_on(engines, env, expansion):  # noqa: F811
    """WebKit is told where on the SCREEN the finger is, as an iPhone is: a row at the bottom of the list, the first bar and the last"""
    c, p = opened(engines("webkit"), env)
    try:
        tap = lambda x, y: p.touchscreen.tap(x * .75, y * .75)  # noqa: E731
        k = p.evaluate(CARD)
        tap(k["x"], k["y"])
        p.wait_for_function("!document.querySelector('#hub-card').hidden")
        p.wait_for_selector("#hub-detail .h-back", state="visible")
        assert p.evaluate("id => location.hash.includes(encodeURIComponent(id.split('|')[2])) || !!document.querySelector('#hub-detail').innerText.trim()", k["id"])
        p.wait_for_timeout(900)
        tap(*p.evaluate(SEEN, MORE))
        p.wait_for_function("!!" + SHEET)
        assert not p.errors
    finally:
        c.close()


@pytest.mark.parametrize("which", ["chromium", "webkit"])
def test_a_field_is_not_taken_for_an_open_keyboard_and_a_keyboard_is(engines, env, expansion, which):  # noqa: F811
    c, p = opened(engines(which), env)
    try:
        p.locator('.sc-v3-bar [data-v3="search"]').click()
        p.wait_for_function("document.activeElement.id === 'hub-q'")
        p.evaluate("visualViewport.dispatchEvent(new Event('resize'))")
        p.wait_for_timeout(400)
        kb = "['data-af-kb', 'data-af-typing'].map(k => document.documentElement.hasAttribute(k))"
        assert p.evaluate(kb) == [False, False]                                        # nothing covers the page: no room is made, the bar stays
        p.evaluate("""() => { const eye = visualViewport, h = eye.height; Object.defineProperty(eye, 'height', {configurable: true, get: () => h - 336 / .75}); eye.dispatchEvent(new Event('resize')); }""")
        p.wait_for_timeout(400)
        assert p.evaluate(kb)[0] and p.evaluate("parseInt(document.documentElement.style.getPropertyValue('--af-kb'))") in range(446, 451)
        p.evaluate("() => { delete visualViewport.height; visualViewport.dispatchEvent(new Event('resize')); document.activeElement.blur(); }")
        p.wait_for_timeout(400)
        assert p.evaluate(kb) == [False, False] and not p.errors
    finally:
        c.close()


def test_no_sheet_of_the_phone_ends_below_the_largest_iphone():
    """the split filters of a card, the board's sheets and the price sheet keep their phone form up to 600 px (440 / 0.75 = 587)"""
    import pathlib
    import re
    v3 = pathlib.Path(__file__).resolve().parent.parent / "web" / "v3"
    for name, what in (("splits.css", "dialog.v3s-modal{margin:auto auto 0"), ("research.css", "dialog.rx-sheet[open]{inset:auto 0 0 0")):
        head = (v3 / name).read_text(encoding="utf-8").split(what)[0]
        assert int(re.findall(r"@media ?\(max-width: ?(\d+)px\)", head)[-1]) >= 600, name
    assert "(max-width: 600px)" in (v3 / "pricing.js").read_text(encoding="utf-8")


def test_light_theme_headings_and_button_words_are_readable(engines, env, expansion, monkeypatch):  # noqa: F811
    """the guide's headings were white on white in the light theme, and the count on Apply filters dark on blue"""
    monkeypatch.setenv("SCOUT_TOUR", "1")
    c, p = opened(engines("chromium"), env, theme="light")
    ink = "s => { const e = document.querySelector(s); return [getComputedStyle(e).color, getComputedStyle(e.parentElement).color]; }"
    try:
        p.evaluate("document.querySelector('#hub-board-section .rx-actions>button[data-rx=filters]').click()")
        p.wait_for_selector("dialog[open] footer button[data-rx=apply]")
        p.evaluate("document.querySelector('dialog[open] footer button[data-rx=apply] small') || document.querySelector('dialog[open] footer button[data-rx=apply]').append(document.createElement('small'))")
        small, button = p.evaluate(ink, "dialog[open] footer button[data-rx=apply] small")
        assert small == button
        p.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
        p.evaluate("location.hash = '#/tools?v3=guide'")
        p.wait_for_selector(".sc-guide__s h2")
        for s in (".sc-guide__h", ".sc-guide__s h2"):
            r = [int(x) for x in p.evaluate(ink, s)[0][4:-1].split(",")[:3]]
            assert max(r) < 90, (s, r)
    finally:
        c.close()
