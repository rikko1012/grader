"""Ad-to-product journey in a real browser (owner brief 2026-11-30 sections 7 QoL 5 and 8), against the real Handler with fixture data
only. Whop is never called: start_login sends the browser straight to this server's own /auth/callback, and finish_login answers
from a fixed table. Nothing here buys anything or reads production.

- A prop's Copy link (player card) opens that player on the exact market and period for any member, and survives Whop sign-in:
  signed out -> landing -> Sign in -> (Whop) -> callback -> the same prop's card. A moved line and a prop that left the board say so.
- A lapsed member on a share link gets the gate; its Check again link returns to the same page.
- A sign-in that ends while the page is open: one notice with a sign-in link back to the same page, never a status code or raw JSON,
  no further member-API requests, the slip kept.
- Undo after an add removes exactly that pick (row add and card add), for 8 s.
- The More sheet: Enter and Space open it, Tab stays inside, Escape closes only the sheet, focus returns to More.
- The phone player card keeps Tab inside it.
- Phone trays: the last board row, the toast and the card's last control stay clear of the tab bar.
JOURNEY_SHOTS=<folder> keeps a screenshot per state at 1280 and 390 (light and dark for the notice); every file name says 'fixture'."""
import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

import whop_auth
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401

PHONE, DESK = {"width": 390, "height": 844}, {"width": 1280, "height": 900}
SHOTS = Path(os.environ.get("JOURNEY_SHOTS") or "")
ROW = "#hub-rows>tr[data-record]"
MODE = {}           # user -> 'good' | 'lapsed' | 'gone': flips a session while the page is open
RAW = re.compile(r"\bapi \d{3}\b|members_only|\bforbidden\b|\{\s*\"error\"|not found", re.I)


def sess(v):
    if not v or "-" not in v:
        return None
    kind, user = v.split("-", 1)
    kind = MODE.get(user, kind)
    return {"user": user, "name": "Tester", "ok": kind == "good"} if kind in ("good", "lapsed") else None


@pytest.fixture
def site(env, monkeypatch):
    MODE.clear()
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setattr(whop_auth, "session", sess)
    monkeypatch.setattr(whop_auth, "cookie_valid", lambda v: bool(sess(v)))
    monkeypatch.setattr(whop_auth, "cookie_user", lambda v: (sess(v) or {}).get("user"))
    monkeypatch.setattr(whop_auth, "start_login", lambda: (env.url + "/auth/callback?code=c&state=s", "pkce-value"))
    monkeypatch.setattr(whop_auth, "finish_login", lambda code, state, pkce: ("good-u7", "ok") if code == "c" else (None, "Sign-in expired - please try again"))
    return env


def page(browser, env, size, cookie=None, theme="dark", clipboard=False):
    c = browser.new_context(viewport=size)
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    if clipboard:
        c.grant_permissions(["clipboard-read", "clipboard-write"], origin=env.url)
    c.add_init_script(f"try{{localStorage.setItem('scout-theme','{theme}')}}catch(e){{}}")
    if cookie:
        c.add_cookies([{"name": whop_auth.COOKIE, "value": cookie, "url": env.url}])
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.api = []
    p.on("request", lambda r: p.api.append(r.url) if "/api/" in r.url or "/auth/me" in r.url else None)
    return c, p


def board(p, env, path="/#all-sports"):
    p.goto(env.url + path)
    p.wait_for_selector(ROW, timeout=30000)
    p.wait_for_function("!!window.ScoutV3")
    p.wait_for_timeout(400)


def shot(p, name, size, theme="dark"):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(350)
        p.screenshot(path=str(SHOTS / f"after-fixture-{name}-{theme}-{size['width']}.png"))


def card_open(p):
    p.wait_for_selector("#hub-card:not([hidden]) #hub-card-title", timeout=20000)
    return p.locator("#hub-card-title").inner_text()


def copy_link(p, size):
    """Open the first CS2 row's card and press its Copy link; -> (url, title)."""
    p.locator(f"#hub-sports [data-id=cs2]").click()
    p.wait_for_function("[...document.querySelectorAll('#hub-rows>tr[data-record]')].every(r => r.dataset.record.startsWith('cs2|'))")
    p.locator(f"{ROW} .h-player").first.click()
    title = card_open(p)
    btn = p.locator("#hub-detail .h-card-head .h-share")
    assert btn.is_visible() and btn.get_attribute("aria-label").startswith("Copy a link to ")
    box, star = btn.bounding_box(), p.locator("#hub-detail .h-card-head .h-star").bounding_box()
    assert box["y"] + box["height"] <= star["y"] + 1 or box["x"] + box["width"] <= star["x"] + 1, (box, star)    # never on the star
    btn.click()
    p.wait_for_function("/Link copied/.test(document.getElementById('u-toast')?.textContent||'')")
    return p.evaluate("navigator.clipboard.readText()"), title


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "390"])
def test_a_shared_prop_opens_the_exact_card_through_sign_in(browser, site, size):
    c, p = page(browser, site, size, "good-u3", clipboard=True)
    try:
        board(p, site)
        url, title = copy_link(p, size)
        shot(p, "member-card-copy-link", size)
        u = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        assert u.path == "/" and not u.fragment and set(q) == {"sport", "player", "stat", "period", "book", "line"} and q["sport"] == "cs2"
        assert len(url) < 300
        assert not p.errors, p.errors
    finally:
        c.close()
    # a member opening the link: the same card, exact market and period, the address back to a plain board route
    c, p = page(browser, site, size, "good-u4")
    try:
        p.goto(url)
        assert card_open(p) == title
        assert p.evaluate("location.search") == "" and p.evaluate("location.hash") == "#/board?sport=cs2"
        assert not p.errors, p.errors
    finally:
        c.close()
    # signed out: the landing, then Sign in -> Whop (stubbed) -> callback -> the same card
    c, p = page(browser, site, size)
    try:
        p.goto(url)
        assert p.locator("#u-hub").count() == 0                                      # the landing, no member bundle
        shot(p, "signed-out-share-link-landing", size)
        link = p.locator('a[href="/auth/login"]').first
        assert link.count(), "the landing has a Sign in link"
        link.evaluate("a => a.click()")
        assert card_open(p) == title                                                   # the prop's card after the round trip
        assert any(ck["name"] == whop_auth.COOKIE for ck in c.cookies())
        assert not any(ck["name"] == "cs2s_next" and ck["value"] for ck in c.cookies())   # the return target is used once
        shot(p, "signed-in-returned-to-shared-card", size)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_a_moved_line_and_a_gone_prop_say_so(browser, site):
    c, p = page(browser, site, DESK, "good-u3", clipboard=True)
    try:
        board(p, site)
        url, title = copy_link(p, DESK)
    finally:
        c.close()
    moved = re.sub(r"line=[0-9.]+", "line=99.5", url)
    c, p = page(browser, site, DESK, "good-u5")
    try:
        p.goto(moved)
        assert card_open(p) == title                                                   # same player, market and period
        p.wait_for_function("/The shared line 99.5 is not offered now/.test(document.getElementById('u-toast')?.textContent||'')")
        p.goto(site.url + "/?sport=cs2&player=nobody&stat=kills&period=maps12&book=prizepicks&line=38.5")
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_function("/This prop is no longer on the board/.test(document.getElementById('u-toast')?.textContent||'')")
        assert p.locator("#hub-card").is_hidden()
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "390"])
def test_a_lapsed_member_gets_the_gate_and_check_again_comes_back(browser, site, size):
    share = "/?sport=cs2&player=vargo&stat=kills&period=maps12&book=prizepicks&line=38.5"
    c, p = page(browser, site, size, "lapsed-u6")
    try:
        p.goto(site.url + share)
        p.wait_for_selector("#gate:not([hidden]) .v3-renew", timeout=20000)
        assert "Renew it on Whop" in p.locator("#gate .v3-renew").inner_text()
        assert p.locator("#u-hub").count() == 0 or p.locator("#u-hub").is_hidden()
        shot(p, "lapsed-member-gate", size)
        p.evaluate("document.addEventListener('click', e => e.preventDefault())")      # stay on the page to read the address
        p.locator('#gate a[href="/auth/login"]', has_text="Check again").click()       # the capture listener rewrites it at the click
        href = p.locator('#gate a', has_text="Check again").get_attribute("href")
        assert href == "/auth/login?next=" + share.replace("/", "%2F").replace("?", "%3F").replace("=", "%3D").replace("&", "%26"), href
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "390"])
@pytest.mark.parametrize("kind", ["lapsed", "gone"])
def test_a_sign_in_that_ends_mid_visit_shows_one_notice(browser, site, size, theme, kind):
    c, p = page(browser, site, size, "good-u8", theme)
    try:
        board(p, site, "/#/board?sport=cs2")
        p.locator(f"{ROW} [data-hub=add]").first.click()
        p.wait_for_function("+document.getElementById('hub-slip-count')?.textContent > 0")
        legs = p.evaluate("document.getElementById('hub-slip-count').textContent")
        MODE["u8"] = kind
        p.evaluate("document.querySelector('#u-hub [data-hub=refresh]')?.click()")
        p.wait_for_selector("#u-session[role=alert]", timeout=20000)
        text = p.locator("#u-session").inner_text()
        link = p.locator("#u-session a[href^='/auth/login']")
        assert link.get_attribute("href") == "/auth/login?next=%2F%23%2Fboard%3Fsport%3Dcs2"      # back to this exact page
        if kind == "lapsed":
            assert "no longer includes Grader" in text and p.locator("#u-session a", has_text="Renew on Whop").count() == 1
        else:
            assert "Your sign-in has ended" in text and "Sign in with Whop" in text
        assert p.locator("#u-session").count() == 1
        assert p.evaluate("getComputedStyle(document.querySelector('#u-session p')).color === getComputedStyle(document.getElementById('u-session')).color")   # readable in both themes
        body = p.evaluate("document.body.innerText")
        assert not RAW.search(body), RAW.search(body).group(0)
        assert "no longer on the board" not in body
        # it sits under the header, above the phone tab bar, and covers neither
        box = p.locator("#u-session").bounding_box()
        top = p.evaluate("document.querySelector('.sc-v3-bar').getBoundingClientRect().bottom")
        assert box["y"] >= top - 1, (box, top)
        if size is PHONE:
            assert box["y"] + box["height"] <= p.evaluate("document.querySelector('.sc-v3-tabs').getBoundingClientRect().top")
        no_h_scroll(p)
        shot(p, f"session-ended-{kind}", size, theme)
        # no member-API request after the notice: another refresh and a section change ask nothing
        n = len(p.api)
        p.evaluate("document.querySelector('#u-hub [data-hub=refresh]')?.click()")
        p.wait_for_timeout(1500)
        assert len(p.api) == n, p.api[n:]
        assert p.evaluate("document.getElementById('hub-slip-count').textContent") == legs                 # the slip is kept
        assert p.evaluate("Object.keys(localStorage).some(k => k.startsWith('scout-workspace-draft:') && JSON.parse(localStorage[k]).legs.length)")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "390"])
def test_undo_after_an_add_removes_that_pick(browser, site, size):
    c, p = page(browser, site, size, "good-u9")
    try:
        board(p, site, "/#/board?sport=cs2")
        count = lambda: int(p.evaluate("document.getElementById('hub-slip-count').textContent") or 0)
        before = count()
        p.locator(f"{ROW} [data-hub=add]").first.click()
        p.wait_for_function(f"+document.getElementById('hub-slip-count').textContent === {before + 1}")
        assert p.locator("#u-toast .u-toast-undo").count() == 1                         # one Undo, the add's own
        p.wait_for_timeout(6000)
        assert p.locator("#u-toast .u-toast-undo").is_visible()                         # still there at 6 s
        shot(p, "undo-after-add", size)
        p.locator("#u-toast .u-toast-undo").click()
        p.wait_for_function(f"+document.getElementById('hub-slip-count').textContent === {before}")
        # a card add, then Undo: that pick goes, no other row is added or revealed
        p.locator(f"{ROW} .h-player").nth(1).click()
        card_open(p)
        p.wait_for_selector("#hub-decision [data-hub=detail-add]:not([disabled])", timeout=20000)
        p.locator("#hub-decision [data-hub=detail-add]").click()
        p.wait_for_function(f"+document.getElementById('hub-slip-count').textContent === {before + 1}")
        assert p.locator("#u-toast .u-toast-undo").count() == 1
        p.locator("#u-toast .u-toast-undo").click()
        p.wait_for_function(f"+document.getElementById('hub-slip-count').textContent === {before}")
        assert p.locator("#hub-decision [data-hub=detail-add]").inner_text().startswith("Add ")        # the card shows it off the slip
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("hub_first", [False, True], ids=["normal", "late-shell"])
def test_the_more_sheet_is_a_keyboard_dialog(browser, site, hub_first):
    for size in (PHONE, DESK):
        c, p = page(browser, site, size, "good-the-owner")
        try:
            if hub_first:
                # The main hub can mount while the deferred navigation script is still in flight.
                held = []
                p.route("**/v3/member.js*", lambda route: held.append(route))
                p.goto(site.url + "/#all-sports", wait_until="commit")
                p.wait_for_selector("#u-hub", state="attached")
                assert held and not p.evaluate("!!window.ScoutV3")
                for route in held:
                    route.continue_()
                p.wait_for_selector(ROW)
                p.wait_for_function("!!window.ScoutV3")
            else:
                board(p, site)
            more = p.locator(".sc-v3-tabs [data-v3=more]" if size is PHONE else ".sc-v3-bar [data-v3=more]")
            assert more.get_attribute("aria-controls") == "sc-v3-more"
            more.focus()
            p.keyboard.press("Space" if size is PHONE else "Enter")
            p.wait_for_selector("#sc-v3-more:not([hidden])")
            assert p.evaluate("document.getElementById('sc-v3-more').getAttribute('aria-modal')") == "true"
            n = p.evaluate("document.querySelectorAll('#sc-v3-more a[href], #sc-v3-more button:not([disabled])').length")
            for _ in range(n + 2):
                p.keyboard.press("Tab")
                assert p.evaluate("document.getElementById('sc-v3-more').contains(document.activeElement)")
            p.keyboard.press("Shift+Tab")
            assert p.evaluate("document.getElementById('sc-v3-more').contains(document.activeElement)")
            shot(p, "owner-more-sheet", size)
            p.keyboard.press("Escape")
            p.wait_for_selector("#sc-v3-more", state="hidden")
            assert p.evaluate("document.activeElement === document.querySelector('%s')" % (".sc-v3-tabs [data-v3=more]" if size is PHONE else ".sc-v3-bar [data-v3=more]"))
            # with a player card open, one Escape closes the sheet only
            p.locator(f"{ROW} .h-player").first.click()
            card_open(p)
            more.click()
            p.wait_for_selector("#sc-v3-more:not([hidden])")
            p.keyboard.press("Escape")
            p.wait_for_selector("#sc-v3-more", state="hidden")
            p.wait_for_function("!history.state?.qSheet")
            assert p.locator("#hub-card").is_visible()
            assert more.evaluate("el => document.activeElement === el")
            p.keyboard.press("Escape")
            p.wait_for_selector("#hub-card", state="hidden")
            assert not p.errors, p.errors
        finally:
            c.close()


def test_the_phone_card_keeps_tab_inside_and_trays_leave_room(browser, site):
    c, p = page(browser, site, PHONE, "good-u10")
    try:
        board(p, site, "/#/board?sport=cs2")
        # the end of the board stays above the tab bar
        p.evaluate("document.getElementById('hub-center').scrollTop=1e6")
        p.wait_for_timeout(300)
        tabs = p.evaluate("document.querySelector('.sc-v3-tabs').getBoundingClientRect().top")
        last = p.evaluate("Math.max(...[...document.querySelectorAll('#hub-rows>tr[data-record], #hub-pagination')].map(e=>e.getBoundingClientRect().bottom))")
        assert last <= tabs + 1, (last, tabs)
        # a toast sits above the tab bar
        p.locator(f"{ROW} [data-hub=add]").first.click()
        p.wait_for_selector("#u-toast.on")
        t = p.locator("#u-toast").bounding_box()
        assert t["y"] + t["height"] <= tabs + 1, (t, tabs)
        shot(p, "phone-toast-above-tabs", PHONE)
        p.evaluate("document.querySelector('#u-toast .u-toast-undo')?.click()")
        # the card: aria-modal on a phone, Tab never leaves it, its last control clears the tab bar
        p.evaluate("document.getElementById('hub-center').scrollTop=0")
        p.locator(f"{ROW} .h-player").first.click()
        card_open(p)
        assert p.evaluate("document.getElementById('hub-card').getAttribute('aria-modal')") == "true"
        for _ in range(40):
            p.keyboard.press("Tab")
            assert p.evaluate("document.getElementById('hub-card').contains(document.activeElement)"), p.evaluate("document.activeElement.outerHTML.slice(0,120)")
        # scrolled to its end, nothing of the card hides under a tray: the sticky Slip dock (it takes the tab bar's place while it
        # shows) starts below the card's last block, and a visible tab bar starts below the card
        for _ in range(2):                          # the dock shows once the card's own Add scrolls away: scroll again after it settles
            p.evaluate("document.getElementById('hub-detail').scrollTop=1e6")
            p.wait_for_timeout(500)
        geo = p.evaluate("""(() => { const d = document.getElementById('hub-detail'), dock = d.querySelector(':scope>.v3p-dock'),
              leaves = [...d.querySelectorAll('*')].filter(x => !(dock && dock.contains(x)) && x.getClientRects().length && !x.closest('details:not([open]) > :not(summary)') &&
                getComputedStyle(x).visibility !== 'hidden' && (x.matches('button,a,select,input,svg') || (!x.children.length && x.textContent.trim()))),
              last = {bottom: Math.max(...leaves.map(x => x.getBoundingClientRect().bottom))},
              tabs = document.querySelector('.sc-v3-tabs'), card = document.getElementById('hub-card').getBoundingClientRect();
            return {last: last.bottom, dock: dock && dock.getClientRects().length ? dock.getBoundingClientRect().top : null,
                    tabs: tabs.getClientRects().length && getComputedStyle(tabs).display !== 'none' ? tabs.getBoundingClientRect().top : null,
                    card: card.bottom, vh: innerHeight}; })()""")
        if geo["dock"] is not None:
            assert geo["last"] <= geo["dock"] + 1, geo
        if geo["tabs"] is not None:
            assert geo["card"] <= geo["tabs"] + 1, geo
        assert geo["card"] <= geo["vh"], geo
        shot(p, "phone-card-end", PHONE)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "390"])
def test_role_pages_in_the_browser(browser, site, size):
    """The remaining role states as a member sees them: an unknown address and an owner route opened by a member."""
    c, p = page(browser, site, size, "good-u11")
    try:
        r = p.goto(site.url + "/results")
        assert r.status == 404 and "This page is not available" in p.inner_text("body") and p.locator('a[href="/"]').count() == 1
        shot(p, "member-unknown-page", size)
        r = p.goto(site.url + "/admin/slips.json")
        assert r.status in (403, 404)
        assert json.loads(p.inner_text("body") or "{}").keys() <= {"error"}
        shot(p, "member-admin-refused", size)
    finally:
        c.close()


def test_reduced_motion_stops_the_shell_transitions(browser, site):
    c = browser.new_context(viewport=PHONE, reduced_motion="reduce")
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-u12", "url": site.url}])
    p = c.new_page()
    try:
        board(p, site, "/#/board?sport=cs2")
        p.locator(f"{ROW} [data-hub=add]").first.click()
        p.wait_for_selector("#u-toast.on")
        assert p.evaluate("getComputedStyle(document.getElementById('u-toast')).transitionDuration.split(',').every(d => parseFloat(d) === 0)")
        p.locator(".sc-v3-tabs [data-v3=more]").click()
        p.wait_for_selector("#sc-v3-more:not([hidden])")
        for sel in ("#sc-v3-more", ".sc-v3-scrim"):
            assert p.evaluate(f"(s => {{ const cs = getComputedStyle(document.querySelector(s)); return cs.animationName === 'none' && cs.transitionDuration.split(',').every(d => parseFloat(d) === 0); }})('{sel}')"), sel
    finally:
        c.close()


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "390"])
def test_a_member_whose_sign_in_holds_never_asks_auth_me_again(browser, site, size):
    """The session check runs only after a refused member-API answer: a healthy visit (board, card, refresh, another section, a card
    for a prop the server no longer knows) adds no /auth/me request after the page's own first read - no new polling at 700 members."""
    c, p = page(browser, site, size, "good-u13")
    try:
        board(p, site, "/#/board?sport=cs2")
        me = lambda: sum(1 for u in p.api if "/auth/me" in u)
        first = me()
        p.locator(f"{ROW} .h-player").first.click()
        card_open(p)
        p.wait_for_timeout(800)
        p.evaluate("document.querySelector('#u-hub [data-hub=card-close]')?.click()")
        p.evaluate("document.querySelector('#u-hub [data-hub=refresh]')?.click()")
        p.wait_for_timeout(1200)
        p.goto(site.url + "/#/picks")
        p.wait_for_selector("#hub-picks-section:not([hidden])", timeout=20000)
        n = me()
        p.wait_for_timeout(1500)
        p.evaluate("document.querySelector('#u-hub [data-hub=refresh]')?.click()")
        p.wait_for_timeout(1500)
        assert me() == n, p.api                                  # nothing more after the page's own read
        assert first <= 2 and n <= first + 2, (first, n)          # each page load reads it once or twice (shell + page), never on a timer
        assert p.locator("#u-session").count() == 0
        assert not p.errors, p.errors
    finally:
        c.close()
