"""ra-1210 in a real browser: the member review request card on the app (v3 and the classic hub) at 390 and 1440, dark and light
(OS light with no saved theme, and data-theme=light), against the real Handler with fixture data (a won slip seeded in the store; no
network). The card appears once the page is idle, sits clear of the bottom bars and the Slip tray, moves nothing on the board, says
only the approved words, "Not now" hides it for good (server-side, so a reload keeps it hidden), and "Leave a review" lands on
/reviews#write with the form focused. Signed out, /reviews#write offers sign-in that comes back to the open form.
REVIEW_ASK_SHOTS=<folder> keeps screenshots."""
import os
import re
from pathlib import Path

import pytest

import review_ask
import whop_auth
import workspace_api
from tests.test_review_ask import member, seed
from tests.test_upgrade_browser import browser, env, context  # noqa: F401

DESK, PHONE = {"width": 1440, "height": 900}, {"width": 390, "height": 844}
BANNED = re.compile(r"hit rate|unconfirmed|not confirmed|beta|coming soon|undefined|NaN|null", re.I)
SHOTS = Path(os.environ.get("REVIEW_ASK_SHOTS") or "")
USER = "member1"


@pytest.fixture
def asked(env, monkeypatch):     # noqa: F811
    monkeypatch.setenv("SCOUT_REVIEW_ASK", "1")
    monkeypatch.setenv("UI_NEXT", "1")
    review_ask.reset()
    seed(USER, "slipwon", ["hit", "push", "hit"])
    yield env
    review_ask.reset()


def open_app(browser, env, size, scheme="dark", path="/#/board", before=None):     # noqa: F811
    c = browser.new_context(viewport=size, color_scheme=scheme)
    if before:
        before(c)
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{USER}", "url": env.url}])
    c.add_init_script(f"({COVERED})()")
    p = c.new_page()
    p.set_default_timeout(25000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + path)
    return c, p


def luminance(rgb):
    nums = [float(x) for x in re.findall(r"[\d.]+", rgb)[:3]]
    return (0.2126 * nums[0] + 0.7152 * nums[1] + 0.0722 * nums[2]) / 255


def overlaps(p):
    """Visible fixed bars / controls at the bottom that the card's box touches, plus any player-card dock or its buttons the card
    sits on top of (a hit-test, whatever their position: the v3 dock is sticky inside a full-screen layer). Expected: none."""
    return p.evaluate("""() => {
      const card = document.getElementById('pg-ra'), a = card.getBoundingClientRect(), out = [];
      if (!card.getClientRects().length) return out;
      for (const el of document.querySelectorAll('.sc-v3-tabs, .h-tabbar, #u-tray-btn, .u-tray-btn, .h-mobile-slip, .slipbtn, .modes, #scout-bn, .u-toast.on, .toast.on')) {
        const s = getComputedStyle(el), b = el.getBoundingClientRect();
        if (s.display === 'none' || s.visibility === 'hidden' || !b.width || !b.height || s.position !== 'fixed') continue;
        if (b.left < a.right && b.right > a.left && b.top < a.bottom && b.bottom > a.top) out.push(el.className || el.id);
      }
      return out.concat(window.__raCovered('.v3p-dock, .sc-dock, .v3p-dock button, .sc-dock button'));
    }""")


COVERED = """() => {
  /* the controls matching sel that #pg-ra sits on top of: the topmost element at the middle of their shared box is inside the card */
  window.__raCovered = (sel) => {
    const card = document.getElementById('pg-ra'), out = [];
    if (!card || !card.getClientRects().length) return out;
    const a = card.getBoundingClientRect();
    for (const el of document.querySelectorAll(sel)) {
      const b = el.getBoundingClientRect(), s = getComputedStyle(el);
      if (!el.getClientRects().length || !b.width || !b.height || s.visibility === 'hidden') continue;
      const l = Math.max(a.left, b.left), r = Math.min(a.right, b.right, innerWidth), t = Math.max(a.top, b.top), btm = Math.min(a.bottom, b.bottom, innerHeight);
      if (l >= r || t >= btm) continue;
      const top = document.elementFromPoint((l + r) / 2, (t + btm) / 2);
      if (top && card.contains(top)) out.push((el.textContent || el.className || el.tagName).trim().slice(0, 40));
    }
    return out;
  };
}"""


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(350)
        p.screenshot(path=str(SHOTS / f"{name}.png"))


CASES = [("1", "dark", None), ("1", "light", None), ("1", "dark", "light"), ("0", "dark", None), ("0", "dark", "light")]


@pytest.mark.parametrize("v3,scheme,attr", CASES, ids=["v3-dark", "v3-os-light", "v3-theme-light", "classic-dark", "classic-theme-light"])
@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "390"])
def test_card_shows_once_looks_right_and_not_now_hides_it(browser, asked, monkeypatch, size, v3, scheme, attr):
    monkeypatch.setenv("SCOUT_UI_V3", v3)
    c, p = open_app(browser, asked, size, scheme)
    try:
        p.wait_for_selector("#u-hub", state="attached")
        if attr:
            p.evaluate("t => document.documentElement.setAttribute('data-theme', t)", attr)
        card = p.wait_for_selector("#pg-ra:not([hidden])")
        p.wait_for_timeout(500)                                  # the entrance animation and the second placement
        text = card.inner_text()
        assert "Your slip won" in text and "Every review is posted, good or bad." in text, text
        assert "Leave a review" in text and "Not now" in text
        assert not BANNED.search(text), BANNED.search(text).group(0)
        assert p.locator("#pg-ra .ra-go").get_attribute("href") == "/reviews#write"
        box = card.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= size["width"] + 0.5 and box["y"] >= 0 and box["y"] + box["height"] <= size["height"] + 0.5
        assert box["height"] < size["height"] * 0.4
        assert not overlaps(p), overlaps(p)
        assert p.evaluate("document.documentElement.scrollWidth - innerWidth") <= 1
        bg = p.evaluate("getComputedStyle(document.getElementById('pg-ra')).backgroundColor")
        fg = p.evaluate("getComputedStyle(document.querySelector('#pg-ra h2')).color")
        light = (scheme == "light" and v3 == "1") or attr == "light"                  # classic follows only its own Light theme
        assert (luminance(bg) > 0.85) == light, (bg, scheme, attr)                    # the page's own theme surface
        assert abs(luminance(bg) - luminance(fg)) > 0.55, (bg, fg)                     # readable either way
        shot(p, f"card-{'v3' if v3 == '1' else 'classic'}-{scheme}{'-attr' if attr else ''}-{size['width']}")
        layout = "(() => [...document.querySelectorAll('#u-hub section, #u-hub main, main')].slice(0, 12).map(e => { const b = e.getBoundingClientRect(); return [b.top, b.left, b.width, b.height].map(Math.round) }))()"
        before = p.evaluate(layout)
        p.click("#pg-ra .ra-no")
        assert p.locator("#pg-ra").is_hidden()
        assert p.evaluate(layout) == before                      # fixed: closing it moves nothing on the page
        p.wait_for_function("""async () => {
          const r = await fetch('/api/upgrade/state', {credentials: 'same-origin'}); const d = await r.json();
          return !!(d.prefs && d.prefs.reviewAsk && d.prefs.reviewAsk.dismissed_at);
        }""")
        p.evaluate("localStorage.clear()")                       # another device: only the server remembers
        p.reload()
        p.wait_for_selector("#u-hub", state="attached")
        p.wait_for_timeout(4500)
        assert p.locator("#pg-ra:not([hidden])").count() == 0
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "390"])
def test_leave_a_review_opens_the_form_focused(browser, asked, monkeypatch, size):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c, p = open_app(browser, asked, size)
    try:
        p.wait_for_selector("#pg-ra:not([hidden])")
        p.click("#pg-ra .ra-go")
        p.wait_for_url(re.compile(r"/reviews#write$"))
        p.wait_for_selector("#review-form")
        p.wait_for_function("document.activeElement && document.activeElement.name === 'stars'")
        assert p.evaluate("document.getElementById('write').classList.contains('deep')")
        p.wait_for_timeout(600)
        r = p.evaluate("(() => { const b = document.getElementById('write').getBoundingClientRect(); return [b.top, b.bottom] })()")
        assert r[0] < size["height"] and r[1] > 0                # the form is on screen
        shot(p, f"reviews-write-{size['width']}")
        p.keyboard.press("ArrowRight")                           # the focused rating takes the keyboard at once
        assert p.evaluate("!!document.querySelector('#review-form input[name=stars]:checked')")
        p.wait_for_timeout(800)                                  # the press is saved with a keepalive request
        ra = (workspace_api.store().get_state(member(USER))["prefs"] or {}).get("reviewAsk") or {}
        assert "slipwon" in ra["asked"] and not ra.get("dismissed_at"), ra     # counted as shown, not as "Not now"
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "390"])
def test_shareable_link_signed_out_signs_in_back_to_the_form(browser, env, size):     # noqa: F811
    c = browser.new_context(viewport=size)
    c.route("https://fonts.*/**", lambda r: r.abort())
    try:
        p = c.new_page()
        p.errors = []
        p.on("pageerror", lambda e: p.errors.append(str(e)))
        p.goto(env.url + "/reviews#write")
        link = p.locator("#write a", has_text="Sign in with Whop")
        link.wait_for()
        assert link.get_attribute("href") == "/auth/login?next=%2Freviews%23write"
        p.wait_for_function("document.activeElement && document.activeElement.textContent.includes('Sign in with Whop')")
        p.goto(env.url + "/reviews")                             # the plain page keeps its own link
        p.locator("#write a", has_text="Sign in with Whop").wait_for()
        assert p.locator("#write a", has_text="Sign in with Whop").get_attribute("href") == "/auth/login?next=reviews"
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("v3", ["1", "0"], ids=["v3", "classic"])
@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "390"])
def test_slip_saved_after_the_card_moved_the_state_revision(browser, asked, monkeypatch, v3, size):
    """The card's "shown" write moves the member's state revision under a page that read it earlier: the next slip save gets 409,
    merges and lands, and the server-owned prefs.reviewAsk stays. The add's toast (with Undo) never ends up under the card."""
    monkeypatch.setenv("SCOUT_UI_V3", v3)
    from tests.test_research_hub_browser import add_first, saved_state
    c, p = open_app(browser, asked, size)
    try:
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_selector("#pg-ra:not([hidden])")
        saved_state(p, lambda s: bool((s.get("prefs") or {}).get("reviewAsk")))
        add_first(p)
        p.wait_for_timeout(1500)                                 # the card places itself again after the press
        if p.locator("#pg-ra").is_visible():
            assert not overlaps(p), overlaps(p)
            slip = "#u-hub .h-slip button, #u-hub .h-slip a, #u-hub .h-slip select"       # Track / Copy at the Slip column's foot
            assert not p.evaluate(f"window.__raCovered('{slip}')"), p.evaluate(f"window.__raCovered('{slip}')")
            shot(p, f"slip-leg-{'v3' if v3 == '1' else 'classic'}-{size['width']}")
        st = saved_state(p, lambda s: len(((s.get("slip") or {}).get("legs")) or []) == 1)
        assert st["prefs"]["reviewAsk"]["asked"] == ["slipwon"]
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "390"])
def test_late_noninteractive_toast_clears_the_review_card(browser, asked, monkeypatch, size):
    monkeypatch.setenv("SCOUT_UI_V3", "0")
    c, p = open_app(browser, asked, size)
    try:
        p.wait_for_selector("#pg-ra:not([hidden])")
        p.wait_for_timeout(500)  # after initial settling, with no click or resize to trigger a new placement
        p.evaluate("""() => {
          const t = document.getElementById('u-toast'), r = document.getElementById('pg-ra').getBoundingClientRect();
          t.textContent = 'Slip saved';
          t.style.cssText = 'pointer-events:none!important;transition:none;position:fixed;bottom:' +
            (innerHeight - r.bottom + 12) + 'px;left:' + (r.left + r.width / 2) + 'px';
          t.classList.add('on');
        }""")
        p.wait_for_selector('#u-toast.on')
        p.wait_for_function("document.querySelector('#pg-ra').getBoundingClientRect().bottom < document.querySelector('#u-toast').getBoundingClientRect().top")
        assert not overlaps(p), overlaps(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def open_player(p):
    p.locator("#hub-rows tr[data-record] .h-player").first.click()
    p.wait_for_selector("#hub-card:not([hidden]) #hub-detail .h-why", timeout=20000)
    p.wait_for_function("!document.querySelector('#hub-detail .h-detail-loading')", timeout=20000)
    p.wait_for_timeout(500)


def close_player(p):
    p.locator("#hub-detail [data-hub=card-close]").first.click()
    p.wait_for_function("document.getElementById('hub-card').hidden")


PLAYER = [("1", DESK), ("1", PHONE), ("0", PHONE)]


@pytest.mark.parametrize("v3,size", PLAYER, ids=["v3-1440", "v3-390", "classic-390"])
def test_open_player_card_keeps_its_dock_free_and_the_card_comes_back(browser, asked, monkeypatch, v3, size):
    """The card steps aside while a player card is open (its bottom dock - Slip, Previous, Next - is never under it) and comes back,
    placed clear of the bars, when the player card closes."""
    monkeypatch.setenv("SCOUT_UI_V3", v3)
    c, p = open_app(browser, asked, size)
    try:
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_selector("#pg-ra:not([hidden])")
        p.wait_for_timeout(500)
        open_player(p)
        if v3 == "1":
            if size is PHONE:                                    # the phone dock shows once the card's own Add scrolled away
                p.evaluate("(() => { const d = document.getElementById('hub-detail'), a = document.querySelector('#hub-decision'); d.scrollTop = a.offsetTop + a.offsetHeight + 40; })()")
                p.wait_for_function("document.documentElement.classList.contains('v3p-dock-on')", timeout=5000)
            dock = p.locator("#hub-detail > .v3p-dock")
            dock.wait_for(state="visible")
            b = dock.bounding_box()
            assert b and b["width"] > 0 and b["height"] > 0 and b["y"] < size["height"]          # the dock is really on screen
            assert p.locator("#hub-detail > .v3p-dock button").count() > 0
            assert not p.evaluate("window.__raCovered('#hub-detail .v3p-dock, #hub-detail .v3p-dock button')")
            shot(p, f"player-dock-{size['width']}")
        assert not p.locator("#pg-ra").is_visible()              # stepped aside, not closed
        assert p.locator("#pg-ra").count() == 1 and not p.evaluate("document.getElementById('pg-ra').hidden")
        close_player(p)
        p.wait_for_selector("#pg-ra:not([hidden])", state="visible")
        p.wait_for_timeout(600)
        assert not overlaps(p), overlaps(p)
        b = p.locator("#pg-ra").bounding_box()
        assert b["y"] >= 0 and b["y"] + b["height"] <= size["height"] + 0.5
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "390"])
def test_an_ask_that_arrives_under_an_open_player_card_waits_for_it(browser, asked, monkeypatch, size):
    """The once-per-slip ask is never spent unseen: answered while a player card is open, the card (and its "shown" write) waits
    until the player card closes."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    held = []

    def hold(route):
        if route.request.method == "GET":
            held.append(route)
        else:
            route.continue_()
    c, p = open_app(browser, asked, size, before=lambda ctx: ctx.route("**/api/upgrade/review-ask", hold))
    try:
        from tests.test_research_hub_browser import saved_state
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        open_player(p)
        for _ in range(100):
            if held:
                break
            p.wait_for_timeout(200)
        assert held, "the page never asked"
        held.pop(0).continue_()
        p.wait_for_timeout(1500)
        assert not p.locator("#pg-ra").is_visible()
        assert not ((p.evaluate("fetch('/api/upgrade/state').then(r => r.json())").get("prefs") or {}).get("reviewAsk"))
        close_player(p)
        p.wait_for_selector("#pg-ra:not([hidden])", state="visible")
        saved_state(p, lambda s: ((s.get("prefs") or {}).get("reviewAsk") or {}).get("asked") == ["slipwon"])
        assert not overlaps(p), overlaps(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("v3,size", PLAYER, ids=["v3-1440", "v3-390", "classic-390"])
def test_board_end_scrolls_clear_of_the_card(browser, asked, monkeypatch, v3, size):
    """Scrolled to the end, the last row's buttons and Previous / Next sit above the card (room after the last row only, while the
    card shows); "Not now" takes the room away."""
    monkeypatch.setenv("SCOUT_UI_V3", v3)
    c, p = open_app(browser, asked, size)
    try:
        p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
        p.wait_for_selector("#pg-ra:not([hidden])")
        p.wait_for_timeout(600)
        end = "(() => { const s = document.getElementById('hub-center'); s.scrollTop = s.scrollHeight; return s.scrollHeight; })()"
        tall = p.evaluate(end)
        p.wait_for_timeout(400)
        p.evaluate("(() => { const rows = document.querySelectorAll('#hub-rows tr[data-record]'); rows[rows.length - 1].setAttribute('data-ra-last', ''); })()")
        sel = "#hub-pagination button, #hub-rows tr[data-ra-last] button, #hub-rows tr[data-ra-last] a"
        seen = p.evaluate(f"[...document.querySelectorAll('{sel}')].filter(e => e.getClientRects().length && e.getBoundingClientRect().bottom > 0 && e.getBoundingClientRect().top < innerHeight).length")
        assert seen > 0                                          # the end of the board is on screen
        assert not p.evaluate(f"window.__raCovered('{sel}')"), p.evaluate(f"window.__raCovered('{sel}')")
        shot(p, f"board-end-{'v3' if v3 == '1' else 'classic'}-{size['width']}")
        p.click("#pg-ra .ra-no")
        p.wait_for_timeout(200)
        assert p.evaluate("document.getElementById('hub-center').scrollHeight") < tall    # the room went with the card
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("agent,drawn", [("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 PropGraderApp/1.0", False),
                                         ("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605.1.15 Version/19.0 Mobile/15E148 Safari/604.1", True)], ids=["app", "safari"])
def test_the_iphone_app_never_draws_it_and_never_spends_the_ask(browser, asked, monkeypatch, agent, drawn):
    """launch-1225 4.5: Apple allows only its own prompt. The app asks the server nothing, so the site still gets this member's one ask."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = browser.new_context(viewport=PHONE, user_agent=agent)
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{USER}", "url": asked.url}])
    p, calls, errors = c.new_page(), [], []
    p.on("request", lambda r: calls.append(r.method) if "/api/upgrade/review-ask" in r.url else None)
    p.on("pageerror", lambda e: errors.append(str(e)))
    try:
        p.goto(asked.url + "/#/board")
        p.wait_for_selector("#u-hub:not([hidden])", state="attached", timeout=25000)
        if drawn:
            p.wait_for_selector("#pg-ra:not([hidden])", timeout=15000)
        else:
            p.wait_for_selector("script[src*='review-ask.js']", state="attached")
            p.wait_for_timeout(8000)
            assert p.evaluate("window.scoutReviewAsk") is None
        assert p.locator("#pg-ra").count() == int(drawn) and bool(calls) == drawn, calls
        assert not errors, errors
    finally:
        c.close()


def test_switch_off_no_script_no_card(browser, env, monkeypatch):     # noqa: F811
    monkeypatch.delenv("SCOUT_REVIEW_ASK", raising=False)
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    seed(USER, "slipwon", ["hit", "hit"])
    c, p = open_app(browser, env, DESK)
    try:
        p.wait_for_selector("#u-hub", state="attached")
        p.wait_for_timeout(4500)
        assert p.evaluate("!window.scoutReviewAsk && !document.querySelector('script[src=\"/upgrade/review-ask.js\"]')")
        assert p.locator("#pg-ra").count() == 0
        assert not p.errors, p.errors
    finally:
        c.close()
