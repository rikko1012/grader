"""/tour: "Make the call. Then see the grade." The page's facts, and the whole way from the first tap to the checkout link."""
import json
import re
from urllib.request import urlopen

import pytest

import iphone_welcome
import plans
import tour_v2
from tests.test_upgrade_browser import browser  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401

SAME_GAME = {"corr", "game"}                               # the two builds that put players of one game together on purpose


def _data(html):
    return json.loads(re.search(r'<script type="application/json" id="pg-tour-data">(.*?)</script>', html, re.S).group(1))


SPORTS = ("nba", "nfl", "mlb", "nhl", "wnba", "cbb", "cfb", "soccer", "tennis", "cs2", "lol", "dota", "valorant", "cod")
APPS = (("prizepicks", "PrizePicks"), ("underdog", "Underdog"), ("sleeper", "Sleeper"), ("splash", "Splash"), ("hotstreak", "HotStreak"),
        ("draftkings", "DraftKings"), ("unibet_au", "Unibet (AU)"), ("fanduel", "FanDuel"), ("betrivers", "BetRivers"),
        ("hardrockbet", "Hard Rock Bet"), ("thunderpick", "Thunderpick"), ("kalshi", "Kalshi"), ("polymarket", "Polymarket"), ("novig", "Novig"))


@pytest.fixture(autouse=True)
def live_catalog(monkeypatch):
    """The sports and apps that are on at propsgrader.com (Dec 23, 2026); the test server itself has the sportsbooks off."""
    monkeypatch.setattr(iphone_welcome, "catalog", lambda: (SPORTS, tuple((*a, "app") for a in APPS)))


def test_page_is_whole_and_only_says_what_is_true(env):
    with urlopen(env.base + "/tour", timeout=10) as r:
        assert r.status == 200
        html = r.read().decode("utf-8")
    assert not re.search(r"__[A-Z][A-Z_]+__|/\*TOUR_", html)
    data = _data(html)
    said = re.sub(r"data:[a-z/0-9]+;base64,[A-Za-z0-9+/=]+", "", html).lower()
    for word in ("hit rate", "guarantee", "sharp book", "genie ai", "free trial", "no bet", "win rate", "coming soon"):
        assert word not in said, word
    assert "http" not in re.sub(r'https://(whop\.com/checkout/|propsgrader\.com/(?:tour|landing/og\.png))|http://www\.w3\.org', "", said)     # nothing is fetched from anyone else
    assert [p["key"] for p in data["plans"]] == list(plans.DEFAULT_SHOWN)
    for p in data["plans"]:
        assert p["url"] == plans.checkout(p["key"]) and p["price"] == plans.money(plans.get(p["key"]).price_cents)
    assert data["date"] == iphone_welcome.VERSION and set(data["props"]) == {"nfl", "nba", "cs2"}
    hero = {l["app"]: l for l in data["props"]["nfl"]["lines"]}
    assert (hero["underdog"]["line"], hero["underdog"]["p"], hero["underdog"]["g"]) == (5.5, 60.4, "A")
    assert (hero["prizepicks"]["line"], hero["prizepicks"]["g"]) == (5.0, "Lean")
    assert "g" not in hero["betrivers"]                     # a line without a grade never gets one here
    shown = {a[0] for a in data["apps"]}
    for row in [*data["props"].values(), data["swap"], *data["board"]]:
        assert {l["app"] for l in row["lines"]} <= shown
    assert [r["name"] for r in data["board"]] == [r["name"] for r in sorted(data["board"], key=lambda r: -next(l["p"] for l in r["lines"] if l["app"] == r["app"]))]


def test_saved_slips_never_hold_a_lean_a_player_twice_or_one_game_twice(env):
    with urlopen(env.base + "/tour", timeout=10) as r:
        data = _data(r.read().decode("utf-8"))
    board = {(r["name"], r["stat"]): r for r in data["board"]}
    built = [m for m in data["modes"] if m["legs"]]
    assert len(built) >= 5
    for m in built:
        legs = m["legs"]
        assert all(l["g"][0] in "AB" for l in legs), m["id"]
        assert len({l["name"] for l in legs}) == len(legs), m["id"]
        assert m["app"] in ("prizepicks", "underdog") and 2 <= len(legs) <= 6
        assert m["seen"] >= m["fit"] >= len(legs)
        if m["app"] == "underdog":
            assert len({l["sport"] for l in legs}) == 1, m["id"]    # the member app does not mix sports on Underdog
    swap = data["swap"]
    assert swap["lines"][0]["app"] == "prizepicks" and swap["lines"][0]["g"][0] in "AB" and (swap["name"], swap["stat"]) in board
    assert swap["name"] not in {p["name"] for p in data["props"].values()}


def test_a_sport_or_app_that_is_off_leaves_the_tour(monkeypatch):
    import server
    monkeypatch.setattr(iphone_welcome, "catalog", lambda: (("nba", "cs2", "nhl"), tuple((*a, "app") for a in APPS if a[0] != "fanduel")))
    data = _data(tour_v2.page(server).decode("utf-8"))
    assert set(data["props"]) == {"nba", "cs2"} and data["genie"] == []
    assert {r["sport"] for r in data["board"]} <= {"nba", "cs2"} and set(data["counts"]) <= {"nba", "cs2"}
    assert "fanduel" not in json.dumps(data["props"])


def _phone(browser, env, size=(390, 844), **more):
    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, is_mobile=True, has_touch=True, **more)
    ctx.set_default_timeout(8000)
    page, errors = ctx.new_page(), []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)
    assert page.goto(env.base + "/tour?utm_source=meta&utm_campaign=x&fbclid=secret").status == 200
    page.wait_for_selector("#field[data-mode='ask']")
    return ctx, page, errors


def _fits(p):
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth && scrollY === 0")
    out = p.evaluate("""() => { const d = document.querySelector('#dock .cta'); if (!d) return ''; const r = d.getBoundingClientRect();
      return r.height >= 44 && r.top >= 0 && r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth ? '' : JSON.stringify(r); }""")
    assert not out, out


def _next(p, act="next"):
    p.locator(f"#dock [data-act='{act}']").tap()


def test_whole_way_from_the_first_call_to_the_checkout(browser, env):
    ctx, p, errors = _phone(browser, env)
    text = lambda sel: p.locator(sel).inner_text()
    try:
        assert "Make the call." in text("h1") and "Dec 17" in text("#head p")
        p.locator(".half.under").tap()
        p.wait_for_selector("#dock [data-act='next']:visible")
        p.wait_for_function("document.querySelector('h1').textContent.includes('So did the grader.') && document.querySelector('.big .pc').textContent === '60.4%'")
        assert "You said Under." in text("h1") and "So did the grader." in text("h1") and "8 of the last 10" in text("#head p")
        assert p.locator(".bead.under").count() == 8 and p.locator(".bead.over").count() == 2
        assert text(".big .g") == "A"
        _fits(p)

        p.locator("[data-act='why']").tap()                 # Genie, in the member app's own words
        assert "3.6" in text(".sheet .it")
        p.locator(".asks button").nth(2).tap()
        assert "PrizePicks lists 5" in text(".sheet .it")
        p.keyboard.press("Escape")
        assert p.locator("#sheet").evaluate("e => e.inert")

        _next(p)                                            # another app moves the line, and the A goes with it
        p.locator("[data-act='app'][data-id='prizepicks']").tap()
        p.wait_for_function("document.querySelector('.big .pc').textContent === '50.9%'")
        assert text(".big .g") == "Lean" and "The A is gone." in text("h1")
        p.locator("[data-act='app'][data-id='betrivers']").tap()
        assert text(".big .pc") == "4.5" and p.locator(".big .meter").is_hidden() and "%" not in text(".big")
        p.locator("[data-act='app'][data-id='underdog']").tap()
        assert text(".big .g") == "A" and "That is the A." in text("h1")
        _fits(p)

        _next(p)                                            # two more calls
        assert "Kyrie Irving" in text("#who")
        p.locator(".half.over").tap()
        p.wait_for_selector("#dock [data-act='turn']:visible")
        p.wait_for_function("document.querySelector('h1').textContent.includes('The grader said Under.')")
        _next(p, "turn")
        assert "nilo" in text("#who")
        p.locator(".half.over").tap()
        p.wait_for_function("document.querySelector('h1').textContent.includes('So did the grader.')")
        assert p.locator(".mate").count() == 5 and "4 of the last 10" in text("#head p")
        _fits(p)

        _next(p, "turn")                                    # the slip, its weak pick and the replacement
        assert "agreed on 2 of 3" in text("#head p")
        assert p.locator("#slip .g").all_inner_texts() == ["Lean", "B", "B"] and "zeRRoFIX" in text("#more")
        _next(p, "swap")
        p.wait_for_function("[...document.querySelectorAll('#slip .g')].every(g => g.textContent !== 'Lean')")
        assert p.locator("#slip .row").count() == 3 and "zeRRoFIX" in text("#slip")
        for b in p.locator("#more [data-act='mode']").all():
            b.tap()
            assert "Lean" not in "".join(p.locator("#slip .g").all_inner_texts())
        p.locator("[data-act='mode'][data-id='corr']").tap()
        assert "They can also miss together." in text("#built")
        _fits(p)

        _next(p)                                            # the board
        assert "You made 3 calls." in text("h1") and "1,219" in text("h1")
        assert p.locator("#slip .row").count() >= 15
        p.locator("#slip .rmain").nth(1).tap()
        assert p.locator("#slip .row.open .tile").count() == 5
        p.locator("[data-act='sport'][data-id='nba']").tap()
        assert 5 <= p.locator("#slip .row").count() < 15
        _fits(p)

        _next(p)                                            # the plan, on the same line
        cta = p.locator("#dock a.cta")
        assert cta.inner_text() == "Join for $9.99 a week"
        href = cta.get_attribute("href")
        assert href == plans.checkout("weekly") + ("&" if "?" in plans.checkout("weekly") else "?") + "utm_source=meta&utm_campaign=x"
        p.locator("[data-act='plan'][data-id='yearly']").tap()
        assert "$249.99" in cta.inner_text() and plans.get("yearly").plan_id in cta.get_attribute("href")
        assert p.locator(".stop[aria-checked='true']").count() == 1 and "Whop" in text("#dock .fine")
        _fits(p)
    finally:
        ctx.close()
    assert not errors, errors


def test_reload_and_back_keep_the_place(browser, env):
    ctx, p, errors = _phone(browser, env)
    scene = lambda n: p.wait_for_selector(f"#tour[data-scene='{n}']")
    try:
        p.locator(".half.over").tap()
        p.wait_for_function("document.querySelector('h1').textContent.includes('The grader said Under.')")
        _next(p); scene(1)
        p.locator("[data-act='app'][data-id='fanduel']").tap()
        p.wait_for_selector("[data-id='fanduel'][aria-pressed='true']")
        p.reload(); scene(1)
        assert p.locator("[data-act='app'][data-id='fanduel']").get_attribute("aria-pressed") == "true"
        row = p.locator(".big").inner_text()                # a book without a grade comes back without one
        assert "%" not in row and "8 of 10 went Under" in row and "5.5" in row and p.locator(".big .ten i").count() == 10
        p.locator("#skip").tap(); scene(4)
        p.locator("[data-act='plan'][data-id='monthly']").tap()
        p.wait_for_selector("[data-id='monthly'][aria-checked='true']")
        p.reload(); scene(4)
        assert "$24.99 a month" in p.locator("#dock a.cta").inner_text()
        p.locator("[data-act='back']").tap(); scene(1)
        assert "Same line here." in p.locator("h1").inner_text()
        p.go_back(); scene(0)                               # the answer to the first call is still there
        assert "You said Over." in p.locator("h1").inner_text() and p.locator(".big .g").inner_text() == "A"
        p.go_forward(); scene(1)
    finally:
        ctx.close()
    assert not errors, errors


def test_the_demo_switch_never_overrides_a_tap(browser, env):
    """Left alone, the app step shows one switch by itself. Once the visitor has picked an app, their pick stays."""
    ctx, p, errors = _phone(browser, env)
    try:
        p.locator(".half.under").tap()
        p.wait_for_function("document.querySelector('h1').textContent.includes('So did the grader.')")
        _next(p)
        p.wait_for_function("document.querySelector('.big .pc').textContent === '50.9%'", timeout=6000)       # by itself, to PrizePicks
        p.locator("[data-act='app'][data-id='fanduel']").tap()
        p.locator("[data-act='back']").tap()
        p.wait_for_selector("#tour[data-scene='0']")
        p.go_forward()
        p.wait_for_selector("#tour[data-scene='1'] [data-id='fanduel'][aria-pressed='true']")
        p.wait_for_timeout(4000)
        assert p.locator("[data-id='fanduel']").get_attribute("aria-pressed") == "true"
    finally:
        ctx.close()
    assert not errors, errors


def test_the_line_alert_comes_and_goes_whatever_is_tapped(browser, env):
    ctx, p, errors = _phone(browser, env)
    try:
        p.locator(".half.under").tap()
        p.wait_for_function("document.querySelector('h1').textContent.includes('So did the grader.')")
        _next(p)
        p.locator("[data-act='app'][data-id='prizepicks']").tap()
        p.locator("[data-act='app'][data-id='betrivers']").tap()       # before the alert: it still comes
        p.wait_for_selector("#ping.on", timeout=4000)
        assert "4.5 to 5.5" in p.locator("#ping").inner_text()
        p.locator("[data-act='app'][data-id='underdog']").tap()        # while it is up: it still goes
        p.wait_for_selector("#ping:not(.on)", timeout=7000, state="attached")
        p.locator("[data-act='why']").tap()
        assert p.locator("#ping.on").count() == 0
    finally:
        ctx.close()
    assert not errors, errors


def test_the_tag_can_be_pulled_to_a_side(browser, env):
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx.set_default_timeout(8000)
    p, errors = ctx.new_page(), []
    p.on("pageerror", lambda e: errors.append(str(e)))
    try:
        p.goto(env.base + "/tour")
        p.wait_for_function("(() => { const r = document.querySelector('.knob span').getBoundingClientRect(); return r.width > 60 })()")
        p.wait_for_timeout(700)
        box = p.locator(".knob span").bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        p.mouse.move(x, y); p.mouse.down(); p.mouse.move(x, y + 12, steps=3); p.mouse.up()       # a small pull is not a call
        assert p.locator("#field").get_attribute("data-mode") == "ask"
        p.wait_for_timeout(600)
        p.mouse.move(x, y); p.mouse.down(); p.mouse.move(x, y - 90, steps=8)
        assert p.locator("#field").get_attribute("data-lean") == "over"
        p.mouse.up()
        p.wait_for_function("document.querySelector('h1').textContent.includes('You said Over.')")
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    finally:
        ctx.close()
    assert not errors, errors


@pytest.mark.parametrize("size", [(320, 568), (375, 600), (430, 932)])
def test_still_version_shows_the_answer_at_once(browser, env, size):
    """Less motion asked for: nothing has to be waited for, and it still fits the smallest and the largest phone."""
    ctx, p, errors = _phone(browser, env, size, reduced_motion="reduce")
    try:
        p.locator(".half.under").press("Enter")             # by keyboard as well
        assert "So did the grader." in p.locator("h1").inner_text() and p.locator(".big .pc").inner_text() == "60.4%"
        _fits(p)
        for act in ("next", "next"):
            _next(p, act); _fits(p)
        for _ in range(2):
            p.locator(".half.over").tap(); _fits(p); _next(p, "turn")
        _next(p, "swap"); _fits(p)
        _next(p); _fits(p)
        _next(p); _fits(p)
    finally:
        ctx.close()
    assert not errors, errors
