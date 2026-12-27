"""app-feel-1222 (owner 2026-12-22: "our app feels and act's like a site"): how the installed app moves under a finger (web/v3/app-feel.*).

Real touch sequences (CDP) on a phone-size page with the app's user agent. The header and the bottom bar never move; a pull on the list
presses the page's own refresh; a player card slides over the board and back off it and leaves nothing behind; a sheet follows the finger;
a tab brings its page back where it was left; reduced motion moves nothing; a browser tab has none of it. Real Handler, fixture data only."""
import time

import pytest

from tests.test_upgrade_browser import browser, env, OWNER  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_ui_qol_1216_browser import member_flags, ROW  # noqa: F401
import whop_auth

APP = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 PropGraderApp/1.0"
SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
STATE = """() => { const q = s => document.querySelector(s), box = s => { const r = q(s).getBoundingClientRect(); return [Math.round(r.top), Math.round(r.bottom)]; },
  c = q('#hub-center'), more = q('#sc-v3-more'), dlg = q('dialog[open]');
  return {bar: box('.sc-v3-bar'), tabs: box('.sc-v3-tabs'), list: Math.round(c.getBoundingClientRect().top), top: Math.round(c.scrollTop), page: [scrollX, scrollY], card: !q('#hub-card').hidden,
    layers: document.querySelectorAll('.fe-copy, .fe-veil, .fe-scrim').length, dim: !!q('.fe-dim') && !q('.fe-dim').hidden, ring: !!q('.fe-pull') && !q('.fe-pull').hidden,
    moving: [c, q('#hub-card'), q('.sc-v3-bar'), more].filter(Boolean).map(n => getComputedStyle(n).translate).filter(t => t !== 'none').length,
    details: document.querySelectorAll('#hub-detail').length, more: more && !more.hidden ? Math.round(more.getBoundingClientRect().top) : null, sheet: dlg ? Math.round(dlg.getBoundingClientRect().top) : null,
    focus: document.activeElement.className || document.activeElement.id || document.activeElement.nodeName}; }"""
# the first prop card that is whole on the screen: a point on its name, its id and where it stands
CARD = """() => { const top = document.querySelector('.sc-v3-bar').getBoundingClientRect().bottom, end = document.querySelector('.sc-v3-tabs').getBoundingClientRect().top;
  for (const r of document.querySelectorAll('#hub-rows [data-record]')) { const b = r.getBoundingClientRect(); if (b.top > top + 4 && b.bottom < end - 4) { const n = r.querySelector('.h-player').getBoundingClientRect(); return {x: n.left + 40, y: n.top + n.height / 2, id: r.dataset.record, top: Math.round(b.top)}; } }
  return null; }"""
WHERE = "id => { const r = [...document.querySelectorAll('#hub-rows [data-record]')].find(n => n.dataset.record === id); return r ? Math.round(r.getBoundingClientRect().top) : null; }"
SEEN = "q => { const n = [...document.querySelectorAll(q)].find(n => n.getClientRects().length && n.getBoundingClientRect().width > 8); if (!n) return null; const r = n.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }"
SPY = """(() => { window.__moves = []; const o = Element.prototype.animate; Element.prototype.animate = function (f, t) { const s = JSON.stringify(f); if (/translate|scale|transform/.test(s)) window.__moves.push([this.id || this.className || this.nodeName, s]); return o.apply(this, arguments); };
  window.__felt = []; window.webkit = {messageHandlers: {propGraderResearch: {postMessage: m => window.__felt.push(m)}}}; })();"""



@pytest.fixture(autouse=True)
def one_pixel_is_one_pixel(monkeypatch):
    """the numbers in this file are both the finger's and the page's; the size the app is shown at has its own file (test_app_size_1224_browser.py)"""
    monkeypatch.setenv("SCOUT_APP_SCALE", "1")


class Finger:
    def __init__(self, c, p):
        self.p, self.cdp = p, c.new_cdp_session(p)

    def put(self, kind, x=None, y=None):
        self.cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [] if x is None else [{"x": x, "y": y, "id": 1}]})

    def drag(self, x, y, x2, y2, ms=160, steps=8, up=True):
        self.put("touchStart", x, y)
        for i in range(1, steps + 1):
            time.sleep(ms / steps / 1000)
            self.put("touchMove", x + (x2 - x) * i / steps, y + (y2 - y) * i / steps)
        if up:
            self.put("touchEnd")

    def tap(self, x, y):
        self.put("touchStart", x, y)
        time.sleep(.04)
        self.put("touchEnd")

    def on(self, q):
        at = self.p.evaluate(SEEN, q)
        assert at, f"{q} is not on the screen"
        self.tap(*at)


def member(browser, env, ua=APP, reduced=False):  # noqa: F811
    c = browser.new_context(viewport={"width": 402, "height": 778}, has_touch=True, is_mobile=True, color_scheme="dark", user_agent=ua, reduced_motion="reduce" if reduced else "no-preference")
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    c.add_init_script("try{localStorage.setItem('scout-theme','dark');localStorage.setItem('scout-tour-v1','seen')}catch(e){}" + SPY)
    p = c.new_page()
    p.set_default_timeout(25000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + "/#all-sports")
    p.wait_for_selector(ROW, timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    p.wait_for_timeout(1500)
    return c, p, Finger(c, p)


def rest(p):
    """everything has come to rest: no layer, no shift, one card"""
    p.wait_for_function("() => !document.querySelector('.fe-copy, .fe-veil, .fe-scrim') && document.querySelector('.fe-dim').hidden && document.querySelector('.fe-pull').hidden", timeout=8000)
    p.wait_for_timeout(120)
    s = p.evaluate(STATE)
    assert s["moving"] == 0 and s["layers"] == 0 and s["details"] == 1 and s["page"] == [0, 0], s
    return s


def scroll(p, y):
    p.evaluate("y => { document.querySelector('#hub-center').scrollTop = y; }", y)
    p.wait_for_timeout(350)


BACK = '#hub-detail .h-back'
# from now until the card is closed, frame by frame: how far off it is, how many parts it has, what else was built
WAY = """() => { const c = document.querySelector('#hub-card'), w = window.__way = {far: [], parts: [], layers: 0, whole: c.querySelectorAll('*').length}; window.__moves = [];
  (function look() { if (c.hidden) return; const x = getComputedStyle(c).translate, n = c.querySelectorAll('*').length; w.layers += document.querySelectorAll('.fe-copy').length;
    if (x !== 'none') { w.far.push(parseFloat(x)); if (!w.parts.includes(n)) w.parts.push(n); } requestAnimationFrame(look); })(); }"""


def test_only_the_list_moves_and_a_pull_refreshes_it(browser, env, expansion):  # noqa: F811
    c, p, f = member(browser, env)
    try:
        s0 = p.evaluate(STATE)
        for x, y, y2 in ((120, 24, 300), (200, 750, 380)):                             # on the header, on the bottom bar
            f.drag(x, y, x, y2, up=False)
            s = p.evaluate(STATE)
            f.put("touchEnd")
            assert (s["bar"], s["tabs"], s["list"], s["top"], s["page"]) == (s0["bar"], s0["tabs"], s0["list"], s0["top"], [0, 0]), s
        for _ in range(3):
            scroll(p, 1e6)                                                            # rows further down get their real height on the way
        end = p.evaluate(STATE)["top"]
        f.drag(200, 600, 200, 250, up=False)                                          # past the end of the list
        s = p.evaluate(STATE)
        f.put("touchEnd")
        assert (s["bar"], s["tabs"], s["page"], s["list"]) == (s0["bar"], s0["tabs"], [0, 0], s0["list"]) and abs(s["top"] - end) <= 2, (end, s)
        scroll(p, 0)
        p.wait_for_function("document.querySelector('#hub-center').scrollTop === 0")
        p.evaluate("() => { window.__n = 0; document.querySelector('.h-refresh[data-hub=\"refresh\"]').addEventListener('click', () => window.__n++); }")
        f.drag(200, 330, 200, 390, up=False)                                          # a short pull: the list follows, nothing is pressed
        s = p.evaluate(STATE)
        assert s["ring"] and 10 < s["list"] - s0["list"] < 60 and (s["bar"], s["tabs"]) == (s0["bar"], s0["tabs"]), s
        f.put("touchEnd")
        assert rest(p)["list"] == s0["list"] and p.evaluate("window.__n") == 0
        f.drag(200, 330, 200, 560, ms=260, steps=12, up=False)                        # a real one: the page's own refresh, once
        s = p.evaluate(STATE)
        assert s["list"] - s0["list"] > 64 and (s["bar"], s["tabs"]) == (s0["bar"], s0["tabs"]), s
        f.put("touchEnd")
        p.wait_for_function("document.querySelector('.fe-pull').classList.contains('is-on')")
        assert rest(p)["list"] == s0["list"] and p.evaluate("window.__n") == 1
        assert [m["kind"] for m in p.evaluate("window.__felt")] == ["light"]            # felt where it catches; the lines are the same, so no "done" (launch-1225; new lines, no connection: test_launch_feel_browser)
        assert p.errors == []
    finally:
        c.close()


def test_research_finishing_during_back_keeps_the_outgoing_card_intact(browser, env, expansion, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_APP_LIKE", "1")  # AppPlace.go also lets the board repaint under a closing card.
    # Hold only fixture reads. Deliver them after the app has intercepted a real Back tap.
    gate = r"""(() => {
      const json = Response.prototype.json;
      let finish;
      const wait = new Promise(done => { finish = done; });
      Response.prototype.json = async function () {
        const doc = await json.apply(this, arguments);
        if (/\/api\/upgrade\/(?:line|card-lines)\?/.test(this.url)) {
          window._cardRead = true;
          await wait;
          if (document.querySelector('#hub-card').style.pointerEvents === 'none' && !window._returnedDuringBack) {
            // Repainting the board also refreshes the line separately from the full player read.
            // Exercise that path during the slide without waiting for a second network response.
            const place = window.AppPlace, page = place.page();
            const strip = document.querySelector('#hub-decision'), original = strip.firstElementChild;
            place.go(page + 1);
            place.go(page);
            window._sameDecision = !!original && original.isConnected && strip.firstElementChild === original;
            window._returnedDuringBack = true;
          }
        }
        return doc;
      };
      window.addEventListener('click', e => {
        const panel = e.isTrusted && e.target.closest('#hub-card [data-hub="card-close"]')?.closest('#hub-card');
        if (!panel) return;
        // Begin the delayed response at the transition itself. A timer can fire after the last frame on a busy phone.
        const closing = new MutationObserver(() => {
          if (panel.style.pointerEvents !== 'none') return;
          closing.disconnect();
          finish();
        });
        closing.observe(panel, {attributes: true, attributeFilter: ['style']});
      }, true);
    })();"""
    monkeypatch.setitem(globals(), "SPY", SPY + gate)
    c, p, f = member(browser, env)
    try:
        scroll(p, 700)
        a = p.evaluate(CARD)
        f.tap(a["x"], a["y"])
        p.wait_for_function("() => !document.querySelector('#hub-card').hidden && window._cardRead")
        assert p.evaluate("typeof window.AppPlace?.go === 'function' && typeof window.AppPlace?.page === 'function'")
        assert rest(p)["card"]
        p.evaluate(WAY)
        f.on(BACK)
        p.wait_for_function("document.querySelector('#hub-card').hidden")
        assert p.evaluate("window._returnedDuringBack"), p.errors
        assert p.evaluate("window._sameDecision")
        way = p.evaluate("window.__way")
        assert way["parts"] == [way["whole"]] and not way["layers"], way
        assert not rest(p)["card"]
        f.tap(a["x"], a["y"])
        p.wait_for_function("id => document.querySelector('#hub-detail').dataset.id === id && !!document.querySelector('#hub-card .h-card-head')?.__v3Card?.doc?.record", arg=a["id"])
        assert rest(p)["card"] and not p.errors, p.errors
    finally:
        c.close()


def test_a_card_slides_over_the_board_and_leaves_nothing_behind(browser, env, expansion):  # noqa: F811
    c, p, f = member(browser, env)
    try:
        scroll(p, 700)
        a = p.evaluate(CARD)
        s0 = p.evaluate(STATE)
        f.tap(a["x"], a["y"])
        p.wait_for_function("() => !document.querySelector('#hub-card').hidden && !document.querySelector('.fe-dim').hidden")      # on its way in
        moves = p.evaluate("window.__moves")
        assert any(m[0] == "hub-card" and '"100% 0"' in m[1] for m in moves) and any(m[0] == "hub-center" and '"-24% 0"' in m[1] for m in moves), moves
        # Test closing a loaded card. The interrupted first read is covered separately above.
        p.wait_for_function("!!document.querySelector('#hub-card .h-card-head')?.__v3Card?.doc?.record")
        s = rest(p)
        assert s["card"] and s["focus"] == "hub-card-title" and s["top"] == s0["top"], s
        p.evaluate(WAY)
        f.on(BACK)
        p.wait_for_function("document.querySelector('#hub-card').hidden")
        s = rest(p)
        way = p.evaluate("window.__way")
        # the card itself slides away, whole, and nothing is built for it; the page closes it once it is out of sight
        assert [m for m in p.evaluate("window.__moves") if m[0] == "hub-card" and '"0% 0"' in m[1] and '"100% 0"' in m[1]] and way["layers"] == 0 and way["parts"] == [way["whole"]], way
        assert way["far"][0] < 40 and way["far"][-1] > 90 and way["far"] == sorted(way["far"]) and len(way["far"]) > 5, way
        assert not s["card"] and s["top"] == s0["top"] and "h-player" in s["focus"] and p.evaluate(WHERE, a["id"]) == a["top"], s
        for _ in range(3):                                                             # open, close, open, close: faster than either takes
            f.tap(a["x"], a["y"])
            p.wait_for_function("!document.querySelector('#hub-card').hidden")
            p.wait_for_timeout(60)
            p.evaluate("q => [...document.querySelectorAll(q)].find(n => n.getClientRects().length).click()", BACK)
            p.wait_for_timeout(60)
        s = rest(p)
        assert not s["card"] and s["top"] == s0["top"], s
        # the phone's own back swipe has already drawn the way out: no second one
        f.tap(a["x"], a["y"])
        p.wait_for_function("!document.querySelector('#hub-card').hidden")
        assert rest(p)["card"]
        p.evaluate("window.__moves = []")
        p.go_back()
        p.wait_for_function("document.querySelector('#hub-card').hidden")
        s = rest(p)
        assert p.evaluate("window.__moves.filter(m => m[0] === 'hub-card')") == [] and s["top"] == s0["top"] and p.evaluate(WHERE, a["id"]) == a["top"], s
        # Escape, and the board's own tab while a card is up
        for how in ("Escape", "tab"):
            f.tap(a["x"], a["y"])
            p.wait_for_function("!document.querySelector('#hub-card').hidden")
            assert rest(p)["card"]
            p.keyboard.press("Escape") if how == "Escape" else f.on('.sc-v3-tabs [data-v3-nav="board"]')
            p.wait_for_function("document.querySelector('#hub-card').hidden")
            assert rest(p)["top"] == s0["top"], how
        # what is pressed while the card is still leaving finds it closed: the tab under the finger opens at once
        f.tap(a["x"], a["y"])
        p.wait_for_function("!document.querySelector('#hub-card').hidden")
        rest(p)
        f.on(BACK)
        p.wait_for_function("document.querySelector('#hub-card').style.pointerEvents === 'none'")
        f.on('.sc-v3-tabs [data-v3-nav="slips"]')
        p.wait_for_function("document.querySelector('#hub-card').hidden && !document.querySelector('#hub-studio-section').hidden")
        assert not rest(p)["card"] and p.evaluate("document.querySelector('#hub-card').style.pointerEvents") == ""
        assert p.errors == []
    finally:
        c.close()


def test_a_card_that_was_closed_leaves_the_memory(browser, env, expansion):  # noqa: F811
    """twelve cards opened and closed with a finger on the bar's Back: the page holds as much as before (a card is about 1,400 nodes)"""
    c, p, f = member(browser, env)
    try:
        f.cdp.send("Performance.enable")
        f.cdp.send("HeapProfiler.enable")

        def nodes():
            p.wait_for_timeout(1200)
            for _ in range(4):
                f.cdp.send("HeapProfiler.collectGarbage")
                p.wait_for_timeout(60)
            return next(m["value"] for m in f.cdp.send("Performance.getMetrics")["metrics"] if m["name"] == "Nodes")

        def cards(n):
            for _ in range(n):
                a = p.evaluate(CARD)
                f.tap(a["x"], a["y"])
                p.wait_for_selector("#hub-decision")
                p.wait_for_timeout(450)
                f.on(BACK)
                p.wait_for_function("document.querySelector('#hub-card').hidden")
                p.wait_for_timeout(350)
        cards(4)                                                                      # what is built once
        was = nodes()
        cards(12)
        more = (nodes() - was) / 12
        assert more < 500, more
        assert p.errors == []
    finally:
        c.close()


def test_the_phones_own_back_finds_every_page_where_it_was(browser, env, expansion):  # noqa: F811
    """left with a tab, come back with the edge swipe, moved on, left with the swipe: the last place counts, not the first. And while
    another page stands in the list, the row the board holds on to moves nothing"""
    c, p, f = member(browser, env)
    shown = "k => !document.querySelector('#hub-' + k + '-section').hidden"
    try:
        p.evaluate("""() => { const c = document.querySelector('#hub-center'), own = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollTop'); window.__held = [];
          Object.defineProperty(c, 'scrollTop', {configurable: true, get() { return own.get.call(this); }, set(y) { if (document.querySelector('#hub-board-section').hidden && /\\bat hold\\b/.test(new Error().stack)) window.__held.push(y); own.set.call(this, y); }}); }""")
        scroll(p, 700)
        a = p.evaluate(CARD)
        f.on('.sc-v3-tabs [data-v3-nav="slips"]')
        p.wait_for_function(shown, arg="studio")
        p.wait_for_timeout(500)
        for y in (320, 900):
            p.go_back()
            p.wait_for_function(shown, arg="board")
            p.wait_for_timeout(700)
            assert p.evaluate(WHERE, a["id"]) == a["top"], (y, a, p.evaluate(STATE))
            scroll(p, y)                                                              # read on, somewhere else
            p.wait_for_timeout(500)
            a = p.evaluate(CARD)
            p.go_forward()
            p.wait_for_function(shown, arg="studio")
            p.wait_for_timeout(700)
            assert p.evaluate(STATE)["top"] == 0, y                                   # Slips opens at its own top
        p.go_back()
        p.wait_for_function(shown, arg="board")
        p.wait_for_timeout(700)
        assert p.evaluate(WHERE, a["id"]) == a["top"] and p.evaluate("window.__held") == []
        assert p.errors == []
    finally:
        c.close()


def test_a_sheet_follows_the_finger(browser, env, expansion):  # noqa: F811
    c, p, f = member(browser, env)
    more = '.sc-v3-tabs [data-v3="more"]'
    try:
        def up(q, key):
            f.on(q)
            p.wait_for_function("k => k === 'more' ? !!document.querySelector('#sc-v3-more:not([hidden])') : !!document.querySelector('dialog[open]')", arg=key)
            p.wait_for_timeout(500)
            s = p.evaluate(STATE)
            assert s[key] is not None and s["moving"] == 0, s
            return s[key]
        gone = "k => k === 'more' ? document.querySelector('#sc-v3-more').hidden : !document.querySelector('dialog[open]')"
        for q, key in ((more, "more"), ('#u-hub .rx-book-list, .sc-v3-bar .rx-book-list', "sheet")):
            top = up(q, key)
            f.drag(200, top + 12, 200, top + 90, up=False)                            # a little way down: it follows, and springs back
            s = p.evaluate(STATE)
            assert 40 < s[key] - top < 85, (key, top, s)
            time.sleep(.15)
            f.put("touchEnd")
            p.wait_for_timeout(450)
            assert p.evaluate(STATE)[key] == top, key
            f.drag(200, top + 12, 200, top + 12 + (778 - top) * .5, ms=300)           # half way: it goes
            p.wait_for_function(gone, arg=key)
            up(q, key)
            f.tap(200, max(8, top // 2))                                              # beside it: it slides away
            p.wait_for_function(gone, arg=key)
            up(q, key)
            p.keyboard.press("Escape")
            p.wait_for_function(gone, arg=key)
            p.wait_for_timeout(350)
            left = p.evaluate("k => { const n = k === 'more' ? document.querySelector('#sc-v3-more') : document.querySelector('dialog.rx-sheet'); return [n.getAttribute('style') || '', getComputedStyle(n).display, document.querySelectorAll('.fe-scrim').length]; }", key)
            assert left == ["", "none", 0], (key, left)
        up('#u-hub .rx-book-list, .sc-v3-bar .rx-book-list', "sheet")                 # its own X still closes it and gives the focus back
        f.on('dialog[open] [data-rx="close"]')
        p.wait_for_function("!document.querySelector('dialog[open]')")
        assert "rx-book-list" in p.evaluate(STATE)["focus"]
        # a sheet that is scrolled scrolls first
        top = up(more, "more")
        p.evaluate("document.querySelector('#sc-v3-more').scrollTop = 150")
        p.wait_for_timeout(150)
        f.drag(200, 400, 200, 460)
        p.wait_for_timeout(250)
        assert p.evaluate(STATE)["more"] == top and p.evaluate("document.querySelector('#sc-v3-more').scrollTop") < 150
        assert p.errors == []
    finally:
        c.close()


def test_a_tab_brings_its_page_back_where_it_was(browser, env, expansion):  # noqa: F811
    c, p, f = member(browser, env)
    try:
        scroll(p, 700)
        a = p.evaluate(CARD)
        assert a
        tabs = p.evaluate("[...document.querySelectorAll('.sc-v3-tabs [data-v3-nav]')].filter(n => n.getClientRects().length).map(n => n.dataset.v3Nav)")
        for t in [t for t in tabs if t != "board"]:
            f.on(f'.sc-v3-tabs [data-v3-nav="{t}"]')
            p.wait_for_function("document.querySelector('#hub-board-section').hidden")
            p.wait_for_timeout(300)
            f.on('.sc-v3-tabs [data-v3-nav="board"]')
            p.wait_for_function("!document.querySelector('#hub-board-section').hidden")
            p.wait_for_timeout(300)
            assert p.evaluate(WHERE, a["id"]) == a["top"] and p.evaluate("getComputedStyle(document.querySelector('#hub-center')).opacity") == "1", t
        f.on('.sc-v3-tabs [data-v3-nav="board"]')                                     # the tab already open: its list runs to the top
        p.wait_for_function("document.querySelector('#hub-center').scrollTop === 0")
        assert {"action": "haptic", "kind": "select"} in p.evaluate("window.__felt")
        assert p.errors == []
    finally:
        c.close()


@pytest.mark.parametrize("cards", ["1", "0"])
def test_a_press_answers_and_nothing_is_selected_by_mistake(browser, env, expansion, monkeypatch, cards):  # noqa: F811
    monkeypatch.setenv("SCOUT_CARDS_1223", cards)
    c, p, f = member(browser, env)
    look = "id => { const n = [...document.querySelectorAll('#hub-rows [data-record]')].find(n => n.dataset.record === id), c = getComputedStyle(n); return [+c.opacity, c.scale].concat(n.matches('.pg-card') ? c.transform : []); }"
    down, up = ([0.9, "none", "matrix(0.985, 0, 0, 0.985, 0, 0)"], [1, "none", "none"]) if cards == "1" else ([0.9, "0.985"], [1, "none"])      # the new card's own rules let no animation through
    try:
        p.wait_for_timeout(2500)                                                      # the hover rules are taken out when the page is idle
        a = p.evaluate(CARD)
        f.put("touchStart", a["x"], a["y"])
        assert p.evaluate("document.querySelectorAll('#hub-rows>.pg-card').length > 0") == (cards == "1")
        p.wait_for_function(f"([id, down]) => String(({look})(id)) === String(down)", arg=[a["id"], down], timeout=1500)      # the whole card, not only the name under the finger
        f.put("touchMove", a["x"], a["y"] - 14)
        f.put("touchMove", a["x"], a["y"] - 40)
        p.wait_for_timeout(300)
        assert p.evaluate(look, a["id"]) == up                                        # a scroll is not a press
        f.put("touchEnd")
        p.wait_for_timeout(300)
        assert not p.evaluate(STATE)["card"]
        left = p.evaluate("""() => { let n = 0; const w = l => { for (const r of l) { if (r.selectorText && r.selectorText.includes(':hover')) n++; if (r.cssRules) w(r.cssRules); } }; for (const s of document.styleSheets) { try { w(s.cssRules); } catch (e) {} } return n; }""")
        assert left == 0
        css = p.evaluate("""() => { const s = q => { const n = document.querySelector(q); return n ? getComputedStyle(n).userSelect : null; }; return [s('#hub-rows .h-player'), s('.sc-v3-tabs a'), s('#hub-q')]; }""")
        assert css == ["none", "none", "text"]
        # the keyboard goes when the list is moved, and the header never left
        p.evaluate("document.querySelector('.sc-v3-bar [data-v3=\"search\"]').click()")
        p.wait_for_function("document.activeElement.id === 'hub-q'")
        s = p.evaluate(STATE)
        assert s["page"] == [0, 0] and s["bar"][0] == 0 and p.evaluate("document.activeElement.enterKeyHint") == "search", s
        f.drag(200, 560, 200, 470)
        p.wait_for_function("document.activeElement.id !== 'hub-q'")
        assert p.errors == []
    finally:
        c.close()


def test_reduced_motion_moves_nothing(browser, env, expansion):  # noqa: F811
    c, p, f = member(browser, env, reduced=True)
    try:
        scroll(p, 700)
        a, s0 = p.evaluate(CARD), p.evaluate(STATE)
        f.tap(a["x"], a["y"])
        p.wait_for_function("!document.querySelector('#hub-card').hidden")
        s = p.evaluate(STATE)
        assert s["moving"] == 0 and not s["dim"], s
        f.on(BACK)
        p.wait_for_function("document.querySelector('#hub-card').hidden")
        s = p.evaluate(STATE)
        assert s["layers"] == 0 and s["moving"] == 0 and s["top"] == s0["top"], s
        f.on('.sc-v3-tabs [data-v3="more"]')
        p.wait_for_function("!!document.querySelector('#sc-v3-more:not([hidden])')")
        top = p.evaluate(STATE)["more"]
        f.tap(200, top // 2)
        p.wait_for_function("document.querySelector('#sc-v3-more').hidden")
        scroll(p, 0)
        p.evaluate("() => { window.__n = 0; document.querySelector('.h-refresh[data-hub=\"refresh\"]').addEventListener('click', () => window.__n++); }")
        f.drag(200, 330, 200, 560, ms=260, steps=12, up=False)                        # the pull still refreshes; the list stays put
        s = p.evaluate(STATE)
        assert s["ring"] and s["list"] == s0["list"], s
        f.put("touchEnd")
        p.wait_for_function("window.__n === 1")
        assert rest(p)["list"] == s0["list"]
        assert p.evaluate("window.__moves") == [] and p.errors == []
    finally:
        c.close()


@pytest.mark.parametrize("ua,flag", [(SAFARI, "1"), (APP, "0")], ids=["a browser tab", "switched off"])
def test_a_browser_tab_has_none_of_it(browser, env, expansion, monkeypatch, ua, flag):  # noqa: F811
    monkeypatch.setenv("SCOUT_APP_FEEL", flag)
    c, p, f = member(browser, env, ua=ua)
    try:
        got = p.evaluate("""() => ({mark: document.documentElement.hasAttribute('data-app-feel'), parts: document.querySelectorAll('[class*="fe-"]').length, tick: typeof ScoutV3.tick, html: getComputedStyle(document.documentElement).overscrollBehaviorY,
          sel: getComputedStyle(document.querySelector('#hub-rows .h-player')).userSelect, pos: getComputedStyle(document.querySelector('#hub-center')).position, touch: getComputedStyle(document.querySelector('#hub-center')).touchAction})""")
        assert got == {"mark": False, "parts": 0, "tick": "undefined", "html": "auto", "sel": "auto", "pos": "static", "touch": "auto"}, got
        a = p.evaluate(CARD)
        f.tap(a["x"], a["y"])
        p.wait_for_function("!document.querySelector('#hub-card').hidden")
        f.on("#hub-detail .h-back")
        p.wait_for_function("document.querySelector('#hub-card').hidden")
        assert p.evaluate("document.querySelectorAll('[class*=\"fe-\"]').length") == 0
        assert [m for m in p.evaluate("window.__moves") if m[0] in ("hub-card", "hub-center")] == [] and p.errors == []
    finally:
        c.close()
