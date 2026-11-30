"""Browser checks for the ad-visitor landing (SCOUT_LANDING_AD, web/v3/landing-demo.*): real server.Handler, the dated saved example,
fixture reviews. 390 / 768 / 1280 / 1440: no sideways scroll, no clipped or overlapping text, the phone card never covers a board control,
keyboard, pause, reduced motion, the reviews carousel controls, the feature tabs. LAD_SHOTS=<folder> keeps screenshots and a
frame sequence of the hero tour (labelled 'fixture' only where fixture reviews show)."""
import os
from pathlib import Path

import pytest

import landing_v3
from tests.test_landing_v3 import srv, seed, board, wait_builder, review  # noqa: F401
from tests.test_upgrade_browser import browser  # noqa: F401

SHOTS = Path(os.environ.get("LAD_SHOTS") or "")
SIZES = [(390, 844), (768, 1024), (1280, 900), (1440, 900)]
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


# the generated slips as [[{who, what, match}]]: player, side + line, match
LEGS = r"""[...document.querySelectorAll('#jp-build .lad-bslip')].map(s => [...s.querySelectorAll('.lad-sl')].map(l => ({
  who: l.querySelector('b').textContent, what: l.children[1].textContent.split(' · ')[0],
  match: l.querySelector('small').textContent.split(' · ')[0]})))"""


@pytest.mark.parametrize("size", SIZES, ids=lambda s: str(s[0]))
def test_reduced_motion_final_frame_and_layout(browser, live, size):
    c, p = open_(browser, live, size)
    p.wait_for_selector(".lad-leg", state="attached")
    assert p.evaluate("document.documentElement.scrollWidth") <= size[0]
    st = p.evaluate("window.__ladDemo.state")
    # the final frame of the tour, drawn at once: the Map 1 example (its own saved board), its card and the slip
    assert st["step"] == 5 == p.evaluate("window.__ladDemo.last") and st["per"] == "map1"
    assert st["sel"] == "c4t" and [l["id"] for l in st["slip"]] == ["c4t"]
    assert not p.evaluate("window.__ladDemo.tour.playing")                       # reduced motion: no tour runs on its own
    assert p.get_attribute(".lad-pause", "aria-pressed") == "true"
    card = p.inner_text(".lad-card")
    assert "Over 11.5" in card and "69.3%" in card and "9/10" in card and "Projection 14.3" in card and "Map 1" in card
    assert "Saved example · Nov 23, 2026 · CS2 Kills, Map 1" in p.inner_text("#demo .lad-cap")
    # reduced motion: nothing animates (no running CSS animation anywhere on the page)
    assert p.evaluate("document.getAnimations().filter(a => a.playState === 'running').length") == 0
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
    # the period: Map 1 switches the board to the Map 1 example (its own date), and back
    cap0 = p.inner_text("#demo .lad-cap")
    p.click(".lad-pers [data-per=map1]")
    assert p.locator(".lad-row").count() == 4 and "Nov 23, 2026" in p.inner_text("#demo .lad-cap") != cap0
    p.click(".lad-row[data-id=c4t] .lad-pick")
    card = p.inner_text(".lad-card")
    assert "Map 1" in card and "first map only" in card and "Over 11.5" in card and "69.3%" in card
    p.click(".lad-card [data-win='5']")
    assert "4/5 Over 11.5" in " ".join(p.inner_text(".lad-card .lad-hits").split())
    p.click(".lad-card .lad-cadd")                                                 # a Map 1 leg (Nov 23 board) in the slip
    if narrow:
        p.click(".lad-back")
    p.click(".lad-pers [data-per=maps12]")
    assert p.locator(".lad-row").count() == 6 and p.inner_text("#demo .lad-cap") == cap0
    p.click(".lad-row[data-id=jco] .lad-add")                                      # + a Nov 25 leg: never priced as one entry
    t = p.inner_text(".lad-tray")
    assert "two saved examples" in t and "if every leg hits" not in t and "break-even" not in t
    p.click(".lad-tray [data-act=drop][data-id=c4t]"); p.click(".lad-tray [data-act=drop][data-id=jco]")
    assert p.locator(".lad-leg").count() == 0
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
    p.focus("[data-step='4']"); p.keyboard.press("Enter")
    assert p.evaluate("window.__ladDemo.state.per") == "map1" and p.evaluate("window.__ladDemo.state.sel") == "c4t"
    p.focus(".lad-pers [data-per=maps12]"); p.keyboard.press("Enter")
    assert p.evaluate("window.__ladDemo.state.per") == "maps12" and p.locator(".lad-row").count() == 6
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
    frames, seen = [], set()
    for i in range(48):                                                            # up to 24 s: the whole first pass
        k = p.evaluate("window.__ladDemo.state.step")
        frames.append(k)
        if k not in seen:
            seen.add(k)
            shot(p, f"landing-ad_tour_1280_dark_step{k + 1}")                      # a frame of each step for the owner
        if k == 5:
            break
        p.wait_for_timeout(500)
    seq = [k for i, k in enumerate(frames) if i == 0 or frames[i - 1] != k]
    assert seq == [0, 1, 2, 3, 4, 5], seq                                         # every step, in order, none skipped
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
    p.click("#jt-build")
    assert p.is_disabled("#jp-build [data-type=flex]")                            # Flex from 3 picks
    p.click("#jp-build [data-legs='3']"); p.click("#jp-build [data-build]")
    t = p.inner_text("#jp-build")
    assert p.locator("#jp-build .lad-bslip .lad-sl").count() == 3 and "Power 3-pick" in t and "6×" in t
    p.click("#jp-build [data-type=flex]")
    assert "Flex 3-pick" in p.inner_text("#jp-build")
    # 6 legs (one per match), then a no-repeat batch of 2 x 4: every prop once across the batch
    p.click("#jp-build [data-type=power]"); p.click("#jp-build [data-legs='6']"); p.click("#jp-build [data-build]")
    assert p.locator("#jp-build .lad-bslip").count() == 1 and p.locator("#jp-build .lad-bslip .lad-sl").count() == 6
    p.click("#jp-build [data-legs='4']"); p.click("#jp-build [data-slips='2']"); p.click("#jp-build [data-build]")
    legs = p.evaluate(LEGS)
    assert len(legs) == 2 and all(len(s) == 4 for s in legs), legs
    props = [x["who"] + "|" + x["what"] for s in legs for x in s]
    assert len(set(props)) == 8, props                                            # no repeat props across the batch
    assert all(len({x["match"] for x in s}) == 4 for s in legs)                   # one leg per match inside a slip
    p.locator("#jp-build .lad-bslip").first.scroll_into_view_if_needed()
    shot(p, f"landing-ad_job-build-batch-2x4_{size[0]}_dark")
    # a batch the saved rows cannot fill says why instead of padding it
    p.click("#jp-build [data-slips='1']"); p.click("#jp-build [data-legs='6']"); p.click("#jp-build [data-bside='Overs only']")
    p.click("#jp-build [data-build]")
    t = p.inner_text("#jp-build")
    assert p.locator("#jp-build .lad-bslip").count() == 0 and "could not be filled" in t and "one leg per match" in t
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
    # sportsbook prices at the exact line: the best one marked; one book alone = nothing marked, and the page says so
    best = p.locator("#jp-compare .lad-qt tr.best")
    assert best.count() == 1 and "FanDuel" in best.inner_text() and "−118" in best.inner_text()
    best.scroll_into_view_if_needed()
    shot(p, f"landing-ad_job-compare-best-price_{size[0]}_dark")
    p.click("#jp-compare [data-pi='1']")
    assert p.locator("#jp-compare .lad-qt tr.best").count() == 0 and "nothing to compare" in p.inner_text("#jp-compare")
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
    for i in range(6):
        p.evaluate(f"window.__ladDemo.setStep({i}, false)")
        shot(p, f"landing-ad_tour_390_dark_frame{i + 1}")
        assert p.evaluate("document.documentElement.scrollWidth") <= 390
    assert not p.errs, p.errs
    c.close()


# ------------------------------------------------------------------------------------------------ review fixes (2026-11-30, r3 fix)
def _hand(p):
    """the visitor takes the demo: the tour stops at step 1 (no card, empty slip)"""
    p.wait_for_selector(".lad-row", state="attached")
    p.click("[data-step='0']")


@pytest.mark.parametrize("size", [(390, 844), (1440, 900)], ids=lambda s: str(s[0]))
def test_period_click_moves_the_open_card_to_that_periods_example(browser, live, size):
    """A hand click on Map 1 shows the Map 1 example and its explanation (it cleared the card to the placeholder); back on
    Maps 1-2 the card returns to the Maps 1-2 example; a sport with no Map 1 rows leaves the card waiting for a pick."""
    c, p = open_(browser, live, size)
    _hand(p)
    narrow = size[0] < 760
    p.click(".lad-sports [data-sport=cs2]")
    p.click(".lad-row[data-id=twi] .lad-pick")
    if narrow:
        p.click(".lad-back")
    p.click(".lad-pers [data-per=map1]")
    st = p.evaluate("window.__ladDemo.state")
    assert st["sel"] == "c4t" and st["view"] == ("board" if narrow else "card"), st
    if narrow:
        p.click(".lad-row[data-id=c4t] .lad-pick")
    card = p.inner_text(".lad-card")
    assert "cool4st" in card and "first map only" in card and "Over 11.5" in card and "Open a player" not in card
    assert "saved example · nov 23, 2026" in card.lower()                           # the tag is drawn in capitals
    shot(p, f"landing-ad_fix_period-map1-card_{size[0]}_dark")
    if narrow:
        p.click(".lad-back")
    p.click(".lad-pers [data-per=maps12]")
    assert p.evaluate("window.__ladDemo.state.sel") == "twi"
    if narrow:
        p.click(".lad-row[data-id=twi] .lad-pick")
        assert p.is_visible(".lad-phone")
    card = p.inner_text(".lad-card")
    assert "Twistzz" in card and "Maps 1–2" in card and "Open a player" not in card
    if narrow:
        p.click(".lad-back")
    p.click(".lad-sports [data-sport=nba]")
    p.click(".lad-pers [data-per=map1]")
    assert p.evaluate("window.__ladDemo.state.sel") is None and "CS2 rows only" in p.inner_text(".lad-rows")
    assert not p.errs, p.errs
    c.close()


@pytest.mark.parametrize("size", [(390, 844), (768, 1024), (1440, 900)], ids=lambda s: str(s[0]))
def test_a_line_from_the_other_app_is_named_at_every_width(browser, live, size):
    """HObbit's Map 1 line is on Underdog only: under the PrizePicks pill the row names Underdog where it can be seen (the market
    column is hidden below 1024 px), and a slip mixing the apps names each leg's app beside 'One entry per app'."""
    c, p = open_(browser, live, size)
    _hand(p)
    p.click(".lad-pers [data-per=map1]")
    assert p.get_attribute(".lad-apps [data-app=pp]", "aria-pressed") == "true"
    hob = p.inner_text(".lad-row[data-id=hob]")
    assert hob.count("Underdog") == 1, hob                                         # visible once, never twice
    assert "on Underdog" in p.get_attribute(".lad-row[data-id=hob] .lad-add", "aria-label")
    assert "Underdog" not in p.inner_text(".lad-row[data-id=doc]")
    p.click(".lad-row[data-id=hob] .lad-add")
    p.click(".lad-row[data-id=doc] .lad-add")
    t = p.inner_text(".lad-tray")
    assert "One entry per app" in t and "Underdog" in t and "PrizePicks" in t, t
    shot(p, f"landing-ad_fix_other-app-named_{size[0]}_dark")
    assert p.evaluate(LAYOUT, ".lad-hero") == {"overlap": [], "clipped": [], "covered": []}
    assert not p.errs, p.errs
    c.close()


def test_nba_and_nfl_rows_show_their_underdog_line(browser, live):
    c, p = open_(browser, live, (1440, 900))
    _hand(p)
    p.click(".lad-sports [data-sport=all]")
    p.click(".lad-apps [data-app=ud]")
    for rid in ("mil", "atw"):
        t = p.inner_text(f".lad-row[data-id={rid}]")
        assert "PrizePicks" not in t and "Under" in t, t                            # Underdog listed it: no fallback marker
    p.click("#jt-compare")
    assert "NaN" not in p.inner_text("#jp-compare")
    assert not p.errs, p.errs
    c.close()


@pytest.mark.parametrize("size", [(390, 844), (1440, 900)], ids=lambda s: str(s[0]))
def test_keyboard_focus_stays_on_the_control_after_each_board_action(browser, live, size):
    """Enter on a row's +, a row's open button or a slip leg's x redraws the board and the slip; focus stays on the same control
    (or the nearest one left) instead of dropping to <body>."""
    c, p = open_(browser, live, size)
    _hand(p)
    narrow = size[0] < 760
    act = "document.activeElement"
    p.focus(".lad-row[data-id=jbo] .lad-add")
    p.keyboard.press("Enter")
    assert p.evaluate(f"{act}.matches('.lad-row[data-id=jbo] .lad-add')"), p.evaluate(f"{act}.outerHTML.slice(0, 80)")
    p.focus(".lad-row[data-id=jco] .lad-add")
    p.keyboard.press("Enter")
    assert p.evaluate("window.__ladDemo.state.slip.length") == 2
    p.focus(".lad-tray [data-act=drop][data-id=jbo]")
    p.keyboard.press("Enter")
    assert p.evaluate(f"{act}.matches('.lad-tray [data-act=drop][data-id=jco]')")   # the next leg's x
    p.keyboard.press("Enter")
    assert p.evaluate("window.__ladDemo.state.slip.length") == 0
    assert p.evaluate(f"{act}.matches('.lad-row[data-id=jco] .lad-add')")           # slip empty: back to that row's +
    p.focus(".lad-row[data-id=fl1] .lad-pick")
    p.keyboard.press("Enter")
    assert p.evaluate("window.__ladDemo.state.sel") == "fl1"
    want = ".lad-back" if narrow else ".lad-row[data-id=fl1] .lad-pick"
    assert p.evaluate(f"{act}.matches('{want}')")
    assert not p.errs, p.errs
    c.close()


def test_the_timed_tour_does_not_announce_and_a_step_click_does(browser, live):
    c, p = open_(browser, live, (1280, 900), motion="no-preference")
    p.wait_for_selector(".lad-row", state="attached")
    p.evaluate("""window.__liveN = 0; new MutationObserver(() => window.__liveN++).observe(document.querySelector('.lad-live'),
                  {childList: true, characterData: true, subtree: true})""")
    s0 = p.evaluate("window.__ladDemo.state.step")
    p.wait_for_timeout(6500)                                                       # two timed steps
    assert p.evaluate("window.__ladDemo.state.step") >= s0 + 2 and p.evaluate("window.__liveN") == 0
    p.click("[data-step='3']")
    assert "Step 4 of 6" in p.text_content(".lad-live")
    c.close()


def test_the_history_note_matches_the_chart_order(browser, live):
    """the chart draws the saved series oldest on the left; the note under it says so (it said 'newest first')"""
    import json
    c, p = open_(browser, live, (1440, 900))
    _hand(p)
    p.click(".lad-row[data-id=twi] .lad-pick")
    d = json.loads((landing_v3.ROOT / "web" / "v3" / "landing-demo.json").read_text(encoding="utf-8"))
    bars = p.evaluate("[...document.querySelectorAll('.lad-card .lad-chart i')].map(i => Number(i.title))")
    assert bars == d["card"]["last20"][::-1]                                      # oldest left, newest right
    note = p.inner_text(".lad-card .lad-note")
    assert "oldest on the left" in note and "newest first" not in note
    c.close()


TAG_CLEAR = """(() => { const r = document.querySelector('.lad-tag').getBoundingClientRect();
  return [[r.left + 2, r.top + 2], [r.right - 2, r.top + 2], [r.left + 2, r.bottom - 2], [r.right - 2, r.bottom - 2]]
    .map(([x, y]) => document.elementFromPoint(x, y)).every(e => e && e.closest('.lad-tag')); })()"""
CUT = "[...document.querySelectorAll('.lad-who b')].filter(b => b.offsetParent && b.scrollWidth > b.clientWidth).map(b => b.textContent)"


@pytest.mark.parametrize("size", [(390, 844), (768, 1024), (1024, 900), (1280, 900), (1440, 900)], ids=lambda s: str(s[0]))
def test_no_cut_names_no_covered_tag_and_the_phone_names_the_step(browser, live, size):
    """The LAYOUT check skips ellipsis text and the window bar; these are checked here: every player name on every sport and period
    fits its box, the 'Saved example' tag is not under the phone card, and at phone width the current step has a visible name."""
    c, p = open_(browser, live, size)
    _hand(p)
    for per in ("maps12", "map1"):
        p.click(f".lad-pers [data-per={per}]")
        for sp in ("all", "cs2"):
            p.click(f".lad-sports [data-sport={sp}]")
            if size[0] < 760 and p.evaluate("window.__ladDemo.state.view") == "card":
                p.click(".lad-back")
            assert p.evaluate(CUT) == [], (per, sp, p.evaluate(CUT))
    if size[0] >= 760:
        assert p.evaluate(TAG_CLEAR)
    else:
        p.click("[data-step='0']")
        assert p.is_visible(".lad-now") and "Pick a sport" in p.inner_text(".lad-now")
        p.click("[data-step='4']")
        assert "Change the period" in p.inner_text(".lad-now")
    c.close()


def test_feature_demo_filters_keep_keyboard_focus(browser, live):
    """Find and Understand redraw on every click; Enter on a filter or a line keeps focus on that control (it dropped to <body>)."""
    c, p = open_(browser, live, (1280, 900))
    p.evaluate("document.getElementById('features').scrollIntoView()")
    for sel in ("#jp-find [data-side=Over]", "#jp-find [data-differ]", "#jp-find [data-app=ud]"):
        p.focus(sel)
        p.keyboard.press("Enter")
        assert p.evaluate(f"document.activeElement.matches('{sel}')"), sel
    p.click("#jt-understand")
    for sel in ("#jp-understand [data-app=ud]", "#jp-understand [data-win='20']"):
        p.focus(sel)
        p.keyboard.press("Enter")
        assert p.evaluate(f"document.activeElement.matches(\"{sel}\")"), sel
    assert not p.errs, p.errs
    c.close()


def test_a_mouse_click_on_a_slip_x_does_not_scroll_the_page(browser, live):
    """Focus is put back only after keyboard-made clicks: a tap on the last leg's x with the board scrolled away stays put."""
    c, p = open_(browser, live, (390, 844))
    _hand(p)
    p.click(".lad-row[data-id=jbo] .lad-add")
    p.evaluate("window.scrollTo(0, document.querySelector('.lad-tray').getBoundingClientRect().top + scrollY - 100)")
    y0 = p.evaluate("scrollY")
    assert p.evaluate("document.querySelector('.lad-row[data-id=jbo]').getBoundingClientRect().top") < 0
    p.click(".lad-tray [data-act=drop]")
    assert p.evaluate("window.__ladDemo.state.slip.length") == 0 and abs(p.evaluate("scrollY") - y0) <= 2
    c.close()
