"""The third-pass landing in a real browser: nothing scrolls sideways at 268, 320, 390, 768 and 1440 px; the board, Auto-build, player-card and
sports controls work by pointer and by keyboard; the phone tour never shows two screens at once; with reduced motion or no script
every section is its finished frame; nothing third-party is requested. Fixture reviews only."""
import copy
import threading
from http.server import ThreadingHTTPServer
from urllib.parse import urlparse

import pytest

import landing_multi3
import landing_v3
import seo
import server
from tests.test_landing_multi import _flags
from tests.test_landing_multi3 import DOC, everything_on
from tests.test_landing_v3 import REVIEWS, board, seed, srv  # noqa: F401

sync_api = pytest.importorskip("playwright.sync_api")
PHONE, DESK = {"width": 390, "height": 844}, {"width": 1440, "height": 900}


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except sync_api.Error as e:
            pytest.skip(f"chromium missing: {e}")
        yield b
        b.close()


@pytest.fixture
def base(srv, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO", "SCOUT_LANDING_AD"):
        monkeypatch.delenv(k, raising=False)
    for k in ("SCOUT_SOCCER_ENABLED", "SCOUT_TENNIS_ENABLED"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setenv("SCOUT_LANDING_1223", "0")                     # the round of 2026-12-23: tests/test_landing_1223_browser.py
    monkeypatch.setenv("SCOUT_HOME_HERO", "0")                        # this pass's own hero; the centred one: tests/test_home_hero_browser_1222.py
    _flags(monkeypatch, SCOUT_LANDING_MULTI2="1", SCOUT_LANDING_MULTI3="1")
    everything_on(monkeypatch)                                        # the longest page: every sport tab the page can name
    seed(srv, monkeypatch, board())
    landing_v3.reset()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    landing_v3.reset()


def open_(browser, base, size, **kw):
    c = browser.new_context(viewport=size, **kw)
    p = c.new_page()
    p.errs, p.hosts, p.bad = [], set(), []
    p.on("pageerror", lambda e: p.errs.append(str(e)))
    p.on("console", lambda m: p.errs.append(m.text) if m.type in ("error", "warning") else None)
    p.on("request", lambda r: p.hosts.add(urlparse(r.url).hostname))
    p.on("response", lambda r: p.bad.append((r.url, r.status)) if r.status >= 400 else None)
    p.goto(base + "/", wait_until="load")
    return c, p


OVER = """() => { const vw = document.documentElement.clientWidth, out = [];
  for (const e of document.querySelectorAll('body *')) {
    const r = e.getBoundingClientRect(); if (!r.width || (r.right <= vw + 1 && r.left >= -1)) continue;
    let q = e.parentElement, clipped = false;
    while (q && q !== document.body) { if (getComputedStyle(q).overflowX !== 'visible') { clipped = true; break; } q = q.parentElement; }
    if (!clipped && getComputedStyle(e).position !== 'fixed') out.push(e.tagName + '.' + e.className);
  } return out; }"""
# text cut off inside the cards a visitor reads (an ellipsis or a hidden overflow)
CUT = """() => [...document.querySelectorAll('.rw *, .cd *, .leg b, .ab-b *, .gap *, .chk *, .pk-c *, .why td, .pf li *')].filter(e =>
  e.children.length === 0 && e.offsetParent && e.textContent.trim() && e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline').map(e => e.className + ':' + e.textContent.slice(0, 30))"""


@pytest.mark.parametrize("w", [268, 320, 390, 768, 1440])
def test_nothing_scrolls_or_is_cut_off_sideways(browser, base, w):
    c, p = open_(browser, base, {"width": w, "height": 844}, reduced_motion="reduce")
    try:
        for s in ("nba", "nfl", "cs2"):
            p.locator(f"#bd-t-{s}").click()
            p.locator(f"#cd-t-{s}").click()
            assert p.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]") == [w, w]
            assert p.evaluate(OVER) == [], (w, s)
            if w >= 390:
                assert p.evaluate(CUT) == [], (w, s)
        for b in [x["id"] for x in DOC["builds"]]:
            p.locator(f".ab-b[data-b={b}]").click()
            assert p.evaluate(OVER) == [], (w, b)
        assert not p.errs and not p.bad, (p.errs, p.bad)
        assert p.hosts == {"127.0.0.1"}                              # fonts and pictures are our own files
    finally:
        c.close()


PROOF = """() => { const q = s => document.querySelector(s), r = e => e.getBoundingClientRect(), pill = q('.hero-t .pill');
  const seen = [...pill.children].find(e => e.tagName === 'SPAN' && !e.classList.contains('sr-only') && !e.classList.contains('star'));
  const rg = document.createRange(); rg.selectNodeContents(seen);          // the span is a flex item (one box however it wraps): count text rows
  const tops = [...rg.getClientRects()].filter(x => x.width).map(x => x.top).sort((a, b) => a - b);
  const m = q('#members .rv-m'), src = q('#members .rv-src'), ft = q('.foot .foot-src'), to = pill.getAttribute('href');
  return {text: seen.textContent, lines: tops.filter((t, i) => !i || t - tops[i - 1] > 6).length, h: r(pill).height, right: r(pill).right, slack: r(pill).width - r(seen).width,
          vw: document.documentElement.clientWidth, sw: document.documentElement.scrollWidth, h1: r(q('.hero h1')).top, cta: r(q('#hero-cta')).top,
          ctaB: r(q('#hero-cta')).bottom, row: m ? [...m.children].map(e => Math.round(r(e).top + r(e).height / 2)) : [],
          link: m ? r(m.querySelector('a')).height : 0, src: src ? [r(src).left, r(src).right, src.scrollWidth - src.clientWidth] : null,
          to: to, there: to && to[0] === '#' ? document.querySelectorAll(to).length : -1,
          foot: ft ? [r(ft).left, r(ft).right, ft.scrollWidth - ft.clientWidth, ft.textContent, ft.id, parseFloat(getComputedStyle(ft).fontSize)] : null}; }"""


def proof(browser, base, w):
    c, p = open_(browser, base, {"width": w, "height": 844}, reduced_motion="reduce")
    try:
        assert not p.errs and not p.bad, (p.errs, p.bad)
        got = p.evaluate(PROOF)
        got["over"] = p.evaluate(OVER)
        return got
    finally:
        c.close()


@pytest.mark.parametrize("w", [268, 320, 360, 390, 1440])
def test_rating_line_fits_and_moves_nothing(browser, base, monkeypatch, w):
    """home-proof-1222: the Whop rating line says "reviews on Whop" in the text a visitor sees. It is one line from 360 px
    up and takes two lines on a narrower phone, inside the same 44 px, so the headline and the Join button sit exactly where they
    do with the switch off (the page of before). The reviews head keeps its link and buttons on one row; its dated source line
    stays inside the page."""
    monkeypatch.delenv("SCOUT_HOME_WHOP_PROOF", raising=False)
    on = proof(browser, base, w)
    monkeypatch.setenv("SCOUT_HOME_WHOP_PROOF", "0")
    off = proof(browser, base, w)
    assert on["text"].endswith(" reviews on Whop") and off["text"].endswith("member reviews")
    assert on["lines"] == (1 if w >= 360 else 2) and off["lines"] == 1
    assert on["h"] == off["h"] == 44 and on["right"] <= on["vw"] - 18 and on["sw"] == on["vw"] == w and on["over"] == []
    assert on["slack"] <= 48                                            # two lines or one, the arrow stays beside the words
    assert (on["h1"], on["cta"], on["ctaB"]) == (off["h1"], off["cta"], off["ctaB"])
    assert max(on["row"]) - min(on["row"]) <= 1 and on["link"] >= 43.5 and len(on["row"]) == 2
    assert on["src"] and on["src"][0] >= 18 and on["src"][1] <= w - 18 and on["src"][2] <= 0 and off["src"] is None
    assert on["to"] == "#members" and on["there"] == 1 and on["foot"] is None and off["foot"] is None     # dated in the section, said once


@pytest.mark.parametrize("w", [268, 320, 390, 1440])
def test_rating_line_with_no_reviews_section_opens_its_dated_source(browser, base, srv, monkeypatch, w):  # noqa: F811
    """A page with no reviews section (no featured review yet, or the page built before the reviews are read) still prints the
    Whop figure, so its footer carries the day it was read and whose rating it is, and the hero line opens that line."""
    doc = copy.deepcopy(REVIEWS)
    doc["reviews"] = []
    seed(srv, monkeypatch, None, rv=doc, recs=False)
    landing_v3.reset()
    monkeypatch.delenv("SCOUT_HOME_WHOP_PROOF", raising=False)
    on = proof(browser, base, w)
    avg, n, day = seo.WHOP_RATING
    assert on["text"] == f"{avg} · {n} reviews on Whop" and on["lines"] == (1 if w >= 360 else 2) and on["h"] == 44 and on["slack"] <= 48
    assert on["src"] is None and on["row"] == [] and on["to"] == "#rating-source" and on["there"] == 1
    left, right, cut, said, ident, size = on["foot"]
    assert ident == "rating-source" and left >= 18 and right <= w - 18 and cut <= 0 and size >= 14
    assert " ".join(said.split()) == f"★ {avg} out of 5 from {n} reviews on Whop, read {day}. {landing_multi3.PROOF_FOR}"
    assert on["sw"] == on["vw"] == w and on["over"] == []
    monkeypatch.setenv("SCOUT_HOME_WHOP_PROOF", "0")                    # the page of before prints no Whop line and no footer source
    off = proof(browser, base, w)
    assert off["foot"] is None and off["to"] == "/reviews" and off["text"].endswith("member reviews")


def test_phone_page_is_a_quarter_shorter_than_the_page_it_replaces(browser, base):
    c, p = open_(browser, base, PHONE)
    try:
        p.wait_for_timeout(500)
        assert p.evaluate("document.documentElement.scrollHeight") <= 9750      # 12,882 px before (real reviews)
    finally:
        c.close()


def test_touch_targets_and_names(browser, base):
    c, p = open_(browser, base, PHONE, reduced_motion="reduce")
    try:
        small = p.evaluate("""() => [...document.querySelectorAll('a[href], button')].filter(e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
            return r.width > 0 && s.visibility !== 'hidden' && !e.closest('.skip') && !e.classList.contains('skip') && r.height < 43.5; }).map(e => [e.textContent.trim().slice(0, 30), e.getBoundingClientRect().height])""")
        assert small == []
        assert p.evaluate("[...document.querySelectorAll('a[href], button')].filter(e => !(e.textContent.trim() || e.getAttribute('aria-label'))).length") == 0
        assert p.evaluate("[...document.querySelectorAll('img')].filter(e => !e.hasAttribute('alt')).length") == 0
        assert p.evaluate("document.querySelectorAll('h1').length") == 1
    finally:
        c.close()


def test_auto_build_assembles_each_slip_and_ends_complete(browser, base):
    c, p = open_(browser, base, DESK)
    try:
        sec = p.locator("#auto-build")
        assert sec.locator(".ab-p:not([hidden])").count() == 1 and p.locator("#ab-p-corr").is_visible()
        for b in DOC["builds"]:
            t = p.locator(f'.ab-b[data-b={b["id"]}]')
            t.click()
            panel = p.locator(f'#ab-p-{b["id"]}')
            assert t.get_attribute("aria-pressed") == "true" and sec.locator(".ab-p:not([hidden])").count() == 1 and panel.is_visible()
            if b.get("legs"):
                assert "run" in panel.get_attribute("class")          # it assembles
                p.wait_for_function("id => !document.getElementById(id).classList.contains('run')", arg=f'ab-p-{b["id"]}', timeout=8000)
                assert panel.locator(".leg").count() == len(b["legs"])
                assert p.evaluate("id => [...document.querySelectorAll('#' + id + ' .leg, #' + id + ' .ab-why')].every(e => getComputedStyle(e).opacity === '1')", f'ab-p-{b["id"]}')
                assert panel.locator("[data-n]").all_inner_texts() == [f"{b['seen']:,}", f"{b['fit']:,}", str(len(b["legs"]))]
        # keyboard: the builds are buttons, Enter picks one; leaving mid-way for another build leaves nothing half drawn
        p.locator(".ab-b[data-b=corr]").focus()
        p.keyboard.press("Enter")
        p.wait_for_timeout(300)
        p.locator(".ab-b[data-b=top]").press("Space")
        p.wait_for_timeout(4500)
        assert p.locator(".ab-p.run").count() == 0 and not p.errs
    finally:
        c.close()


def test_phone_tour_shows_one_screen_at_a_time(browser, base):
    c, p = open_(browser, base, PHONE)
    try:
        p.evaluate("document.querySelector('#tour').scrollIntoView({block:'center',behavior:'instant'})")
        p.evaluate("""() => { window.__s = { max: 0, seen: new Set(), navs: 0 }; const t = document.querySelector('#tour');
            (function f() { const on = [...t.querySelectorAll('.tr-s')].filter(e => getComputedStyle(e).visibility === 'visible'); window.__s.max = Math.max(window.__s.max, on.length);
              on.forEach(e => window.__s.seen.add(e.dataset.s)); window.__s.navs = Math.max(window.__s.navs, [...t.querySelectorAll('.tr-nav')].filter(e => !e.hidden).length); requestAnimationFrame(f); })(); }""")
        p.wait_for_function("window.__s.seen.size === 4", timeout=40000)
        assert p.evaluate("[window.__s.max, window.__s.navs]") == [1, 1]
        p.locator(".tr-c [data-s='2']").click()                       # a picked screen stays, and the tour is paused
        assert p.locator(".tr-p").get_attribute("aria-label") == "Play the tour"
        p.wait_for_timeout(700)
        assert p.evaluate("document.querySelector('.tr-s.on').dataset.s") == "2"
        assert p.evaluate("document.querySelector('.tr-s.on img').naturalWidth") > 0
        assert not p.errs and not p.bad
    finally:
        c.close()


def test_board_card_and_sports_controls(browser, base):
    c, p = open_(browser, base, PHONE, reduced_motion="reduce")
    try:
        rows = p.locator("#bd-p-nba .rw")
        assert sum(rows.nth(i).is_visible() for i in range(rows.count())) == 3
        more = p.locator("#bd-p-nba .bd-more")
        more.click()
        assert all(rows.nth(i).is_visible() for i in range(rows.count())) and more.get_attribute("aria-expanded") == "true"
        more.click()
        assert sum(rows.nth(i).is_visible() for i in range(rows.count())) == 3
        p.locator("#bd-t-nba").press("ArrowRight")
        assert p.locator("#bd-p-nfl").is_visible() and not p.locator("#bd-p-nba").is_visible() and p.evaluate("document.activeElement.id") == "bd-t-nfl"
        card = p.locator("#cd-p-nba")
        r = DOC["cards"]["nba"]
        for n in (5, 20, 10):
            card.locator(f'[data-w="{n}"]').first.click() if n != 10 else card.locator('.cd-ws [data-w="10"]').click()
            bars = card.locator(".cd-bars li")
            assert sum(bars.nth(i).is_visible() for i in range(bars.count())) == n
            h = r["hist"][f"l{n}"]
            assert card.locator(".cd-say").inner_text() == f'{h[r["side"]]} of {h["n"]}'
        p.locator("#cd-t-cs2").click()
        for j, v in enumerate(DOC["cards"]["cs2"]["duo"]["rivals"]):
            p.locator(f'.vs-c [data-v="{j}"]').click()
            assert p.locator(".vs:not([hidden])").count() == 1 and v["name"] in p.locator(f"#cd-v-{j}").inner_text()
        p.locator("#sp-t-nba").press("End")
        assert p.locator("#sp .sp-panel:not([hidden])").count() == 1 and not p.locator("#sp-p-nba").is_visible()
        box = p.evaluate("document.activeElement.getBoundingClientRect().toJSON()")
        assert box["left"] >= 0 and box["right"] <= 390                # the strip follows the picked sport
        q = p.locator("#q13")
        q.click()
        assert p.locator("#a13").is_visible() and q.get_attribute("aria-expanded") == "true"
        assert p.locator('#acc button[aria-expanded="true"]').count() == 1
        assert not p.errs
    finally:
        c.close()


def test_join_bar_shows_after_the_hero_and_never_over_the_plans(browser, base):
    c, p = open_(browser, base, PHONE)
    try:
        shown = "document.querySelector('#dock').classList.contains('show')"
        assert not p.evaluate(shown)
        p.evaluate("document.querySelector('#board').scrollIntoView({behavior:'instant'})")
        p.wait_for_function(shown)
        for s in ("#plans", "#final", "#foot"):
            p.evaluate("s => document.querySelector(s).scrollIntoView({behavior:'instant'})", s)
            p.wait_for_function("!" + shown)
    finally:
        c.close()


@pytest.mark.parametrize("kw", [{"reduced_motion": "reduce"}, {"java_script_enabled": False}], ids=["reduced-motion", "no-script"])
def test_still_page_is_complete(browser, base, kw):
    c, p = open_(browser, base, PHONE, **kw)
    try:
        assert p.locator("#ab-p-corr .leg").count() == 3 and p.locator("#ab-p-corr .ab-why").is_visible()
        assert p.locator("#ab-p-corr .leg").first.is_visible() and "116" in p.locator("#ab-p-corr .ab-fn").inner_text()
        if "reduced_motion" in kw:
            p.locator(".ab-b[data-b=top]").click()
            assert p.locator(".ab-p.run").count() == 0 and p.locator("#ab-p-top .leg").first.is_visible()
            p.wait_for_timeout(400)
            assert p.evaluate("document.getAnimations().filter(a => a.playState === 'running').length") == 0
        else:                                                        # without script every panel is open and no dead control shows
            for sel in ("#bd-p-cs2", "#cd-p-cs2", "#ab-p-mixed", "#sp-p-nfl", "#a13", "#cd-v-4"):
                assert p.locator(sel).is_visible(), sel
            assert p.locator(".rw").count() == sum(1 for i in range(p.locator(".rw").count()) if p.locator(".rw").nth(i).is_visible())
            for sel in (".tabs", ".bd-more", ".tr-c", ".rv-b", ".sp-tabs"):
                assert not p.locator(sel).first.is_visible(), sel
    finally:
        c.close()


def test_no_layout_shift_while_it_loads_and_plays(browser, base):
    for size in (PHONE, DESK):
        c = browser.new_context(viewport=size)
        p = c.new_page()
        p.add_init_script("window.__cls=0;new PerformanceObserver(l=>{for(const e of l.getEntries())if(!e.hadRecentInput)window.__cls+=e.value}).observe({type:'layout-shift',buffered:true})")
        try:
            p.goto(base + "/", wait_until="load")
            for y in range(0, p.evaluate("document.documentElement.scrollHeight"), 600):
                p.evaluate("y => window.scrollTo({top:y,behavior:'instant'})", y)
                p.wait_for_timeout(250)
            assert p.evaluate("window.__cls") < 0.05, size
        finally:
            c.close()


def test_the_module_is_the_one_on_screen(base):
    assert landing_v3.multi3_enabled() and landing_multi3.ready()
