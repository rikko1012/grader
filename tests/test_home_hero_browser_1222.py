"""The home page's centred hero (home_hero.py) in a real browser: one centre line at every width, even gaps between sections, nothing
cut off or scrolling sideways, one Join button on the first screen, the recording plays and can be paused, and the still is a whole
page with reduced motion or no script. Fixture reviews only."""
import pytest

import home_hero
import landing_multi3
import landing_v3
from tests.test_landing_multi3 import DOC
from tests.test_landing_multi3_browser import CUT, DESK, OVER, PHONE, base, browser, open_  # noqa: F401
from tests.test_landing_v3 import srv  # noqa: F401

# how far each piece's middle is from the page's middle, in px
AXIS = """() => { const mid = document.documentElement.clientWidth / 2;
  return ['.hero-t .pill', '.hero h1', '.hero-s', '#hero-cta .btn', '.micro', '#phone', '.pf ul', '#board .hd h2', '#auto-build .hd h2', '#inside .hd h2',
    '#sports .hd h2', '#why h2', '#members h2', '#pricing .hd h2', '.faq h2', '#final h2', '#final .btn'].map(s => { const e = document.querySelector(s);
    if (!e) return [s, 'missing']; const r = e.getBoundingClientRect(); return [s, Math.abs((r.left + r.right) / 2 - mid)]; }).filter(x => !(x[1] <= 1)); }"""
# the empty space above each section's heading, from the end of the section before it
GAPS = """() => ['#board', '#inside', '#sports', '#why', '#members', '#pricing'].map(s => { const e = document.querySelector(s), h = e.querySelector('h2');
  return Math.round(h.getBoundingClientRect().top - e.previousElementSibling.getBoundingClientRect().bottom); })"""


@pytest.fixture
def home(base, monkeypatch):  # noqa: F811
    monkeypatch.delenv(home_hero.FLAG, raising=False)
    landing_multi3._CACHE.clear()
    landing_v3.reset()
    yield base
    landing_multi3._CACHE.clear()


@pytest.mark.parametrize("w", [268, 320, 390, 768, 1024, 1180, 1440])
def test_one_centre_line_and_nothing_cut_off(browser, home, w):  # noqa: F811
    c, p = open_(browser, home, {"width": w, "height": 844}, reduced_motion="reduce")
    try:
        assert p.locator('[data-hh="1"]').count() == 1
        assert p.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]") == [w, w]
        assert p.evaluate(AXIS) == [] and p.evaluate(OVER) == []
        if w >= 390:
            assert p.evaluate(CUT) == []
        gaps = p.evaluate(GAPS)
        assert max(gaps) - min(gaps) <= 2 and min(gaps) >= 90, gaps
        assert p.locator(".deck").is_visible() == (w >= 1180)
        assert not p.errs and not p.bad and p.hosts == {"127.0.0.1"}, (p.errs, p.bad, p.hosts)
    finally:
        c.close()


@pytest.mark.parametrize("size", [{"width": 390, "height": 664}, PHONE, DESK], ids=["phone-664", "phone-844", "desk"])
def test_first_screen(browser, home, size):  # noqa: F811
    """The rating, headline, one Join button, its terms and the first line of the board with its chance are in the first screen."""
    c, p = open_(browser, home, size)
    try:
        p.wait_for_timeout(1300)
        box = p.evaluate("""() => { const b = s => document.querySelector(s).getBoundingClientRect(), v = b('#vid-box');
          return {pill: b('.hero-t .pill').top, micro: b('.micro').bottom, phone: b('#phone').top, chance: v.top + v.height * .135}; }""")
        assert 56 <= box["pill"] < box["micro"] < box["phone"] and box["chance"] < size["height"], box
        seen = p.evaluate("""h => [...document.querySelectorAll('.btn')].filter(e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
          return r.width && s.visibility !== 'hidden' && s.opacity !== '0' && r.top < h && r.bottom > 0; }).map(e => e.textContent)""", size["height"])
        assert seen == ["Join Prop Grader"]
        assert p.locator(".nav-cta").get_by_text("Sign in").is_visible()
        p.evaluate("document.querySelector('#board').scrollIntoView({behavior:'instant'})")
        p.wait_for_timeout(500)
        nav = p.evaluate("getComputedStyle(document.querySelector('.btn-nav')).visibility + getComputedStyle(document.querySelector('.btn-nav')).display")
        assert (nav.startswith("visible") and "none" not in nav) == (size is DESK)
        assert p.evaluate("document.querySelector('#dock').classList.contains('show')") or size is DESK
    finally:
        c.close()


def test_recording_plays_after_the_page_and_pauses(browser, home):  # noqa: F811
    c, p = open_(browser, home, PHONE)
    try:
        p.wait_for_function("document.getElementById('vid-box').classList.contains('on')", timeout=8000)
        assert p.evaluate("document.getElementById('vid').currentTime") > 0
        start = p.evaluate("""() => { const v = performance.getEntriesByType('resource').find(e => /board-first\\.(mp4|webm)/.test(e.name));
          return [v.startTime, performance.getEntriesByType('navigation')[0].loadEventStart]; }""")
        assert start[0] >= start[1]                                      # the first screen never waits for it
        b = p.locator("#ph-pause")
        b.click()
        assert p.evaluate("document.getElementById('vid').paused") and b.get_attribute("aria-pressed") == "true" and b.inner_text().strip() == "Play"
        b.click()
        p.wait_for_function("!document.getElementById('vid').paused")
        p.evaluate("document.querySelector('#pricing').scrollIntoView({behavior:'instant'})")
        p.wait_for_function("document.getElementById('vid').paused")     # not decoded while it is off screen
        assert not p.errs and not p.bad
    finally:
        c.close()


@pytest.mark.parametrize("kw", [{"reduced_motion": "reduce"}, {"java_script_enabled": False}], ids=["reduced-motion", "no-script"])
def test_the_still_is_complete(browser, home, kw):  # noqa: F811
    c, p = open_(browser, home, PHONE, **kw)
    try:
        img = p.locator(".vid-still")
        assert img.is_visible() and img.bounding_box()["width"] > 250 and not p.locator("#vid").is_visible() and not p.locator("#ph-pause").is_visible()
        assert p.locator("#hero-cta .btn").is_visible() and p.locator("#ab-p-corr .leg").count() == 3
        if "reduced_motion" in kw:
            assert img.evaluate("e => e.complete && e.naturalWidth > 0") and "board-first-poster" in img.evaluate("e => e.currentSrc")
            assert p.evaluate("performance.getEntriesByType('resource').filter(e => /board-first\\.(mp4|webm)/.test(e.name)).length") == 0
            assert p.evaluate("document.getAnimations().filter(a => a.playState === 'running').length") == 0
        else:
            assert p.locator(".btn-nav").is_visible()                    # with no script the header keeps its own button
    finally:
        c.close()


def test_touch_targets_names_and_page_controls(browser, home):  # noqa: F811
    c, p = open_(browser, home, PHONE, reduced_motion="reduce")
    try:
        small = p.evaluate("""() => [...document.querySelectorAll('a[href], button')].filter(e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
            return r.width > 0 && s.visibility !== 'hidden' && !e.classList.contains('skip') && r.height < 43.5; }).map(e => [e.textContent.trim().slice(0, 30), e.getBoundingClientRect().height])""")
        assert small == []
        assert p.evaluate("[...document.querySelectorAll('a[href], button')].filter(e => !(e.textContent.trim() || e.getAttribute('aria-label'))).length") == 0
        assert p.evaluate("[...document.querySelectorAll('img')].filter(e => !e.hasAttribute('alt')).length") == 0
        assert p.evaluate("document.querySelectorAll('h1').length") == 1
        for b in [x["id"] for x in DOC["builds"]]:                       # the page's own controls work beside the new sheet
            p.locator(f".ab-b[data-b={b}]").click()
            assert p.locator(f"#ab-p-{b}").is_visible() and p.evaluate(OVER) == [], b
        for s in ("nfl", "cs2", "nba"):
            p.locator(f"#bd-t-{s}").click()
            p.locator(f"#cd-t-{s}").click()
            assert p.locator(f"#bd-p-{s}").is_visible() and p.evaluate(OVER) == [] and p.evaluate(CUT) == [], s
        assert not p.errs and not p.bad
    finally:
        c.close()


def test_no_layout_shift(browser, home):  # noqa: F811
    for size in (PHONE, DESK):
        c = browser.new_context(viewport=size)
        p = c.new_page()
        p.add_init_script("window.__cls=0;new PerformanceObserver(l=>{for(const e of l.getEntries())if(!e.hadRecentInput)window.__cls+=e.value}).observe({type:'layout-shift',buffered:true})")
        try:
            p.goto(home + "/", wait_until="load")
            for y in range(0, p.evaluate("document.documentElement.scrollHeight"), 600):
                p.evaluate("y => window.scrollTo({top:y,behavior:'instant'})", y)
                p.wait_for_timeout(200)
            assert p.evaluate("window.__cls") < 0.02, size
        finally:
            c.close()


def test_late_fonts_keep_the_join_button_in_place(browser, home):  # noqa: F811
    """The first paint keeps the same headline and intro line counts, even with cold fonts."""
    c = browser.new_context(viewport=PHONE)
    try:
        p = c.new_page()
        waiting = []
        p.route("**/font/*.woff2", lambda route: waiting.append(route))
        p.goto(home + "/", wait_until="domcontentloaded")
        p.wait_for_function("document.fonts.status === 'loading' && document.querySelector('#hero-cta .btn')")
        widths = (320, 360, 375, 390, 414, 768, 820, 900, 1024, 1440)

        def positions():
            rows = {}
            for w in widths:
                p.set_viewport_size({"width": w, "height": 844})
                rows[w] = p.evaluate("""()=>['.hero h1','.hero-s','#hero-cta','#stage'].map(s=>{
                    const r=document.querySelector(s).getBoundingClientRect();
                    return [Math.round(r.top), Math.round(r.height)]})""")
            return rows

        before = positions()
        assert len(waiting) == 2
        for route in waiting:
            route.continue_()
        p.evaluate("document.fonts.ready")
        assert p.evaluate("document.fonts.check('800 42px Manrope') && document.fonts.check('16px Inter')")
        after = positions()
        for w in widths:
            for old, new in zip(before[w], after[w]):
                assert abs(old[0] - new[0]) <= 2 and abs(old[1] - new[1]) <= 2, (w, before[w], after[w])
    finally:
        c.close()
