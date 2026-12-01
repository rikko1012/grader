"""The 2026-12-01 landing upgrade pass (landing_v3.pro_enabled, owner: "Perfect the landing page"; references PickFinder, SharpStack,
OddsJam): a centred hero over the same interactive window, a fact strip, the feature sections without the repeated board, a tools
grid, a per-sport switcher, a by-hand comparison, pricing and FAQ copy fixes.

- on by default with the hero; SCOUT_LANDING_PRO=0 serves the prior story page: the template with the upgrade's blocks taken out
  is the prior template byte for byte (its pinned hash), and the page then carries none of the upgrade's markup, styles or script;
- one self-contained response (nothing fetched, no image), unique ids, every in-page link has its section, every Join button opens
  the Monthly checkout, no placeholder left;
- copy: none of the landing's banned words or avoided phrases ("hit rate", "guarantee", ...), no result / income / user-count
  claim, no free trial, no sportsbook or competitor name;
- the sports switcher lists only the sports that are on; the rating chip and fact appear only with a published average;
- in a real browser at 320 / 390 / 768 / 1440: no horizontal scroll, no page error, no request beyond the page itself, the tabs work
  by click and keyboard, reduced motion shows everything at once, the line section carries the full board."""
import hashlib
import re

import pytest

import landing_v3
from tests.test_landing_story import Structure, render
from tests.test_landing_v3 import JOIN, REVIEWS, board, seed, srv, wait_builder  # noqa: F401
from tests.test_landing_words import hits, inline_js, strip_js_comments, words

ROOT = landing_v3.ROOT
PRIOR_TEMPLATE = "cf1620c4ae274693"       # web/v3/landing-story.html before the upgrade pass (tests/test_landing_demo.py pinned it)
SECTIONS = ("experience", "inside", "f-card", "f-maps", "f-lines", "f-slip", "tools", "sports", "why", "members", "pricing", "plans",
            "faq", "final")
# what the references print and this page never does: results, income, user counts, trials, sportsbooks, rivals
CLAIMS = re.compile(r"\bwin(s|ning|ners?)\b|you(.ll| will) win|\bprofit|guarantee|\$\s?\d+\s?k\b|\b\d[\d,]*\+\s*(?:bettors|members|users|books|leagues|sports|wins)|accura|\bhit rate of\b|free trial|\btrial\b|"
                    r"\bdiscord\b|fanduel|draftkings|betrivers|pickfinder|oddsjam|sharpstack|competitor|sportsbook|arbitrage|\bmiddles?\b", re.I)


@pytest.fixture
def page(srv, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO", "SCOUT_LANDING_AD"):
        monkeypatch.delenv(k, raising=False)
    seed(srv, monkeypatch, board())
    landing_v3.reset()
    yield srv
    wait_builder()
    landing_v3.reset()


def visible(s):
    s = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", s)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))


def test_on_by_default_and_needs_the_hero(monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_STORY", "1")
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO"):
        monkeypatch.delenv(k, raising=False)
    assert landing_v3.pro_enabled()
    for off in ("0", "false", "off"):
        monkeypatch.setenv("SCOUT_LANDING_PRO", off)
        assert not landing_v3.pro_enabled()
    monkeypatch.delenv("SCOUT_LANDING_PRO", raising=False)
    monkeypatch.setenv("SCOUT_LANDING_HERO", "0")
    assert not landing_v3.pro_enabled()                    # the centred head is the hero's: no hero, no upgrade pass
    monkeypatch.delenv("SCOUT_LANDING_HERO", raising=False)
    monkeypatch.setenv("SCOUT_LANDING_STORY", "0")
    assert not landing_v3.pro_enabled()


def test_the_template_without_the_upgrade_blocks_is_the_prior_template():
    s = (ROOT / "web/v3/landing-story.html").read_bytes().replace(b"\r\n", b"\n").decode("utf-8")
    s = re.sub(r"(?s)<!--if:PRO-->.*?<!--/if:PRO-->", "", s)
    s = re.sub(r"(?s)<!--if:NOPRO-->(.*?)<!--/if:NOPRO-->", r"\1", s)
    assert hashlib.sha256(s.encode("utf-8")).hexdigest()[:16] == PRIOR_TEMPLATE


def test_off_serves_the_prior_page(page, monkeypatch):
    monkeypatch.setenv("SCOUT_LANDING_PRO", "0")
    landing_v3.reset()
    s = render(page); doc = Structure(); doc.feed(s)
    assert 'class="hx-page"' in s and "Every player prop.<br><span>One board.</span>" in s and "f-board" in doc.ids
    assert "body.pro" not in s and "pro-" not in s and 'id="sp"' not in s and 'id="tools"' not in s and 'id="why"' not in s
    assert "One plan. Every sport." in s and "Five tools. One board." in s
    assert "{{" not in s and "<!--if:" not in s and "<!--/if:" not in s


def test_structure_is_one_complete_response(page):
    s = render(page); doc = Structure(); doc.feed(s)
    assert 'class="hx-page pro"' in s
    assert len(doc.ids) == len(set(doc.ids))
    assert all(i in doc.ids for i in SECTIONS + ("hx", "signin-error", "fx-card", "fx-maps", "fx-lines", "fx-slip", "sp", "acc"))
    assert "f-board" not in doc.ids and "fx-board" not in doc.ids          # the hero is the board; the line section shows it in full
    assert not doc.images and not doc.scripts                              # nothing fetched: one response
    assert all(h[1:] in doc.ids for h in doc.links if h.startswith("#")), [h for h in doc.links if h.startswith("#") and h[1:] not in doc.ids]
    assert "{{" not in s and "<!--if:" not in s and "<!--/if:" not in s
    # nav, hero, the slip section, the comparison, final, dock + the demo's own data-join: all the Monthly checkout
    assert s.count(JOIN.replace("&", "&amp;")) >= 8
    assert s.count("<h1") == 1 and "Every player prop, graded" in s and "before you lock it in." in s
    assert "One membership. Every sport." in s and "One plan." not in s
    assert "Frequently asked questions" in s and "Why <span translate=\"no\">Prop Grader</span> stands apart." in s


def test_copy_has_no_banned_word_and_no_claim(page):
    b = landing_v3.build(page, JOIN, fetch=False)
    assert hits(words(b)) == []
    assert hits(strip_js_comments(inline_js(b))) == []
    t = visible(b.decode("utf-8"))
    # the member reviews are members' own words (their own filter: landing_v3._MONEY); everything else is the page's copy
    own = t.replace(visible(re.search(r'(?s)<ul class="review-track">.*?</ul>', b.decode("utf-8")).group(0)), " ")
    assert not CLAIMS.search(own), CLAIMS.search(own)
    # the phrases the story page has always kept out of its own copy (tests/test_landing_hero.py, test_landing_features.py)
    assert not re.search(r"hit rate|guarantee|lock of|sure thing|most accurate", own, re.I)
    # a Lean row has no letter: the page never says every line gets one
    assert "letter grade or Lean" in own and not re.search(r"every (line|prop) gets[^.]*letter", own, re.I)
    js = (ROOT / "web/v3/landing-pro.js").read_text(encoding="utf-8")
    css = (ROOT / "web/v3/landing-pro.css").read_text(encoding="utf-8")
    assert not re.search(r"\bfetch\(|XMLHttpRequest|/api/|localStorage|sessionStorage|document\.cookie", js)
    assert "prefers-reduced-motion" in js and "prefers-reduced-motion" in css
    # every rule of the sheet is scoped to the upgraded page (keyframes and their steps aside)
    rules = re.sub(r"(?s)/\*.*?\*/", "", css)
    rules = re.sub(r"(?s)@keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", rules)
    sels = [x.strip() for x in re.findall(r"(?:^|[{}])\s*([^{}@]+?)\s*\{", rules)]
    assert sels and all("body.pro" in part for sel in sels for part in sel.split(",")), [s for s in sels if "body.pro" not in s][:5]


def test_sports_switcher_lists_only_the_sports_that_are_on(page, monkeypatch):
    monkeypatch.setattr(landing_v3, "sports_on", lambda: ["cs2", "nba"])
    landing_v3.reset()
    s = render(page)
    assert re.findall(r'id="sp-t-([a-z0-9]+)"', s) == ["cs2", "nba"] and re.findall(r'id="sp-p-([a-z0-9]+)"', s) == ["cs2", "nba"]
    assert s.count('aria-selected="true"') >= 1 and 'id="sp-p-nba" aria-labelledby="sp-t-nba" data-sp="nba" tabindex="0" hidden' in s
    assert "<span>Covering</span><b>2</b>" in s and "One membership covers CS2 and NBA." in s
    assert "Tennis" not in visible(re.search(r'(?s)<section class="pro-sec pro-sp".*?</section>', s).group(0))
    # every sport that can be switched on has its facts, and they are facts only: no digit beyond a map / set number or a stat name
    for key, (blurb, markets, adds) in landing_v3.PRO_SPORTS.items():
        assert key in landing_v3.LONG and markets and len(adds) == 3
        assert not re.search(r"\d\s?%|\$", " ".join((blurb,) + markets + adds))


def test_rating_shows_only_with_a_published_average(page, monkeypatch):
    s = render(page)
    assert 'class="pro-pill"' in s and "<span>Rated</span>" in s and "4.8" in s
    few = dict(REVIEWS, summary=dict(REVIEWS["summary"], count=4))          # under ten reviews: no average is shown anywhere
    seed(page, monkeypatch, board(), rv=few)
    landing_v3.reset()
    s = render(page)
    assert 'class="pro-pill"' not in s and "<span>Rated</span>" not in s
    assert s.count("<li><span>") == 3                                       # the fact strip keeps its three product facts


def test_request_path_serves_one_built_object(page, monkeypatch):
    monkeypatch.setattr(landing_v3, "_kick", lambda *a: None)
    a = landing_v3.page(page, JOIN)
    assert landing_v3.page(page, JOIN) is a and b'class="hx-page pro"' in a


def test_700_signed_out_visitors_get_one_body_and_one_etag(page, monkeypatch):
    """The upgraded page keeps the capacity rule: one prebuilt body, one ETag, gzip once, a 304 for a repeat visit."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from http.server import ThreadingHTTPServer

    import server
    from tests.test_landing_v3 import get
    monkeypatch.setattr(ThreadingHTTPServer, "request_queue_size", 2048)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        want = get(port, "/")[2]
        assert b'class="hx-page pro"' in want and b'id="sports"' in want
        wait_builder()

        def one(_):
            for attempt in range(3):
                try:
                    return get(port, "/", {"Accept-Encoding": "gzip"})
                except OSError:
                    time.sleep(0.2 * (attempt + 1))
            return get(port, "/", {"Accept-Encoding": "gzip"})

        with ThreadPoolExecutor(max_workers=700) as pool:
            out = list(pool.map(one, range(700)))
        assert all(st == 200 for st, _h, _b in out)
        assert len({b for _s, _h, b in out}) == 1 and len({h["etag"] for _s, h, _b in out}) == 1
        assert out[0][1].get("content-encoding") == "gzip" and len(out[0][2]) < 110_000       # the whole page, compressed
        st, _h, _b = get(port, "/", {"If-None-Match": out[0][1]["etag"], "Accept-Encoding": "gzip"})
        assert st == 304
    finally:
        httpd.shutdown(); httpd.server_close()


# ---- in a real browser ----
from tests.test_upgrade_browser import browser  # noqa: E402,F401


@pytest.fixture
def live(page):
    import threading
    from http.server import ThreadingHTTPServer
    import server
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/"
    httpd.shutdown(); httpd.server_close()


def open_(browser, url, size, motion="reduce"):
    c = browser.new_context(viewport={"width": size[0], "height": size[1]}, reduced_motion=motion, color_scheme="dark")
    c.route("https://fonts.*/**", lambda r: r.abort())
    p = c.new_page()
    p.errs, p.reqs = [], []
    p.on("pageerror", lambda e: p.errs.append(str(e)))
    p.on("console", lambda m: p.errs.append(m.text) if m.type == "error" and "ERR_FAILED" not in m.text else None)
    p.on("request", lambda r: p.reqs.append((r.resource_type, r.url)))
    p.goto(url, wait_until="load")
    # reduced motion paints every stage's finished frame at once; with motion a stage plays when it scrolls into view
    p.wait_for_selector("#fx-slip .fx-legs li" if motion == "reduce" else "#hx .hx-row")
    return c, p


@pytest.mark.parametrize("size", [(320, 640), (390, 844), (768, 1024), (1440, 900)], ids=lambda s: str(s[0]))
def test_page_fits_and_every_new_block_shows(browser, live, size):
    c, p = open_(browser, live, size)
    try:
        assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        assert p.evaluate("document.body.classList.contains('pro')")
        # nothing but the page itself is requested (fonts are blocked here; in production they are the one stylesheet link)
        assert [r for r in p.reqs if r[0] in ("fetch", "xhr", "image", "script")] == []
        # reduced motion: every revealed block is fully shown
        assert p.evaluate("""[...document.querySelectorAll('.pro-rv, .tl-grid > li')].every(e => { const cs = getComputedStyle(e);
            return cs.opacity === '1' && (cs.transform === 'none' || cs.transform === 'matrix(1, 0, 0, 1, 0, 0)'); })""")
        # the head: one centred statement, the Join button on the first screen, the product window after it
        h1 = p.locator("h1").bounding_box(); go = p.locator(".real-actions .hx-go").bounding_box(); win = p.locator("#hx").bounding_box()
        assert abs((h1["x"] + h1["width"] / 2) - size[0] / 2) < 3
        assert go["y"] + go["height"] < size[1] and go["height"] >= 48 and win["y"] > go["y"] + go["height"]
        # no text is cut off sideways in the new blocks, and no two tool tiles overlap
        assert p.evaluate("""[...document.querySelectorAll('.pro-facts li, .tl-grid li, .sp-panel:not([hidden]) *, .why-t th, .why-t td, .pro-hd *')]
            .every(e => e.scrollWidth <= e.clientWidth + 1 || getComputedStyle(e).display === 'inline')""")
        boxes = p.evaluate("[...document.querySelectorAll('.tl-grid li')].map(e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })")
        assert len(boxes) == 8
        for i, a in enumerate(boxes):
            for b in boxes[i + 1:]:
                assert a[2] <= b[0] + 1 or b[2] <= a[0] + 1 or a[3] <= b[1] + 1 or b[3] <= a[1] + 1, (a, b)
        # the comparison keeps all eight rows readable, the Prop Grader answer visible in each
        assert p.locator(".why-t tbody tr").count() == 8
        assert p.evaluate("[...document.querySelectorAll('.why-t td.pg')].every(e => e.getBoundingClientRect().width > 120 && e.innerText.trim().length > 8)")
        # plans: three link cards, tall enough to tap
        cards = p.locator("#plans a.pk-c")
        assert cards.count() == 3 and all(cards.nth(i).bounding_box()["height"] >= 44 for i in range(3))
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(320, 640), (390, 844), (768, 1024), (1024, 768), (1440, 900)], ids=lambda s: str(s[0]))
def test_new_blocks_survive_a_wide_fallback_font(browser, live, size):
    """When the web font does not load the page falls back to whatever the device has; on Linux that is a much wider face (the
    first CI run cut "L5 · L10 · L20" in the fact strip at 320, 390 and 768). Every glyph forced to monospace - wider than any
    fallback - still leaves no text cut off in the new blocks and no horizontal scroll."""
    c, p = open_(browser, live, size)
    try:
        p.add_style_tag(content="*{font-family:monospace!important}")
        p.wait_for_timeout(300)
        for tab in p.locator("#sp [role=tab]").all():
            tab.click()
            cut = p.evaluate("""sel => [...document.querySelectorAll(sel)]
                .filter(e => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline')
                .map(e => [e.tagName, String(e.className).slice(0, 20), e.textContent.trim().slice(0, 30), e.scrollWidth, e.clientWidth])""",
                             ".pro-facts li, .pro-facts li *, .tl-grid li, .tl-grid li *, .sp-panel:not([hidden]) *, .why-t th, .why-t td, "
                             ".pro-hd *, .pk-c, .pk-c *, .pro-pill, .pro-pill *, .faq-hd *, .real-heading > *, .fx-k, .why-cta *, .plan *")
            assert cut == [], cut
            assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(390, 844), (1440, 900)], ids=lambda s: str(s[0]))
def test_sports_tabs_work_by_click_and_keyboard(browser, live, size):
    c, p = open_(browser, live, size)
    try:
        tabs = p.locator("#sp [role=tab]")
        n = tabs.count()
        assert n >= 4 and p.locator("#sp [role=tabpanel]:not([hidden])").count() == 1
        for i in range(n):
            tabs.nth(i).click()
            key = tabs.nth(i).get_attribute("data-sp")
            assert tabs.nth(i).get_attribute("aria-selected") == "true" and p.locator("#sp [aria-selected=true]").count() == 1
            shown = p.locator("#sp [role=tabpanel]:not([hidden])")
            assert shown.count() == 1 and shown.get_attribute("id") == f"sp-p-{key}"
            assert shown.locator(".sp-mk li").count() >= 2 and shown.locator(".sp-side li").count() == 3
            assert tabs.nth(i).bounding_box()["height"] >= 40
            assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        tabs.nth(n - 1).focus()
        p.keyboard.press("ArrowRight")                                      # wraps to the first, focus follows the selection
        assert p.evaluate("document.activeElement.id") == tabs.nth(0).get_attribute("id")
        assert tabs.nth(0).get_attribute("aria-selected") == "true" and tabs.nth(n - 1).get_attribute("tabindex") == "-1"
        p.keyboard.press("End")
        assert tabs.nth(n - 1).get_attribute("aria-selected") == "true"
        p.keyboard.press("Home")
        assert tabs.nth(0).get_attribute("aria-selected") == "true"
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(390, 844), (1440, 900)], ids=lambda s: str(s[0]))
def test_demos_still_work_without_the_board_section(browser, live, size):
    """The feature script mounts each stage by id: with section 01 gone the other four still render their finished frames and
    answer clicks, and the line section is the full board (all six saved rows before a view is chosen)."""
    c, p = open_(browser, live, size)
    try:
        assert p.locator("#fx-board").count() == 0 and p.locator(".fx-sec").count() == 4
        assert p.locator("#fx-slip .fx-legs li[data-id]").count() == 3 and "6×" in p.inner_text("#fx-slip .fx-pay")
        assert p.locator("#fx-maps .fx-map[aria-pressed=true]").count() == 2 and "14.84" in p.inner_text("#fx-maps .fx-comb")
        p.click("#fx-card [data-tab=lines]"); p.click("#fx-card [data-book=ud]")
        assert "53.8%" in p.inner_text("#fx-card .fx-dp")
        assert p.locator("#fx-lines .fx-row:not([hidden])").count() == 5    # reduced motion ends on the "Lines differ" view
        p.click("#fx-lines .fx-vbtn"); p.click("#fx-lines [data-view=all]")
        assert p.locator("#fx-lines .fx-row:not([hidden])").count() == 6
        p.click("#fx-lines [data-app=pp]")
        assert "58.8%" in p.inner_text("#fx-lines .fx-row >> nth=0")
        # the hero window is the board: a row opens its card
        p.click("#hx .hx-pick >> nth=1")
        assert "JBOEN" in p.inner_text("#hx")
        assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        assert not p.errs, p.errs
    finally:
        c.close()


def test_motion_reveals_finish_and_nothing_stays_hidden(browser, live):
    c, p = open_(browser, live, (1440, 900), motion="no-preference")
    try:
        h = p.evaluate("document.documentElement.scrollHeight")
        for y in range(0, h, 500):
            p.evaluate(f"window.scrollTo(0, {y})"); p.wait_for_timeout(60)
        p.wait_for_timeout(1500)
        assert p.evaluate("[...document.querySelectorAll('.pro-rv')].every(e => e.classList.contains('seen'))")
        assert p.evaluate("[...document.querySelectorAll('.pro-rv, .tl-grid > li')].every(e => getComputedStyle(e).opacity === '1')")
        assert not p.errs, p.errs
    finally:
        c.close()
