"""Browser checks for the ad-visitor landing (SCOUT_LANDING_AD, web/v3/landing-demo.*): real server.Handler, the dated saved example,
fixture reviews. 390 / 768 / 1280: no sideways scroll, no clipped or overlapping text, the phone card never covers a board control,
keyboard, pause, reduced motion, the reviews carousel controls, the feature tabs. LAD_SHOTS=<folder> keeps screenshots and a
frame sequence of the hero tour (labelled 'fixture' only where fixture reviews show)."""
import os
from pathlib import Path

import pytest

import landing_v3
from tests.test_landing_v3 import srv, seed, board, wait_builder, review  # noqa: F401
from tests.test_upgrade_browser import browser  # noqa: F401

SHOTS = Path(os.environ.get("LAD_SHOTS") or "")
SIZES = [(390, 844), (768, 1024), (1280, 900)]
RV = {"summary": {"count": 12, "average": 4.8}, "reviews": [
    review(1, "a", "The cards explain every lean and the map numbers are easy to read on my phone."),
    review(2, "b", "Love the stats and the breakdown on every player card."),
    review(3, "c", "The board design is clean and the reasons behind each prop are clear."),
    review(4, "d", "Navigation between the board and the player cards is quick and the data is easy to follow."),
    review(5, "e", "Great tool for reading the matchup and the projection before I decide."),
]}


@pytest.fixture
def live(srv, monkeypatch):
    import threading
    from http.server import ThreadingHTTPServer
    import server
    monkeypatch.setenv("SCOUT_LANDING_AD", "1")
    seed(srv, monkeypatch, board(), rv=RV)
    landing_v3.reset()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/"
    httpd.shutdown(); httpd.server_close()
    wait_builder(); landing_v3.reset()


def shot(p, name, full=False):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(200)
        p.screenshot(path=str(SHOTS / f"{name}.png"), full_page=full)


def open_(browser, url, size, motion="reduce"):
    c = browser.new_context(viewport={"width": size[0], "height": size[1]}, reduced_motion=motion, color_scheme="dark")
    c.route("https://fonts.*/**", lambda r: r.abort())
    p = c.new_page(); p.errs = []
    p.on("pageerror", lambda e: p.errs.append(str(e)))
    p.goto(url, wait_until="load")
    return c, p


# text boxes that overlap other text (not their own ancestors), text cut off by its box, and visible board controls the phone covers
LAYOUT = r"""(sel) => {
  const root = document.querySelector(sel), out = {overlap: [], clipped: [], covered: []};
  const vis = e => { const s = getComputedStyle(e); if (s.visibility === 'hidden' || s.display === 'none' || +s.opacity === 0) return false; const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const boxes = [];
  for (const e of root.querySelectorAll('*')) {
    if (!vis(e) || e.closest('.lad-chart') || e.closest('.sr-only')) continue;
    const shut = e.closest('details:not([open])');
    if (shut && !e.closest('summary')) continue;                  // a closed accordion's content is not drawn
    for (const n of e.childNodes) if (n.nodeType === 3 && n.textContent.trim()) {
      const r = document.createRange(); r.selectNodeContents(n);
      for (const x of r.getClientRects()) if (x.width > 1 && x.height > 1) boxes.push({e, x});
    }
    const cs = getComputedStyle(e);
    if ((cs.overflowX === 'hidden' || cs.overflow === 'hidden') && cs.textOverflow !== 'ellipsis' && e.scrollWidth > e.clientWidth + 2 && e.children.length === 0)
      out.clipped.push(e.className + ': ' + e.textContent.trim().slice(0, 40));
  }
  const phone = root.querySelector('.lad-phone');
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const a = boxes[i], b = boxes[j];
    if (a.e === b.e || a.e.contains(b.e) || b.e.contains(a.e)) continue;
    const pa = phone && phone.contains(a.e), pb = phone && phone.contains(b.e);
    const w = Math.min(a.x.right, b.x.right) - Math.max(a.x.left, b.x.left), h = Math.min(a.x.bottom, b.x.bottom) - Math.max(a.x.top, b.x.top);
    if (w > 2 && h > 3 && pa === pb) out.overlap.push(a.e.textContent.trim().slice(0, 30) + ' | ' + b.e.textContent.trim().slice(0, 30));
  }
  if (phone && vis(phone)) {
    const pr = phone.getBoundingClientRect();
    for (const e of root.querySelectorAll('.lad-desk button, .lad-desk .lad-ln, .lad-desk .lad-sd, .lad-desk .lad-gr, .lad-tray *')) {
      if (!vis(e)) continue;
      const r = e.getBoundingClientRect();
      if (Math.min(r.right, pr.right) - Math.max(r.left, pr.left) > 1 && Math.min(r.bottom, pr.bottom) - Math.max(r.top, pr.top) > 1) out.covered.push(e.className + ': ' + e.textContent.trim().slice(0, 20));
    }
  }
  return out;
}"""


@pytest.mark.parametrize("size", SIZES, ids=lambda s: str(s[0]))
def test_reduced_motion_final_frame_and_layout(browser, live, size):
    c, p = open_(browser, live, size)
    p.wait_for_selector(".lad-leg", state="attached")
    assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
    st = p.evaluate("window.__ladDemo.state")
    assert st["step"] == 4 and st["sel"] == "twi" and [l["id"] for l in st["slip"]] == ["twi"]
    assert not p.evaluate("window.__ladDemo.tour.playing")                       # reduced motion: no tour runs on its own
    assert p.get_attribute(".lad-pause", "aria-pressed") == "true"
    card = p.inner_text(".lad-card")
    assert "Under 30.5" in card and "58.8%" in card and "7/10" in card and "Projection 28.8" in card
    for sel in (".lad-hero", "#reviews", "#features", "#membership", "#faq"):
        lay = p.evaluate(LAYOUT, sel)
        assert lay == {"overlap": [], "clipped": [], "covered": []}, (sel, lay)
    w = size[0]
    shot(p, f"landing-ad_hero_{w}_dark_reduced-motion_fixture-reviews")
    shot(p, f"landing-ad_full_{w}_dark_fixture-reviews", full=True)
    assert not p.errs, p.errs
    c.close()


@pytest.mark.parametrize("size", SIZES, ids=lambda s: str(s[0]))
def test_click_through_by_hand(browser, live, size):
    c, p = open_(browser, live, size)
    p.wait_for_selector(".lad-row", state="attached")
    narrow = size[0] < 760
    p.click("[data-step='0']")                                                     # back to the start of the tour
    if narrow:
        assert p.is_visible(".lad-desk") and not p.is_visible(".lad-phone")       # one surface: the board
    p.click(".lad-sports [data-sport=nba]")
    assert p.locator(".lad-row").count() == 1 and "Brandon Miller" in p.inner_text(".lad-rows")
    p.click(".lad-sports [data-sport=cs2]")
    assert p.locator(".lad-row").count() == 6
    p.click(".lad-apps [data-app=ud]")
    assert "53.8%" in p.inner_text(".lad-row[data-id=twi] .lad-sd") and "Lean Under" in p.inner_text(".lad-row[data-id=twi] .lad-gr")
    p.click(".lad-row[data-id=twi] .lad-pick")
    if narrow:
        assert p.is_visible(".lad-phone") and not p.is_visible(".lad-desk")
    card = p.inner_text(".lad-card")
    assert "Under 29.5" in card and "53.8%" in card and "Lean Under" in card and "PrizePicks line 30.5" in card
    p.click(".lad-card [data-win='20']")
    assert "9/20" in p.inner_text(".lad-card .lad-hits")
    p.click(".lad-cadd")
    assert p.locator(".lad-leg").count() == 1 and "2+ picks" in p.inner_text(".lad-tray")
    if narrow:
        p.click(".lad-back")
        assert p.is_visible(".lad-desk")
    p.click(".lad-apps [data-app=pp]")
    p.click(".lad-row[data-id=fl1] .lad-add")
    p.click(".lad-row[data-id=twi] .lad-add")                                      # twi already in: removed
    p.click(".lad-row[data-id=jbo] .lad-add")
    assert p.locator(".lad-leg").count() == 2 and "3×" in p.inner_text(".lad-tray")
    p.click(".lad-row[data-id=jco] .lad-add")                                      # jco + jbo: one match on PrizePicks
    assert "same-match limits" in p.inner_text(".lad-tray") and "×" not in p.inner_text(".lad-tray .lad-pay")
    p.click(".lad-row[data-id=jco] .lad-add")
    assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
    assert p.evaluate(LAYOUT, ".lad-hero") == {"overlap": [], "clipped": [], "covered": []}
    shot(p, f"landing-ad_hero_{size[0]}_dark_clicked-through")
    assert not p.errs, p.errs
    c.close()


def test_keyboard_reaches_every_demo_control_and_tabs_use_arrows(browser, live):
    c, p = open_(browser, live, (1280, 900))
    p.wait_for_selector(".lad-row", state="attached")
    p.focus("[data-step='1']"); p.keyboard.press("Enter")
    assert p.evaluate("window.__ladDemo.state.step") == 1
    p.focus(".lad-row[data-id=jco] .lad-pick"); p.keyboard.press("Enter")
    assert p.evaluate("window.__ladDemo.state.sel") == "jco"
    p.focus(".lad-cadd"); p.keyboard.press("Space")
    assert p.evaluate("window.__ladDemo.state.slip.length") == 1
    p.focus("#jt-find"); p.keyboard.press("ArrowRight")
    assert p.evaluate("document.activeElement.id") == "jt-understand" and p.get_attribute("#jt-understand", "aria-selected") == "true"
    assert p.is_visible("#jp-understand") and not p.is_visible("#jp-find")
    p.keyboard.press("End"); assert p.evaluate("document.activeElement.id") == "jt-save"
    p.keyboard.press("Home"); assert p.evaluate("document.activeElement.id") == "jt-find"
    # every button in the hero demo is a real, focusable button with a name
    names = p.evaluate("[...document.querySelectorAll('#demo button')].filter(b=>b.offsetParent).map(b=>(b.getAttribute('aria-label')||b.textContent).trim())")
    assert names and all(names)
    assert not p.errs, p.errs
    c.close()


def test_tour_plays_pauses_stops_on_takeover_offscreen_and_hidden(browser, live):
    c, p = open_(browser, live, (1280, 900), motion="no-preference")
    p.wait_for_selector(".lad-row", state="attached")
    assert p.evaluate("window.__ladDemo.tour.playing")
    frames = []
    for i in range(6):                                                             # a frame sequence of the tour for the owner
        frames.append(p.evaluate("window.__ladDemo.state.step"))
        shot(p, f"landing-ad_tour_1280_dark_frame{i + 1}")
        p.wait_for_timeout(2650)
    assert frames[0] == 0 and max(frames) == 4 and frames == sorted(frames[:5]) + frames[5:]
    p.click(".lad-pause")
    s0 = p.evaluate("window.__ladDemo.state.step")
    assert not p.evaluate("window.__ladDemo.tour.playing")
    p.wait_for_timeout(3000)
    assert p.evaluate("window.__ladDemo.state.step") == s0                       # paused stays put
    p.click(".lad-pause"); assert p.evaluate("window.__ladDemo.tour.playing")
    # off screen: the timer is dropped, the step does not move
    p.evaluate("document.getElementById('membership').scrollIntoView()"); p.wait_for_timeout(400)
    s1 = p.evaluate("window.__ladDemo.state.step")
    assert not p.evaluate("window.__ladDemo.tour.visible")
    p.wait_for_timeout(3000)
    assert p.evaluate("window.__ladDemo.state.step") == s1
    p.evaluate("window.scrollTo(0,0)"); p.wait_for_timeout(400)
    assert p.evaluate("window.__ladDemo.tour.visible")
    # a visitor click hands the demo over for good
    p.click(".lad-row[data-id=jbo] .lad-pick")
    assert not p.evaluate("window.__ladDemo.tour.playing") and p.evaluate("window.__ladDemo.state.sel") == "jbo"
    p.wait_for_timeout(3000)
    assert p.evaluate("window.__ladDemo.state.sel") == "jbo"
    # "Try the Grader" stops the tour and puts focus on the demo's first control
    p.evaluate("window.scrollTo(0,0)")
    p.click(".lad-hero [data-try]"); p.wait_for_timeout(700)
    assert p.evaluate("document.activeElement.closest('#demo') !== null")
    assert not p.errs, p.errs
    c.close()


def test_tour_waits_in_a_background_tab(browser, live):
    c, p = open_(browser, live, (1280, 900), motion="no-preference")
    p.wait_for_selector(".lad-row", state="attached")
    p.evaluate("""Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});
                  document.dispatchEvent(new Event('visibilitychange'))""")
    s = p.evaluate("window.__ladDemo.state.step")
    p.wait_for_timeout(3200)
    assert p.evaluate("window.__ladDemo.state.step") == s and p.evaluate("window.__ladDemo.tour.timer") is None
    c.close()


@pytest.mark.parametrize("size", [(390, 844), (1280, 900)], ids=lambda s: str(s[0]))
def test_reviews_carousel_controls_touch_and_pause(browser, live, size):
    c, p = open_(browser, live, size, motion="no-preference")
    p.evaluate("document.getElementById('reviews').scrollIntoView()"); p.wait_for_timeout(300)
    n = p.locator(".lad-rv").count()
    assert n == 5 and p.locator(".lad-rv[aria-hidden]").count() == 0           # each review once, no clones
    hs = p.evaluate("[...document.querySelectorAll('.lad-rv figure')].map(f=>Math.round(f.getBoundingClientRect().height))")
    ws = p.evaluate("[...document.querySelectorAll('.lad-rv')].map(f=>Math.round(f.getBoundingClientRect().width))")
    assert len(set(hs)) == 1 and len(set(ws)) == 1, (hs, ws)                   # consistent card sizes
    assert p.evaluate("window.__ladReviews.auto")
    p.hover(".lad-rv-win"); assert p.evaluate("window.__ladReviews.hover")
    x0 = p.evaluate("document.querySelector('.lad-rv-win').scrollLeft")
    p.click("[data-rv=next]"); p.wait_for_timeout(700)
    x1 = p.evaluate("document.querySelector('.lad-rv-win').scrollLeft")
    assert x1 > x0 and not p.evaluate("window.__ladReviews.auto")            # a click takes over: no more auto
    assert p.get_attribute("[data-rv=pause]", "aria-pressed") == "true"
    p.click("[data-rv=prev]"); p.wait_for_timeout(700)
    assert p.evaluate("document.querySelector('.lad-rv-win').scrollLeft") < x1
    p.click("[data-rv=pause]"); assert p.evaluate("window.__ladReviews.auto")
    p.focus(".lad-rv-win"); assert p.evaluate("window.__ladReviews.focus")
    p.keyboard.press("ArrowRight"); assert not p.evaluate("window.__ladReviews.auto")
    assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
    shot(p, f"landing-ad_reviews_{size[0]}_dark_fixture-reviews")
    assert not p.errs, p.errs
    c.close()


def test_reduced_motion_reviews_never_auto(browser, live):
    c, p = open_(browser, live, (1280, 900))
    p.evaluate("document.getElementById('reviews').scrollIntoView()"); p.wait_for_timeout(300)
    assert not p.evaluate("window.__ladReviews.auto") and p.get_attribute("[data-rv=pause]", "aria-pressed") == "true"
    c.close()


@pytest.mark.parametrize("size", [(390, 844), (1280, 900)], ids=lambda s: str(s[0]))
def test_feature_job_demos_work(browser, live, size):
    c, p = open_(browser, live, size)
    p.evaluate("document.getElementById('features').scrollIntoView()")
    # Find: filters combine
    p.click("#jp-find [data-side=Over]")
    assert "2 of 8 saved rows shown" in p.inner_text("#jp-find")
    p.click("#jp-find [data-side=Both]"); p.click("#jp-find [data-differ]")
    assert "5 of 8 saved rows shown" in p.inner_text("#jp-find")
    shot(p, f"landing-ad_job-find_{size[0]}_dark")
    # Understand: the line changes the re-count and shows the estimate saved for that line
    p.click("#jt-understand")
    assert "58.8%" in p.inner_text("#jp-understand")
    p.click("#jp-understand [data-app=ud]")
    t = p.inner_text("#jp-understand")
    assert "53.8%" in t and "Lean Under" in t
    p.click("#jp-understand [data-win='20']")
    assert "9/20" in p.inner_text("#jp-understand .lad-hits")
    shot(p, f"landing-ad_job-understand_{size[0]}_dark")
    # Build: a slip, the shortage explanation, the recheck of a moved line
    p.click("#jt-build"); p.click("#jp-build [data-build]")
    t = p.inner_text("#jp-build")
    assert p.locator("#jp-build .lad-sl").count() == 2 and "Power 2-pick" in t and "3×" in t
    p.click("#jp-build [data-legs='3']"); p.click("#jp-build [data-build]")
    t = p.inner_text("#jp-build")
    assert p.locator("#jp-build .lad-sl").count() == 3 and "Power 3-pick" in t and "6×" in t
    p.click("#jp-build [data-bside='Overs only']"); p.click("#jp-build [data-build]")
    assert "Only 1 of 3 legs" in p.inner_text("#jp-build")
    p.click("#jp-build [data-rc=run]")
    t = p.inner_text("#jp-build")
    assert "29.5" in t and "53.8%" in t and "Lean Under" in t
    p.click("#jp-build [data-rc=keep]"); assert "Kept at 29.5" in p.inner_text("#jp-build")
    shot(p, f"landing-ad_job-build_{size[0]}_dark")
    # Compare: the better line for the side is marked
    p.click("#jt-compare")
    assert p.locator("#jp-compare .lad-q.best").count() == 1 and "PrizePicks" in p.inner_text("#jp-compare .lad-q.best")
    p.click("#jp-compare [data-p=jco]")
    assert p.locator("#jp-compare .lad-q.best").count() == 0 and "same line" in p.inner_text("#jp-compare")
    shot(p, f"landing-ad_job-compare_{size[0]}_dark")
    p.click("#jt-save")
    assert "Won / Lost" in p.inner_text("#jp-save") and "Pushed" in p.inner_text("#jp-save")
    shot(p, f"landing-ad_job-save_{size[0]}_dark")
    for sel in ("#features",):
        lay = p.evaluate(LAYOUT, sel)
        assert lay == {"overlap": [], "clipped": [], "covered": []}, lay
    assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
    assert not p.errs, p.errs
    c.close()


def test_phone_tour_frames(browser, live):
    c, p = open_(browser, live, (390, 844), motion="no-preference")
    p.wait_for_selector(".lad-row", state="attached")
    p.evaluate("document.getElementById('demo').scrollIntoView()")
    for i in range(5):
        p.evaluate(f"window.__ladDemo.setStep({i}, false)")
        shot(p, f"landing-ad_tour_390_dark_frame{i + 1}")
        assert p.evaluate("document.documentElement.scrollWidth") <= 390
    assert not p.errs, p.errs
    c.close()


def test_reviews_carousel_swipes_on_a_touch_phone(browser, live):
    c = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, color_scheme="dark")
    c.route("https://fonts.*/**", lambda r: r.abort())
    p = c.new_page(); errs = []
    p.on("pageerror", lambda e: errs.append(str(e)))
    p.goto(live)
    p.evaluate("document.getElementById('reviews').scrollIntoView()"); p.wait_for_timeout(300)
    b = p.locator(".lad-rv-win").bounding_box()
    cdp = c.new_cdp_session(p)
    x0, y = int(b["x"] + b["width"] - 30), int(b["y"] + b["height"] / 2)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x0, "y": y}]})
    for k in range(1, 13):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x0 - 22 * k, "y": y}]})
        p.wait_for_timeout(16)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    p.wait_for_timeout(800)
    assert p.evaluate("document.querySelector('.lad-rv-win').scrollLeft") > 100
    assert not p.evaluate("window.__ladReviews.auto")                              # a touch hands the carousel to the visitor
    assert p.evaluate("document.documentElement.scrollWidth") <= 390
    assert not errs, errs
    c.close()
