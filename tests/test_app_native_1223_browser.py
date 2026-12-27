"""app-native-1223: the installed app opens where it was left, stays current by itself and never shows an empty page (web/v3/app-open.js,
app-live.js, app-first.html). WebKit with the iPhone app's user agent and the real Handler over the local fixture; nothing leaves this
computer. "Closing the app" keeps what a phone keeps (localStorage and cookies) and loses what it loses (sessionStorage)."""
import json
import re

import pytest

import whop_auth
from tests.test_app_frame_1222_browser import webkit, still, APP, SAFARI, TOP  # noqa: F401
from tests.test_ui_v3_board_browser import PROD_FLAGS, ROW
from tests.test_upgrade_browser import env, OWNER  # noqa: F401

ON = "k => { const n = document.querySelector(k + '[aria-pressed=\"true\"]'); return n ? n.dataset.id : null; }"
SPORT, BOOK = "#hub-sports [data-id]", "#hub-platform [data-id]"
TAB = "() => { const n = document.querySelector('.sc-v3-tabs [aria-current=\"page\"]'); return n ? n.dataset.v3Nav || n.dataset.v3 : null; }"
PLACE = "JSON.parse(localStorage.getItem('scout-app-place') || 'null')"


@pytest.fixture
def phone(webkit, env, monkeypatch):  # noqa: F811
    for flag in ("SCOUT_UI_V3", "SCOUT_WORKSPACE_V2", "SCOUT_RESEARCH_1220", "SCOUT_APP_FEEL", "SCOUT_TOUR", "SCOUT_WB_POLISH", "SCOUT_WB_ALERTS", "SCOUT_PUBLIC_RECORD", *PROD_FLAGS):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    opened = []

    def launch(path="/#/board", kept=None, ua=APP, w=402, h=778, setup=None, wait=ROW, standalone=False, until="load", theme=None):
        ctx = webkit.new_context(user_agent=ua, viewport={"width": w, "height": h}, has_touch=True, storage_state=kept)
        opened.append(ctx)
        ctx.route("https://**/*", lambda route: route.abort())
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        ctx.add_init_script("try { localStorage.setItem('scout-tour-v1', 'seen');" + (f"localStorage.setItem('scout-theme', '{theme}')" if theme else "") + "} catch (e) {}")
        if standalone:
            ctx.add_init_script("Object.defineProperty(Navigator.prototype, 'standalone', {configurable: true, get: () => true})")
        p = ctx.new_page()
        p.errors, p.asked = [], []
        p.on("pageerror", lambda exc: p.errors.append(str(exc)) if "ResizeObserver" not in str(exc) else None)
        p.on("request", lambda r: p.asked.append(r.url.split("/api/upgrade/")[1]) if "/api/upgrade/" in r.url else None)
        p.set_default_timeout(9000)
        if setup:
            setup(p)
        p.goto(env.url + path, wait_until=until)
        if wait:
            p.wait_for_selector(wait, timeout=20000)
        return p

    yield launch
    for ctx in opened:
        ctx.close()


def close_app(p, place=None):
    """the member leaves the app; -> what the phone keeps. place: wait until this is what it remembers"""
    if place:
        p.wait_for_function(f"([k, v]) => {{ const p = {PLACE}; return p && p[k] === v }}", arg=list(place))
    kept = p.context.storage_state()
    p.context.close()
    return kept


def remembers(env, **place):  # noqa: F811
    return {"cookies": [], "origins": [{"origin": env.url, "localStorage": [{"name": "scout-app-place", "value": json.dumps(place)}]}]}


# ---------------------------------------------------------------- the last sport, app and tab
def test_the_last_sport_and_app_are_back_and_asked_for_first(phone):
    p = phone("/#/board?sport=nfl")
    assert p.evaluate(ON, SPORT) == "nfl"
    p.locator(".rx-book-list").click()   # Apps, as on the site
    p.locator('dialog[open] .rx-book-menu [data-rid="prizepicks"]').click()
    p.wait_for_function("document.querySelector('#hub-platform [data-id=\"prizepicks\"]').getAttribute('aria-pressed') === 'true'")
    kept = close_app(p, ("book", "prizepicks"))

    q = phone(kept=kept)                                                     # the iPhone app always opens "/#/board"
    assert q.evaluate(ON, SPORT) == "nfl" and q.evaluate(ON, BOOK) == "prizepicks"
    boards = [a for a in q.asked if a.startswith("board")]
    assert boards[0] in ("board-first?sport=nfl", "board?sport=nfl")          # (its small first page goes ahead of it)
    boards = [a for a in boards if not a.startswith("board-first")]
    assert boards and boards[0] == "board?sport=nfl"                         # the first board it asks for is the one it opens on
    assert set(q.evaluate("[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(r => r.dataset.record.split('|').slice(0, 2).join())")) == {"nfl,prizepicks"}
    assert not q.errors


def test_the_last_tab_is_back_and_the_board_behind_it_keeps_its_sport(phone):
    p = phone("/#/board?sport=nfl")
    p.locator('.sc-v3-tabs [data-v3-nav="slips"]').click()
    p.locator('.h-studio-tabs [data-id="build"]').click()
    kept = close_app(p, ("sub", "build"))

    q = phone(kept=kept, wait='.h-studio-tabs [data-id="build"][aria-selected="true"]')
    q.wait_for_function("document.querySelector('.sc-v3-tabs [data-v3-nav=\"slips\"]').getAttribute('aria-current') === 'page'")
    assert q.locator("#hub-studio-section").is_visible() and q.locator("#hub-board-section").is_hidden()
    q.locator('.sc-v3-tabs [data-v3-nav="board"]').click()
    q.wait_for_selector(ROW)
    assert q.evaluate(ON, SPORT) == "nfl"
    for tab in ("picks", "edge"):
        q.locator(f'.sc-v3-tabs [data-v3-nav="{tab}"]').click()
        q.wait_for_function(f"document.querySelector('.sc-v3-tabs [data-v3-nav=\"{tab}\"]').getAttribute('aria-current') === 'page'")
        q.wait_for_function(f"{PLACE}.at !== 'board'")
        tool = q.evaluate("() => { const n = document.querySelector('.sc-v3-edge [aria-current]'); return n ? n.dataset.v3Edge : 'picks' }")
        q.wait_for_function(f"t => {PLACE}.at === t", arg=tool)
    kept = close_app(q)
    r = phone(kept=kept, wait="#u-hub")
    r.wait_for_function("document.querySelector('.sc-v3-tabs [data-v3-nav=\"edge\"]').getAttribute('aria-current') === 'page'")
    assert not r.errors


def test_the_form_view_is_back(phone):
    p = phone("/#/board?sport=nba")
    p.locator('.rx-tabs [data-rid="form"]').click()
    kept = close_app(p, ("form", True))
    q = phone(kept=kept, wait='#hub-board-section[data-rx-mode="form"]')
    assert q.locator('.rx-tabs [data-rid="form"]').get_attribute("aria-pressed") == "true" and not q.errors


@pytest.mark.parametrize("place", [dict(at="board", sport="cricket", book="all"), dict(at="board", sport="mlb", book="sleeper"),
                                   dict(at="board", sport="nba", book="gone_book"), dict(at="nowhere", sport="nba"), dict(at="board", sport="<script>")])
def test_a_place_that_is_gone_opens_a_full_board(phone, env, place):  # noqa: F811
    p = phone(kept=remembers(env, key=f"scout-board-state:{OWNER}", **place))
    assert p.locator(ROW).count() > 0
    p.wait_for_function(f"({ON})('{BOOK}') === 'all'")
    assert p.evaluate(ON, SPORT) == ("nba" if place["sport"] == "nba" and place["at"] == "board" else "all") and not p.errors


def test_an_app_without_lines_today_opens_on_all(phone, env):  # noqa: F811
    for m in env.sports.boards["nfl"][0]["markets"]:                          # Underdog lists nothing for the NFL today
        m["q"] = [q for q in m["q"] if "underdog" not in json.dumps(q)]
    env.sports.boards["nfl"][0]["markets"] = [m for m in env.sports.boards["nfl"][0]["markets"] if m["q"]]
    p = phone(kept=remembers(env, at="board", sport="nfl", book="underdog", key=f"scout-board-state:{OWNER}"))
    assert p.evaluate(ON, SPORT) == "nfl" and p.evaluate(ON, BOOK) == "all" and p.locator(ROW).count() > 0 and not p.errors


@pytest.mark.parametrize("path,hash_", [("/#/board?sport=nba", "#/board?sport=nba"), ("/#/slips?tab=build", "#/slips?tab=build"), ("/#/picks", "#/picks")])
def test_an_address_with_a_place_of_its_own_wins(phone, env, path, hash_):  # noqa: F811
    p = phone(path, kept=remembers(env, at="ev", sport="nfl", book="all"), wait="#u-hub")
    assert p.evaluate("location.hash") == hash_


def test_it_happens_once_per_opening_and_only_in_the_app(phone, env, monkeypatch):  # noqa: F811
    kept = remembers(env, at="board", sport="nfl", book="all")
    p = phone(kept=kept)
    assert p.evaluate("location.hash") == "#/board?sport=nfl"
    p.goto("about:blank")
    p.goto(env.url + "/#/board")                                              # signed in again, or loaded again: the page's own start
    p.wait_for_selector(ROW, timeout=20000)
    assert p.evaluate("location.hash") == "#/board"
    q = phone(kept=kept, ua=SAFARI)
    assert q.evaluate("location.hash") == "#/board" and q.evaluate(f"{PLACE}.sport") == "nfl"      # a browser tab neither reads nor writes it
    r = phone("/", kept=kept, ua=SAFARI, standalone=True)                     # opened from the home screen: the same, from the script bundle
    assert r.evaluate("location.hash") == "#/board?sport=nfl" and r.evaluate(ON, SPORT) == "nfl"
    monkeypatch.setenv("SCOUT_APP_FEEL", "0")
    assert phone(kept=kept).evaluate("location.hash") == "#/board"


# ---------------------------------------------------------------- the first frame
def hold(p):
    """every request but the page itself waits; p.let(but=...) answers them, except those whose address holds one of `but`"""
    p.held, p.but = [], None

    def handler(route):
        url = route.request.url
        if route.request.resource_type == "document":
            return route.fallback()
        if p.but is None or any(b in url for b in p.but):
            return p.held.append(route)
        route.fallback()

    def let(but=()):
        waiting, p.held, p.but = p.held, [], tuple(but)
        for r in waiting:
            handler(r)
    p.let = let
    p.route("**/*", handler)


FRAME = """() => { const f = document.getElementById('af-first'); if (!f) return null;
  const all = q => [...f.querySelectorAll(q)].filter(n => n.getClientRects().length), t = q => all(q).map(n => n.textContent.trim());
  return {brand: t('.a-bar b')[0], title: t('.a-h')[0] || t('.a-band')[0] || '', tabs: t('.a-tabs a'), lit: t('.a-tabs .a-on')[0] || '', view: t('.a-vw b')[0] || '', all: t('.a-sp b')[0] || '', tool: t('.a-st .a-on')[0] || '', slip: t('.a-3 .a-on')[0] || '',
    rows: all('.a-rows>div').length, back: getComputedStyle(f).backgroundColor, light: f.classList.contains('a-l'),
    covers: [[4, 4], [200, 60], [200, 300], [200, innerHeight - 60], [innerWidth - 4, innerHeight - 4]].every(([x, y]) => f.contains(document.elementFromPoint(x, y)))}; }"""
PAINTED = "performance.getEntriesByName('first-contentful-paint').length"


def test_the_first_frame_waits_for_nothing(phone, env, monkeypatch):  # noqa: F811
    p = phone("/#/board?sport=nfl", setup=hold, wait=None, until="commit", theme="dark")
    p.wait_for_function(PAINTED)                                              # WebKit has put it on the screen
    f = p.evaluate(FRAME)
    assert f == {"brand": "Prop Grader", "title": "", "tabs": ["Board", "Slips 0", "Edge", "My picks", "More"], "lit": "Board", "view": "Props", "all": "", "tool": "", "slip": "",
                 "rows": 6, "back": "rgb(12, 14, 17)", "light": False, "covers": True}
    assert {r.request.resource_type for r in p.held} >= {"stylesheet", "script"} and p.evaluate("!window.ScoutV3")      # nothing has been answered
    q = phone("/#/board?sport=nfl", setup=hold, wait=None, until="commit", theme="light")
    q.wait_for_function(PAINTED)
    assert q.evaluate(FRAME)["back"] == "rgb(246, 247, 249)"
    monkeypatch.setenv("SCOUT_APP_FEEL", "0")
    r = phone("/#/board?sport=nfl", setup=hold, wait=None, until="commit")
    r.wait_for_timeout(1500)
    assert r.evaluate(f"[document.getElementById('af-first'), {PAINTED}]") == [None, 0]                                # the page as it was: empty until its style sheets are in


@pytest.mark.parametrize("path,want", [
    ("/#/slips?tab=build", dict(title="SlipsSaved to your account · available on your other devices", lit="Slips 0", slip="Auto-build", rows=0)), ("/#/ev", dict(title="EV", lit="Edge", tool="EV", rows=0)),
    ("/#/tools?v3=moneylines", dict(title="", lit="Edge", tool="Moneylines", rows=0)), ("/#/picks", dict(title="My picks", lit="My picks", tool="", rows=0)), ("/#/board", dict(title="", lit="Board", all="All", rows=6)),
    ("/#/board?v3=moves&sport=nba", dict(title="", lit="Edge", tool="Line moves", view="Props", all="")), ("/?sport=soccer", dict(title="", lit="Board", view="Props", all="")),
    ("/?view=classic", dict(brand="Prop Grader", title="", view="", rows=0))])
def test_every_start_has_its_own_first_frame(phone, path, want):
    p = phone(path, setup=hold, wait=None, until="commit")
    p.wait_for_selector("#af-first", state="attached")
    f = p.evaluate(FRAME)
    assert {k: f[k] for k in want} == want and f["covers"]


BAR = {".a-bar": ".sc-v3-bar", ".a-bar img": ".sc-v3-bar .sc-brand img", ".a-bar i:nth-of-type(1)": ".sc-v3-bar [data-v3-bell]", ".a-bar i:nth-of-type(2)": ".sc-v3-bar [data-v3-help]",
       ".a-bar i:nth-of-type(3)": '.sc-v3-bar [data-v3="search"]', ".a-bar i:nth-of-type(4)": '.sc-v3-bar [data-v3="theme"]', ".a-tabs": ".sc-v3-tabs", ".a-tabs a:nth-child(1)": '.sc-v3-tabs [data-v3-nav="board"]',
       ".a-tabs a:nth-child(2) span": '.sc-v3-tabs [data-v3-nav="slips"] span', ".a-tabs a:nth-child(5)": '.sc-v3-tabs [data-v3="more"]'}
SAME = {**BAR, ".a-no": ".rx-sport-list", ".a-ap": ".rx-book-list", ".a-vw b": '.rx-tabs [data-rid="board"]', ".a-vw span": '.rx-tabs [data-rid="form"]', ".a-vw .a-c": '.rx-tabs [data-rid="community"]', ".a-vw .a-x": ".rx-tabs .rx-explore",
        ".a-go": '.rx-actions [data-rx="use-view"]', ".a-fi": '.rx-actions [data-rx="filters"]', ".a-to": ".pg-board-tools", ".a-rows>div": "#sc-bd-skel>div", ".a-rows>div:last-child": "#sc-bd-skel>div:last-child", ".a-rows i": "#sc-bd-skel .k-f", ".a-rows s u": "#sc-bd-skel .k-b i"}
PLACES = """qs => qs.map(q => { const n = document.querySelector(q); if (!n) return q; const r = n.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(x => Math.round(x * 2) / 2); })"""


@pytest.mark.parametrize("w,h", [(402, 778), (430, 860), (390, 763), (375, 667), (320, 568), (536, 1037), (573, 1147), (500, 889), (427, 757)])
def test_the_page_takes_over_without_a_move(phone, w, h):
    p = phone("/#/board?sport=nba", setup=hold, wait=None, until="commit", w=w, h=h)
    p.wait_for_function(PAINTED)
    p.evaluate("document.addEventListener('scout-app-ready', () => window.__ready = performance.now())")
    p.let(but=("/api/upgrade/board", "/api/upgrade/me"))                      # styles, scripts and letters come in, the frame still waits for the page under it
    p.wait_for_function("window.ScoutV3 && document.fonts.status === 'loaded'")
    p.wait_for_timeout(300)
    assert p.evaluate("!!document.getElementById('af-first') && !window.__ready && !document.getElementById('af-first').inert") and p.evaluate(FRAME)["covers"]      # no tap falls through
    first = p.evaluate(PLACES, ["#af-first " + q for q in SAME])
    p.let(but=("/api/upgrade/board",))
    p.wait_for_function("window.__ready && !document.getElementById('af-first')")
    still(p)
    page = p.evaluate(PLACES, list(SAME.values()))
    far = lambda a, b: isinstance(b, str) or any(abs(x - y) > 1 for x, y in zip(a, b))  # noqa: E731
    # the fixture's board names its sports only with its first answer: the sports button is measured then
    off = {k: (a, b) for k, a, b in zip(SAME, first, page) if k != ".a-no" and far(a, b)}
    assert not off, off
    p.let()
    p.wait_for_selector(ROW)
    p.wait_for_selector(".rx-sport-list", state="visible")
    menu = p.evaluate(PLACES, [".rx-sport-list"])[0]
    assert not far(first[list(SAME).index(".a-no")][:2], menu[:2]) and menu[3] == 34, menu
    assert p.evaluate("document.querySelector('#hub-rows').contains(document.elementFromPoint(200, 300))") and not p.errors


@pytest.mark.parametrize("path,parts", [
    ("/#/slips?tab=build", {".a-band": ".sb-band", ".a-3": ".h-studio-tabs", ".a-3 .a-on": '.h-studio-tabs [aria-selected="true"]', ".a-3 u": "#hub-studio-tab-n"}),
    ("/#/ev", {".a-st i": ".sc-v3-edge__h", ".a-st>div": ".sc-v3-edge__list", ".a-st .a-on": ".sc-v3-edge [aria-current]"}),
    ("/#/tools?v3=moneylines", {".a-st i": ".sc-v3-edge__h", ".a-st>div": ".sc-v3-edge__list"}),
    ("/#/board?v3=moves&sport=nba", {".a-st i": ".sc-v3-edge__h", ".a-st>div": ".sc-v3-edge__list", ".a-vw b": '.rx-tabs [data-rid="board"]', ".a-to": ".pg-board-tools"})])
def test_the_other_pages_take_over_without_a_move(phone, path, parts):
    parts = {**BAR, **parts}
    p = phone(path, setup=hold, wait=None, until="commit")
    p.wait_for_function(PAINTED)
    p.let(but=("/api/upgrade/me",))
    p.wait_for_function("window.ScoutV3 && document.fonts.status === 'loaded'")
    p.wait_for_timeout(300)
    first = p.evaluate(PLACES, ["#af-first " + q for q in parts])
    p.let()
    p.wait_for_function("!document.getElementById('af-first')", timeout=20000)
    p.wait_for_selector(list(parts.values())[-1], state="visible")
    p.wait_for_timeout(600)
    still(p)
    page = p.evaluate(PLACES, list(parts.values()))
    off = {k: (a, b) for k, a, b in zip(parts, first, page) if isinstance(b, str) or any(abs(x - y) > 1 for x, y in zip(a, b))}
    assert not off and not p.errors, off


def test_without_community_the_first_frame_has_no_word_of_it(phone, monkeypatch):
    seen = "[...document.querySelectorAll('#af-first .a-vw>*')].filter(n => n.getClientRects().length).map(n => n.innerText.trim())"
    for on, words in (("1", ["Props", "Form", "Community", ""]), ("0", ["Props", "Form", "Explore"])):      # "" = Explore as an icon, as on the page
        monkeypatch.setenv("SCOUT_COMMUNITY_SLIPS", on)
        p = phone("/#/board?sport=nba", setup=hold, wait=None, until="commit")
        p.wait_for_function(PAINTED)
        assert p.evaluate(seen) == words, on


def test_a_tab_pressed_in_the_first_frame_is_where_it_opens(phone):
    p = phone("/#/board?sport=nba", setup=hold, wait=None, until="commit")
    p.wait_for_function(PAINTED)
    p.locator('#af-first [data-k="slips"]').click()
    assert p.evaluate(FRAME)["title"].startswith("Slips")
    p.let()
    p.wait_for_function("!document.getElementById('af-first')", timeout=20000)
    p.wait_for_function("document.querySelector('.sc-v3-tabs [data-v3-nav=\"slips\"]').getAttribute('aria-current') === 'page'")
    assert p.locator("#hub-studio-section").is_visible() and not p.errors


def test_a_part_that_does_not_arrive_is_asked_for_again_then_said(phone):
    asked = []

    def lose(times):
        def setup(p):
            def handler(route):
                asked.append(1)
                route.fulfill(status=503, body="") if len(asked) <= times else route.fallback()
            p.route("**/v3/member.js*", handler)
        return setup
    p = phone("/#/board?sport=nba", setup=lose(1), wait=None)                 # lost once: the app loads itself again and nobody notices
    p.wait_for_function("window.ScoutV3 && !document.getElementById('af-first')", timeout=20000)
    p.wait_for_selector(ROW)
    assert len(asked) == 2
    asked.clear()
    q = phone("/#/board?sport=nba", setup=lose(2), wait=None)
    q.wait_for_selector("#af-first.a-fail .a-err button")
    assert q.locator("#af-first .a-err").inner_text().split("\n")[0] == "The board did not load." and q.locator("#af-first .a-tabs").is_visible()
    q.wait_for_timeout(1600)
    assert len(asked) == 2                                                    # it does not go round and round
    q.locator("#af-first .a-err button").click()
    q.wait_for_function("window.ScoutV3 && !document.getElementById('af-first')", timeout=20000)
    q.wait_for_selector(ROW)
    assert len(asked) == 3


HIT = "document.querySelector('#hub-rows').contains(document.elementFromPoint(200, 420))"


@pytest.mark.parametrize("part,comes", [("/upgrade/potd.js", False), ("/upgrade/review-ask.js", False), ("/upgrade/hub-plus.css", False), ("/v3/member.css", True)])
def test_a_missing_part_never_covers_a_board_that_works(phone, monkeypatch, part, comes):
    """what counts is what stands there: the board, its frame and its styles. A script beside them that is lost takes nothing away and starts
    nothing again; a style sheet is asked for once more in its place"""
    for flag in ("SCOUT_POTD", "SCOUT_REVIEW_ASK"):
        monkeypatch.setenv(flag, "1")
    asked, starts = [], []

    def setup(p):
        def lose(route):
            asked.append(route.request.url)                                   # (comes: it is there when the app asks for it once more)
            route.fallback() if comes and "r=" in route.request.url else route.fulfill(status=503, body="busy")
        p.on("request", lambda r: starts.append(r.url) if r.resource_type == "document" else None)
        p.route("**" + part + "*", lose)
    p = phone("/#/board?sport=nba", setup=setup)
    p.wait_for_function("!document.getElementById('af-first')")
    p.wait_for_timeout(3000)                                                  # longer than the app waits before it starts itself again
    assert len(starts) == 1 and asked and len({u for u in asked if "r=" in u}) == part.endswith(".css"), (starts, asked)      # (WebKit reads a sheet again when its media changes)
    assert p.evaluate(HIT) and p.locator(ROW).count() > 0 and not p.locator(".a-fail").count()
    if part == "/v3/member.css":
        assert p.evaluate("getComputedStyle(document.querySelector('.sc-v3-tabs')).position") == "fixed"


# ---------------------------------------------------------------- the tab that is open
def test_the_tab_that_is_open_runs_its_page_to_the_top(phone):
    p = phone("/#/board?sport=nba")
    long = "() => { const c = document.querySelector('#hub-center'); c.scrollTop = 260; return c.scrollTop; }"
    for tab in ("board", "slips", "edge", "picks"):
        t = p.locator(f'.sc-v3-tabs [data-v3-nav="{tab}"]')
        if tab != "board":
            t.click()
            p.wait_for_function(f"document.querySelector('.sc-v3-tabs [data-v3-nav=\"{tab}\"]').getAttribute('aria-current') === 'page'")
        if tab == "slips":
            p.locator('.h-studio-tabs [data-id="build"]').click()
        p.wait_for_timeout(300)
        if p.evaluate(long) > 40:
            p.wait_for_timeout(200)
            t.click()
            p.wait_for_function("document.querySelector('#hub-center').scrollTop === 0")
        else:
            assert tab in ("edge", "picks")                                   # nothing to scroll there in this fixture
    assert not p.errors


# ---------------------------------------------------------------- without a connection, and back
class Boards:
    """what the page asks for its boards and what it gets: .asked = [(sport, held mark)]; .rows(doc) may change an answer; .mode"""

    def __init__(self, clock=True):
        self.asked, self.mode, self.change, self.clock, self.held, self.small = [], "ok", None, clock, [], False

    def __call__(self, p):
        if self.clock:
            p.context.clock.install()
        else:                                                                 # a phone that sleeps: its timers stand still, the time of day goes on
            p.add_init_script("{ const now = Date.now.bind(Date); window.__later = 0; Date.now = () => now() + window.__later; }")
        p.route("**/api/upgrade/board*", self.answer)
        p.route("**/api/upgrade/live?*", self.live)

    def live(self, route):
        """the small questions between two board reads (live-1223, tests of their own): a server that is gone, slow or behind is it for them
        too, and what changed on a board comes with the whole board here (.small = True: as the server really answers)"""
        if self.mode != "ok":
            return self.fail(route)
        if "live?board=" in route.request.url and not self.small:
            return route.fulfill(status=200, content_type="application/json", body='{"v":1,"full":true}')
        route.fallback()

    def fail(self, route):
        if self.mode == "slow":                                               # it takes the question and does not answer
            return self.held.append(route)
        if self.mode == "lost":
            return route.abort("connectionrefused")
        if self.mode == "gate":                                               # the proxy in front of a server that is not there
            return route.fulfill(status=502, content_type="text/html", body="<h1>Bad Gateway</h1>")
        route.fulfill(status=500, content_type="application/json", body='{"error":"read failed"}')      # "busy"

    def answer(self, route):
        q = route.request
        if "/board-first" in q.url:                                           # the small first page (board-first-1222) is not a board read
            return route.fallback()
        mark = q.headers.get("if-none-match")
        self.asked.append((q.url.rpartition("sport=")[2] if "sport=" in q.url else "cs2", mark))
        if self.mode != "ok":
            return self.fail(route)
        if not self.change:
            return route.fallback()
        r = route.fetch(headers={k: v for k, v in q.headers.items() if k != "if-none-match"})
        doc = r.json()
        self.change(doc)
        route.fulfill(status=200, content_type="application/json", headers={"ETag": '"changed"'}, body=json.dumps(doc))


def quiet(p, b, first=0):
    """the page has asked what it wants to ask: at least `first` boards, and none for a second (this computer may be slow)"""
    n, calm = -1, 0
    for _ in range(150):
        n, calm = len(b.asked), calm + 1 if len(b.asked) == n else 0
        if calm >= 10 and n >= first:
            return
        p.wait_for_timeout(100)
    raise AssertionError((first, b.asked))


ROWS = "[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(r => r.dataset.record)"
LINE = "(document.querySelector('.af-off:not([hidden])') || {textContent: ''}).textContent"


def seconds(p, n, step=3):
    """in small steps: a jump over 15 s would end the page's own patience and the app's second question in the same moment"""
    for _ in range(int(n // step)):
        p.clock.fast_forward(step * 1000)
        p.wait_for_timeout(90)


def minutes(p, n):
    seconds(p, n * 60, 5)


def test_without_a_connection_the_last_board_stays_and_it_comes_back_by_itself(phone):
    b = Boards()
    p = phone("/#/board?sport=nba", setup=b)
    rows, line = p.evaluate(ROWS), p.evaluate(LINE)
    assert rows and "Offline" not in line
    p.context.set_offline(True)
    b.mode = "lost"
    p.wait_for_function(f"/^Offline · from \\d+:\\d\\d\\s[AP]M$/.test({LINE})")
    minutes(p, 3)                                                            # (from the fourth minute on they are too old to add: test_app_way_repairs_1223_browser.py)
    assert p.evaluate(ROWS) == rows and p.locator("#hub-empty").is_hidden() and not p.locator("#hub-sources p").count()
    assert p.evaluate("[...document.querySelectorAll('.sc-v3-tabs [data-v3-nav],.sc-v3-tabs [data-v3]')].filter(n => n.getClientRects().length).length") == 5
    p.locator("#u-hub .h-refresh").first.dispatch_event("click")             # what a pull presses: it ends, nothing is lost
    p.wait_for_function("document.querySelector('#u-hub .h-refresh').getAttribute('aria-busy') === 'false'")
    assert p.evaluate(ROWS) == rows and p.locator(".af-say").inner_text().startswith("No connection. The lines on screen are from ")
    p.locator('.sc-v3-tabs [data-v3-nav="picks"]').click()                   # said on every screen, also those with a title alone
    p.wait_for_function("!document.querySelector('#hub-picks-section').hidden")
    p.wait_for_function(f"{LINE} === 'Offline'")                             # the time belongs to the board's lines
    off, bar = p.locator(".af-off").bounding_box(), p.locator(".sc-v3-tabs").bounding_box()
    assert off["y"] > 600 and 4 <= bar["y"] - off["y"] - off["height"] <= 12 and p.evaluate("getComputedStyle(document.querySelector('.af-off')).pointerEvents") == "none"
    # a short message stands above that line, not on it
    toast = """(() => { const t = document.createElement('div'); t.className = 'u-toast'; document.body.append(t); const y = parseFloat(getComputedStyle(t).bottom); t.remove(); return y; })()"""
    assert abs(p.evaluate(toast) - p.evaluate("parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--af-low'))") - 38) < 0.6
    p.locator('.sc-v3-tabs [data-v3-nav="board"]').click()
    p.wait_for_function("!document.querySelector('#hub-board-section').hidden")
    p.wait_for_timeout(400)
    b.mode, b.asked = "ok", []
    p.context.set_offline(False)
    p.wait_for_function(f"!{LINE}.startsWith('Offline')")
    quiet(p, b, 1)
    p.wait_for_function("document.querySelector('#u-hub .h-refresh').getAttribute('aria-busy') === 'false'")
    assert len(b.asked) == 1 and b.asked[0][0] == "nba" and b.asked[0][1]     # one question, with the mark of the copy it holds
    assert p.evaluate(ROWS) == rows and p.locator(".af-say").inner_text() == "Connected again." and not p.errors


def test_a_server_out_of_reach_is_found_again(phone):
    """(a proxy that answers in its place is no lost connection: tests/test_app_way_repairs_1223_browser.py)"""
    how, b = "lost", Boards()
    p = phone("/#/board?sport=nba", setup=b)
    rows = p.evaluate(ROWS)
    b.mode = how

    def gone(route):                                                          # nothing of it answers, neither a board nor anything small
        if b.mode == "ok":
            return route.fulfill(status=200, body="{}") if "webmanifest" in route.request.url else route.fallback()
        return route.abort("connectionrefused")
    p.route("**/*", gone)
    for _ in range(50):                                                       # the page asks for the NBA every two minutes, on a round of half a minute
        seconds(p, 5, 5)
        if p.evaluate(LINE).startswith("Offline"):
            break
    assert p.evaluate(LINE).startswith("Offline")
    minutes(p, 1)
    assert p.evaluate(ROWS) == rows and p.evaluate(LINE).startswith("Offline")
    b.mode = "ok"
    minutes(p, 1)
    p.wait_for_function(f"!{LINE}.startsWith('Offline')")
    assert p.evaluate(ROWS) == rows and not p.errors


def test_offline_the_line_says_the_time_of_the_sport_on_screen(phone):
    """each sport has a read of its own; changing the sport moves only the mark on its tab (nothing in the row is made anew)"""
    b = Boards()
    p = phone("/#/board?sport=nba", setup=b)
    quiet(p, b, 1)
    p.evaluate(f"document.querySelector('#hub-sports [data-id=\"nfl\"]').click()")
    p.wait_for_selector('#hub-rows>tr[data-record^="nfl|"]')
    minutes(p, 9)                                                             # only the NFL is on screen and read
    quiet(p, b)
    b.mode = "lost"
    p.context.set_offline(True)
    p.wait_for_function(f"/^Offline · from /.test({LINE})")
    nfl = p.evaluate(LINE)
    tabs = "[...document.querySelectorAll('#hub-sports [data-id]')]"
    p.evaluate(f"{tabs}.forEach(n => {{ n.__was = 1; }})")
    p.evaluate("document.querySelector('#hub-sports [data-id=\"nba\"]').click()")
    p.wait_for_selector('#hub-rows>tr[data-record^="nba|"]')
    p.wait_for_timeout(400)
    assert p.evaluate(ON, SPORT) == "nba" and p.evaluate(f"{tabs}.every(n => n.__was)")
    nba = p.evaluate(LINE)
    assert nba.startswith("Offline · from ") and nba != nfl, (nba, nfl)
    p.evaluate("document.querySelector('#hub-sports [data-id=\"nfl\"]').click()")
    p.wait_for_selector('#hub-rows>tr[data-record^="nfl|"]')
    p.wait_for_function(f"t => {LINE} === t", arg=nfl)
    assert not p.errors


def test_an_answer_that_was_on_its_way_does_not_end_the_offline_line(phone):
    b = Boards()
    p = phone("/#/board?sport=nba", setup=b)
    quiet(p, b, 1)
    p.route("**/api/upgrade/board?late=1", lambda route: route.fulfill(status=200, content_type="application/json", body="{}"))
    p.evaluate("Object.defineProperty(navigator, 'onLine', {configurable: true, get: () => false}), window.dispatchEvent(new Event('offline'))")
    p.wait_for_function(f"{LINE}.startsWith('Offline')")
    assert p.evaluate("fetch('/api/upgrade/board?late=1').then(r => r.status)") == 200
    p.wait_for_timeout(200)
    assert p.evaluate(LINE).startswith("Offline") and not p.errors


def test_a_server_that_answers_with_an_error_is_not_offline(phone):
    b = Boards()
    p = phone("/#/board?sport=nba", setup=b)
    b.mode = "busy"
    minutes(p, 1.5)
    assert len(b.asked) > 1 and "Offline" not in p.evaluate(LINE)             # the page's own words for that, as on the site


@pytest.mark.parametrize("how", ["slow", "lost"])
def test_it_never_asks_a_struggling_server_for_more_than_the_page_itself(phone, monkeypatch, how):
    """five minutes with a server that takes every question for a board and does not answer, and five with one that loses them while every
    small answer still comes: the same page without the app's parts (SCOUT_APP_FEEL=0) is the measure"""
    asked, seen = {}, []
    for feel in ("0", "1"):
        monkeypatch.setenv("SCOUT_APP_FEEL", feel)
        b = Boards()
        p = phone("/#/board?sport=nba", setup=b)
        quiet(p, b, 1)
        rows = p.evaluate(ROWS)
        b.mode, b.asked = how, []
        p.locator("#u-hub .h-refresh").first.dispatch_event("click")
        for _ in range(20):
            seconds(p, 15)
            if feel == "1":
                seen.append((p.evaluate(LINE), p.evaluate("(document.querySelector('.af-say') || {}).textContent || ''"), p.evaluate(ROWS) == rows))
        asked[feel] = len(b.asked)
        assert rows and not p.errors
    assert 1 <= asked["1"] <= asked["0"], asked
    assert all(same for _, _, same in seen[:14])                              # the lines stay for three and a half minutes; from the fourth on they are old, as on the site
    # a server that is behind is not gone: nobody is told "No connection" (or "Connected again" a moment later), and lines that are minutes old say from when
    assert not any("Offline" in line or say for line, say, _ in seen), seen
    assert re.match(r"^Lines from \d+:\d\d\s[AP]M$", seen[13][0]) and "Lines from" not in seen[0][0], seen
    b.mode = "ok"
    seconds(p, 18)                                                            # a question that is still open is given up first
    p.locator("#u-hub .h-refresh").first.dispatch_event("click")
    p.wait_for_function(f"!{LINE}.startsWith('Lines from')")
    p.wait_for_function(f"n => {ROWS}.length === n", arg=len(rows))
    assert p.evaluate(ROWS) == rows and not p.errors


# ---------------------------------------------------------------- back from the background
SLEEP = """on => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => on}); Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => on ? 'hidden' : 'visible'});
  document.dispatchEvent(new Event('visibilitychange')); if (!on) { window.dispatchEvent(new Event('focus')); window.dispatchEvent(new Event('online')); } }"""


def nap(p, ms):
    p.evaluate(SLEEP, True)
    p.evaluate("ms => { window.__later += ms; }", ms)
    p.evaluate(SLEEP, False)


def test_it_wakes_up_with_fresh_lines_once(phone):
    b = Boards(clock=False)
    p = phone("/#/board?sport=nba", setup=b)
    quiet(p, b, 1)                                                            # its own first reads are done
    for asleep, wanted in ((20000, 0), (70000, 1), (400000, 1)):              # the site reads the NBA every two minutes; the app after one minute away
        b.asked = []
        nap(p, asleep)
        quiet(p, b, wanted)
        assert len(b.asked) == wanted and all(m for _, m in b.asked), (asleep, b.asked)
        assert "Offline" not in p.evaluate(LINE)
    assert not p.errors


def small(p, b, n=1):
    """the board is kept by the small answers (live-1223) from here on; the server knows its version once it has sent it whole"""
    b.small = True
    p.wait_for_function("fetch('/api/upgrade/live?on=nba').then(r => r.json()).then(d => !!(d.b || {}).nba)")
    p.asked.clear()


def test_waking_up_does_not_press_refresh_when_small_answers_keep_the_board(phone):
    """the page's own question on waking is a small one now: the app did not know it as a board's, pressed Refresh too, and its sentence came up"""
    b = Boards(clock=False)
    p = phone("/#/board?sport=nba", setup=b)
    quiet(p, b, 1)
    small(p, b)
    p.evaluate("window.__pressed = 0; document.addEventListener('click', e => { if (e.target.closest && e.target.closest('.h-refresh')) window.__pressed++; }, true)")
    b.asked = []
    nap(p, 130000)
    p.wait_for_timeout(1500)
    assert [a for a in p.asked if a.startswith("live?board=nba")] and not b.asked, (p.asked, b.asked)
    assert p.evaluate("window.__pressed") == 0 and not p.errors


def test_lines_kept_by_small_answers_are_as_old_as_the_last_of_them(phone):
    """six minutes without one whole board, then the server is gone: the lines are from a moment ago, not from the first read, and stay"""
    b = Boards()
    p = phone("/#/board?sport=nba", setup=b)
    quiet(p, b, 1)
    small(p, b)
    b.asked, rows = [], p.evaluate(ROWS)
    minutes(p, 6)
    assert not b.asked and [a for a in p.asked if a.startswith("live?board=nba")]
    b.mode = "lost"
    p.context.set_offline(True)
    p.wait_for_function(f"/^Offline · from /.test({LINE})")
    now, said = p.evaluate(f"[Date.now(), {LINE}]")
    fresh = p.evaluate("now => [0, 1, 2, 3].map(m => new Date(now - m * 60000).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}))", now)
    assert said.split("from ")[1] in fresh, (said, fresh)
    seconds(p, 30)
    assert p.evaluate(ROWS) == rows and p.locator('#hub-rows>tr[data-record^="nba|"] .h-add').first.is_enabled() and not p.errors


def without(rows):
    """the board without the players of these rows"""
    def change(doc):
        gone = {r["player"]["key"] for r in doc["records"] if "|".join((r["sport"], r["offer"]["platform"], str(r["offer"]["offer_id"]))) in rows}
        assert gone
        doc["records"] = [r for r in doc["records"] if r["player"]["key"] not in gone]
    return change


FOLLOW = """id => { const row = () => [...document.querySelectorAll('#hub-rows>tr[data-record]')].find(r => r.dataset.record === id); window.__tops = [];
  const c = document.querySelector('#hub-center'), look = () => { const r = row(); window.__tops.push(r ? Math.round(r.getBoundingClientRect().top) : null); window.__f = requestAnimationFrame(() => setTimeout(look, 0)); }; look(); }"""      # after each picture: a card that has just come is an outline of about its height until then


def test_new_lines_above_do_not_push_the_row_being_read(phone):
    b = Boards(clock=False)
    p = phone("/#/board?sport=nba", setup=b, h=568)
    ids = p.evaluate(ROWS)
    p.evaluate("id => { const c = document.querySelector('#hub-center'), r = [...document.querySelectorAll('#hub-rows>tr[data-record]')].find(n => n.dataset.record === id); c.scrollTop += r.getBoundingClientRect().top - 260; }", ids[3])
    p.wait_for_function("() => { const c = document.querySelector('#hub-center'), k = c.scrollTop + '/' + c.scrollHeight; if (window.__k !== k) { window.__k = k; window.__n = 0; } return ++window.__n > 30; }", polling="raf")      # rows have their real height
    p.evaluate(FOLLOW, ids[3])
    p.wait_for_timeout(100)
    b.change = without(ids[:2])                                               # two rows above it leave the board while the app is away
    nap(p, 90000)
    p.wait_for_function("n => document.querySelectorAll('#hub-rows>tr[data-record]').length === n", arg=len(ids) - 2)
    p.wait_for_timeout(400)
    tops = p.evaluate("(cancelAnimationFrame(window.__f), window.__tops)")
    assert None not in tops and max(tops) - min(tops) <= 1, sorted(set(tops))
    # at the top of the list nothing is held: the newest rows are what is wanted there
    p.evaluate("document.querySelector('#hub-center').scrollTop = 0")
    p.wait_for_timeout(300)
    b.change = None
    nap(p, 90000)
    p.wait_for_function("n => document.querySelectorAll('#hub-rows>tr[data-record]').length === n", arg=len(ids))
    p.wait_for_timeout(300)
    assert p.evaluate("document.querySelector('#hub-center').scrollTop") == 0 and p.evaluate(ROWS)[0] == ids[0] and not p.errors


def test_a_list_the_page_moved_itself_still_holds_the_row(phone):
    """rows that take their real height move the list a little; new lines right after that found nothing to hold on to. The list is far
    longer than what leaves it: at its end the browser's own stop would keep the row where it is, whatever this file does."""
    p = phone("/#/board?sport=nba", h=568)
    p.evaluate("document.querySelector('#hub-board-section').style.paddingBottom = '1500px'")
    row = p.evaluate(ROWS)[2]
    p.evaluate("id => { const c = document.querySelector('#hub-center'), r = [...document.querySelectorAll('#hub-rows>tr[data-record]')].find(n => n.dataset.record === id); c.scrollTop += r.getBoundingClientRect().top - 200; }", row)
    p.wait_for_timeout(900)
    was, now, st, left = p.evaluate("""async id => { const c = document.querySelector('#hub-center'), f = () => new Promise(requestAnimationFrame), row = [...document.querySelectorAll('#hub-rows>tr[data-record]')].find(n => n.dataset.record === id);
      await new Promise(ok => { c.addEventListener('scroll', () => setTimeout(ok, 0), {once: true}); c.scrollTop -= 6; });      // no finger, no key: the page did it
      const was = row.getBoundingClientRect().top, st = c.scrollTop;                                          // and the new lines come right after it
      row.parentNode.querySelector('tr[data-record]').remove(); await f(); await f(); return [was, row.getBoundingClientRect().top, st - c.scrollTop, c.scrollHeight - c.clientHeight - c.scrollTop]; }""", row)
    assert left > 300                                                         # not the end of the list
    assert abs(was - now) <= 1 and st > 100 and not p.errors, (was, now, st)


def test_a_list_that_is_sent_somewhere_is_not_pulled_back(phone):
    """the page sends the list to a place of its own and something above the rows changes in the same moment; the scroll itself is told only
    after that. What stood where is old by then: the holder pulled the list back to where it was"""
    p = phone("/#/board?sport=nba", h=568)
    p.evaluate("document.querySelector('#hub-board-section').style.paddingBottom = '2500px'")
    p.evaluate("document.querySelector('#hub-center').scrollTop = 200")
    p.wait_for_timeout(900)
    was, now = p.evaluate("""async () => { const c = document.querySelector('#hub-center'), was = c.scrollTop;
      c.scrollTop = was + 300; document.querySelector('#hub-board-section').insertAdjacentHTML('afterbegin', '<div style="height:9px"></div>');
      await new Promise(ok => setTimeout(ok, 500)); return [was, c.scrollTop]; }""")
    assert was > 100 and 290 <= now - was <= 320 and not p.errors, (was, now)


# ---------------------------------------------------------------- the keyboard
KEYS = """window.__eye = new (class extends EventTarget { constructor() { super(); this.width = innerWidth; this.height = 778; this.offsetTop = 0; this.offsetLeft = 0; this.pageTop = 0; this.scale = 1; } })();
  Object.defineProperty(window, 'visualViewport', {configurable: true, get: () => window.__eye});"""
KEYBOARD = "h => { window.__eye.height = 778 - h; window.__eye.dispatchEvent(new Event('resize')); }"


def types_into_a_field_low_on_the_page(p):
    p.goto(p.url.split("#")[0] + "#/slips?tab=build")
    p.locator('#hub-build-modes button:has-text("Build around a pick")').click()
    f = p.locator("#hub-build-q")
    f.wait_for(state="visible")
    f.evaluate("n => { const c = document.querySelector('#hub-center'); c.scrollTop += n.getBoundingClientRect().bottom - 700; n.focus({preventScroll: true}); }")
    assert f.bounding_box()["y"] > 778 - 336
    p.evaluate(KEYBOARD, 336)
    p.wait_for_timeout(200)
    box = f.bounding_box()
    assert 52 < box["y"] and box["y"] + box["height"] <= 778 - 336 and not p.errors, box


@pytest.mark.parametrize("offline_before", [False, True])
def test_the_keyboard_never_covers_the_field_it_types_into(phone, offline_before):
    p = phone("/#/board?sport=nba", setup=lambda p: p.add_init_script(KEYS))
    if offline_before:                                                        # the offline line once took the keyboard's own variable
        p.context.set_offline(True)
        p.wait_for_function("(document.querySelector('.af-off') || {}).textContent && !document.querySelector('.af-off').hidden")
        p.context.set_offline(False)
        p.wait_for_function("document.querySelector('.af-off').hidden")
    p.locator('.sc-v3-bar [data-v3="search"]').click()
    p.wait_for_function("document.activeElement.id === 'hub-q'")
    p.evaluate(KEYBOARD, 336)
    q = p.locator("#hub-q").bounding_box()
    assert 48 <= q["y"] and q["y"] + q["height"] < 200                        # the board's search is at the top, whatever opens below
    p.evaluate("document.querySelector('#hub-center').scrollTop = 1e6")
    p.wait_for_timeout(300)
    last = p.evaluate("Math.max(...[...document.querySelectorAll('#hub-rows>tr[data-record],#hub-pagination')].filter(n => n.getClientRects().length).map(n => n.getBoundingClientRect().bottom))")
    assert last <= 778 - 336 + 8                                              # and the end of the list comes out from under the keys
    p.evaluate("document.activeElement.blur()")
    p.evaluate(KEYBOARD, 0)
    p.wait_for_function("!document.documentElement.hasAttribute('data-af-kb')")
    types_into_a_field_low_on_the_page(p)


@pytest.mark.parametrize("mode,says", [("lost", "Offline"), ("gate", "Lines from ")])
def test_the_keyboard_has_its_room_also_after_the_line_above_the_bar(phone, mode, says):
    """the line that says "Offline" or since when the lines are has a timer of its own: it took the keyboard's place once"""
    b = Boards()

    def setup(p):
        p.add_init_script(KEYS)
        b(p)
    p = phone("/#/board?sport=nba", setup=setup)
    quiet(p, b, 1)
    b.mode = mode
    p.context.set_offline(mode == "lost")
    for _ in range(80):
        if p.evaluate(LINE).startswith(says):
            break
        seconds(p, 5, 5)
    assert p.evaluate(LINE).startswith(says)
    types_into_a_field_low_on_the_page(p)                                     # while it stands there
    p.evaluate("document.activeElement.blur()")
    p.evaluate(KEYBOARD, 0)
    p.wait_for_function("!document.documentElement.hasAttribute('data-af-kb')")
    b.mode = "ok"
    p.context.set_offline(False)
    for _ in range(80):
        if not p.evaluate(LINE):
            break
        seconds(p, 5, 5)
    assert not p.evaluate(LINE)
    types_into_a_field_low_on_the_page(p)                                     # and once it is gone
