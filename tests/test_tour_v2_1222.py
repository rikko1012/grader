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
    for word in ("hit rate", "guarantee", "sharp book", "genie ai", "free trial", "no bet", "win rate", "coming soon", "your slip", "no other book"):
        assert word not in said, word
    assert "http" not in re.sub(r'https://(whop\.com/checkout/|propsgrader\.com/(?:tour|landing/og\.png))|http://www\.w3\.org', "", said)     # nothing is fetched from anyone else
    assert [p["key"] for p in data["plans"]] == list(plans.DEFAULT_SHOWN)
    for p in data["plans"]:
        assert p["url"] == plans.checkout(p["key"]) and p["pay"] == plans.pay_url(p["key"]) and p["price"] == plans.money(plans.get(p["key"]).price_cents)
    assert data["date"] == iphone_welcome.VERSION and set(data["props"]) == {"nfl", "nba", "cs2"}
    hero = {l["app"]: l for l in data["props"]["nfl"]["lines"]}
    assert (hero["underdog"]["line"], hero["underdog"]["p"], hero["underdog"]["g"]) == (5.5, 60.4, "A")
    assert (hero["prizepicks"]["line"], hero["prizepicks"]["g"]) == (5.0, "Lean")
    assert "g" not in hero["betrivers"]                     # a line without a grade never gets one here
    shown = {a[0] for a in data["apps"]}
    for row in [*data["props"].values(), data["swap"], *data["board"]]:
        assert {l["app"] for l in row["lines"]} <= shown
    easier = dict(data["genie"])["Is there a better line elsewhere?"]
    listed = {l["line"] for l in data["props"]["nfl"]["lines"]}
    assert "None of these lists an easier Under line than 5.5 on Underdog." in easier and max(listed) == 5.5       # Polymarket had 8.5 that morning
    assert "door" not in data and "pay" not in data         # the app's own screens never reach the website
    assert data["quote"]["by"].startswith("Whop review")
    assert [r["name"] for r in data["board"]] == [r["name"] for r in sorted(data["board"], key=lambda r: -next(l["p"] for l in r["lines"] if l["app"] == r["app"]))]


def test_saved_slips_never_hold_a_lean_a_player_twice_or_one_game_twice(env):
    with urlopen(env.base + "/tour", timeout=10) as r:
        data = _data(r.read().decode("utf-8"))
    board = {(r["name"], r["stat"]): r for r in data["board"]}
    built = [m for m in data["modes"] if m["legs"]]
    assert len(data["modes"]) == 7 and {"top", "soon"} <= {m["id"] for m in built}
    assert not SAME_GAME & {m["id"] for m in built}         # Auto-build takes no CS2 kills any more, and those two saved slips hold them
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


NEW = {"nhl", "soccer", "cfb", "dota"}                       # saved on Dec 23, beside NFL, NBA and CS2 of Dec 17


def test_the_board_step_has_every_sport_with_a_saved_board(monkeypatch):
    """Owner, Dec 23: "why is only 3 sports shown here". A sport has a chip, a count and a day only with real saved rows behind it."""
    import server
    import pyvips as vips
    data, day = _data(tour_v2.page(server).decode("utf-8")), json.loads(server.web_file("tour/day.json"))
    assert set(data["counts"]) == set(data["days"]) == {"nfl", "nba", "cs2"} | NEW == {r["sport"] for r in data["board"]}
    assert {data["days"][s] for s in ("nfl", "nba", "cs2")} == {"2026-12-17"} and {data["days"][s] for s in NEW} == {"2026-12-23"}
    assert sum(c["graded"] for c in data["counts"].values()) == 1219 + 1505 + 959 + 1844 + 93
    for sport in NEW:
        saved, rows = day["boards"][sport], [r for r in data["board"] if r["sport"] == sport]
        assert data["counts"][sport] == saved["counts"] and 0 < saved["counts"]["graded"] <= saved["counts"]["lines"]
        assert len(rows) == len(saved["rows"]) == 6 and len({r["name"] for r in rows}) == 6
        mine = [next(l for l in r["lines"] if l["app"] == r["app"]) for r in rows]
        assert {l["side"] for l in mine} == {"over", "under"} and {"Lean", "D"} < {l["g"] for l in mine} and any(l["g"][0] == "A" for l in mine)
        for r, l in zip(rows, mine):
            assert r["app"] in ("prizepicks", "underdog") and 0 < l["p"] < 100 and r["proj"] > 0, r["name"]
            assert (l["p"] < 50) == (l["g"] == "D") and (l["g"] != "D" or r["only"]), r["name"]     # a D stands on the one side the app offers
            assert all(0 <= h[l["side"]] <= h["n"] for h in r["hist"].values()) and r["hist"]["l10"]["n"] == 10, r["name"]
            assert f"{sport}:{r['name']}" in day["faces"], r["name"]
    strip = vips.Image.webpload_buffer((server.WEB / "iphone" / day["strip"]).read_bytes())
    assert (strip.width, strip.height) == (112 * len(day["faces"]), 112) and day["strip"] in iphone_welcome.ASSETS
    monkeypatch.setenv("SCOUT_TOUR_SPORTS", "0")            # the switch: the three sports of before
    old = _data(tour_v2.page(server).decode("utf-8"))
    assert set(old["counts"]) == {"nfl", "nba", "cs2"} and not NEW & {r["sport"] for r in old["board"]}


def test_a_sport_or_app_that_is_off_leaves_the_tour(monkeypatch):
    import server
    monkeypatch.setattr(iphone_welcome, "catalog", lambda: (("nba", "cs2", "nhl"), tuple((*a, "app") for a in APPS if a[0] != "fanduel")))
    data = _data(tour_v2.page(server).decode("utf-8"))
    assert set(data["props"]) == {"nba", "cs2"} and data["genie"] == []
    assert {r["sport"] for r in data["board"]} == set(data["counts"]) == set(data["days"]) == {"nba", "cs2", "nhl"}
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


def _bar(p):
    return float(p.locator("#prog").evaluate("e => e.style.getPropertyValue('--at')"))


def _next(p, act="next"):
    p.locator(f"#dock [data-act='{act}']").tap()


def test_whole_way_from_the_first_call_to_the_checkout(browser, env):
    ctx, p, errors = _phone(browser, env)
    text = lambda sel: p.locator(sel).inner_text()
    try:
        assert "Make the call." in text("h1") and text("#head p").startswith("A real prop. Tap")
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
        assert "Kyrie Irving" in text("#who") and "Two more calls." in text("h1")
        assert "PrizePicks slip" in text("#slip .phead") and "Chance" in text("#slip .cols") and "Grade" in text("#slip .cols")
        at = [_bar(p)]
        p.locator(".half.over").tap()
        p.wait_for_selector("#dock [data-act='turn']:visible")
        p.wait_for_function("document.querySelector('h1').textContent.includes('The grader said Under.')")
        _next(p, "turn")
        assert "nilo" in text("#who") and "The last one is Counter-Strike 2." in text("h1")
        at.append(_bar(p))
        p.locator(".half.over").tap()
        p.wait_for_function("document.querySelector('h1').textContent.includes('So did the grader.')")
        assert p.locator(".mate").count() == 5 and "4 of the last 10" in text("#head p")
        _fits(p)

        _next(p, "turn")                                    # the slip, its weak pick and the replacement
        assert "agreed on 2 of 3" in text("#head p")
        assert p.locator("#slip .g").all_inner_texts() == ["Lean", "B", "B"] and "Jayson Kent" in text("#more")
        at.append(_bar(p))
        _next(p, "swap")
        p.wait_for_function("[...document.querySelectorAll('#slip .g')].every(g => g.textContent !== 'Lean')")
        assert p.locator("#slip .row").count() == 3 and "Jayson Kent" in text("#slip")
        at.append(_bar(p))
        assert at == sorted(set(at)) and at[0] > .25 and at[-1] < .75, at           # four screens in this step, and the bar moves on each
        for b in p.locator("#more [data-act='mode']").all():
            b.tap()
            assert "Lean" not in "".join(p.locator("#slip .g").all_inner_texts())
        p.locator("[data-act='mode'][data-id='soon']").tap()
        assert "IceBerg" in text("#slip") and "Starting soon." in text("h1")
        assert [t for t in p.locator("#slip .face").all_inner_texts() if t.strip()] == ["AM"]      # no photo of ammar: two letters, one alone reads as a grade
        p.locator("[data-act='mode'][data-id='corr']").tap()       # no saved slip for this one: the visitor's own is back, with its words
        assert "They can also miss together." in text("#built")
        assert "Jayson Kent" in text("#slip") and "Kyrie Irving" in text("#slip") and "Swapped." in text("h1")
        _fits(p)

        _next(p)                                            # the board
        assert "You called 3 lines." in text("h1") and "5,620 were graded." in text("h1") and "Seven sports on real boards." in text("#head p")
        assert p.locator("#slip .row").count() >= 40
        p.locator("#slip .row", has_text="Jayson Kent").locator(".rmain").tap()
        assert "8 of the last 10" in text("#slip .row.open .said") and p.locator("#slip .row.open .apps span").count() == 2
        p.locator("[data-act='sport'][data-id='nba']").tap()
        assert 5 <= p.locator("#slip .row").count() < 15
        _fits(p)

        _next(p)                                            # the plan, on the same line
        cta = p.locator("#dock a.cta")
        assert cta.inner_text() == "Join for $9.99 a week"
        href = cta.get_attribute("href")
        assert href == "/pay?plan=weekly&utm_source=meta&utm_campaign=x"
        p.locator("[data-act='plan'][data-id='yearly']").tap()
        assert "$249.99" in cta.inner_text() and cta.get_attribute("href").startswith("/pay?plan=yearly")
        assert p.locator(".stop[aria-checked='true']").count() == 1 and "Whop" in text("#dock .fine")
        _fits(p)
    finally:
        ctx.close()
    assert not errors, errors


BOARD = {"step": 3, "calls": {"nfl": "under", "nba": "over", "cs2": "over"}, "app": "", "k": 5, "mode": "", "sport": "all", "plan": "", "door": 0,
         "in": False, "out": ""}
DATE = re.compile(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* \d|\d:\d\d|\b\d{4}-\d\d-\d\d")
LOOK = """() => { const W = innerWidth, bad = [], top = s => Math.round(document.querySelector(s).getBoundingClientRect().top);
  if (document.documentElement.scrollWidth > W || scrollY) bad.push('the page scrolls');
  for (const e of document.querySelectorAll('.sports .chip')) { const r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
    if (x > 5 && x < W - 5) for (const at of [y - 21.8, y + 21.8]) if (document.elementFromPoint(x, at) !== e) bad.push('small: ' + e.textContent); }
  for (const e of document.querySelectorAll('#slip .rn b, #slip .rn small')) if (e.scrollWidth > e.clientWidth + 1) bad.push('cut: ' + e.textContent);
  const box = s => document.querySelector(s).getBoundingClientRect();
  if (box('#when').right > box('#top nav').left || box('#when').left < box('#top .left').right) bad.push('the day lies on a button');
  return {bad, at: ['#head', '.sports', '#slip .panel', '#dock'].map(top)}; }"""


@pytest.mark.parametrize("path,size", [("/tour", (402, 778)), ("/tour", (320, 568)), ("/tour", (1280, 800)), ("app", (402, 778)), ("app", (402, 700)), ("app", (320, 568))])
def test_each_sport_shows_its_own_rows_and_day_and_nothing_jumps(browser, env, monkeypatch, path, size):
    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, is_mobile=size[0] < 900, has_touch=True, reduced_motion="reduce")
    ctx.set_default_timeout(8000)
    ctx.add_init_script("if (!history.state) history.replaceState({pgTour: %s}, '')" % json.dumps(BOARD))
    p, errors = ctx.new_page(), []
    p.on("pageerror", lambda e: errors.append(str(e)))
    if path == "app":                                       # the same step inside the iPhone app's page
        import server
        html = tour_v2.app_page(server.web_file).decode("utf-8")
        ctx.route("**/tour", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=html))
    try:
        p.goto(env.base + "/tour")
        p.wait_for_selector("#tour[data-scene='3'] .sports .chip")
        data = json.loads(p.locator("#pg-tour-data").text_content())
        ids = p.locator(".sports .chip").evaluate_all("l => l.map(e => e.dataset.id)")
        assert ids == ["all", *data["counts"]] and set(ids) == {"all", "nfl", "nba", "cs2"} | NEW
        first = p.evaluate(LOOK)["at"]
        for sport in [*ids[1:], "all"]:
            p.locator(f".sports [data-id='{sport}']").click()
            want = sum(c["graded"] for k, c in data["counts"].items() if sport in ("all", k))
            assert p.locator(".knob").text_content() == f"{want:,} graded" and p.locator("#when").text_content() == "Replay"
            assert not DATE.search(p.locator("body").inner_text()), sport        # owner, Dec 24: no dates on the tour
            assert p.locator("#slip .row").count() == sum(sport in ("all", r["sport"]) for r in data["board"]) > 0
            look = p.evaluate(LOOK)
            assert look == {"bad": [], "at": first}, sport
            chip = p.locator(f".sports [data-id='{sport}']").bounding_box()
            assert chip["x"] >= 0 and chip["x"] + chip["width"] <= size[0] and p.locator("#slip .panel").inner_text().count("NaN") == 0
        assert "Tennis" in p.locator(".none").text_content() and "Soccer" not in p.locator(".none").text_content()
        p.locator(".sports [data-id='cfb']").click()
        p.locator("#slip .row", has_text="Devon Dampier").locator(".rmain").click()
        assert p.locator(".row.open .said").inner_text() == "Projection 2.4 · Over in 9 of the last 10. This side pays less, so the letter is lower."
        p.locator("#slip .row", has_text="Byrum Brown").locator(".rmain").click()
        assert "Underdog has only the Over here." in p.locator(".row.open .said").inner_text()
        p.reload()                                          # the chosen sport is still there, its chip in sight
        p.wait_for_selector(".sports [data-id='cfb'][aria-pressed='true']")
        chip = p.locator(".sports [data-id='cfb']").bounding_box()
        assert p.locator(".knob").text_content().endswith(" graded") and chip["x"] >= 0 and chip["x"] + chip["width"] <= size[0]
        p.locator("#dock .cta").click()
        p.wait_for_selector("#tour[data-scene='4']")
        assert ("Get today’s board." if path == "app" else "That was a replay.") in p.locator("h1").inner_text() and p.locator("#when").text_content() == "Replay"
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


# Every frame: the number beside a letter as the eye gets it, and how much of the number and of the letter can be seen.
WATCH = """([chance, letter]) => { window.__f = []; const see = (e, top) => { let o = 1; for (; e && e !== top; e = e.parentElement) o *= Number(getComputedStyle(e).opacity); return o; };
  (function f() { const n = document.querySelector(chance), g = document.querySelector(letter), row = n && n.closest('.row, .vd');
    if (n && g) __f.push([n.innerText.trim(), see(n.querySelector('span') || n, row), g.innerText.trim(), see(g, row), Math.round((n.querySelector('span') || n).getBoundingClientRect().top - n.getBoundingClientRect().top)]);
    window.__w = requestAnimationFrame(f); })(); }"""


def _frames(p, sel, act, last):
    """What each frame showed from just before `act` until the letter had its time to land."""
    p.evaluate(WATCH, sel)
    act()
    p.wait_for_function("t => __f.length > 60 && __f.at(-1)[0] === t && __f.at(-1)[3] > .99", arg=last, timeout=8000)
    p.evaluate("cancelAnimationFrame(__w)")
    return p.evaluate("__f")


def _never_false(frames, pairs):
    """pairs: number -> its letter. No other number is ever there, and no letter before its number stands."""
    for text, there, g, seen, _off in frames:
        assert text in pairs, (text, "is neither the old nor the final chance")
        assert seen <= there + .03, (text, there, g, seen)  # both may leave together, but the letter never comes before its number
        if seen > .02:
            assert g == pairs[text], (text, g)


@pytest.mark.parametrize("moving", [True, False])
def test_no_frame_ever_shows_a_chance_nobody_calculated(browser, env, moving):
    """launch-1225 4.1: it counted up through believable wrong values beside a finished letter (52.9% next to a B that is 56.0%)."""
    ctx, p, errors = _phone(browser, env, reduced_motion="no-preference" if moving else "reduce")
    tap = lambda app: (lambda: p.locator(f"[data-act='app'][data-id='{app}']").tap())
    big = [".big .pc", ".big .g"]
    try:
        first = _frames(p, big, lambda: p.locator(".half.under").tap(), "60.4%")
        _never_false(first, {"60.4%": "A"})
        _next(p)
        _never_false(_frames(p, big, tap("prizepicks"), "50.9%"), {"60.4%": "A", "50.9%": "Lean"})
        _never_false(_frames(p, big, tap("underdog"), "60.4%"), {"60.4%": "A", "50.9%": "Lean"})
        tap("betrivers")()                                  # a line of its own, no chance: it never comes back with a % sign
        back = _frames(p, big, tap("prizepicks"), "50.9%")
        _never_false([f for f in back if f[0] != "4.5"], {"50.9%": "Lean"})
        assert any(f[1] < .9 for f in back) == moving      # it slides in, or with reduced motion it is there at once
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
        assert "Underdog moved McConkey to 5.5" in p.locator("#ping").inner_text() and "it was 4.5" in p.locator("#ping").inner_text()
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


def test_a_link_can_open_the_plans_on_one_plan(browser, env):
    """/tour?plan=yearly#plan opens the last step on that plan. An unknown plan is the site's own first one, and the answer is the
    website's page for the app's web view too."""
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, user_agent="PropGraderApp/1.0")
    p, errors = ctx.new_page(), []
    p.on("pageerror", lambda e: errors.append(str(e)))
    try:
        for query, words in (("?plan=yearly#plan", "Join for $249.99 a year"), ("?plan=nothing#plan", "Join for $9.99 a week")):
            p.goto("about:blank"); p.goto(env.base + "/tour" + query)
            p.wait_for_selector("#tour[data-scene='4']")
            assert p.locator("#dock a.cta").inner_text() == words
            assert p.locator("#in").count() == 0
        p.goto("about:blank"); p.goto(env.base + "/tour?plan=yearly")       # without the mark the tour starts at its start
        p.wait_for_selector("#tour[data-scene='0']")
    finally:
        ctx.close()
    assert not errors, errors


@pytest.mark.parametrize("size", [(568, 320), (667, 375), (844, 390), (932, 430)])
def test_a_phone_held_sideways_reaches_the_board(browser, env, size):
    """The steps scroll there. The button is always in reach with nothing on top of it: "Swap it in" once lay under the slip."""
    ctx, p, errors = _phone(browser, env, size, reduced_motion="reduce")
    on_top = """() => { const b = document.querySelector('#dock .cta'), r = b.getBoundingClientRect(), e = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return r.top >= 0 && r.bottom <= innerHeight && b.contains(e) && document.documentElement.scrollWidth <= innerWidth; }"""
    try:
        for _ in range(14):
            if p.locator("#field[data-mode='ask'] .half.over").is_visible():
                p.locator(".half.over").tap()
            p.locator("#dock .cta").wait_for()
            p.wait_for_function(on_top)
            if p.locator("#tour[data-stage='board']").count():
                break
            p.evaluate("document.querySelector('#tour').scrollTop = 200")
            _next(p, p.locator("#dock .cta").get_attribute("data-act"))
            p.wait_for_timeout(250)
        assert p.locator("#tour[data-stage='board']").count() and p.evaluate("document.querySelector('#tour').scrollTop") == 0
    finally:
        ctx.close()
    assert not errors, errors


@pytest.mark.parametrize("size", [(320, 568), (390, 763), (402, 700)])
def test_every_game_stays_in_sight_beside_the_apps(browser, env, size):
    """The second step's ten games: none under a logo or a line's number, none outside the field, whatever the phone."""
    ctx, p, errors = _phone(browser, env, size, reduced_motion="reduce")
    try:
        p.locator(".half.under").tap(); _next(p)
        for app in ("prizepicks", "betrivers", "underdog"):
            p.locator(f"[data-act='app'][data-id='{app}']").tap()
            bad = p.evaluate("""async () => { await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
              const box = e => e.getBoundingClientRect(), f = box(document.querySelector('#field')),
              solid = [...document.querySelectorAll('.rail button .lg, .rail span, .knob span')].map(box);
              return [...document.querySelectorAll('.bead')].map(b => ({t: b.textContent, r: box(b)})).filter(({r}) => r.left < 0 || r.right > innerWidth || r.top < f.top - 2 || r.bottom > f.bottom + 2 ||
                solid.some(s => r.left < s.right - 2 && r.right > s.left + 2 && r.top < s.bottom - 2 && r.bottom > s.top + 2)).map(({t, r}) => [t, Math.round(r.left), Math.round(r.top)]); }""")
            assert not bad, (app, bad)
            rails = p.locator(".rail button").evaluate_all("l => l.map(b => { const r = b.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })")
            assert all(a[2] <= b[0] + 1 or b[2] <= a[0] + 1 or a[3] <= b[1] + 1 or b[3] <= a[1] + 1 for i, a in enumerate(rails) for b in rails[i + 1:]), rails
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


@pytest.mark.parametrize("size", [(320, 568), (360, 640), (375, 667), (390, 763)])
def test_no_name_on_the_board_is_cut(browser, env, size):
    """"Christian McCaffrey" is the longest of the day. A row never shortens a name or a line, on any sport and any phone."""
    ctx, p, errors = _phone(browser, env, size, reduced_motion="reduce")
    try:
        p.evaluate("""() => { history.replaceState({pgTour: {step: 3, calls: {nfl: 'under', nba: 'over', cs2: 'over'}, app: '', k: 4, mode: '', sport: 'all', plan: ''}}, ''); location.reload(); }""")
        p.wait_for_selector("#tour[data-scene='3']")
        seen = set()
        for sport in ("nfl", "nba", "cs2"):
            p.locator(f"[data-act='sport'][data-id='{sport}']").tap()
            words = p.locator("#slip .rn > *").evaluate_all("""l => l.map(e => {
                const r = document.createRange(); r.selectNodeContents(e);
                return [e.textContent.trim(), Math.round(10 * (e.clientWidth - r.getBoundingClientRect().width)) / 10]; })""")
            tight = [w for w in words if w[1] < 3]                                             # room left: Linux, Windows and an iPhone draw the same letters up to 4 px apart
            assert not tight, (sport, tight)
            seen |= {w[0] for w in words}
        assert "Christian McCaffrey" in seen, seen
    finally:
        ctx.close()
    assert not errors, errors
