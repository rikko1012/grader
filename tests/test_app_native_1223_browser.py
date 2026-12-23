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

    def launch(path="/#/board", kept=None, ua=APP, w=402, h=778, setup=None, wait=ROW, standalone=False):
        ctx = webkit.new_context(user_agent=ua, viewport={"width": w, "height": h}, has_touch=True, storage_state=kept)
        opened.append(ctx)
        ctx.route("https://**/*", lambda route: route.abort())
        ctx.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        ctx.add_init_script("try { localStorage.setItem('scout-tour-v1', 'seen') } catch (e) {}")
        if standalone:
            ctx.add_init_script("Object.defineProperty(Navigator.prototype, 'standalone', {configurable: true, get: () => true})")
        p = ctx.new_page()
        p.errors, p.asked = [], []
        p.on("pageerror", lambda exc: p.errors.append(str(exc)) if "ResizeObserver" not in str(exc) else None)
        p.on("request", lambda r: p.asked.append(r.url.split("/api/upgrade/")[1]) if "/api/upgrade/" in r.url else None)
        p.set_default_timeout(9000)
        if setup:
            setup(p)
        p.goto(env.url + path)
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
