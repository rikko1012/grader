"""launch-1225, how the app feels: one Back is one visible step after a reload; a plain start within twenty minutes stands where the app was
left; one owner of the list's place; a sheet goes where it is thrown; the offline line has its own room. Chromium and WebKit with the iPhone
app's user agent, the real page over the local fixture; nothing leaves this computer. LAUNCH_SHOTS=<folder> keeps a picture per state."""
import json
import os
from pathlib import Path

import pytest

import whop_auth
from tests.test_app_frame_1222_browser import APP, SAFARI
from tests.test_app_native_1223_browser import Boards, LINE, ROWS, close_app, nap, quiet
from tests.test_ui_v3_board_browser import PROD_FLAGS, ROW
from tests.test_upgrade_browser import env, sync_api, OWNER  # noqa: F401
from tests.workspace_other_fixture import big_nba_board

SHOTS = os.environ.get("LAUNCH_SHOTS") or ""
LEFT = "JSON.parse(localStorage.getItem('scout-app-left') || 'null')"
Y = "Math.round(document.querySelector('#hub-center').scrollTop)"
TOP_ROW = """() => { const l = document.querySelector('#hub-center').getBoundingClientRect().top;
  for (const r of document.querySelectorAll('#hub-rows>tr[data-record]')) { const b = r.getBoundingClientRect(); if (b.height && b.bottom > l + 1) return [r.dataset.record, Math.round(b.top - l)]; } }"""


@pytest.fixture(scope="module")
def engines():
    """both engines out of one Playwright (a second one cannot start beside it), each started when it is asked for"""
    with sync_api.sync_playwright() as pw:
        up = {}

        def get(name):
            if name not in up:
                try:
                    up[name] = getattr(pw, name).launch()
                except sync_api.Error as e:
                    pytest.skip(f"{name} missing: {e}")
            return up[name]
        yield get
        for b in up.values():
            b.close()


@pytest.fixture
def app(engines, env, monkeypatch):  # noqa: F811
    for flag in ("SCOUT_UI_V3", "SCOUT_WORKSPACE_V2", "SCOUT_RESEARCH_1220", "SCOUT_APP_FEEL", "SCOUT_TOUR", "SCOUT_WB_POLISH", "SCOUT_WB_ALERTS", "SCOUT_PUBLIC_RECORD", *PROD_FLAGS):
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    opened = []

    def launch(path="/#/board", engine="webkit", kept=None, ua=APP, w=402, h=778, setup=None, wait=ROW, theme="dark", user=OWNER, calm=False):
        ctx = engines(engine).new_context(user_agent=ua, viewport={"width": w, "height": h}, has_touch=True, storage_state=kept, reduced_motion="reduce" if calm else "no-preference")
        opened.append(ctx)
        ctx.route("https://**/*", lambda route: route.abort())
        ctx.clear_cookies()
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{user}", "url": env.url}])
        ctx.add_init_script(f"try {{ localStorage.setItem('scout-tour-v1', 'seen'); localStorage.setItem('scout-theme', '{theme}') }} catch (e) {{}}")
        p = ctx.new_page()
        p.errors, p.asked = [], []
        p.on("pageerror", lambda exc: p.errors.append(str(exc)) if "ResizeObserver" not in str(exc) else None)
        p.on("request", lambda r: p.asked.append(r.url.split("/api/upgrade/")[1]) if "/api/upgrade/" in r.url else None)
        p.set_default_timeout(12000)
        if setup:
            setup(p)
        p.goto(env.url + path)
        if wait:
            p.wait_for_selector(wait, timeout=20000)
        return p

    yield launch
    for ctx in opened:
        ctx.close()


def pic(p, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        p.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


def marks(p):
    return p.evaluate("(document.documentElement.dataset.launch || '').split(' ')")


# ---------------------------------------------------------------- 3.1 Back after a reload
SHEET = {"more": ".sc-v3-tabs [data-v3=more]", "sports": ".rx-sport-list", "apps": ".rx-book-list", "bell": ".sc-v3-bar [data-v3-bell]"}
ON = "() => { const s = [...document.querySelectorAll('#hub-center>section')].find(n => !n.hidden), c = document.querySelector('#hub-card'); return [s ? s.id : '', !c.hidden]; }"


def backs(p, n):
    """what stands on the screen after each of n presses of Back"""
    seen = []
    for _ in range(n):
        p.go_back(wait_until="commit")
        p.wait_for_timeout(700)
        seen.append(p.evaluate(ON))
    return seen


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("sheet", list(SHEET))
@pytest.mark.parametrize("card", [False, True], ids=["board", "card"])
def test_after_a_reload_one_back_is_one_step(app, engine, sheet, card):
    p = app("/#/slips", engine=engine, wait="#hub-studio-section:not([hidden])")
    p.wait_for_function("!!document.querySelector('.sc-v3-tabs')")
    p.locator('.sc-v3-tabs [data-v3-nav="board"]').click()
    p.wait_for_selector(ROW)
    if card:
        p.locator(ROW + " .h-player").nth(1).click()
        p.wait_for_selector("#hub-detail > .v3p-tabs3")
        was = p.evaluate("document.querySelector('#hub-detail').dataset.id")
    p.wait_for_timeout(300)
    p.locator(SHEET[sheet]).first.evaluate("n => n.click()")
    p.wait_for_function("history.state && history.state.qSheet")
    p.wait_for_timeout(900)                                                   # the app has noted where it stands
    p.reload()
    p.wait_for_selector(ROW, state="attached", timeout=20000)
    if card:                                                                  # it is open again, as before
        p.wait_for_selector("#hub-detail > .v3p-tabs3", timeout=20000)
        assert p.evaluate("document.querySelector('#hub-detail').dataset.id") == was
    p.wait_for_function("!window.ScoutV3.stepping")
    p.wait_for_timeout(500)
    assert p.evaluate(ON) == ["hub-board-section", card]
    want = [["hub-board-section", False]] * card + [["hub-studio-section", False]]
    assert backs(p, len(want)) == want and p.evaluate("location.pathname") == "/" and not p.errors


@pytest.mark.parametrize("sheet", ["more", None])
def test_after_a_reload_in_a_browser_the_closed_card_leaves_no_dead_step(app, sheet):
    """a browser tab opens the board without the card: its step is gone too"""
    p = app("/#/slips", engine="chromium", ua=SAFARI, wait="#hub-studio-section:not([hidden])")
    p.locator('.sc-v3-tabs [data-v3-nav="board"]').click()
    p.locator(ROW + " .h-player").nth(1).click()
    p.wait_for_selector("#hub-detail > .v3p-tabs3")
    if sheet:
        p.locator(SHEET[sheet]).first.evaluate("n => n.click()")
        p.wait_for_function("history.state && history.state.qSheet")
    p.reload()
    p.wait_for_selector(ROW, timeout=20000)
    p.wait_for_timeout(900)
    assert p.evaluate("[history.state, location.hash]") == [None, "#/board?sport=all"] or not p.evaluate("(history.state || {}).hubCard || (history.state || {}).qSheet")
    assert backs(p, 1) == [["hub-studio-section", False]] and not p.errors


def test_on_a_computer_a_reload_with_a_card_open_leaves_no_dead_step(app):
    p = app("/#/slips", engine="chromium", ua=SAFARI, w=1440, h=900, wait="#hub-studio-section:not([hidden])")
    p.evaluate("location.hash = '#/board?sport=all'")
    p.locator(ROW + " .h-player").nth(1).click()
    p.wait_for_selector("#hub-detail > .v3p-tabs3")
    p.wait_for_function("history.state && (history.state.scV3Card || history.state.hubCard)")
    p.reload()
    p.wait_for_selector(ROW, timeout=20000)
    p.wait_for_timeout(900)
    assert p.evaluate(ON) == ["hub-board-section", False]
    assert backs(p, 1) == [["hub-studio-section", False]] and not p.errors


def test_a_reload_with_a_sheet_open_keeps_the_place(app, env):  # noqa: F811
    """the step that is taken off is nobody's press: the row being read is back all the same"""
    env.sports.boards["nba"] = big_nba_board(60)
    p = app("/#/board?sport=nba")
    row = deep(p)
    p.locator(SHEET["more"]).click()
    p.wait_for_function("history.state && history.state.qSheet")
    p.wait_for_timeout(900)
    p.reload()
    p.wait_for_selector(ROW, timeout=20000)
    p.wait_for_function(f"{Y} > 100")
    same(p, row)
    assert not p.errors


# ---------------------------------------------------------------- 3.2 the app opens where it was left
def deep(p, y=1300):
    p.evaluate("y => { document.querySelector('#hub-center').scrollTop = y; }", y)
    p.wait_for_timeout(1100)
    return p.evaluate(TOP_ROW)


def same(p, row):
    p.wait_for_timeout(700)
    now = p.evaluate(TOP_ROW)
    assert now and now[0] == row[0] and abs(now[1] - row[1]) <= 2, (row, now)


def later(kept, minutes, **change):
    """the same phone, `minutes` after the app was left"""
    for o in kept["origins"]:
        for x in o["localStorage"]:
            if x["name"] in ("scout-app-left", "scout-my-sports"):
                d = json.loads(x["value"])
                for k in ("at", "t"):
                    if x["name"] == "scout-app-left" and k == "at" or x["name"] == "scout-my-sports" and k == "t" and k in d:
                        d[k] -= minutes * 60000
                if x["name"] == "scout-app-left":
                    d.update(change)
                x["value"] = json.dumps(d)
    return kept


FIRST = """window.__first = null; new MutationObserver(() => { if (window.__first || !document.querySelector('#hub-rows>tr[data-record]')) return; const q = document.querySelector('#hub-q');
  window.__first = {at: performance.now(), find: q ? q.value : '', early: performance.getEntriesByType('resource').filter(e => /upgrade\\/board(\\?|$)/.test(e.name) && e.responseEnd).length}; }).observe(document, {childList: true, subtree: true});"""


def lines(p):
    return [a for a in p.asked if a.startswith("line?")]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("minutes", [1, 19])
def test_a_plain_start_stands_where_the_app_was_left(app, env, engine, minutes):  # noqa: F811
    env.sports.boards["nba"] = big_nba_board(120)
    p = app("/#/board?sport=nba", engine=engine)
    assert "place" in marks(p)
    row = deep(p)
    p.evaluate("id => document.querySelector(`#hub-rows>tr[data-record=\"${CSS.escape(id)}\"] .h-player`).click()", row[0])
    p.wait_for_selector("#hub-detail > .v3p-tabs3")
    was = p.evaluate("document.querySelector('#hub-detail').dataset.id")
    p.wait_for_function(f"id => (({LEFT}) || {{}}).card === id", arg=was)
    kept = close_app(p)
    # the measure: the same phone after half an hour, as the app opened until now
    old = app(kept=later(json.loads(json.dumps(kept)), 30), engine=engine, setup=lambda p: p.add_init_script(FIRST))
    old.wait_for_timeout(2500)
    asked = len(lines(old))
    assert old.evaluate(Y) == 0 and old.evaluate(ON)[1] is False
    old.context.close()

    q = app(kept=later(kept, minutes), engine=engine, setup=lambda p: p.add_init_script(FIRST))
    assert q.evaluate("location.hash") == "#/board?sport=nba"
    q.wait_for_selector("#hub-detail > .v3p-tabs3", timeout=20000)
    assert q.evaluate("document.querySelector('#hub-detail').dataset.id") == was
    q.wait_for_timeout(2500)
    assert len(lines(q)) <= asked + 1, (asked, lines(q))
    q.go_back(wait_until="commit")
    q.wait_for_function("document.querySelector('#hub-card').hidden")
    same(q, row)
    assert not q.errors and not old.errors


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_the_search_is_back_after_the_first_rows(app, env, engine):  # noqa: F811
    env.sports.boards["nba"] = big_nba_board(120)
    p = app("/#/board?sport=nba", engine=engine)
    p.locator('.sc-v3-bar [data-v3="search"]').click()
    p.locator("#hub-q").fill("Player 04")
    p.wait_for_function("document.querySelectorAll('#hub-rows>tr[data-record]').length === 10")
    p.evaluate("document.activeElement.blur()")
    row = deep(p, 500)
    p.wait_for_function(f"(({LEFT}) || {{}}).find === 'Player 04'")
    kept = later(close_app(p), 5)
    q = app(kept=kept, engine=engine, setup=lambda p: p.add_init_script(FIRST))
    q.wait_for_function("document.querySelector('#hub-q').value === 'Player 04' && document.querySelectorAll('#hub-rows>tr[data-record]').length === 10", timeout=20000)
    first = q.evaluate("window.__first")
    assert first["find"] == "" and [a for a in q.asked if a.startswith("board-first")], (first, q.asked[:6])      # the quick first page came first
    assert q.locator("#hub-q").is_visible()
    same(q, row)
    assert not q.errors


def test_the_second_page_is_back_behind_the_quick_first_one(app, env):  # noqa: F811
    env.sports.boards["nba"] = big_nba_board(120)
    p = app("/#/board?sport=nba")
    shown = "document.querySelector('#hub-pagination span').textContent"
    one = p.evaluate(shown)
    p.locator('#hub-pagination [data-id="1"]').evaluate("n => n.click()")
    p.wait_for_function(f"was => {shown} !== was", arg=one)
    two, row = p.evaluate(shown), deep(p, 900)
    p.wait_for_function(f"(({LEFT}) || {{}}).page === 1")
    q = app(kept=later(close_app(p), 2))
    assert [a for a in q.asked if a.startswith("board-first")]
    q.wait_for_function(f"was => document.querySelector('#hub-pagination span') && {shown} === was", arg=two, timeout=20000)
    same(q, row)
    assert not q.errors


def test_another_tab_is_back_at_its_place(app):
    p = app("/#/board?sport=nba")
    p.locator('.sc-v3-tabs [data-v3-nav="slips"]').click()
    p.locator('.h-studio-tabs [data-id="build"]').click()
    p.wait_for_selector("#hub-build-modes .bm-b")
    p.wait_for_timeout(600)
    p.evaluate("document.querySelector('#hub-center').scrollTop = 400")
    p.wait_for_timeout(1100)
    assert p.evaluate(Y) == 400 and p.evaluate(LEFT)["sec"] == "hub-studio-section", p.evaluate(LEFT)
    q = app(kept=later(close_app(p, ("sub", "build")), 3), wait="#hub-build-modes .bm-b")
    q.wait_for_function(f"Math.abs({Y} - 400) < 3")
    assert q.evaluate(ON)[0] == "hub-studio-section"
    assert not q.errors


@pytest.mark.parametrize("why", ["21 minutes", "a shared line", "a shortcut", "another member", "switched off", "line gone"])
def test_when_the_place_is_not_used(app, env, monkeypatch, why):  # noqa: F811
    env.sports.boards["nba"] = big_nba_board(120)
    p = app("/#/board?sport=nba")
    row = deep(p)
    p.wait_for_function(f"{LEFT} && {LEFT}.row")
    p.evaluate("window.dispatchEvent(new Event('pagehide'))")                # the app is left: the sport and the tab are kept too, without them no start comes back
    assert p.evaluate("JSON.parse(localStorage.getItem('scout-app-place') || '{}').sport") == "nba"
    kept = close_app(p)
    good = later(json.loads(json.dumps(kept)), 2)
    kept = later(kept, 21 if why == "21 minutes" else 2, **({"row": ["nba|gone|1", row[1]], "card": "nba|gone|1"} if why == "line gone" else {}))
    path, how = "/#/board", {}
    if why == "a shared line":
        path = "/?sport=nba&player=nba%3Aplayer%3Aespn%3Ab7&stat=points&period=full_game&book=underdog&line=20.5"
    if why == "a shortcut":
        path, how = "/#/picks", {"wait": "#hub-picks-section:not([hidden])"}
    if why == "another member":
        how = {"user": "somebody-else"}
    if why == "switched off":
        monkeypatch.setenv("SCOUT_LAUNCH_OFF", "place")
    q = app(path, kept=kept, **how)
    if why == "switched off":
        assert "place" not in marks(q)
    q.wait_for_timeout(2500)
    assert q.evaluate(Y) == 0 and not q.errors
    assert q.evaluate(ON) == ["hub-picks-section" if why == "a shortcut" else "hub-board-section", why == "a shared line" and q.evaluate(ON)[1]]
    if why in ("another member", "switched off"):
        assert not q.evaluate(LEFT) or q.evaluate(f"{LEFT}.m") != OWNER
    q.context.close()
    monkeypatch.delenv("SCOUT_LAUNCH_OFF", raising=False)                     # and with nothing against it the same phone comes back to the row
    q = app(kept=good)
    q.wait_for_function(f"{Y} > 100")
    same(q, row)
    assert not q.errors


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_the_row_is_back_when_the_whole_board_comes_seven_seconds_late(app, env, engine):  # noqa: F811
    env.sports.boards["nba"] = big_nba_board(120)
    p = app("/#/board?sport=nba", engine=engine)
    p.evaluate("(() => { const r = [...document.querySelectorAll('#hub-rows>tr[data-record]')].filter(n => n.getClientRects().length), c = document.querySelector('#hub-center'); c.scrollTop += r[r.length - 5].getBoundingClientRect().top - 300; })()")
    p.wait_for_timeout(1100)
    row = p.evaluate(TOP_ROW)
    p.evaluate("window.dispatchEvent(new Event('pagehide'))")
    held, free = [], []

    def late(route):
        route.fallback() if free or "/board-first" in route.request.url else held.append(route)
    q = app(kept=later(close_app(p), 2), engine=engine, setup=lambda p: p.route("**/api/upgrade/board**", late))
    q.wait_for_timeout(7000)
    assert held and q.locator(ROW).count()                                    # only the quick first page stands there
    free.append(1)
    for r in held:
        r.fallback()
    q.wait_for_function(f"{Y} > 100")
    same(q, row)
    assert not q.errors


@pytest.mark.parametrize("yes", [True, False])
def test_sign_out_takes_the_place_with_it(app, env, yes):  # noqa: F811
    p = app("/#/board?sport=nba")
    p.wait_for_timeout(800)
    p.evaluate("document.querySelector('#hub-center').scrollTop = 300")
    p.wait_for_function(f"{LEFT} && {LEFT}.y > 100")
    p.on("dialog", lambda d: d.accept() if yes else d.dismiss())
    p.route("**/auth/logout", lambda route: route.fulfill(status=200, content_type="text/html", body="<p>out</p>"))
    p.evaluate("document.querySelector('a[href=\"/auth/logout\"]').click()")
    p.wait_for_timeout(900)
    assert (p.evaluate("[localStorage.getItem('scout-app-left'), sessionStorage.getItem('scout-app-spot')]") == [None, None]) == yes


# ---------------------------------------------------------------- 3.3 one owner of the scroll
HOLD_BY = {
    "finger": "() => { const n = document.elementFromPoint(200, 300), e = new Event('touchstart', {bubbles: true, cancelable: true}); e.touches = e.targetTouches = e.changedTouches = [{identifier: 1, target: n, clientX: 200, clientY: 300}]; n.dispatchEvent(e); }",
    "roll": "() => { const c = document.querySelector('#hub-center'); window.__iv = setInterval(() => { c.scrollTop += 1; window.__m++; }, 60); }",
    "press": "() => {}",
}
WHERE = "id => { const r = [...document.querySelectorAll('#hub-rows>tr[data-record]')].find(n => n.dataset.record === id); return Math.round(r.getBoundingClientRect().top) + window.__m; }"


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("how", list(HOLD_BY))
def test_lines_that_leave_and_come_back_under_the_hand_do_not_move_the_row(app, env, engine, how):  # noqa: F811
    """a finger down, a list that rolls, just after a press: our own hold() keeps still then, the browser's scroll anchoring holds the row"""
    env.sports.boards["nba"] = big_nba_board(45)
    b = Boards(clock=False)
    p = app("/#/board?sport=nba", engine=engine, setup=b)
    quiet(p, b, 1)
    ids = p.evaluate(ROWS)
    p.evaluate("id => { window.__m = 0; const c = document.querySelector('#hub-center'), r = [...document.querySelectorAll('#hub-rows>tr[data-record]')].find(n => n.dataset.record === id); c.scrollTop += r.getBoundingClientRect().top - 260; }", ids[25])
    p.wait_for_timeout(1200)
    was = p.evaluate(WHERE, ids[25])

    def drop(doc):
        keys = {r["player"]["key"] for r in doc["records"] if "|".join((r["sport"], r["offer"]["platform"], str(r["offer"]["offer_id"]))) in ids[:4]}
        doc["records"] = [r for r in doc["records"] if r["player"]["key"] not in keys]
    p.evaluate(HOLD_BY[how])
    for change, first in ((drop, False), (None, True)):                       # four players above it leave, then they come back
        b.change = change
        nap(p, 90000)
        for _ in range(120):
            if how != "finger":
                p.keyboard.press("Shift")                                     # the member has just pressed something, or moves the list
            if (p.evaluate(ROWS)[0] == ids[0]) == first:
                break
            p.wait_for_timeout(50)
        assert (p.evaluate(ROWS)[0] == ids[0]) == first
        p.wait_for_timeout(300)
        assert abs(p.evaluate(WHERE, ids[25]) - was) <= 3, (how, first, was, p.evaluate(WHERE, ids[25]))
    assert not p.errors


TOPS = """id => { window.__tops = []; const at = () => { const r = [...document.querySelectorAll('#hub-rows>tr[data-record]')].find(r => r.dataset.record === id); window.__tops.push(r ? Math.round(r.getBoundingClientRect().top) : null);
  window.__f = requestAnimationFrame(() => setTimeout(at, 0)); }; at(); }"""


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_row_30_stands_through_ten_updates_and_a_sort(app, env, engine):  # noqa: F811
    env.sports.boards["nba"] = big_nba_board(38)
    b = Boards(clock=False)
    p = app("/#/board?sport=nba", engine=engine, setup=b)
    quiet(p, b, 1)
    ids = p.evaluate(ROWS)
    assert len(ids) == 38
    p.evaluate("id => { const c = document.querySelector('#hub-center'), r = [...document.querySelectorAll('#hub-rows>tr[data-record]')].find(n => n.dataset.record === id); c.scrollTop += r.getBoundingClientRect().top - 260; }", ids[29])
    p.wait_for_function("() => { const c = document.querySelector('#hub-center'), k = c.scrollTop + '/' + c.scrollHeight; if (window.__k !== k) { window.__k = k; window.__n = 0; } return ++window.__n > 30; }", polling="raf")
    p.evaluate(TOPS, ids[29])
    p.wait_for_timeout(150)
    for i in range(10):                                                       # lines above it leave and come back, prices of the others change
        def change(doc, i=i):
            keys = {r["player"]["key"] for r in doc["records"] if "|".join((r["sport"], r["offer"]["platform"], str(r["offer"]["offer_id"]))) in ids[:2 + i % 3]}
            if i % 2 == 0:
                doc["records"] = [r for r in doc["records"] if r["player"]["key"] not in keys]
        b.change, n = change, len(b.asked)
        nap(p, 90000)
        for _ in range(60):
            if len(b.asked) > n:
                break
            p.wait_for_timeout(50)
        p.wait_for_timeout(500)
    tops = p.evaluate("window.__tops")
    assert None not in tops and max(tops) - min(tops) <= 1, sorted(set(t for t in tops if t is not None))
    before = p.evaluate(ROWS).index(ids[29])                                  # and through a sort that takes the row to another place in the list
    p.evaluate("(() => { window.__tops = []; const s = document.querySelector('#hub-sort'), o = [...s.options].find(o => o.value !== s.value); s.value = o.value; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
    p.wait_for_timeout(700)
    tops, after = p.evaluate("(cancelAnimationFrame(window.__f), window.__tops)"), p.evaluate(ROWS).index(ids[29])
    assert 3 < after < 33 and after != before, (before, after)
    assert None not in tops and max(tops) - min(tops) <= 1, (before, after, sorted(set(tops)))
    assert not p.errors


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_twenty_times_card_to_board_the_row_stands(app, env, engine):  # noqa: F811
    env.sports.boards["nba"] = big_nba_board(60)
    p = app("/#/board?sport=nba", engine=engine, calm=True)
    row = deep(p)
    for i in range(20):
        p.evaluate("id => document.querySelector(`#hub-rows>tr[data-record=\"${CSS.escape(id)}\"] .h-player`).click()", row[0])
        p.wait_for_selector("#hub-detail > .v3p-tabs3")
        now, shapes = p.evaluate("""async top => { document.querySelector('#hub-detail [data-hub="card-close"]').click(); await new Promise(requestAnimationFrame);
          return [eval('(' + top + ')')(), [...document.querySelectorAll('#hub-board-section .sc-skrow')].filter(n => n.getClientRects().length).length]; }""", TOP_ROW)
        assert now[0] == row[0] and abs(now[1] - row[1]) <= 1 and shapes == 0, (i, row, now, shapes)
        p.wait_for_timeout(60)
    assert not p.errors


# ---------------------------------------------------------------- 3.4 sheets go where they are thrown
# a finger with a clock of its own: [ms, y] steps, told to the page as touches at exactly those times
FINGER = """([q, x, steps, wait]) => { const n = typeof q === 'string' ? document.querySelector(q) : null, base = performance.now(); let last;
  const send = (type, ms, y) => { const t = new Touch({identifier: 1, target: n, clientX: x, clientY: y}), on = type === 'touchend' ? [] : [t],
    e = new TouchEvent(type, {bubbles: true, cancelable: true, composed: true, touches: on, targetTouches: on, changedTouches: [t]});
    Object.defineProperty(e, 'timeStamp', {value: base + ms}); n.dispatchEvent(e); };
  steps.forEach(([ms, y], i) => { send(i ? 'touchmove' : 'touchstart', ms, y); last = [ms, y]; }); send('touchend', last[0] + (wait || 8), last[1]); }"""
SPY = """(() => { window.__runs = []; const o = Element.prototype.animate; Element.prototype.animate = function (f, t) { if (/translate/.test(JSON.stringify(f))) window.__runs.push([Math.round(t.duration), t.easing, JSON.stringify(f)]); return o.apply(this, arguments); };
  window.__felt = []; window.webkit = {messageHandlers: {propGraderResearch: {postMessage: m => window.__felt.push(m)}}}; })();"""
MORE_360 = "#sc-v3-more{height:360px!important;max-height:360px!important;min-height:0!important;box-sizing:border-box!important}"


def path(y, dy, ms, n=8):
    return [[ms * i / n, y + dy * i / n] for i in range(n + 1)]


def more(p):
    p.locator(SHEET["more"]).click()
    p.wait_for_selector("#sc-v3-more:not([hidden])")
    p.wait_for_timeout(420)
    p.evaluate("window.__runs = []")
    top, tall = p.evaluate("(() => { const r = document.querySelector('#sc-v3-more').getBoundingClientRect(); return [r.top, r.height]; })()")
    assert abs(tall - 360) < 1
    return top


GONE = "(document.querySelector('#sc-v3-more') || {hidden: true}).hidden"
THROWS = {"short and quick": (path(0, 40, 133), 8, True), "short and slow": (path(0, 40, 600), 8, False), "short, quick, then held": (path(0, 40, 133), 200, False),
          "a quarter, slowly": (path(0, 110, 900), 8, True), "far down and thrown up": (path(0, 200, 300) + [[330, 175], [350, 150], [370, 125], [390, 100]], 8, False),
          "past half and thrown up": (path(0, 260, 300) + [[330, 240], [350, 220], [370, 200]], 8, False)}


@pytest.mark.parametrize("name", list(THROWS))
def test_a_sheet_goes_where_it_is_thrown(app, name):
    steps, wait, goes = THROWS[name]
    p = app("/#/board?sport=nba", engine="chromium", setup=lambda p: p.add_init_script(SPY))
    p.add_style_tag(content=MORE_360)
    assert "throw" in marks(p)
    top = more(p)
    p.evaluate(FINGER, ["#sc-v3-more", 200, [[ms, y + top + 14] for ms, y in steps], wait])
    p.wait_for_timeout(700)
    assert p.evaluate(GONE) == goes
    if not goes:
        assert p.evaluate("document.querySelector('#sc-v3-more').getBoundingClientRect().top") == pytest.approx(top, abs=1)
    runs = p.evaluate("window.__runs")
    assert runs and max(r[0] for r in runs) <= 260 and not p.errors, runs


def test_a_short_quick_flick_springs_back_when_it_is_switched_off(app, monkeypatch):
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "throw")
    p = app("/#/board?sport=nba", engine="chromium")
    p.add_style_tag(content=MORE_360)
    assert "throw" not in marks(p)
    top = more_plain(p)
    p.evaluate(FINGER, ["#sc-v3-more", 200, [[ms, y + top + 14] for ms, y in THROWS["short and quick"][0]], 8])
    p.wait_for_timeout(700)
    assert not p.evaluate(GONE)


def more_plain(p):
    p.locator(SHEET["more"]).click()
    p.wait_for_selector("#sc-v3-more:not([hidden])")
    p.wait_for_timeout(420)
    return p.evaluate("document.querySelector('#sc-v3-more').getBoundingClientRect().top")


def test_a_tap_beside_and_close_start_fast(app):
    p = app("/#/board?sport=nba", engine="chromium", setup=lambda p: p.add_init_script(SPY))
    p.add_style_tag(content=MORE_360)
    more(p)
    p.locator(".sc-v3-scrim").click(position={"x": 200, "y": 100})
    p.wait_for_function(GONE)
    runs = p.evaluate("window.__runs")
    assert runs and all(r[1] == "cubic-bezier(.32,.72,0,1)" and r[0] <= 260 for r in runs), runs
    p.locator(".rx-book-list").first.click()
    p.wait_for_selector("dialog[open]")
    p.wait_for_timeout(420)
    p.evaluate("window.__runs = []")
    p.locator('dialog[open] [data-rx="close"]').first.click()
    p.wait_for_function("!document.querySelector('dialog[open]')")
    runs = p.evaluate("window.__runs")
    assert runs and all(r[1] == "cubic-bezier(.32,.72,0,1)" and r[0] <= 260 for r in runs) and not p.errors, runs


def test_with_reduced_motion_a_thrown_sheet_is_gone_at_once(app):
    p = app("/#/board?sport=nba", engine="chromium", calm=True, setup=lambda p: p.add_init_script(SPY))
    p.add_style_tag(content=MORE_360)
    for steps, goes in ((THROWS["short and slow"][0], False), (THROWS["short and quick"][0], True)):
        if p.evaluate(GONE):
            top = more_plain(p)
        p.evaluate(FINGER, ["#sc-v3-more", 200, [[ms, y + top + 14] for ms, y in steps], 8])
        assert p.evaluate(GONE) == goes                                       # in the same moment
    assert p.evaluate("window.__runs") == [] and not p.errors


@pytest.mark.parametrize("steps,shut", [(path(0, 45, 60), True), (path(0, 45, 500), False), (path(0, 100, 400), True), (path(0, 160, 300) + [[330, 140], [350, 115], [370, 95]], False)],
                         ids=["thrown", "short", "pulled", "thrown up again"])
def test_a_card_is_thrown_shut_by_its_head(app, steps, shut):
    p = app("/#/board?sport=nba", engine="chromium")
    p.locator(ROW + " .h-player").nth(1).click()
    p.wait_for_selector("#hub-detail > .v3p-tabs3")
    p.wait_for_timeout(500)
    y = p.evaluate("(() => { const r = document.querySelector('#hub-card .h-card-id').getBoundingClientRect(); return r.top + r.height / 2; })()")
    p.evaluate(FINGER, ["#hub-card .h-card-id", 200, [[ms, dy + y] for ms, dy in steps], 8])
    p.wait_for_timeout(900)
    assert p.evaluate("document.querySelector('#hub-card').hidden") == shut and not p.errors


def test_a_card_is_thrown_shut_with_reduced_motion_too(app):
    p = app("/#/board?sport=nba", engine="chromium", calm=True, setup=lambda p: p.add_init_script(SPY))
    p.locator(ROW + " .h-player").nth(1).click()
    p.wait_for_selector("#hub-detail > .v3p-tabs3")
    p.wait_for_timeout(500)
    y = p.evaluate("(() => { const r = document.querySelector('#hub-card .h-card-id').getBoundingClientRect(); return r.top + r.height / 2; })()")
    for steps, shut in ((path(0, 45, 500), False), (path(0, 45, 60), True)):
        p.evaluate("window.__runs = []")
        p.evaluate(FINGER, ["#hub-card .h-card-id", 200, [[ms, dy + y] for ms, dy in steps], 8])
        p.wait_for_timeout(300)
        assert p.evaluate("document.querySelector('#hub-card').hidden") == shut and p.evaluate("window.__runs") == []
    assert p.evaluate(ON) == ["hub-board-section", False] and not p.errors


# ---------------------------------------------------------------- 3.7 the offline line has its own room
# what the finger or the eye would meet in the line's own room: the room itself, and every bar of the page ends above it
CLEAR = """() => { const a = document.querySelector('.af-off').getBoundingClientRect(), r = document.querySelector('.af-room').getBoundingClientRect(), t = document.querySelector('.sc-v3-tabs').getBoundingClientRect(), bad = [];
  for (let x = a.left + 1; x < a.right; x += 6) for (let y = a.top + 1; y < a.bottom; y += 6) { const n = document.elementFromPoint(x, y); if (!n || !n.classList.contains('af-room')) bad.push([x, y, n && (n.id || n.className)]); }
  const s = getComputedStyle(document.querySelector('.af-room')), solid = /^rgb\\(/.test(s.backgroundColor) && s.opacity === '1';
  const bars = [...document.querySelectorAll('#hub-detail>.v3p-dock:not(.is-view),#hub-studio-section .sb-rail,#hub-card')].filter(n => n.getClientRects().length && getComputedStyle(n).visibility !== 'hidden').map(n => [n.id || n.className, Math.round(n.getBoundingClientRect().bottom - r.top), n.getBoundingClientRect().top < r.top]);
  return {bad: bad.slice(0, 4), solid, inside: a.top >= r.top && a.bottom <= r.bottom && a.left >= 0 && a.right <= innerWidth, joint: Math.abs(r.bottom - t.top) < 1, high: r.height, over: bars.filter(b => b[1] > 0 && b[2]), side: document.documentElement.scrollWidth - innerWidth}; }"""


def clear(p, name, under=()):
    c = p.evaluate(CLEAR)
    c["over"] = [b for b in c["over"] if b[0] not in under]
    assert c == {"bad": [], "solid": True, "inside": True, "joint": True, "high": 44, "over": [], "side": 0}, (name, c)


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("w,h", [(402, 778), (402, 700), (390, 763), (430, 860), (320, 568)])
def test_the_offline_line_never_lies_on_a_number(app, env, w, h, theme):  # noqa: F811
    env.sports.boards["nba"] = big_nba_board(60)
    p = app("/#/board?sport=nba", w=w, h=h, theme=theme)
    p.wait_for_timeout(900)
    tag, end = f"{w}x{h}-{theme}", "() => { const c = document.querySelector('#hub-center'); c.scrollTop = c.scrollHeight; }"
    p.context.set_offline(True)
    p.wait_for_function(f"/^Offline/.test({LINE})")
    for y in (0, 333, 777):
        p.evaluate("y => { document.querySelector('#hub-center').scrollTop = y; }", y)
        p.wait_for_timeout(200)
        clear(p, y)
    pic(p, f"offline-board-{tag}")
    p.evaluate(end)
    p.wait_for_timeout(300)
    clear(p, "end")
    last = p.evaluate("Math.max(...[...document.querySelectorAll('#hub-rows>tr[data-record],#hub-pagination')].filter(n => n.getClientRects().length).map(n => n.getBoundingClientRect().bottom))")
    assert last <= p.evaluate("document.querySelector('.af-room').getBoundingClientRect().top")
    pic(p, f"offline-board-end-{tag}")
    p.context.set_offline(False)
    p.wait_for_function(f"!/^Offline/.test({LINE})")
    p.locator(ROW + " .h-player").nth(1).evaluate("n => n.click()")
    p.wait_for_selector("#hub-detail > .v3p-tabs3")
    p.wait_for_timeout(700)
    p.context.set_offline(True)
    p.wait_for_function(f"/^Offline/.test({LINE})")
    for y in (0, 500, 900, 99999):
        p.evaluate("y => { document.querySelector('#hub-detail').scrollTop = y; }", y)
        p.wait_for_timeout(350)
        clear(p, f"card {y}")
        if y == 900:
            pic(p, f"offline-card-{tag}")
    p.wait_for_timeout(600)
    gap = p.evaluate("""() => { const t = document.querySelector('#u-toast'); t.textContent = 'Added Player 012 Over 20.5 to your slip.'; t.classList.add('on');
      const d = document.querySelector('#hub-detail>.v3p-dock').getBoundingClientRect().top - t.getBoundingClientRect().bottom; t.classList.remove('on'); t.textContent = ''; return d; }""")
    assert 0 <= gap <= 16, gap                                                # a message stands on the card's own bar, not over its Add
    p.go_back(wait_until="commit")
    p.wait_for_function("document.querySelector('#hub-card').hidden")
    p.locator('.sc-v3-tabs [data-v3-nav="slips"]').click()
    p.wait_for_selector("#hub-studio-section:not([hidden])")
    p.locator('.h-studio-tabs [data-id="build"]').click()
    for y in (0, 300, 800, 1100, 99999):
        p.evaluate("y => { document.querySelector('#hub-center').scrollTop = y; }", y)
        p.wait_for_timeout(350)
        clear(p, f"slips {y}", ("sb-rail",) if y <= 300 else ())             # (further up the Generate bar still comes in from below, as the page does; from 720 on it stands)
        if y == 300:
            pic(p, f"offline-slips-{tag}")
    p.context.set_offline(False)
    p.wait_for_function(f"!/^Offline/.test({LINE})")
    assert p.evaluate("getComputedStyle(document.querySelector('.af-room')).display") == "none" and not p.errors


@pytest.mark.parametrize("to", ["picks", "books", "tools"])
def test_a_tap_on_the_offline_line_reaches_nothing_behind_it(app, to):
    """the line comes on the board, then the member goes to another page: the hub makes everything beside itself inert at that moment"""
    p = app("/#/board?sport=nba")
    p.wait_for_timeout(700)
    p.context.set_offline(True)
    p.wait_for_function(f"/^Offline/.test({LINE})")
    p.evaluate("to => { location.hash = '#/' + to; }", to)
    p.wait_for_function("to => document.querySelector('#hub-board-section').hidden && location.hash.startsWith('#/' + to)", arg=to)
    p.wait_for_timeout(700)
    clear(p, to)
    assert not p.errors


@pytest.mark.parametrize("w,h", [(402, 778), (320, 568)])
def test_a_long_line_is_never_cut(app, env, w, h):  # noqa: F811
    p = app("/#/board?sport=nba", w=w, h=h)
    said = """t => { Object.defineProperty(ScoutV3, 'offline', {configurable: true, get: () => t, set() {}}); const s = document.querySelector('#hub-board-section'); s.hidden = true; s.hidden = false; return new Promise(ok => setTimeout(() => {
      const n = document.querySelector('.af-off'), r = n.getBoundingClientRect(); ok([n.textContent, n.scrollWidth <= n.clientWidth + 1 && r.left >= 0 && r.right <= innerWidth]); }, 60)); }"""
    assert p.evaluate(said, "College football, College basketball and 5 more: lines from 11:59 PM") == ["Some lines from 11:59 PM", True]
    assert p.evaluate(said, "NBA lines from 11:59 PM") == ["NBA lines from 11:59 PM", True]


# ---------------------------------------------------------------- 3.5 vibration tells the truth
FELT = "window.__felt.filter(m => m.action === 'haptic').map(m => m.kind)"
SAY = """t => { let n = document.querySelector('#u-toast'); n.textContent = t; n.classList.add('on'); }"""


def felt(p, act, wait=900):
    p.wait_for_timeout(120)
    p.evaluate("window.__felt = []; window.__when = []")
    act()
    p.wait_for_timeout(wait)
    when = p.evaluate("window.__when")
    assert all(b - a >= 49 for a, b in zip(when, when[1:])), when
    return p.evaluate(FELT)


HAND = SPY + "(() => { const h = window.webkit.messageHandlers.propGraderResearch, o = h.postMessage; window.__when = []; h.postMessage = m => { window.__when.push(performance.now()); o(m); }; })();"


def test_a_pick_is_felt_when_it_is_on_the_slip(app):
    p = app("/#/board?sport=nba", engine="chromium", setup=lambda p: p.add_init_script(HAND))
    add = p.locator("#hub-rows .h-add").first
    assert felt(p, lambda: add.click()) == ["light", "success"]
    assert felt(p, lambda: add.click()) == ["light"]                          # it is there already: it is shown, nothing new
    p.locator('.sc-v3-tabs [data-v3-nav="board"]').click()                     # (the slip was opened to show it)
    assert felt(p, lambda: p.locator("#hub-rows .h-star").first.click()) in (["light"], ["light", "success"])
    assert felt(p, lambda: (p.mouse.move(200, 500), p.mouse.wheel(0, 900))) == [] and not p.errors


# the app's own words, one good and one refused for each kind of press (copy, track, line, share, view, report)
WORDS = [("Copied PrizePicks entry as text", "Copy failed. Nothing from the PrizePicks entry is on your clipboard."),
         ("2 picks tracked.", "Track did not finish. Your slip is still here."), ("Added Sam Field Over 20.5 to your slip.", "A slip holds 6 picks."),
         ("Link copied. It opens this prop for any member, after sign-in too.", "Select the link to copy it."), ("Saved. NBA comes first.", "This entry cannot be tracked yet."),
         ("Thanks. Your report was sent to the Grader team.", "Too many reports just now. Try again in a minute."), ("Swapped A for B Over 3.5.", "That line has left the board."),
         ("Rechecked and opened in My slip.", "The line check failed. No book was opened. Try again.")]


def test_the_words_of_the_page_answer_a_press_once(app):
    p = app("/#/board?sport=nba", engine="chromium", setup=lambda p: p.add_init_script(HAND))
    p.wait_for_timeout(500)
    star = p.locator("#hub-rows .h-star").first
    for pair in WORDS:
        for text, kind in zip(pair, ("success", "error")):
            def act():
                p.evaluate("document.querySelector('#u-toast').textContent = ''")
                p.locator('.sc-v3-bar [data-v3="theme"]').click()             # a press that says nothing itself
                p.evaluate(SAY, text)
                p.evaluate(SAY, text + " ")
            assert felt(p, act, 250) == [kind], text
    for text in ("Removed Sam Field Over 20.5", "No connection. The lines on screen are from 5:08 AM.", "Connected again."):
        assert felt(p, lambda: (p.locator('.sc-v3-bar [data-v3="theme"]').click(), p.evaluate(SAY, text)), 250) == [], text
    p.wait_for_timeout(200)
    felt(p, lambda: (star.click(), p.evaluate(SAY, "That line has left the board.")), 250)
    assert felt(p, lambda: p.evaluate(SAY, "This line has expired. The board has been updated."), 250) == [] and not p.errors      # nobody pressed anything


@pytest.mark.parametrize("line,kind", [("1 of 1 slip generated and rechecked. Review them below; your slip is unchanged.", "success"), ("No combinations passed recheck. Widen your settings.", "error")])
def test_generate_is_felt_when_the_slips_stand_there(app, line, kind):
    p = app("/#/slips?tab=build", engine="chromium", wait="#hub-generate", setup=lambda p: p.add_init_script(HAND))
    p.wait_for_timeout(500)
    p.evaluate("""() => { const b = document.querySelector('#hub-generate'); window.addEventListener('click', e => { if (e.target !== b) return; e.stopPropagation(); b.disabled = true; }, true); }""")
    assert felt(p, lambda: p.locator("#hub-generate").click(), 700) == ["light"]        # pressed, not done
    done = "t => { document.querySelector('#hub-generation-status').textContent = t; document.querySelector('#hub-generate').disabled = false; }"
    assert felt(p, lambda: p.evaluate(done, line), 300) == [kind] and not p.errors


def test_generate_really_refused_is_felt_as_a_no(app):
    p = app("/#/slips?tab=build", engine="chromium", wait="#hub-generate", setup=lambda p: p.add_init_script(HAND))
    p.wait_for_timeout(500)
    p.evaluate("document.querySelectorAll('#hub-generation-sports input:checked').forEach(n => { n.checked = false; })")
    assert felt(p, lambda: p.locator("#hub-generate").click(), 1200) == ["light", "error"]
    assert p.locator("#hub-generation-status").inner_text() and not p.errors


def test_a_sheet_that_springs_back_says_nothing(app):
    p = app("/#/board?sport=nba", engine="chromium", setup=lambda p: p.add_init_script(HAND))
    p.add_style_tag(content=MORE_360)
    top = more(p)
    drag = lambda name: p.evaluate(FINGER, ["#sc-v3-more", 200, [[ms, y + top + 14] for ms, y in THROWS[name][0]], 8])      # noqa: E731
    assert felt(p, lambda: drag("short and slow")) == []
    assert felt(p, lambda: drag("short and quick")) == ["light"] and p.evaluate(GONE) and not p.errors


def test_a_pull_is_felt_when_new_lines_came(app, env):  # noqa: F811
    env.sports.boards["nba"] = big_nba_board(38)
    b = Boards(clock=False)
    p = app("/#/board?sport=nba", engine="chromium", setup=lambda p: (p.add_init_script(HAND), b(p)))
    quiet(p, b, 1)

    def pull():
        n = len(b.asked)
        p.evaluate(FINGER, ["#hub-center", 200, path(330, 260, 260, 12), 8])
        for _ in range(60):
            if len(b.asked) > n or b.mode == "off":
                break
            p.wait_for_timeout(50)
    b.change = lambda doc: doc["records"].pop()
    assert felt(p, pull, 2500) == ["light", "success"]                        # the point where it catches, then the lines
    b.change = None
    felt(p, pull, 2500)                                                       # (back to the server's own board)
    assert felt(p, pull, 2500) == ["light"]                                   # nothing changed, nothing said
    b.mode = "off"
    p.context.set_offline(True)
    p.wait_for_function(f"/^Offline/.test({LINE})")
    assert felt(p, pull, 7500) == ["light", "error"] and not p.errors


# ---------------------------------------------------------------- 3.6 the bottom bar steps aside while typing
BAR = "document.querySelector('.sc-v3-tabs').getClientRects().length > 0"


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_the_bottom_bar_steps_aside_while_typing(app, env, engine):  # noqa: F811
    env.sports.boards["nba"] = big_nba_board(60)
    p = app("/#/board?sport=nba", engine=engine)
    assert "bar" in marks(p)
    p.set_viewport_size({"width": 402, "height": 442})                        # shorter, but nobody types
    p.wait_for_timeout(200)
    assert p.evaluate(BAR)
    p.set_viewport_size({"width": 402, "height": 778})
    p.locator('.sc-v3-bar [data-v3="search"]').click()
    p.locator("#hub-q").fill("Player 04")
    p.wait_for_timeout(300)
    assert p.evaluate(BAR)                                                    # typing, but nothing is taken from the page
    p.set_viewport_size({"width": 402, "height": 442})
    p.wait_for_function("!(" + BAR + ")")
    q, row = p.locator("#hub-q").bounding_box(), p.locator(ROW).first.bounding_box()
    assert 48 <= q["y"] and q["y"] + q["height"] <= 442 and row["y"] < 442 - 40
    pic(p, f"typing-{engine}")
    p.evaluate("window.__t = performance.now(); document.activeElement.blur()")
    p.set_viewport_size({"width": 402, "height": 778})
    p.wait_for_function(BAR)
    assert p.evaluate("performance.now() - window.__t") >= 115 and not p.errors


def test_the_bar_stands_when_it_is_switched_off_and_on_a_computer(app, monkeypatch):
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "bar")
    p = app("/#/board?sport=nba", engine="chromium")
    assert "bar" not in marks(p)
    p.locator('.sc-v3-bar [data-v3="search"]').click()
    p.locator("#hub-q").fill("a")
    p.set_viewport_size({"width": 402, "height": 442})
    p.wait_for_timeout(300)
    assert p.evaluate(BAR)
    monkeypatch.delenv("SCOUT_LAUNCH_OFF")
    q = app("/#/board?sport=nba", engine="chromium", w=1440, h=900)
    q.locator("#hub-q").fill("a")
    q.set_viewport_size({"width": 1440, "height": 600})
    q.wait_for_timeout(300)
    assert not q.evaluate("document.documentElement.hasAttribute('data-af-typing')") and not p.errors and not q.errors


# ---------------------------------------------------------------- 3.8 the frame knows the theme
def test_the_frame_has_the_colour_of_the_theme(app, monkeypatch):
    colour = "[...document.querySelectorAll('meta[name=\"theme-color\"]')].map(n => n.content)"
    p = app("/#/board?sport=nba", engine="webkit")
    assert "theme" in marks(p) and p.evaluate(colour) == ["#0c0e11"]
    p.locator('.sc-v3-bar [data-v3="theme"]').click()
    p.wait_for_function(f"{colour}[0] === '#f6f7f9'")
    p.locator('.sc-v3-bar [data-v3="theme"]').click()
    p.wait_for_function(f"{colour}[0] === '#0c0e11'")
    q = app("/#/board?sport=nba", theme="light")
    assert q.evaluate(colour) == ["#f6f7f9"] and not p.errors and not q.errors
