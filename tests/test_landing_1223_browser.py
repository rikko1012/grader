"""landing-1223 in a real browser: / and /start with the round on. Fixture reviews only, this machine only."""
import re

import pytest

import landing_1223
import landing_multi3
import landing_v3
import seo
from tests.test_landing_multi3_browser import CUT, OVER, base, browser  # noqa: F401
from tests.test_landing_v3 import srv  # noqa: F401

SMALL = """() => [...document.querySelectorAll('a[href], button')].filter(e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
  return r.width > 0 && s.visibility !== 'hidden' && !e.classList.contains('skip') && !e.closest('.cmp') && r.height < 43.5; }).map(e => [e.textContent.trim().slice(0, 30), e.getBoundingClientRect().height])"""
TINY = """() => [...document.querySelectorAll('.steps *, .micro, .try a, .pk-go, .rv-big *, .rv-src, .dock *, .fin-act *')].filter(e => e.getBoundingClientRect().width && parseFloat(getComputedStyle(e).fontSize) < 11).length"""


def go(browser, url, size, **kw):  # noqa: F811
    c = browser.new_context(viewport=size, **kw)
    p = c.new_page()
    p.errs = []
    p.on("pageerror", lambda e: p.errs.append(str(e)))
    p.route("**/*", lambda r: r.continue_() if "//127.0.0.1" in r.request.url else r.abort())       # this machine only
    p.goto(url, wait_until="load")
    return c, p


@pytest.fixture
def site(base, monkeypatch):  # noqa: F811
    for k in (landing_1223.FLAG, "SCOUT_HOME_HERO", "SCOUT_START_V2", "SCOUT_START_PAGE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_SEO", "1")
    monkeypatch.setattr(seo, "_CACHE", {})
    landing_multi3._CACHE.clear()
    landing_v3.reset()
    yield base
    landing_multi3._CACHE.clear()


@pytest.mark.parametrize("path", ["/", "/start"])
@pytest.mark.parametrize("w", [320, 402, 768, 1024, 1180, 1440])
def test_nothing_is_cut_or_scrolls_sideways(browser, site, path, w):  # noqa: F811
    c, p = go(browser, site + path, {"width": w, "height": 800}, reduced_motion="reduce")
    try:
        p.wait_for_timeout(300)
        assert p.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
        assert p.evaluate(TINY) == 0
        if path == "/":
            assert p.evaluate(OVER) == [] and p.evaluate(CUT) == []
            left = p.evaluate("[document.querySelector('.review-track>li').getBoundingClientRect().left, document.querySelector('.bd').getBoundingClientRect().left]")
            assert abs(left[0] - left[1]) <= 1, left                    # the reviews stand on the page's own left edge
        if w < 768:
            assert p.evaluate(SMALL) == []
        assert not p.errs
    finally:
        c.close()


PAST = """e => { const b = e.getBoundingClientRect(), out = [];                        /* what stands past the panel or the screen, or is cut off */
  for (const x of e.querySelectorAll('*')) { const r = x.getBoundingClientRect(); if (!r.width || x.closest('svg') || x.matches('.arc')) continue;
    if (r.right > Math.min(b.right, innerWidth) + 1 || r.left < b.left - 1) out.push(x.tagName + '.' + x.className);
    if (!x.children.length && x.scrollWidth > x.clientWidth + 1 && getComputedStyle(x).display !== 'inline') out.push('cut ' + x.textContent); }
  return b.right > innerWidth ? ['the panel', ...out] : out; }"""

TIGHT = """e => [...e.querySelectorAll('.leg')].map(l => { const a = l.getBoundingClientRect(), t = l.querySelector('p').getBoundingClientRect();
  return Math.round(Math.min(t.top - a.top, a.bottom - t.bottom)); }).filter(gap => gap < 8)"""      # words that touch the edge of their row


@pytest.mark.parametrize("w", [320, 360, 402, 768])
def test_every_slip_and_player_card_stays_inside_the_screen(browser, site, w):  # noqa: F811
    c, p = go(browser, site + "/", {"width": w, "height": 800}, reduced_motion="reduce")
    try:
        for s in ("nba", "nfl", "cs2"):
            p.click(f"#cd-t-{s}")
            assert p.locator(f"#cd-p-{s}").evaluate(PAST) == [], s
        for b in p.evaluate("[...document.querySelectorAll('.ab-b')].map(x => x.dataset.b)"):
            p.click(f".ab-b[data-b={b}]")
            assert p.locator(f".ab-b[data-b={b}]").evaluate(PAST) == [] and p.locator(f"#ab-p-{b}").evaluate(PAST) == [], b
            assert p.locator(f"#ab-p-{b}").evaluate(TIGHT) == [], b
        assert not p.errs
    finally:
        c.close()


@pytest.mark.parametrize("path,row", [("/", .135), ("/start", .135)])
def test_the_first_line_and_its_chance_are_in_the_first_screen(browser, site, path, row):  # noqa: F811
    c, p = go(browser, site + path, {"width": 402, "height": 700}, reduced_motion="reduce")
    try:
        r = p.evaluate("(() => { const r = document.querySelector('#vid-box').getBoundingClientRect(); return [r.top, r.height]; })()")
        assert r[0] + r[1] * row < 700, r
    finally:
        c.close()


@pytest.mark.parametrize("path", ["/", "/start"])
def test_the_ads_tags_go_to_checkout_and_tour_and_the_phone_opens_the_tour(browser, site, path):  # noqa: F811
    c, p = go(browser, site + path + "?utm_source=meta&utm_campaign=d23&fbclid=abc&x=1", {"width": 402, "height": 700}, reduced_motion="reduce")
    try:
        links = p.evaluate("[...document.querySelectorAll('a[href*=\"whop.com/checkout/\"],a[href^=\"/tour\"]')].map(a => a.getAttribute('href'))")
        assert len(links) >= 6 and all(re.search(r"[?&]utm_source=meta&utm_campaign=d23$", u) and "fbclid" not in u and "x=1" not in u for u in links), links
        p.locator(".ph-open").click(position={"x": 100, "y": 60})
        p.wait_for_url("**/tour?utm_source=meta&utm_campaign=d23")
    finally:
        c.close()


def test_start_fetches_its_recording_only_after_the_page(browser, site):  # noqa: F811
    c, p = go(browser, site + "/start", {"width": 402, "height": 700})
    try:
        for _ in range(100):
            if p.evaluate("document.getElementById('vid-box').classList.contains('on')"):
                break
            p.wait_for_timeout(100)
        t = p.evaluate("""() => { const v = performance.getEntriesByType('resource').find(e => /board-first\\.[0-9a-f]+\\.(mp4|webm)/.test(e.name));
          return v && [v.startTime, performance.getEntriesByType('navigation')[0].loadEventStart]; }""")
        assert t and t[0] >= t[1], t
    finally:
        c.close()
