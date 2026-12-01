"""Owner standing rule for every landing page a signed-out visitor can be served: no "stake", "units" (or the 0.5U / 0U unit
abbreviation), "+EV", "Bovada" or "record" wording, checked on the RENDERED page in a real browser - the demos build their rows in
script, so a check of the served bytes alone cannot see them (live 26c91813 showed "Stake 0.5U" on the story page's board and card
demos). Units are still shown to members inside the product; this rule is about the landing pages only.

Every variant: the story page (features + hero, features without the hero, the tabbed theatre), the SCOUT_LANDING_STORY=0 rollback,
the ad page (SCOUT_LANDING_AD=1), the classic page (SCOUT_UI_V3=0) and its UI_NEXT copy, and the classic page with the v3 overlay
(landing_v3_page's exception fallback). 390 and 1440 px, reduced motion (each demo paints its final frame), then the demo controls are
clicked through so every state they can show is read too. What is read: the text of every node outside script/style (collapsed
FAQ answers and noscript copy included), alt / title / aria-label / placeholder / meta content, the title and JSON data blocks.

Also the ad page's cosmetic fixes (2026-12-01): the review summary keeps its space after the dot, the plan cards fill the row at
desktop and stack at phone widths, and the last feature tab ends inside the tab bar. WORDS_SHOTS=<folder> keeps screenshots."""
import os
import re
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

import landing_v3
import server
from tests.test_landing_v3 import srv, seed, board, wait_builder, review  # noqa: F401
from tests.test_upgrade_browser import browser  # noqa: F401

SHOTS = Path(os.environ.get("WORDS_SHOTS") or "")
SIZES = [(390, 844), (1440, 900)]
RV = {"summary": {"count": 12, "average": 4.8}, "reviews": [
    review(1, "a", "The cards explain every lean and the map numbers are easy to read on my phone."),
    review(2, "b", "Love the stats and the breakdown on every player card."),
    review(3, "c", "The board design is clean and the reasons behind each prop are clear."),
]}
# (pattern, flags): the U abbreviation stays case-sensitive (a "5u" in a slug is not a unit); "EV" alone is the member nav's tab name
BANNED = ((r"\bstak(?:e|es|ed|ing)\b", re.I), (r"\bunits?\b", re.I), (r"\b\d+(?:\.\d+)?\s?U\b", 0), (r"\+\s?EV\b", re.I),
          (r"bovada", re.I), (r"\brecords?\b", re.I))

# (id, env): SCOUT_UI_V3, SCOUT_LANDING_STORY / _FEATURES / _HERO, SCOUT_LANDING_AD, UI_NEXT; "fallback" forces landing_v3.page to fail
VARIANTS = {
    "story": {"SCOUT_UI_V3": "1", "SCOUT_LANDING_STORY": "1", "SCOUT_LANDING_FEATURES": "1", "SCOUT_LANDING_HERO": "1"},
    # the same page without the 2026-12-01 upgrade pass (landing_v3.pro_enabled): the rollback SCOUT_LANDING_PRO=0 serves
    "story-prior": {"SCOUT_UI_V3": "1", "SCOUT_LANDING_STORY": "1", "SCOUT_LANDING_FEATURES": "1", "SCOUT_LANDING_HERO": "1",
                    "SCOUT_LANDING_PRO": "0"},
    "story-nohero": {"SCOUT_UI_V3": "1", "SCOUT_LANDING_STORY": "1", "SCOUT_LANDING_FEATURES": "1", "SCOUT_LANDING_HERO": "0"},
    "story-theatre": {"SCOUT_UI_V3": "1", "SCOUT_LANDING_STORY": "1", "SCOUT_LANDING_FEATURES": "0", "SCOUT_LANDING_HERO": "0"},
    "rollback": {"SCOUT_UI_V3": "1", "SCOUT_LANDING_STORY": "0"},
    "ad": {"SCOUT_UI_V3": "1", "SCOUT_LANDING_AD": "1"},
    "classic": {"SCOUT_UI_V3": "0", "UI_NEXT": "0"},
    "classic-next": {"SCOUT_UI_V3": "0", "UI_NEXT": "1"},
    "v3-fallback": {"SCOUT_UI_V3": "1", "SCOUT_LANDING_STORY": "1"},
}

# every word a visitor can be shown or read out: text nodes outside script/style (hidden, collapsed and noscript copy included),
# the attributes a screen reader or the browser shows, the title, and JSON blocks (JSON-LD, the ad page's saved example)
COLLECT = r"""() => {
  const out = [document.title];
  const tw = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_TEXT);
  for (let t; (t = tw.nextNode());) {
    const s = t.parentElement && t.parentElement.closest('script,style');
    if (s && !(s.tagName === 'SCRIPT' && /json/i.test(s.type || ''))) continue;
    out.push(t.data);
  }
  document.querySelectorAll('template').forEach(tp => out.push(tp.content.textContent));
  for (const e of document.querySelectorAll('*'))
    for (const a of ['alt', 'title', 'aria-label', 'aria-description', 'aria-roledescription', 'aria-valuetext', 'placeholder', 'content', 'data-tip'])
      { const v = e.getAttribute(a); if (v) out.push(v); }
  return out.join('\n');
}"""

# the demo controls whose states carry their own copy (story feature stages, the theatre tabs, the ad page's tabs and board)
CLICKS = ("#fx-board [data-app='pp']", "#fx-board [data-app='ud']", "#fx-board .fx-add",
          "#fx-card [data-tab='lines']", "#fx-card [data-book='ud']", "#fx-card .fx-padd", "#fx-card [data-tab='stats']",
          "#fx-lines .fx-vbtn", "#fx-lines [data-view='differ']", "#fx-lines .fx-vbtn", "#fx-lines [data-view='moved']",
          "#fx-maps .fx-map", "#fx-slip button",
          "#feature-tab-1", "#feature-tab-2", ".feature-steps button",
          "#jt-understand", "#jt-build", "#jt-compare", "#jt-save", ".lad-row button", ".lad-steps li button",
          "#hc-nav button", "#sp [role='tab']", ".acc button", "details summary")


def hits(text):
    return sorted({m.group(0) for p, f in BANNED for m in re.finditer(p, text, f)})


@pytest.fixture
def served(srv, monkeypatch):
    """-> start(variant): the real server.Handler, signed out, fixture board + reviews, the variant's flags; returns the base URL."""
    seed(srv, monkeypatch, board(), rv=RV)
    monkeypatch.setenv("LANDING_PUBLIC_URL", "https://grader.example")     # the canonical / OG image block (alt text) renders too
    servers = []

    def start(variant):
        for k in ("SCOUT_LANDING_STORY", "SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO", "SCOUT_LANDING_AD", "UI_NEXT"):
            monkeypatch.delenv(k, raising=False)
        for k, v in VARIANTS[variant].items():
            monkeypatch.setenv(k, v)
        if variant == "v3-fallback":
            def boom(*a, **k):
                raise RuntimeError("test: landing build failed")
            monkeypatch.setattr(landing_v3, "page", boom)
        landing_v3.reset()
        server._LANDING.update(raw=None, data=b"", next=None)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        servers.append(httpd)
        return f"http://127.0.0.1:{httpd.server_address[1]}/"
    yield start
    for h in servers:
        h.shutdown(); h.server_close()
    wait_builder(); landing_v3.reset()


def open_(browser, url, size):
    c = browser.new_context(viewport={"width": size[0], "height": size[1]}, reduced_motion="reduce", color_scheme="dark")
    c.route("https://fonts.*/**", lambda r: r.abort())
    p = c.new_page(); p.errs = []
    p.on("pageerror", lambda e: p.errs.append(str(e)))
    p.goto(url, wait_until="load")
    p.wait_for_timeout(400)
    return c, p


def shot(p, name, full=False, el=None):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(150)
        if el is not None:
            el.screenshot(path=str(SHOTS / f"{name}.png"))
        else:
            p.screenshot(path=str(SHOTS / f"{name}.png"), full_page=full)


def scroll_through(p):
    h = p.evaluate("document.documentElement.scrollHeight")
    for y in range(0, h, 600):
        p.evaluate(f"window.scrollTo(0, {y})")
        p.wait_for_timeout(40)
    p.evaluate("window.scrollTo(0, 0)")
    p.wait_for_timeout(200)


@pytest.mark.parametrize("size", SIZES, ids=lambda s: str(s[0]))
@pytest.mark.parametrize("variant", list(VARIANTS))
def test_no_banned_landing_words_in_any_rendered_state(browser, served, variant, size):
    url = served(variant)
    c, p = open_(browser, url, size)
    try:
        assert p.evaluate("!!document.querySelector('a[href*=\"whop.com\"]')"), variant     # a landing page was served, not the board
        scroll_through(p)
        seen = [p.evaluate(COLLECT)]
        for sel in CLICKS:
            for el in p.locator(sel).all()[:8]:
                try:
                    if el.is_visible():
                        el.click(timeout=1500)
                        p.wait_for_timeout(60)
                        seen.append(p.evaluate(COLLECT))
                except Exception:        # a control hidden at this width or covered: its state is read from the other width
                    pass
        found = hits("\n".join(seen))
        assert found == [], (variant, size, found)
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(390, 844), (768, 1024), (1440, 900)], ids=lambda s: str(s[0]))
def test_story_demos_without_sizes_stay_balanced(browser, served, size):
    """The board rows and the card's decision panel lost their size cells: the letter (or Lean) sits in its own row cell and the
    panel's first row is two tiles that fill the width (no empty third column), at every width. The prior page: its section 01
    is the board (the upgrade pass shows that board in the line section instead; tests/test_landing_pro.py)."""
    url = served("story-prior")
    c, p = open_(browser, url, size)
    try:
        p.locator("#f-board").scroll_into_view_if_needed(); p.wait_for_timeout(200)
        shot(p, f"story-board-{size[0]}", el=p.locator("#f-board"))
        p.locator("#f-card").scroll_into_view_if_needed(); p.wait_for_timeout(200)
        shot(p, f"story-card-{size[0]}", el=p.locator("#f-card"))
        p.locator("#q7").scroll_into_view_if_needed(); p.locator("#q7").click(); p.wait_for_timeout(200)
        shot(p, f"story-faq-lean-{size[0]}", el=p.locator("#faq"))
        rows = p.evaluate("""() => [...document.querySelectorAll('#fx-board .fx-row')].map(r => {
            const g = r.querySelector('.fx-gr'), md = r.querySelector('.fx-md').getBoundingClientRect(), gr = g.getBoundingClientRect();
            return {txt: g.textContent.trim(), kids: g.children.length, inside: gr.left >= md.left - 1 && gr.right <= md.right + 1, h: gr.height};
          })""")
        assert len(rows) == 6
        for r in rows:
            assert re.fullmatch(r"[ABCD][+−]?|Lean (Over|Under)", r["txt"]), r
            assert r["kids"] == 1 and r["inside"] and r["h"] > 0, r
        tiles = p.evaluate("""() => { const g = document.querySelector('#fx-card .fx-dpg:not(.sm)'), b = g.getBoundingClientRect();
            const k = [...g.children].map(e => e.getBoundingClientRect());
            return {n: k.length, cols: getComputedStyle(g).gridTemplateColumns.split(' ').length, w: b.width,
                    used: k.reduce((s, r) => s + r.width, 0), right: Math.max(...k.map(r => r.right)), gright: b.right}; }""")
        assert tiles["n"] == 2 and tiles["cols"] == 2, tiles
        assert tiles["gright"] - tiles["right"] < 2 and tiles["used"] > tiles["w"] * 0.97, tiles
        ans = p.locator("#a7").inner_text()
        assert "Lean Over or Lean Under" in ans and not hits(ans), ans
        assert not p.errs, p.errs
    finally:
        c.close()


@pytest.mark.parametrize("size", [(320, 640), (340, 720), (360, 780), (390, 844), (768, 1024), (1440, 900)], ids=lambda s: str(s[0]))
def test_ad_page_summary_plans_and_tabs(browser, served, size):
    url = served("ad")
    c, p = open_(browser, url, size)
    try:
        for sel, name in (("#reviews", "reviews"), ("#plans", "plans"), (".lad-jtabs", "tabs")):
            p.locator(sel).scroll_into_view_if_needed(); p.wait_for_timeout(100)
            shot(p, f"ad-{name}-{size[0]}", el=p.locator(sel))
        # the summary reads "★ 4.8 · 12 member reviews": a visible gap after the dot (the link is a flex box, which drops a
        # trailing ordinary space at the end of its first item)
        gap = p.evaluate("""() => { const a = document.querySelector('.lad-rv-sum a'), hid = a.querySelector('[aria-hidden]');
            const dot = document.createRange(), t = hid.lastChild, i = t.data.lastIndexOf('·'); dot.setStart(t, i); dot.setEnd(t, i + 1);
            const tail = [...a.childNodes].find(n => n.nodeType === 3 && /member reviews/.test(n.data)), r = document.createRange();
            r.selectNodeContents(tail); return {text: a.textContent, gap: r.getBoundingClientRect().left - dot.getBoundingClientRect().right}; }""")
        assert "4.8 ·" in gap["text"] and gap["gap"] >= 2.5, gap
        # plan cards: one column at phone widths, one row filling the plans block from tablet up (no orphan, no empty quarter)
        g = p.evaluate("""() => { const pk = document.querySelector('.lad-plans .pk'), b = pk.getBoundingClientRect();
            const cs = [...pk.children].map(e => e.getBoundingClientRect());
            return {n: cs.length, lefts: [...new Set(cs.map(r => Math.round(r.left)))].length, tops: [...new Set(cs.map(r => Math.round(r.top)))].length,
                    right: Math.max(...cs.map(r => r.right)), left: Math.min(...cs.map(r => r.left)), bl: b.left, br: b.right}; }""")
        assert g["n"] == 3
        if size[0] < 760:
            assert g["lefts"] == 1 and g["tops"] == 3, g
        else:
            assert g["tops"] == 1 and g["lefts"] == 3, g
        assert abs(g["left"] - g["bl"]) < 2 and abs(g["br"] - g["right"]) < 2, g
        # the feature tabs: every tab ends inside the bar (nothing hangs past its edge, down to 320 px phones; a wider fallback font
        # wraps a tab to a second row instead), each at least 44 px tall
        t = p.evaluate("""() => { const bar = document.querySelector('.lad-jtabs'), b = bar.getBoundingClientRect();
            return {sw: bar.scrollWidth, cw: bar.clientWidth, br: b.right, tabs: [...bar.querySelectorAll('[role=tab]')].map(e => {
              const r = e.getBoundingClientRect(); return {t: e.textContent.trim(), l: r.left, r: r.right, h: r.height}; })}; }""")
        assert t["sw"] <= t["cw"] + 1, t
        for tab in t["tabs"]:
            assert tab["r"] <= t["br"] + 0.5 and tab["l"] >= 0 and tab["h"] >= 44, (tab, t["br"])
        assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        assert not p.errs, p.errs
    finally:
        c.close()


def test_v3_overlay_crop_renders_without_a_size(browser, served):
    """The classic page with the v3 overlay (landing_v3_page's fallback) draws its example pick card from web/v3/landing.js: grade
    and model estimate, no size."""
    url = served("v3-fallback")
    c, p = open_(browser, url, (1440, 900))
    try:
        crop = p.locator("figure.v3-crop")
        assert crop.count() == 1, "the overlay's pick card did not render"
        crop.scroll_into_view_if_needed()
        shot(p, "v3-fallback-crop-1440", el=crop)
        label = crop.get_attribute("aria-label")
        assert "grade B" in label and not hits(label), label
        assert crop.locator(".sc-pick__stake .sc-grade").inner_text().strip() == "B"
        assert not hits(crop.inner_text())
        assert not p.errs, p.errs
    finally:
        c.close()


# 2026-12-01 carousel-1201 (owner brief: no duplicate cards): the story page's reviews carousel used to clone every card (aria-hidden,
# inert) so it could loop; each published review now appears exactly once, at every width, in every story variant.
@pytest.mark.parametrize("size", [(320, 640), (390, 844), (1440, 900)], ids=lambda s: str(s[0]))
@pytest.mark.parametrize("variant", ["story", "story-nohero", "story-theatre"])
def test_story_reviews_carousel_shows_each_review_once(browser, served, variant, size):
    url = served(variant)
    c, p = open_(browser, url, size)
    try:
        win = p.locator(".review-window")
        assert win.count() == 1, variant
        win.scroll_into_view_if_needed(); p.wait_for_timeout(200)
        shot(p, f"reviews-{variant}-{size[0]}", el=p.locator(".member-carousel"))
        # every card, aria-hidden / inert copies included
        cards = p.evaluate("""() => [...document.querySelectorAll('.review-track > *')].map(e => ({
            text: (e.querySelector('blockquote') || e).textContent.trim(), hidden: e.getAttribute('aria-hidden'), inert: !!e.inert}))""")
        texts = [c_["text"] for c_ in cards]
        assert len(cards) == len(RV["reviews"]), (variant, size, texts)
        assert len(set(texts)) == len(cards), (variant, size, texts)
        assert not any(c_["hidden"] or c_["inert"] for c_ in cards), cards
        # reduced motion: the carousel starts paused; the arrow keys move it one card when there is room to scroll, and never past
        # either end (no wrap-around through copies)
        st = p.evaluate("""() => { const w = document.querySelector('.review-window');
            return {max: w.scrollWidth - w.clientWidth, play: document.getElementById('review-play').textContent.trim(),
                    disabled: ['review-prev', 'review-play', 'review-next'].map(i => document.getElementById(i).disabled)}; }""")
        assert st["play"] == "Play", st
        if st["max"] > 1:
            assert st["disabled"] == [False, False, False], st
            win.focus()
            p.keyboard.press("ArrowRight"); p.wait_for_timeout(150)
            x1 = p.evaluate("document.querySelector('.review-window').scrollLeft")
            assert x1 > 0, st
            for _ in range(len(cards) + 1):
                p.keyboard.press("ArrowRight"); p.wait_for_timeout(100)
            assert p.evaluate("document.querySelector('.review-window').scrollLeft") <= st["max"] + 1
            p.keyboard.press("ArrowLeft"); p.wait_for_timeout(150)
            assert p.evaluate("document.querySelector('.review-window').scrollLeft") < st["max"]
        else:                                   # every card fits: nothing to scroll, so the controls are off and hidden
            assert st["disabled"] == [True, True, True], st
            assert not p.locator(".review-controls").is_visible() and not p.locator("#review-play").is_visible()
        assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
        assert not p.errs, p.errs
    finally:
        c.close()
