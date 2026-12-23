"""app-native-1223: the installed app opens where it was left, stays current by itself and never shows an empty page (web/v3/app-open.js,
app-live.js, app-first.html). WebKit with the iPhone app's user agent and the real Handler over the local fixture; nothing leaves this
computer. "Closing the app" keeps what a phone keeps (localStorage and cookies) and loses what it loses (sessionStorage)."""
import json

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
    p.locator('#hub-platform [data-id="prizepicks"]').click()
    p.wait_for_function("document.querySelector('#hub-platform [data-id=\"prizepicks\"]').getAttribute('aria-pressed') === 'true'")
    kept = close_app(p, ("book", "prizepicks"))

    q = phone(kept=kept)                                                     # the iPhone app always opens "/#/board"
    assert q.evaluate(ON, SPORT) == "nfl" and q.evaluate(ON, BOOK) == "prizepicks"
    boards = [a for a in q.asked if a.startswith("board")]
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
    assert q.locator(".af-t").inner_text() == "Slips"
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
  return {title: t('.a-h b')[0], under: t('.a-h i')[0] || '', tabs: t('.a-tabs a'), lit: t('.a-tabs .a-on')[0] || '', sport: t('.a-sp b')[0] || '', app: t('.a-ap .a-on')[0] || '', tool: t('.a-st .a-on')[0] || '', slip: t('.a-3 .a-on')[0] || '',
    cards: all('.a-rows>div,.a-gen>u').length, back: getComputedStyle(f).backgroundColor, light: f.classList.contains('a-l'),
    covers: [[4, 4], [200, 60], [200, 300], [200, innerHeight - 60], [innerWidth - 4, innerHeight - 4]].every(([x, y]) => f.contains(document.elementFromPoint(x, y)))}; }"""
PAINTED = "performance.getEntriesByName('first-contentful-paint').length"


def test_the_first_frame_waits_for_nothing(phone, env, monkeypatch):  # noqa: F811
    p = phone("/#/board?sport=nfl", setup=hold, wait=None, until="commit", theme="dark")
    p.wait_for_function(PAINTED)                                              # WebKit has put it on the screen
    f = p.evaluate(FRAME)
    assert f == {"title": "NFL player props", "under": "Loading lines…", "tabs": ["Board", "Slips", "Edge", "My picks", "More"], "lit": "Board", "sport": "NFL", "app": "All", "tool": "", "slip": "",
                 "cards": 4, "back": "rgb(12, 14, 17)", "light": False, "covers": True}
    assert {r.request.resource_type for r in p.held} >= {"stylesheet", "script"} and p.evaluate("!window.ScoutV3")      # nothing has been answered
    q = phone("/#/board?sport=nfl", setup=hold, wait=None, until="commit", theme="light")
    q.wait_for_function(PAINTED)
    assert q.evaluate(FRAME)["back"] == "rgb(246, 247, 249)"
    monkeypatch.setenv("SCOUT_APP_FEEL", "0")
    r = phone("/#/board?sport=nfl", setup=hold, wait=None, until="commit")
    r.wait_for_timeout(1500)
    assert r.evaluate(f"[document.getElementById('af-first'), {PAINTED}]") == [None, 0]                                # the page as it was: empty until its style sheets are in


@pytest.mark.parametrize("path,want", [
    ("/#/slips?tab=build", dict(title="Slips", under="Saved to your account", lit="Slips", slip="Auto-build")), ("/#/ev", dict(title="EV", under="", lit="Edge", tool="EV")),
    ("/#/tools?v3=moneylines", dict(title="Moneylines", lit="Edge", tool="Moneylines")), ("/#/picks", dict(title="My picks", lit="My picks")),
    ("/#/board?v3=moves&sport=nba", dict(title="Line moves", lit="Edge", tool="Line moves", sport="NBA")), ("/?sport=soccer", dict(title="Soccer player props", lit="Board", sport="Soccer")),
    ("/?view=classic", dict(title="Prop Grader", lit="Board"))])
def test_every_start_has_its_own_first_frame(phone, path, want):
    p = phone(path, setup=hold, wait=None, until="commit")
    p.wait_for_selector("#af-first", state="attached")
    f = p.evaluate(FRAME)
    assert {k: f[k] for k in want} == want and f["covers"] and (f["cards"] > 2 or "classic" in path)


SAME = {".a-bar": ".sc-v3-bar", ".a-bar img": ".sc-v3-bar .sc-brand img", ".a-h b span": ".af-t span", ".a-h i span": ".af-s span", ".a-apps": ".rx-book-list", ".a-ic:nth-last-child(2)": '.sc-v3-bar [data-v3="search"]',
        ".a-ic:last-child": ".sc-v3-bar [data-v3-bell]", ".a-sp b": "#hub-sports .af-now", '[data-b="all"]': '#hub-platform [data-id="all"]', '[data-b="prizepicks"]': '#hub-platform [data-id="prizepicks"]',
        '[data-b="underdog"]': '#hub-platform [data-id="underdog"]', ".a-re": ".af-refine", ".a-rows>div": "#hub-rows .sc-skrow,.sc-bd-skel .sc-skrow", ".a-tabs": ".sc-v3-tabs",
        ".a-tabs a:nth-child(1)": '.sc-v3-tabs [data-v3-nav="board"]', ".a-tabs a:nth-child(5)": '.sc-v3-tabs [data-v3="more"]'}
PLACES = """qs => qs.map(q => { const n = document.querySelector(q); if (!n) return q; const r = n.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(x => Math.round(x * 2) / 2); })"""


@pytest.mark.parametrize("w,h", [(402, 778), (390, 763), (320, 568)])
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
    off = {k: (a, b) for k, a, b in zip(SAME, first, page) if isinstance(b, str) or any(abs(x - y) > 1 for x, y in zip(a, b))}
    assert not off, off
    p.let()
    p.wait_for_selector(ROW)
    assert p.evaluate("document.querySelector('#hub-rows').contains(document.elementFromPoint(200, 300))") and not p.errors


def test_a_tab_pressed_in_the_first_frame_is_where_it_opens(phone):
    p = phone("/#/board?sport=nba", setup=hold, wait=None, until="commit")
    p.wait_for_function(PAINTED)
    p.locator('#af-first [data-k="slips"]').click()
    assert p.evaluate(FRAME)["title"] == "Slips"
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
            p.route("**/v3/member.js", handler)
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


def test_opened_from_the_home_screen_it_starts_with_outlines(phone):
    def setup(p):
        p.route("**/upgrade/upgrade.js", lambda route: None)
    p = phone("/#/board?sport=nba", ua=SAFARI, standalone=True, setup=setup, wait=None, until="commit")
    look = "['::before', '::after'].map(k => getComputedStyle(document.documentElement, k)).map(c => [c.content, c.height, c.visibility])"
    for _ in range(40):
        if p.evaluate("document.styleSheets.length > 4 && !!document.body"):
            break
        p.wait_for_timeout(100)
    assert p.evaluate(look) == [['""', "242px", "visible"], ['""', "778px", "visible"]]
