"""launch-1225 4.2, mark "tour5" (on since Dec 24, 2026): the walkthrough in five steps. One sentence each, at most 20 words, nothing to scroll inside the
card, and every bold word can be read in what the step points at. SCOUT_LAUNCH_OFF=tour5: the longer walkthrough. Whoever finished that one
is not asked again. The site in a phone's browser and on a computer, and the installed app's page. TOUR_SHOTS=<folder> keeps pictures."""
import os
import re
from pathlib import Path

import pytest

import whop_auth
from tests.test_app_frame_1222_browser import APP, SAFARI
from tests.test_ui_v3_board_browser import PROD_FLAGS
from tests.test_upgrade_browser import OWNER, browser, env, no_h_scroll, sync_api  # noqa: F401

SHOTS = Path(os.environ.get("TOUR_SHOTS") or "")
STEPS = ["sports", "read", "open", "slip", "picks"]
DATE = re.compile(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d|\d:\d\d|\b20\d\d\b|ago\b")
NEVER = re.compile(r"hit rate|win rate|guarantee|\block\b|profit|beta|coming soon|Refine|Build from view|undefined|NaN", re.I)
READY = "(() => { const c = document.querySelector('.sc-tour:not([hidden]) .sc-tour__card'); return c && !c.hasAttribute('aria-busy') && c.getAttribute('data-step') === %r; })()"
# the step as the eye gets it. `lost`: a bold word that is not to be read inside the highlight, or lies under the tour's own card
SEE = r"""() => { const c = document.querySelector('.sc-tour__card'), b = c.querySelector('.sc-tour__b'), box = c.getBoundingClientRect(), spot = document.querySelector('.sc-tour__spot').getBoundingClientRect(), lost = [];
  const plain = s => s.replace(/\s+/g, ' ').trim(), hub = [...document.querySelectorAll('#u-hub, .sc-v3-bar, .sc-v3-tabs')];
  for (const w of b.querySelectorAll('b')) { let ok = false;
    for (const root of hub) { const t = document.createTreeWalker(root, NodeFilter.SHOW_TEXT); let run = null;
      for (let n; !ok && (n = t.nextNode());) { if (!n.data.trim()) continue;
        for (let e = n.parentElement, k = 0; !ok && e && k < 3; e = e.parentElement, k++) { if (![plain(e.textContent), plain(n.data)].includes(plain(w.textContent))) continue;
          const g = document.createRange(); g.selectNodeContents(n); const r = g.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2, s = getComputedStyle(n.parentElement);
          ok = r.width > 4 && s.visibility === 'visible' && x > spot.left && x < spot.right && y > spot.top && y < spot.bottom && y > 0 && y < innerHeight && !(x > box.left && x < box.right && y > box.top && y < box.bottom); } } }
    if (!ok) lost.push(plain(w.textContent)); }
  return {n: document.getElementById('sc-tour-n').textContent, title: document.getElementById('sc-tour-t').textContent, body: plain(b.innerText), bold: [...b.querySelectorAll('b')].map(x => x.textContent), lost,
    inner: b.scrollHeight - b.clientHeight, box: [box.left, box.top, box.right, box.bottom], spot: [spot.left, spot.top, spot.width, spot.height], cut: [...c.querySelectorAll('button')].filter(x => x.scrollWidth > x.clientWidth + 1).length,
    small: [...c.querySelectorAll('button')].filter(x => x.offsetHeight < 44 || x.offsetWidth < 44).map(x => x.textContent), rows: new Set([...c.querySelectorAll('.sc-tour__acts button')].map(x => Math.round(x.getBoundingClientRect().top))).size}; }"""


@pytest.fixture
def visit(browser, env, monkeypatch):  # noqa: F811
    for flag in ("SCOUT_UI_V3", "SCOUT_WORKSPACE_V2", "SCOUT_RESEARCH_1220", "SCOUT_APP_FEEL", "SCOUT_TOUR", "SCOUT_WB_POLISH", "SCOUT_WB_ALERTS", "SCOUT_PUBLIC_RECORD", *PROD_FLAGS):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    monkeypatch.delenv("SCOUT_LAUNCH_OFF", raising=False)
    opened, errors = [], []

    def go(size=(402, 778), theme="dark", ua=SAFARI, store=None, path="/#/board"):
        phone = size[0] < 900
        ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, has_touch=phone, is_mobile=phone, reduced_motion="reduce",
                                  device_scale_factor=2 if SHOTS.parts else 1, **({"user_agent": ua} if phone else {}))
        opened.append(ctx)
        ctx.route("https://**/*", lambda r: r.abort())
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        ctx.add_init_script("try { if (!localStorage.getItem('scout-theme')) { localStorage.setItem('scout-theme', '%s');%s } } catch (e) {}" % (
            theme, "".join(f" localStorage.setItem('{k}', '{v}');" for k, v in (store or {}).items())))
        p = ctx.new_page()
        p.set_default_timeout(20000)
        p.on("pageerror", lambda e: errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
        p.goto(env.url + path)
        p.wait_for_selector("#hub-rows>tr[data-record]")
        return p

    yield go
    for ctx in opened:
        ctx.close()
    assert not errors, errors


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(300)
        p.screenshot(path=str(SHOTS / f"{name}.png"))


def press(p, act):
    p.locator(f".sc-tour__card [data-tour={act}]:not(.sc-tour__x)").click()


@pytest.mark.parametrize("ua", [SAFARI, APP], ids=["site", "app"])
@pytest.mark.parametrize("size,theme", [((402, 778), "dark"), ((402, 778), "light"), ((320, 568), "dark"), ((390, 763), "light"), ((1440, 900), "dark")])
def test_five_steps_one_sentence_each_and_every_named_word_is_there(visit, size, theme, ua):
    if ua is APP and size[0] > 900:
        pytest.skip("the app is a phone")
    p = visit(size, theme, ua)
    for i, step in enumerate(STEPS):
        p.wait_for_function(READY % step)
        p.wait_for_timeout(450)
        s = p.evaluate(SEE)
        shot(p, f"{'app-' if ua is APP else ''}{size[0]}-{theme}-{i + 1}-{step}")
        assert s["n"] == f"Step {i + 1} of 5", s
        words = re.sub(r"[^\w%.+' -]", " ", s["body"]).split()
        assert 0 < len(words) <= 20 and s["body"].endswith(".") and not re.search(r"[.!?] [A-Z]", s["body"]), s
        assert not s["lost"] and (s["bold"] or step == "open"), s
        assert s["inner"] <= 0 and not s["small"] and not s["cut"] and s["rows"] == 1, s
        wide, tall = p.evaluate("[innerWidth, innerHeight]")           # the page's own pixels: the app lays 402 out as 536 (ui_v3.app_scale)
        assert s["box"][0] >= 0 and s["box"][1] >= 0 and s["box"][2] <= wide and s["box"][3] <= tall and s["spot"][2] > 8 and s["spot"][3] > 8, s
        assert not DATE.search(s["title"] + " " + s["body"]) and not NEVER.search(s["title"] + " " + s["body"]), s
        no_h_scroll(p)
        if step == "read":                                           # all three of them stand on the first row
            assert re.fullmatch(r"\S+ is the grade, \d+\.\d% the chance and [\d.]+U the stake\.", s["body"]), s
        if step == "open":                                           # the chance is in sight, not under the tour's card (which stands below the pick, or above it)
            seen = p.evaluate("() => { const r = document.querySelector('#hub-decision>.h-dec-chance>b').getBoundingClientRect(); return [r.top, r.bottom]; }")
            head = p.locator('#hub-decision').inner_text().lower()
            assert all(w in s['body'] and w in head for w in ('line', 'chance', 'stake')), (s, head)
            assert size[0] > 900 or 0 < seen[0] < seen[1] <= tall and (seen[1] <= s["box"][1] or seen[0] >= s["box"][3]), (seen, s["box"], s)
            assert p.locator("#hub-card:not([hidden])").count() == 1
        press(p, "next" if i < 4 else "finish")
    p.wait_for_selector(".sc-tour", state="hidden")
    assert p.locator("#hub-card:not([hidden])").count() == 0 and p.locator("#hub-board-section:not([hidden])").count() == 1
    p.reload()                                                       # it never opens by itself again
    p.wait_for_selector("#hub-rows>tr[data-record]")
    p.wait_for_timeout(3500)
    assert p.locator(".sc-tour:not([hidden])").count() == 0


@pytest.mark.parametrize("size,theme", [((844, 390), "dark"), ((844, 330), "light"), ((740, 360), "dark"), ((667, 375), "light"), ((932, 430), "dark"), ((568, 320), "dark")])
def test_sideways_the_card_covers_nothing_of_what_is_lit(visit, size, theme):
    """afterreview-1225: on a phone turned sideways the tour's card lay over the pick it was talking about"""
    p = visit((402, 778), theme)
    p.wait_for_function(READY % "sports")
    p.set_viewport_size({"width": size[0], "height": size[1]})       # turned while the tour is open
    for i, step in enumerate(STEPS):
        p.wait_for_function(READY % step)
        p.wait_for_timeout(500)
        s = p.evaluate(SEE)
        shot(p, f"side-{size[0]}x{size[1]}-{theme}-{i + 1}-{step}")
        (l, t, r, b), (x, y, w, h) = s["box"], s["spot"]
        assert min(r, x + w) - max(l, x) <= 0 or min(b, y + h) - max(t, y) <= 0, (step, s)
        assert l >= 0 and t >= 0 and r <= size[0] and b <= size[1] and w > 8 and h > 8 and x >= 0 and y >= 0 and x + w <= size[0] and y + h <= size[1], (step, s)
        assert not s["lost"] and s["inner"] <= 0 and not s["small"] and not s["cut"] and s["rows"] == 1, (step, s)
        if step == "read":                                           # what the sentence names stands in the light
            lit = p.evaluate("([x, y, w, h]) => { const box = document.querySelector('#hub-rows tr[data-record]'), all = [...box.querySelectorAll('*')].filter(e => !e.children.length && /^(B|61\\.2%|0\\.5U)$/.test(e.textContent.trim()) && e.offsetHeight); return [all.length >= 3, all.every(e => { const r = e.getBoundingClientRect(); return r.top >= y && r.bottom <= y + h; })]; }", s["spot"])
            assert lit == [True, True], s
        if step == "open":                                           # the line, and wherever there is room the chance and the stake, stand in the light
            lit = p.evaluate("([x, y, w, h]) => ['.v3p-sel3', '.h-dec-chance'].map(q => { const r = document.querySelector('#hub-decision>' + q).getBoundingClientRect(); return r.top >= y - 1 && r.bottom <= y + h + 1; })", s["spot"])
            assert lit == [True, size[1] >= 360], (lit, s)
        no_h_scroll(p)
        press(p, "next" if i < 4 else "finish")
    p.wait_for_selector(".sc-tour", state="hidden")


@pytest.mark.parametrize("size", [(1280, 470), (1500, 420)])
def test_a_low_window_on_a_computer_keeps_the_card_of_before(visit, size):
    """half of a computer's screen is no phone: the row is lit in step 2, the pick in step 3"""
    p = visit(size)
    for step, part in (("sports", None), ("read", "#hub-rows tr[data-record]"), ("open", "#hub-decision")):
        p.wait_for_function(READY % step)
        p.wait_for_timeout(500)
        assert p.locator(".sc-tour__card[data-low]").count() == 0
        if part:
            x, y, w, h = p.evaluate(SEE)["spot"]
            r = p.locator(part).first.bounding_box()
            assert w > 8 and h > 8 and x < r["x"] + r["width"] and r["x"] < x + w and y <= r["y"] + 40 < y + h, (step, (x, y, w, h), r)
        press(p, "next")


def test_turned_back_upright_the_card_is_the_one_of_before(visit):
    p = visit()
    p.wait_for_function(READY % "sports")
    p.wait_for_timeout(300)
    was = p.evaluate(SEE)["box"]
    for w, h in ((778, 402), (402, 778)):
        p.set_viewport_size({"width": w, "height": h})
        p.wait_for_timeout(500)
    assert p.evaluate(SEE)["box"] == was and p.locator(".sc-tour__card[data-low]").count() == 0


def test_a_member_who_finished_the_longer_tour_is_not_asked_again(visit):
    p = visit(store={"scout-tour-v1": "seen"})
    p.wait_for_function("!!window.scoutTour && window.scoutTour.key === 'scout-tour-v1'")
    p.wait_for_timeout(4000)
    assert p.locator(".sc-tour:not([hidden])").count() == 0
    p.evaluate("window.scoutTour.start()")                           # asked for, it is the short one; its last step leads to everything else
    for step in STEPS[:-1]:
        p.wait_for_function(READY % step)
        press(p, "next")
    p.wait_for_function(READY % "picks")
    press(p, "guide")
    p.wait_for_selector("#sc-guide:not([hidden])")
    assert "What everything does" in p.locator("#sc-guide").inner_text()


@pytest.mark.parametrize("chip", ["", "Lean Over"], ids=["none", "lean"])
def test_a_row_without_a_letter_is_read_as_it_is(visit, chip):
    p = visit(store={"scout-tour-v1": "seen"})
    # Late board responses redraw the graded fixture while step one is open. Keep the intended chips on each redraw.
    p.evaluate('''t => {
        const rows = document.getElementById('hub-rows');
        const apply = () => rows.querySelectorAll('.h-grade').forEach(e => {
            if (!t) e.remove();
            else if (e.textContent !== t) e.textContent = t;
        });
        new MutationObserver(apply).observe(rows, {childList: true, subtree: true});
        apply();
    }''', chip)
    p.evaluate("window.scoutTour.start()")
    p.wait_for_function(READY % "sports")
    press(p, "next")
    p.wait_for_function(READY % "read")
    assert set(p.locator("#hub-rows .h-grade").all_text_contents()) == ({chip} if chip else set())
    body = p.locator(".sc-tour__b").inner_text()
    assert "is the grade" not in body and ("the chance of Grader’s side" in body or body.startswith("Each card shows")), body


def test_read_step_follows_replaced_row_and_changed_grade(visit):
    p = visit(store={"scout-tour-v1": "seen"})
    # Finish the initial board requests before replacing its rows below.
    # A real reply arriving mid-simulation can overwrite the injected grade.
    p.wait_for_load_state("networkidle")
    p.evaluate("window.scoutTour.start()")
    p.wait_for_function(READY % "sports")
    press(p, "next")
    p.wait_for_function(READY % "read")
    assert "is the grade" in p.locator("#sc-tour-b").inner_text()
    p.evaluate("""() => {
        const rows = document.getElementById('hub-rows');
        const next = rows.cloneNode(true);
        next.querySelectorAll('.h-grade').forEach(e => e.textContent = 'Lean Over');
        next.querySelectorAll('.pc-stake b,.sc-stake b').forEach(e => e.textContent = '0U');
        rows.replaceChildren(...next.childNodes);
    }""")
    p.wait_for_function("document.getElementById('sc-tour-b').innerText.includes('is the chance of Grader’s side')", timeout=2000)
    body = p.locator("#sc-tour-b").inner_text()
    assert "is the grade" not in body and "0U the stake" in body, body
    p.evaluate("document.querySelectorAll('#hub-rows .h-grade').forEach(e => e.textContent = 'A-')")
    p.wait_for_function("document.getElementById('sc-tour-b').innerText.startsWith('A- is the grade')", timeout=2000)


def test_the_open_step_waits_until_the_line_chance_and_stake_have_their_places(visit):
    """The card's title is there first. Seen once in WebKit: the step stood before the pick below it was finished."""
    p = visit(store={"scout-tour-v1": "seen"})
    p.evaluate("window.scoutTour.start()")
    p.wait_for_function(READY % "sports")
    press(p, "next")
    p.wait_for_function(READY % "read")
    p.evaluate("document.querySelector('#hub-rows>tr[data-record] .h-player').click()")
    p.wait_for_selector("#hub-detail>#hub-decision.v3p-line")
    p.wait_for_timeout(600)
    p.evaluate("document.querySelector('#hub-decision').classList.remove('v3p-line')")      # as it is before player.js has drawn it
    press(p, "next")
    p.wait_for_timeout(500)
    assert not p.evaluate(READY % "open")
    p.evaluate("document.querySelector('#hub-decision').classList.add('v3p-line')")
    p.wait_for_function(READY % "open", timeout=900)


def test_without_the_mark_it_is_the_tour_of_before(visit, monkeypatch):
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "tour5")
    p = visit()
    p.wait_for_function(READY % "sports")
    assert int(p.locator("#sc-tour-n").inner_text().split()[-1]) > 7 and "Tabs appear when a sport has open lines." in p.locator(".sc-tour__b").inner_text()


@pytest.mark.parametrize("ua", [SAFARI, APP], ids=["site", "app"])
def test_another_page_under_the_open_tour_closes_it(visit, ua):
    """A link, an alert or Back moved the page on while the first step stood there: the step pointed at nothing, over the wrong page."""
    p = visit(ua=ua)
    p.wait_for_function(READY % "sports")
    p.evaluate("location.hash = '#/slips?tab=build'")
    p.wait_for_selector(".sc-tour", state="hidden")
    p.wait_for_selector("#hub-generation-count", state="attached")
    p.wait_for_function("document.querySelector('#hub-board-section').hidden")
    assert p.evaluate("location.hash").startswith("#/slips") and not p.evaluate("document.documentElement.classList.contains('sc-tour-on')")
    p.go_back()                                                      # and Back is the board, without the tour coming back
    p.wait_for_selector("#hub-board-section:not([hidden])")
    p.wait_for_timeout(2500)
    assert p.locator(".sc-tour:not([hidden])").count() == 0


def test_the_first_sentence_follows_the_sport_count_while_it_stands(visit):
    p = visit((402, 778), "dark", APP)
    p.wait_for_function(READY % "sports")
    p.evaluate("document.querySelector('.rx-sport-list').innerHTML = '99 sports'")
    p.wait_for_function("document.querySelector('#sc-tour-b b').textContent === '99 sports'", timeout=3000)
    press(p, "next")                                                 # and never writes into a later step
    p.wait_for_function(READY % "read")
    was = p.locator("#sc-tour-b").inner_text()
    p.evaluate("document.querySelector('.rx-sport-list').innerHTML = '98 sports'")
    p.wait_for_timeout(300)
    assert p.locator("#sc-tour-b").inner_text() == was and "sports" not in was
