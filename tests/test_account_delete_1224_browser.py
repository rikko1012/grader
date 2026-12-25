"""delacct-1224 in a real browser: the row on the account card, the screen, the typed word, the last page; phone sizes, dark and light, keyboard,
the app's user agent. DELACCT_SHOTS=<folder> keeps the pictures (scripts/delacct_pictures.py)."""
import os
import sqlite3
import time
from pathlib import Path

import pytest

import account_delete as ad
import server
import whop_auth as w
from tests.test_app_frame_1222_browser import app  # noqa: F401
from tests.test_stay_signed_in_1223 import APP, REAL, whop  # noqa: F401
from tests.test_ui_v3_board_browser import PROD_FLAGS
from tests.test_upgrade_browser import env  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")

SHOTS = os.environ.get("DELACCT_SHOTS")
SIZES = [(402, 778), (320, 568)]


@pytest.fixture(scope="module")
def engines():
    """Both from one driver: a second one cannot start beside it."""
    with sync_api.sync_playwright() as pw:
        opened = {}

        def get(name):
            if name not in opened:
                try:
                    opened[name] = getattr(pw, name).launch()
                except sync_api.Error as e:
                    pytest.skip(f"{name} missing: {e}")
            return opened[name]
        yield get
        for b in opened.values():
            b.close()


@pytest.fixture(scope="module")
def webkit(engines):
    return engines("webkit")


@pytest.fixture(scope="module")
def browser(engines):
    return engines("chromium")


def until(p, expression):
    """wait_for_function needs eval(), which these pages' own policy forbids."""
    end = time.time() + 15
    while True:
        try:
            if p.evaluate(expression):
                return
        except sync_api.Error:                          # between two pages
            pass
        assert time.time() < end, (expression, p.url, p.locator("body").inner_text()[:300])
        p.wait_for_timeout(100)


@pytest.fixture(autouse=True)
def switched_on(monkeypatch):
    monkeypatch.delenv("SCOUT_DELETE_ACCOUNT", raising=False)
    ad.reset()
    yield
    ad.reset()


@pytest.fixture
def real(env, whop, monkeypatch):
    """Really signed cookies instead of the stand-in of `env`; no sports service to call."""
    for n, f in REAL.items():
        monkeypatch.setattr(w, n, f)
    for k in ("SPORTS_API", "SPORTS_UI", "SPORTS_API_BASE", "SPORTS_API_INTERNAL", "SPORTS_UPSTREAM"):
        monkeypatch.delenv(k, raising=False)
    for k in PROD_FLAGS + ("SCOUT_UI_V3",):
        monkeypatch.setenv(k, "1")
    return env


def held(ago=5):
    now = int(time.time())
    return w._sign({"u": "user_1", "n": "Mia", "ok": True, "i": "one", "at": now - ago, "chk": now - 5, "exp": now + 86400})


def open_at(browser, env, path, size=(402, 778), theme="dark", cookie=None, ua=APP):
    c = browser.new_context(viewport={"width": size[0], "height": size[1]}, user_agent=ua, has_touch=True, is_mobile=True, device_scale_factor=2, color_scheme=theme)
    c.route("https://**/*", lambda r: r.abort())
    if cookie:
        c.add_cookies([{"name": w.COOKIE, "value": cookie, "url": env.url}])
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.on("console", lambda m: p.errors.append(m.text) if "Content Security Policy" in m.text else None)
    p.set_default_timeout(15000)
    p.goto(env.url + path)
    return c, p


def shot(p, name, full=False):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(400)
        p.screenshot(path=str(Path(SHOTS) / f"{name}.png"), full_page=full)


# contrast of each text against what is painted under it, its size, and the height of everything that can be tapped
LOOK = """() => {
  const rgb = s => (s.match(/[\\d.]+/g) || []).map(Number), lum = c => { const f = c.slice(0, 3).map(v => (v /= 255) <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
  const under = e => { for (; e; e = e.parentElement) { const c = rgb(getComputedStyle(e).backgroundColor); if (c.length === 3 || c[3] === 1) return c; } return [255, 255, 255]; };
  const seen = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden', out = [];
  document.querySelectorAll('main *').forEach(e => {
    if (!seen(e) || ![...e.childNodes].some(n => n.nodeType === 3 && n.data.trim())) return;
    const s = getComputedStyle(e), a = lum(rgb(s.color)), b = lum(under(e)), ratio = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
    if (parseFloat(s.fontSize) < 11) out.push('small ' + e.textContent.trim().slice(0, 30));
    if (ratio < 4.5) out.push('contrast ' + ratio.toFixed(2) + ' ' + e.textContent.trim().slice(0, 30));
  });
  document.querySelectorAll('main a,main button,main input').forEach(e => { const r = e.getBoundingClientRect(); if (seen(e) && (r.height < 43.9 || r.width < 43.9)) out.push('tap ' + r.width + 'x' + r.height + ' ' + e.textContent); });
  if (document.documentElement.scrollWidth > innerWidth) out.push('wide ' + document.documentElement.scrollWidth);
  return out;
}"""


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("engine", ["browser", "webkit"])
def test_the_screen_fits_and_reads(request, real, engine, size, theme):
    b = request.getfixturevalue(engine)
    for cookie, words in ((held(), "Type DELETE to confirm"), (held(3000), "Sign in again first"), (None, "You are signed out.")):
        c, p = open_at(b, real, ad.PAGE, size, theme, cookie)
        assert words in p.locator("main").inner_text() and p.evaluate(LOOK) == [] and p.errors == []
        assert p.locator("h1").inner_text() == "Delete account"
        if cookie and "Type" in words:
            assert p.evaluate("getComputedStyle(document.body).backgroundColor") == ("rgb(12, 14, 17)" if theme == "dark" else "rgb(246, 247, 249)")
            assert p.locator("#go").is_disabled() and p.locator("#w").input_value() == ""         # nothing is filled in for anybody
            if engine == "webkit":
                shot(p, f"screen-{size[0]}-{theme}")
                shot(p, f"screen-{size[0]}-{theme}-whole", full=True)
        elif cookie and engine == "webkit" and size[0] == 402:
            shot(p, f"again-{size[0]}-{theme}-whole", full=True)
        c.close()


@pytest.mark.parametrize("state, ok, ago, words", [("form", True, 5, "Type DELETE to confirm"), ("again", True, 3000, "Open the app again first"), ("ended", False, 9e6, "Type DELETE to confirm")])
def test_the_screen_of_an_apple_subscriber_fits(webkit, real, monkeypatch, state, ok, ago, words):
    monkeypatch.setattr(w, "session", lambda v: {"user": "apple_1", "name": "Apple member", "ok": ok, "billing_provider": "apple"} if v else None)
    monkeypatch.setattr(w, "signed_in_at", lambda v: time.time() - ago)
    c, p = open_at(webkit, real, ad.PAGE, (320, 568), cookie=held())
    said = p.locator("main").inner_text()
    assert words in said and "Subscribed through Apple" in said and "Whop" not in said and p.evaluate(LOOK) == [] and p.errors == []
    shot(p, f"apple-{state}-320-dark-whole", full=True)
    c.close()


def test_the_whole_way_with_the_keyboard(browser, real):
    c, p = open_at(browser, real, ad.PAGE, cookie=held())
    p.evaluate("""() => { localStorage.setItem('scout-theme', 'dark'); localStorage.setItem('scout-tour-v1', 'seen'); localStorage.setItem('scout-draft', 'mine'); sessionStorage.setItem('place', 'x'); }""")
    asked = []
    p.on("request", lambda r: asked.append(r.post_data) if r.method == "POST" else None)
    for _ in range(12):
        p.keyboard.press("Tab")
        if p.evaluate("document.activeElement.id") == "w":
            break
    assert p.evaluate("document.activeElement.id") == "w"
    p.keyboard.type("delete")
    assert p.locator("#go").is_disabled() and p.locator("#said").inner_text() == "Type DELETE in capital letters."
    p.keyboard.press("Enter")                                           # a disabled button: nothing is sent
    p.wait_for_timeout(300)
    assert not asked
    p.keyboard.press("Control+A")
    p.keyboard.type("DELETE")
    assert p.locator("#said").inner_text() == "" and p.locator("#go").is_enabled() and p.evaluate(LOOK) == []
    p.locator("#go").scroll_into_view_if_needed()
    shot(p, "typed-402-dark")
    p.keyboard.press("Tab")
    assert p.evaluate("document.activeElement.id") == "go"
    p.keyboard.press("Enter")
    p.wait_for_url("**" + ad.LAST)
    assert len(asked) == 1 and p.locator("h1").inner_text() == "Your account data is deleted."
    assert p.evaluate("document.activeElement.id") == "t"               # a screen reader starts at the sentence
    assert p.evaluate("Object.keys(localStorage).sort()") == ["scout-theme", "scout-tour-v1"] and p.evaluate("sessionStorage.length") == 0
    assert w.COOKIE not in {k["name"] for k in c.cookies()} and p.evaluate(LOOK) == [] and p.errors == []
    shot(p, "last-402-dark")
    p.goto(real.url + ad.PAGE)
    assert p.locator("h1").inner_text() == "Your account data is deleted."
    c.close()


def test_what_goes_wrong_is_said_and_can_be_tried_again(browser, real, monkeypatch):
    c, p = open_at(browser, real, ad.PAGE, (320, 568), cookie=held())
    p.fill("#w", "DELETE")
    c.route("**" + ad.ROUTE, lambda r: r.abort())
    p.click("#go")
    until(p, "document.getElementById('said').textContent.startsWith('No answer from the server')")
    assert p.locator("#go").is_enabled() and p.evaluate(LOOK) == []
    c.unroute("**" + ad.ROUTE)
    monkeypatch.setattr(ad, "delete", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    p.click("#go")
    until(p, "document.getElementById('said').textContent.startsWith('That did not work, and nothing was deleted')")
    monkeypatch.setattr(ad, "ready", lambda *a: False)                  # the sports service is restarting
    p.click("#go")
    until(p, "document.getElementById('said').textContent === 'This is not possible right now. Nothing was deleted. Try again in a minute.'")
    assert p.locator("#go").is_enabled() and p.locator("#w").input_value() == "DELETE" and p.evaluate(LOOK) == []
    until(p, "(r => r.top >= 0 && r.bottom <= innerHeight)(document.getElementById('said').getBoundingClientRect())")         # the whole sentence is on the screen
    shot(p, "try-again-320-dark")
    monkeypatch.setattr(ad, "_recent", lambda h: False)                 # the quarter of an hour ran out while the page was open
    p.click("#go")
    until(p, "document.body.innerText.includes('Sign in again first')")
    c.close()


@pytest.mark.parametrize("engine", ["webkit", "browser"])
def test_after_a_failed_try_the_focus_is_on_the_button_again(request, real, engine):
    c, p = open_at(request.getfixturevalue(engine), real, ad.PAGE, (320, 568), cookie=held())
    c.route("**" + ad.ROUTE, lambda r: r.abort())
    p.fill("#w", "DELETE")
    p.locator("#w").press("Enter")
    until(p, "document.getElementById('said').textContent.startsWith('No answer from the server')")
    assert p.evaluate("document.activeElement.id") == "go" and p.evaluate(LOOK) == []
    until(p, "(r => r.top >= 0 && r.bottom <= innerHeight)(document.getElementById('said').getBoundingClientRect())")
    c.close()


def test_a_failure_half_way_never_says_that_nothing_was_deleted(browser, real, monkeypatch):
    fails, save = [], ad._save

    def once(*a, **k):
        if not fails:
            fails.append(1)
            raise sqlite3.OperationalError("database or disk is full")
        return save(*a, **k)
    monkeypatch.setattr(ad, "_save", once)
    monkeypatch.setattr(ad, "begin", lambda srv: None)
    c, p = open_at(browser, real, ad.PAGE, cookie=held())
    p.fill("#w", "DELETE")
    p.click("#go")
    p.wait_for_url("**" + ad.LAST)
    assert fails and p.locator("h1").inner_text() == "We are still deleting your account data." and p.evaluate(LOOK) == [] and p.errors == []
    ad._work(ad._ST["jobs"]["user_1"], server)
    p.click("text=Check again")
    until(p, "document.querySelector('h1').textContent === 'Your account data is deleted.'")
    c.close()


def test_an_answer_from_somewhere_else_says_nothing_about_the_data(browser, real):
    """A gateway in front of the server answers for it: the deletion may have begun."""
    c, p = open_at(browser, real, ad.PAGE, (320, 568), cookie=held())
    p.fill("#w", "DELETE")
    now = {}
    c.route("**" + ad.ROUTE, lambda r: r.fulfill(**now))
    for code, body in ((502, "<html>Bad gateway</html>"), (503, "<html>Service unavailable</html>"), (500, "{}")):
        now.update(status=code, body=body)
        p.click("#go")
        until(p, "document.getElementById('said').textContent.startsWith('No clear answer from the server')")
        assert "nothing was deleted" not in p.locator("main").inner_text() and p.locator("#go").is_enabled() and p.evaluate(LOOK) == []
        p.fill("#w", "DELETE")
    c.close()


@pytest.mark.parametrize("arrived", ["nothing", "its cookies"])
@pytest.mark.parametrize("engine", ["webkit", "browser"])
def test_an_answer_that_gets_lost(request, real, engine, arrived):
    """The server deleted everything, and its answer never reached the page. The next tap has to end on the last page, not before a new sign-in."""
    c, p = open_at(request.getfixturevalue(engine), real, ad.PAGE, (320, 568), cookie=held())
    p.evaluate("localStorage.setItem('scout-draft', 'mine')")
    p.fill("#w", "DELETE")

    def lost(route):
        before = c.cookies()
        assert route.fetch().status == 200                              # this keeps the answer's cookies: the old sign-in goes, the note comes
        if arrived == "nothing":                                        # a connection that broke first leaves the browser as it was
            c.clear_cookies()
            c.add_cookies(before)
        route.abort()
    c.route("**" + ad.ROUTE, lost)
    p.click("#go")
    until(p, "document.getElementById('said').textContent.startsWith('No answer from the server')")
    c.unroute("**" + ad.ROUTE)
    names = {k["name"] for k in c.cookies()}
    assert (w.COOKIE in names, ad.DONE_COOKIE in names) == ((True, False) if arrived == "nothing" else (False, True))
    p.click("#go")
    until(p, "document.querySelector('h1').textContent !== 'Delete account' || document.body.innerText.includes('You are signed out.')")
    said = p.locator("main").inner_text()
    assert "Your account data is deleted." in said and "Your plan was not cancelled." in said and "Sign in with Whop" not in said
    assert p.evaluate("localStorage.getItem('scout-draft')") is None and p.evaluate(LOOK) == [] and p.errors == []
    if engine == "webkit" and arrived == "nothing":
        shot(p, "answer-lost-320-dark")
    c.close()


def test_the_reviews_page_leads_there(webkit, real, whop, monkeypatch):  # noqa: F811
    whop.paid = set()
    now = int(time.time())
    none = w._sign({"u": "user_9", "n": "Mia", "ok": False, "i": "nine", "at": now - 5, "chk": now - 5, "exp": now + 86400})
    for value, words, to in (("1", "Delete account", "/?account=delete"), ("0", "Request account data deletion through support", "/contact")):
        monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", value)
        c, p = open_at(webkit, real, "/reviews", cookie=none)
        link = p.locator("#write-body .review-tools a")
        link.wait_for()
        assert (link.inner_text(), link.get_attribute("href")) == (words, to) and link.bounding_box()["height"] >= 43.9
        if value == "1":
            link.scroll_into_view_if_needed()
            shot(p, "reviews-no-plan-402-dark")
            link.click()
            until(p, "document.querySelector('h1') && document.querySelector('h1').textContent === 'Delete account'")
        c.close()


# ---------------------------------------------------------------------------------------- the row in the app
def test_the_row_in_tools(app, monkeypatch):
    for size, theme in (((402, 778), "dark"), ((320, 568), "light")):
        p = app(w=size[0], h=size[1], theme=theme)
        p.evaluate("location.hash = '#/tools'")
        row = p.locator("#hub-tools-body .v3-acct a.v3-del")
        row.wait_for()
        row.scroll_into_view_if_needed()
        p.wait_for_timeout(500)
        box, card = row.bounding_box(), p.locator("#hub-tools-body .v3-acct").bounding_box()
        assert box["height"] >= 44 and card["x"] <= box["x"] and box["x"] + box["width"] <= card["x"] + card["width"] + .5
        assert box["y"] + box["height"] <= card["y"] + card["height"] + .5 and row.count() == 1
        assert float(row.evaluate("e => parseFloat(getComputedStyle(e).fontSize)")) >= 11 and p.errors == []
        out = p.locator("#hub-tools-body .v3-acct a[href='/auth/logout']").bounding_box()
        assert out["y"] + out["height"] <= box["y"] + 4.5               # below Sign out, never over it
        shot(p, f"row-{size[0]}-{theme}")
        row.tap()
        until(p, "document.querySelector('h1') && document.querySelector('h1').textContent === 'Delete account'")


# what is seen of a row on the glass: page pixels times the size the page is shown at
ROW = """e => { const s = getComputedStyle(e), r = e.getBoundingClientRect(), z = visualViewport.scale;
  return {high: r.height, glass: r.height * z, font: parseFloat(s.fontSize), letters: parseFloat(s.fontSize) * z, scale: z}; }"""
LIVE = {"SCOUT_CLASSIC_BOARD": "0", "SCOUT_RECORD_PAGE": "0", "SCOUT_WORKSPACE_V2": "1", "SCOUT_RESEARCH_1220": "1", "SCOUT_APP_FEEL": "1"}


@pytest.mark.parametrize("name, size, theme", [("app-dark", (402, 778), "dark"), ("app-light", (402, 778), "light"), ("computer-light", (1366, 850), "light")])
def test_the_row_is_as_large_as_the_rows_of_the_more_menu(browser, real, monkeypatch, name, size, theme):
    """The way there as a member goes it, at the size the iPhone app shows its pages (ui_v3.app_scale: 0.75) and on a computer."""
    for k, v in LIVE.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SCOUT_APP_SCALE", raising=False)
    phone = size[0] < 700
    c = browser.new_context(viewport={"width": size[0], "height": size[1]}, color_scheme=theme, device_scale_factor=2 if phone else 1,
                            **({"user_agent": APP, "is_mobile": True, "has_touch": True} if phone else {}))
    c.route("https://**/*", lambda r: r.abort())
    c.add_cookies([{"name": w.COOKIE, "value": held(), "url": real.url}])
    c.add_init_script("try{localStorage.setItem('scout-theme','%s');localStorage.setItem('scout-tour-v1','seen')}catch(e){}" % theme)
    p = c.new_page()
    p.set_default_timeout(25000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
    p.goto(real.url + "/#/tools")
    row = p.locator("#hub-tools-body .v3-acct a.v3-del")
    row.wait_for()
    p.wait_for_timeout(1500)
    mine, out = row.evaluate(ROW), p.locator("#hub-tools-body .v3-acct a[href='/auth/logout']").evaluate(ROW)
    shot(p, name + "-row")
    p.locator("[data-v3=more]:visible").first.click()
    p.wait_for_timeout(900)
    theirs = {a: p.locator(f"#sc-v3-more .sc-more__a[href='{a}']").evaluate(ROW) for a in ("/reviews", "/terms", "/privacy", "/contact")}
    p.locator("#sc-v3-more .sc-more__a[href='/reviews']").scroll_into_view_if_needed()
    shot(p, name + "-more-menu")
    assert all(mine == t for t in theirs.values()), (mine, theirs)
    assert mine["scale"] == pytest.approx(.75 if phone else 1, abs=.01) and mine["high"] >= 44 and mine["letters"] >= 11
    assert mine["high"] >= out["high"] and mine["font"] == out["font"] and p.errors == []
    p.keyboard.press("Escape")
    p.wait_for_timeout(500)
    row.click()
    until(p, "document.querySelector('h1') && document.querySelector('h1').textContent === 'Delete account'")
    assert p.evaluate(LOOK) == []
    shot(p, name + "-screen")
    shot(p, name + "-screen-whole", full=True)
    c.close()


def test_switched_off_there_is_no_row(app, monkeypatch):
    monkeypatch.setenv("SCOUT_DELETE_ACCOUNT", "0")
    p = app()
    p.evaluate("location.hash = '#/tools'")
    p.locator("#hub-tools-body .v3-acct a[href='/auth/logout']").wait_for()
    p.wait_for_timeout(500)
    assert p.locator(".v3-del").count() == 0


def test_somebody_without_a_plan_finds_it_under_the_gate(webkit, env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setattr(w, "session", lambda v: {"user": v[5:], "name": "Tester", "ok": False} if v and v.startswith("good-") else None)
    c, p = open_at(webkit, env, "/", cookie="good-user_9", ua="Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15 Version/26.0 Mobile/15E148 Safari/604.1")
    if p.locator("#gate").count() == 0:
        pytest.skip("the start page answers here, not the gate")
    link = p.locator("#gate a.v3-del")
    link.wait_for()
    assert link.count() == 1 and p.errors == []
    c.close()
