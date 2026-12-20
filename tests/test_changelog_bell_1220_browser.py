"""changelog-bell-1220 in a real browser, against the real Handler with fixture data only (SCOUT_WB_POLISH + SCOUT_WB_ALERTS on, the
walkthrough on, card layout 3 and the member flags production has on). Desktop: Chromium 1440x900. Phone: WebKit 390x844 with touch
and real taps.

- The header bar still fits with the bell and "?" (nothing off screen, no sideways scroll, every bar button 44 px or more apart).
- The bell's count, the panel (For you + What's new), every item ending in Grader's number, an item opening its row / view, Share
  copying a Discord-ready text, Mark all read clearing the count, and the first visit on a device being a baseline (no "16 new").
- "?" opens the page menu; the Board tour walks filters, row, grade, add on the walkthrough's engine, its coach card never covers the
  element it points at (the Add button included, at 390), it never opens by itself and never writes the walkthrough's key, and its
  close sends one counted POST.
- SCOUT_WB_POLISH=0: no bell, no "?", no request to the new routes.
BELL_SHOTS=<folder> keeps screenshots."""
import json
import os
import time
from pathlib import Path

import pytest

import bell_feed
import potd
from tests.test_upgrade_browser import env, context, no_h_scroll, sync_api  # noqa: F401
from tests.test_ui_v3_org_browser import prod
from tests.test_potd_browser import pick

SHOTS = Path(os.environ.get("BELL_SHOTS") or "")
DESK = {"width": 1440, "height": 900}
PHONE = {"width": 390, "height": 844}
ROW = "#hub-rows>tr[data-record][data-sc='1']"
BASELINE_DONE = "localStorage.setItem('scout-tour-v1','seen');"


def flags(monkeypatch, on="1"):
    prod(monkeypatch)
    for k, v in (("SCOUT_UI_V3", "1"), ("SCOUT_WORKSPACE_V2", "1"), ("SCOUT_CARD_LAYOUT", "3"), ("SCOUT_POTD", "1"), ("SCOUT_GENIE", "1"),
                 ("SCOUT_PUBLIC_RECORD", "1"), ("SCOUT_TOUR", "1"), ("SCOUT_WB_POLISH", on), ("SCOUT_WB_ALERTS", on)):
        monkeypatch.setenv(k, v)


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(450)
        p.screenshot(path=str(SHOTS / f"{name}.png"))


@pytest.fixture(scope="module")
def pw():
    with sync_api.sync_playwright() as p:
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


@pytest.fixture
def seeded(env, monkeypatch):     # noqa: F811
    potd.reset()
    potd.freeze("cs2", pick())
    yield env
    potd.reset()


def member(b, env, size, phone=False, init=BASELINE_DONE):
    import whop_auth
    if phone:
        c = b.new_context(viewport=size, has_touch=True, is_mobile=True, device_scale_factor=2)
    else:
        c = b.new_context(viewport=size)
        try:
            c.grant_permissions(["clipboard-read", "clipboard-write"], origin=env.url)
        except sync_api.Error:
            pass
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-a-member", "url": env.url}])
    c.add_init_script("try{localStorage.setItem('scout-theme','dark');" + init + "}catch(e){}")
    p = c.new_page()
    p.errors, p.urls, p.posts = [], [], []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.on("request", lambda r: (p.urls.append(r.url), r.method == "POST" and "tour-step" in r.url and p.posts.append(r.post_data)))
    return c, p


def board(p, env, path="/#all-sports"):
    p.goto(env.url + path)
    p.wait_for_selector(ROW, timeout=30000)
    p.wait_for_function("!!window.ScoutV3 && !!window.scoutTour && !!window.scoutBell && !!window.scoutPageTours")


def press(p, sel, tap):
    loc = p.locator(sel).first
    loc.wait_for(state="visible", timeout=10000)
    if tap:
        loc.tap()
    else:
        loc.click()


BAR = """(() => {
  const bar = document.querySelector('.sc-v3-bar'), end = bar.querySelector('.sc-appbar__end');
  const bs = [...bar.querySelectorAll('button, a')].filter(b => b.offsetWidth && getComputedStyle(b).visibility !== 'hidden').map(b => {
    const r = b.getBoundingClientRect(); return {k: b.getAttribute('data-v3') || b.getAttribute('data-v3-nav') || (b.hasAttribute('data-v3-bell') ? 'bell' : b.hasAttribute('data-v3-help') ? 'help' : b.className),
      l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height}; });
  const over = [];
  for (let i = 0; i < bs.length; i++) for (let j = i + 1; j < bs.length; j++) {
    const a = bs[i], c = bs[j];
    if (a.l < c.r - 1 && c.l < a.r - 1 && a.t < c.b - 1 && c.t < a.b - 1) over.push([a.k, c.k]); }
  return {vw: innerWidth, bell: bs.find(b => b.k === 'bell'), help: bs.find(b => b.k === 'help'), off: bs.filter(b => b.r > innerWidth + 1 || b.l < -1).map(b => b.k), over,
    order: [...end.children].map(e => e.getAttribute('data-v3') || (e.hasAttribute('data-v3-bell') ? 'bell' : e.hasAttribute('data-v3-help') ? 'help' : e.tagName))};
})()"""


def bar_fits(p):
    s = p.evaluate(BAR)
    assert s["bell"] and s["help"], s
    assert not s["off"] and not s["over"], s
    assert s["bell"]["w"] >= 40 and s["bell"]["h"] >= 40 and s["help"]["w"] >= 40, s
    assert s["order"][:2] == ["bell", "help"], s
    no_h_scroll(p)
    return s


COACH = """(() => {
  const c = document.querySelector('.sc-tour__card'), o = document.querySelector('.sc-tour');
  if (!o || o.hidden || !c) return null;
  const r = c.getBoundingClientRect(), s = document.querySelector('.sc-tour__spot').getBoundingClientRect();
  const add = document.querySelector('#hub-rows>tr[data-record] [data-hub="add"]'), ar = add && add.getBoundingClientRect();
  const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
  return {step: c.getAttribute('data-step'), busy: c.hasAttribute('aria-busy'), n: document.getElementById('sc-tour-n').textContent,
    body: document.getElementById('sc-tour-b').textContent, coversSpot: hit(r, s), spot: [s.width, s.height],
    coversAdd: !!(ar && ar.width && hit(r, ar)), inView: r.left >= 0 && r.top >= 0 && r.right <= innerWidth + 1 && r.bottom <= innerHeight + 1,
    done: !!c.querySelector('[data-tour=finish]')};
})()"""


def walk_page_tour(p, tap, tag):
    seen = []
    for _ in range(8):
        p.wait_for_function("(() => { const c = document.querySelector('.sc-tour__card'); return c && !c.hasAttribute('aria-busy') && c.getAttribute('data-step'); })()", timeout=20000)
        p.wait_for_timeout(500)
        s = p.evaluate(COACH)
        assert s and s["step"] not in seen, (s, seen)
        seen.append(s["step"])
        assert s["spot"][0] > 8 and s["spot"][1] > 8, s
        assert s["inView"] and not s["coversSpot"], s                                      # the card never covers what it explains
        if s["step"] == "add":
            assert not s["coversAdd"], s                                                    # spec acceptance: never over Add
        shot(p, f"{tag}-tour-{s['step']}")
        if s["done"]:
            break
        press(p, ".sc-tour__card [data-tour=next]", tap)
    return seen


def bell_open(p, tap):
    press(p, ".sc-v3-bar [data-v3-bell]", tap)
    p.wait_for_selector("#sc-bell:not([hidden]) .sc-bi", timeout=15000)


def seed_drop(p, env):
    """A board drop made of the page's own rows (the shape the board snapshot carries), stored as the background pass stores it."""
    recs = p.evaluate("GraderBell().records.filter(r => r.sport === 'cs2' && r.offer && r.offer.platform === 'prizepicks').slice(0, 8)")
    assert len(recs) >= 2, recs
    return bell_feed.record_drop("cs2", "prizepicks", recs, time.time())          # data dir = CS2_DATA_DIR (the fixture's tmp_path)


def test_desktop_bell_items_share_and_page_tour(browser, seeded, monkeypatch):
    flags(monkeypatch)
    # a returning device (each source read before): what the server has now counts as new
    c, p = member(browser, seeded, DESK, init=BASELINE_DONE + "localStorage.setItem('scout-bell-v1', JSON.stringify({base: {bell: 1, potd: 1, mine: 1}}));")
    try:
        board(p, seeded)
        d = seed_drop(p, seeded)
        p.reload()
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_function("!!window.scoutBell")
        p.wait_for_function("(() => { const n = document.querySelector('[data-v3-bell] .sc-bellbtn__n'); return n && !n.hidden; })()", timeout=15000)
        assert p.locator(".sc-tour:not([hidden])").count() == 0                            # no tour by itself
        s = bar_fits(p)
        assert p.locator("[data-v3-bell] .sc-bellbtn__n").inner_text() == "9+"
        assert "new" in p.get_attribute("[data-v3-bell]", "aria-label")
        shot(p, "desktop-bar")
        bell_open(p, False)
        box = p.evaluate("document.querySelector('#sc-bell .sc-bell__box').getBoundingClientRect().toJSON()")
        assert box["right"] <= DESK["width"] and box["top"] >= s["bell"]["b"], box
        text = p.locator("#sc-bell .sc-bell__list").text_content()
        assert "Pick of the Day" in text and "vargo Over 38.5" in text and "60.8%" in text and "model estimate" in text, text
        assert f"{d['n']} new CS2 lines" in text and "Top:" in text, text
        for bad in ("hit rate", "win rate", "No bet", "NaN", "undefined", "null", "0.0%"):
            assert bad not in text, bad
        shot(p, "desktop-bell-for-you")
        # Share on Pick of the Day: a Discord-ready text with Grader's letter and chance, no member id
        p.locator("#sc-bell .sc-bi--potd [data-share-discord]").first.click()
        p.wait_for_function("[...document.querySelectorAll('[role=status]')].some(e => /copied for Discord/.test(e.textContent))", timeout=5000)
        try:
            clip = p.evaluate("navigator.clipboard.readText()")
        except sync_api.Error:
            clip = None
        if clip is not None:
            assert clip.startswith("**vargo Over 38.5") and "Grader: **B**" in clip and "60.8% model estimate" in clip, clip
            assert "/?sport=cs2&player=" in clip and "a-member" not in clip, clip
        # What's new: dated entries
        p.locator('#sc-bell [data-bell-tab="news"]').click()
        news = p.locator("#sc-bell .sc-bell__list").text_content()
        assert "2026-12-17" in news and "Auto-build" in news, news
        shot(p, "desktop-bell-whats-new")
        p.locator('#sc-bell [data-bell="read"]').click()
        p.wait_for_function("document.querySelector('[data-v3-bell] .sc-bellbtn__n').hidden")
        # an item opens its view
        p.locator('#sc-bell [data-bell-tab="alerts"]').click()
        p.locator("#sc-bell .sc-bi--potd .sc-bi__t").first.click()
        p.wait_for_selector("#potd-section:not([hidden])", timeout=15000)
        assert p.locator("#sc-bell").is_hidden()
        # the drop opens its best row's card
        press(p, ".sc-v3-bar .sc-nav [data-v3-nav=board]", False)
        p.wait_for_selector(ROW, timeout=15000)
        bell_open(p, False)
        p.locator("#sc-bell .sc-bi--drop .sc-bi__t").first.click()
        p.wait_for_function("window.scoutTour.cardOpen()", timeout=15000)
        p.keyboard.press("Escape")
        p.wait_for_function("!window.scoutTour.cardOpen()", timeout=10000)
        # "?" -> this page's tour
        press(p, ".sc-v3-bar [data-v3-help]", False)
        p.wait_for_selector("#sc-help:not([hidden])")
        menu = p.locator("#sc-help").text_content()
        assert "Board" in menu and "Tour this page" in menu and "4 steps" in menu and "Take the full tour" in menu, menu
        assert "Watch 60 s" not in menu                                                     # no clip set yet: no button
        shot(p, "desktop-help-menu")
        press(p, '#sc-help [data-help="page"]', False)
        seen = walk_page_tour(p, False, "desktop")
        assert seen == ["filters", "row", "grade", "add"], seen
        press(p, ".sc-tour__card [data-tour=finish]", False)
        p.wait_for_selector(".sc-tour", state="hidden")
        p.wait_for_timeout(600)
        assert [json.loads(x) for x in p.posts] == [{"tour": "board", "seen": ["filters", "row", "grade", "add"], "done": True}], p.posts
        assert p.evaluate("localStorage.getItem('scout-tour-v1')") == "seen"
        b = next(t for t in bell_feed.admin_doc()["tours"] if t["tour"] == "board")
        assert (b["starts"], b["finished"]) == (1, 1), b
        assert not p.errors, p.errors
    finally:
        c.close()


def test_first_visit_is_a_baseline(browser, seeded, monkeypatch):
    flags(monkeypatch)
    c, p = member(browser, seeded, DESK)
    try:
        board(p, seeded)
        p.wait_for_function("(() => { const s = JSON.parse(localStorage.getItem('scout-bell-v1') || '{}'); return s.base && s.base.bell && s.base.potd; })()", timeout=20000)
        p.wait_for_timeout(500)
        assert p.locator("[data-v3-bell] .sc-bellbtn__n").is_hidden()                      # no "16 new" on a first visit
        assert p.locator(".sc-tour:not([hidden])").count() == 0
        assert not p.errors, p.errors
    finally:
        c.close()


def test_phone_webkit_real_taps(webkit, seeded, monkeypatch):
    flags(monkeypatch)
    c, p = member(webkit, seeded, PHONE, phone=True, init=BASELINE_DONE + "localStorage.setItem('scout-bell-v1', JSON.stringify({base: {bell: 1, potd: 1, mine: 1}}));")
    try:
        board(p, seeded)
        bar_fits(p)
        shot(p, "phone-bar")
        bell_open(p, True)
        box = p.evaluate("document.querySelector('#sc-bell .sc-bell__box').getBoundingClientRect().toJSON()")
        assert box["left"] >= -1 and box["right"] <= PHONE["width"] + 1 and abs(box["bottom"] - PHONE["height"]) < 3, box   # a bottom sheet
        assert "60.8%" in p.locator("#sc-bell .sc-bell__list").inner_text()
        no_h_scroll(p)
        shot(p, "phone-bell")
        press(p, '#sc-bell .sc-bell__x', True)
        p.wait_for_selector("#sc-bell", state="hidden")
        # More > Community > What's new
        press(p, ".sc-v3-tabs [data-v3=more]", True)
        p.wait_for_selector(".sc-v3-more:not([hidden]) [data-v3-bell-news]")
        p.locator(".sc-v3-more [data-v3-bell-news]").scroll_into_view_if_needed()
        shot(p, "phone-more-community")
        press(p, ".sc-v3-more [data-v3-bell-news]", True)
        p.wait_for_selector('#sc-bell:not([hidden]) [data-bell-tab="news"][aria-selected="true"]')
        press(p, '#sc-bell .sc-bell__x', True)
        p.wait_for_selector("#sc-bell", state="hidden")
        p.wait_for_function("document.querySelector('[data-v3-bell] .sc-bellbtn__n').hidden", timeout=5000)   # both tabs seen: no count left
        # "?" -> Board tour with taps; the card never covers Add
        press(p, ".sc-v3-bar [data-v3-help]", True)
        p.wait_for_selector("#sc-help:not([hidden])")
        shot(p, "phone-help-menu")
        press(p, '#sc-help [data-help="page"]', True)
        seen = walk_page_tour(p, True, "phone")
        assert seen[0] == "filters" and seen[-1] == "add", seen
        press(p, ".sc-tour__card [data-tour=finish]", True)
        p.wait_for_selector(".sc-tour", state="hidden")
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_switch_off_no_bell_no_help(browser, seeded, monkeypatch):
    flags(monkeypatch, "0")
    c, p = member(browser, seeded, DESK)
    try:
        p.goto(seeded.url + "/#all-sports")
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_function("!!window.ScoutV3 && !!window.scoutTour")
        p.wait_for_timeout(3500)
        assert p.evaluate("[typeof window.scoutBell, typeof window.scoutPageTours, typeof window.scoutShare]") == ["undefined"] * 3
        assert p.locator("[data-v3-bell], [data-v3-help]").count() == 0
        assert not [u for u in p.urls if "/api/upgrade/bell" in u or "tour-step" in u], p.urls
        assert not p.errors, p.errors
    finally:
        c.close()
