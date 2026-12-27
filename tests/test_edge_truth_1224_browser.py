"""edgetrue-1224: Moneylines, EV and Arbitrage say what happened. A server that refuses, an answer that never comes and a good answer
without prices are three different texts; "no prices" is only ever said after a good answer; a failure has a "Try again" that works; one
message at a time while a page waits; and the page never asks more often than before (two requests per feed and minute at most while a
source is down). Words are at least 11 px and 4.5:1 in light and dark. Real Handler, every answer from a route the test controls."""
import json
import re
from datetime import timedelta

import pytest

from tests.test_hub_shell_browser import market_doc
from tests.test_pickem_ev_browser import ev_on  # noqa: F401 (fixture)
from tests.test_ui_v3_moneylines_states_browser import DESK, NOW, PHONE, open_page as ml_page, payloads
from tests.test_upgrade_browser import browser, context, env, no_h_scroll  # noqa: F401 (fixtures)

LEAGUES = ("nba", "nfl", "lol", "soccer", "tennis")
FEEDS = ("cs2",) + LEAGUES


def empty_docs():
    now = NOW().isoformat()
    return {"cs2": {"at": now, "matches": [], "sources": {}}, **{k: {"league": k, "observed_at": now, "pending": False, "games": []} for k in LEAGUES}}


def ml_text(p):
    return p.locator("#v3-ml-section .v3x-ml-list").inner_text()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_moneylines_refusal_timeout_and_a_good_empty_answer_read_differently(browser, env, monkeypatch, size):  # noqa: F811
    c, p, f = ml_page(browser, env, monkeypatch, size, docs=empty_docs(), mode={k: 503 for k in FEEDS}, clock=True)
    try:
        p.clock.run_for(2500)
        p.wait_for_selector(".v3x-fail")
        refused = ml_text(p)
        assert "Prices did not load" in refused and "answered with an error" in refused and "No current" not in refused.split("Price availability")[0], refused
        assert p.locator(".v3x-fail button").bounding_box()["height"] >= 44
        no_h_scroll(p)
        # Try again is the page's own Refresh: one more request per feed, and the good (empty) answer replaces the failure
        before = dict(f.hits)
        for k in FEEDS:
            f.mode[k] = "ok"
        p.get_by_role("button", name="Try again", exact=True).click()
        p.wait_for_function("!document.querySelector('.v3x-fail')", timeout=8000)
        empty = ml_text(p)
        assert "No current pre-game prices" in empty and "did not load" not in empty, empty
        assert {k: f.hits[k] - before[k] for k in FEEDS} == {k: 1 for k in FEEDS}
        # no answer at all: the deadline (12 s), one retry, the deadline again
        for k in FEEDS:
            f.mode[k] = "hang"
        p.locator("[data-v3x=ml-refresh]").click()
        p.clock.run_for(12500)
        p.clock.run_for(2000)
        p.clock.run_for(12500)
        p.wait_for_selector(".v3x-fail", timeout=8000)
        slow = ml_text(p)
        assert "Prices did not load" in slow and "took too long" in slow, slow
        assert len({refused.split("\n")[1], slow.split("\n")[1], empty.split("\n")[0]}) == 3
        assert not p.errors, p.errors
    finally:
        c.close()


def test_moneylines_name_the_sport_that_failed_beside_the_ones_that_loaded(browser, env, monkeypatch):  # noqa: F811
    c, p, f = ml_page(browser, env, monkeypatch, PHONE, docs=payloads(), mode={"nba": 503, "nfl": 503}, clock=True)
    try:
        p.clock.run_for(2500)
        p.wait_for_selector(".v3x-division[aria-label=CS2] .v3x-ml")
        p.wait_for_selector(".v3x-fail")
        assert p.locator(".v3x-fail").count() == 1 and "NBA and NFL: prices did not load" in p.locator(".v3x-fail").inner_text()
        f.mode.clear()
        p.locator(".v3x-fail button").focus()
        p.keyboard.press("Enter")
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml", timeout=8000)
        assert p.locator(".v3x-fail").count() == 0 and not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("on", ["", "calmedge"])
def test_a_search_beside_a_failed_sport_never_says_there_are_no_prices(browser, env, monkeypatch, on):  # noqa: F811
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", ",".join({"calmedge", "evline", "evtop", "folding", "tour5", "why"} - set(on.split(","))))
    c, p, f = ml_page(browser, env, monkeypatch, PHONE, docs=payloads(), mode={"tennis": 503}, clock=True)
    try:
        p.clock.run_for(2500)
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml")
        p.wait_for_selector(".v3x-fail")
        p.locator("#v3-ml-section input[type=search]").fill("zzzqq")
        p.clock.run_for(400)
        p.wait_for_function("!document.querySelector('#v3-ml-section [data-ml-game]')")
        t = ml_text(p)
        assert "No matching games." in t and "Tennis: prices did not load" in t and "No current" not in t, t
        assert not p.errors, p.errors
    finally:
        c.close()


def test_a_sport_without_its_first_prices_yet_is_not_told_as_empty(browser, env, monkeypatch):  # noqa: F811
    d = empty_docs()
    d["nfl"]["pending"] = True
    c, p, f = ml_page(browser, env, monkeypatch, PHONE, docs=d, mode={"nba": 503}, clock=True)
    try:
        p.clock.run_for(2500)
        p.wait_for_selector(".v3x-fail")
        t = ml_text(p).split("Price availability")[0]
        assert "NBA: prices did not load" in t and "Waiting for the first NFL prices." in t and "No current pre-game prices in the other sports." in t, t
        for k in LEAGUES:
            d[k]["pending"] = True
        f.mode.clear()
        p.locator(".v3x-fail button").click()
        p.wait_for_function("!document.querySelector('.v3x-fail')", timeout=8000)
        t = ml_text(p).split("Price availability")[0]
        assert "Waiting for the first" in t and not t.startswith("No current"), t
    finally:
        c.close()


def test_moneylines_ask_no_more_often_while_the_source_is_down(browser, env, monkeypatch):  # noqa: F811
    """Two requests per feed when the page opens and two per minute after it (one retry): the rate before this change."""
    c, p, f = ml_page(browser, env, monkeypatch, PHONE, docs=empty_docs(), mode={k: 503 for k in FEEDS}, clock=True)
    try:
        p.clock.run_for(3000)
        p.wait_for_selector(".v3x-fail")
        p.wait_for_timeout(400)
        for _ in range(3):
            p.clock.fast_forward(57000)
            p.clock.run_for(3000)
            p.wait_for_timeout(400)
        assert all(6 <= f.hits[k] <= 8 for k in FEEDS), f.hits
    finally:
        c.close()


def edge_page(browser, env, monkeypatch, size, path, ev="ok", sheet="ok", theme="dark"):  # noqa: F811
    """#/ev or #/arb with both feeds under the test's control: 'ok' (the real Handler / the fixture sheet), an int or 'hang'."""
    for k in ("SCOUT_PICKEM_EV", "SCOUT_MARKET_TOOLS", "SCOUT_WORKSPACE_V2", "SCOUT_UI_V3"):
        monkeypatch.setenv(k, "1")
    c = context(browser, env, size)
    c.add_init_script(f"try{{localStorage.setItem('scout-theme','{theme}')}}catch(e){{}}")
    p = c.new_page()
    p.errors, p.mode, p.hits = [], {"ev": ev, "sheet": sheet}, {"ev": 0, "sheet": 0}
    p.on("pageerror", lambda e: p.errors.append(str(e)))

    def answer(key, ok):
        def go(route):
            p.hits[key] += 1
            m = p.mode[key]
            if m == "hang":
                return None
            if isinstance(m, int):
                return route.fulfill(status=m, json={"error": "unavailable"})
            return ok(route) if m == "ok" else route.fulfill(json=m)
        return go
    p.route("**/api/upgrade/pickem-ev?*", answer("ev", lambda r: r.continue_()))
    p.route("**/api/upgrade/market-tools", answer("sheet", lambda r: r.fulfill(json=market_doc())))
    p.clock.install()
    p.goto(env.url + path)
    p.wait_for_function("!!window.ScoutPricing", timeout=30000)
    return c, p


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_ev_refusal_timeout_and_a_good_empty_answer_read_differently(browser, env, monkeypatch, size):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, size, "/#/ev", ev=502)
    try:
        body = p.locator("#hub-ev-body")
        p.wait_for_selector("#hub-ev-body .ev-fail", timeout=30000)
        refused = body.locator(".ev-fail").inner_text()
        assert "Prices did not load" in refused and "answered with an error" in refused
        # nothing that cannot work: no generator, no second button beside Try again
        assert body.locator("button").count() == 1 and body.locator("button").bounding_box()["height"] >= 44
        no_h_scroll(p)
        n = p.hits["ev"]
        p.mode["ev"] = "ok"
        p.get_by_role("button", name="Try again", exact=True).click()
        p.wait_for_selector("#hub-ev-body #ev-entry", timeout=30000)
        assert p.hits["ev"] == n + 1
        empty = body.inner_text()
        assert "did not load" not in empty and "right now" in empty, empty
        assert not p.errors, p.errors
    finally:
        c.close()
    c, p = edge_page(browser, env, monkeypatch, size, "/#/ev", ev="hang")
    try:
        p.wait_for_selector("#hub-ev-body .ev-state", timeout=30000)
        assert p.locator("#hub-ev-body").inner_text().count("Checking") == 1
        p.clock.run_for(15500)                                       # the read's own limit, then its one retry
        p.wait_for_timeout(300)
        p.clock.run_for(15500)
        p.wait_for_selector("#hub-ev-body .ev-fail", timeout=8000)
        assert "took too long" in p.locator("#hub-ev-body .ev-fail").inner_text() and p.hits["ev"] == 2
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_arbitrage_failure_and_a_good_empty_sheet_read_differently(browser, env, monkeypatch, size):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, size, "/#/arb", sheet=503)
    try:
        sheet = p.locator("#hub-market-tools")
        p.wait_for_selector("#hub-market-results .pg-failed", timeout=30000)
        failed = sheet.inner_text()
        assert "Prices did not load" in failed and "No qualifying pair" not in failed and "Choose Refresh" not in failed, failed
        shown = [b for b in sheet.locator("button").all() if b.is_visible()]
        assert len(shown) == 1 and shown[0].inner_text() == "Try again" and shown[0].bounding_box()["height"] >= 44
        no_h_scroll(p)
        none = market_doc()
        for d in none["sports"].values():
            d.update(arbitrage=[], ev=[], closest=[])
        n, p.mode["sheet"] = p.hits["sheet"], none
        shown[0].click()
        p.wait_for_function("!document.querySelector('#hub-market-results .pg-failed')", timeout=8000)
        p.wait_for_selector("[aria-label='Arbitrage slip generator']", timeout=8000)
        assert p.hits["sheet"] == n + 1 and "did not load" not in sheet.inner_text() and "No qualifying pair" in sheet.inner_text()
        # an answer in which no sport could be read is a failure too, not "nothing found"
        for d in none["sports"].values():
            d["state"] = "unavailable"
        p.locator("[data-hub=refresh-markets]").first.click()
        p.wait_for_selector("#hub-market-results .pg-failed", timeout=8000)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_arbitrage_says_when_the_answer_took_too_long(browser, env, monkeypatch):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, PHONE, "/#/arb", sheet="hang")
    try:
        p.wait_for_function("document.querySelector('#hub-market-tools')?.dataset.pgState === 'loading'", timeout=30000)
        # Check the 30 s request timeout before the independent one-minute refresh starts another read.
        p.clock.run_for(20000)
        assert p.hits["sheet"] == 1 and p.locator("#hub-market-tools").get_attribute("data-pg-state") == "loading"
        p.clock.run_for(11000)
        p.wait_for_selector("#hub-market-results .pg-failed", timeout=8000)
        assert "took too long" in p.locator("#hub-market-results .pg-failed").inner_text()
        assert p.hits["sheet"] == 1
        p.mode["sheet"] = 503                                        # the next one is refused at once: another text
        p.get_by_role("button", name="Try again", exact=True).click()
        p.wait_for_function("/could not be read/.test(document.querySelector('#hub-market-results .pg-failed')?.textContent || '')", timeout=8000)
        assert p.hits["sheet"] == 2
        assert not p.errors, p.errors
    finally:
        c.close()


def test_when_both_reads_fail_the_ev_page_has_one_box_and_its_button_asks_for_both(browser, env, monkeypatch):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, PHONE, "/#/ev", ev=503, sheet=503)
    try:
        p.wait_for_selector("#hub-ev-body .ev-fail", timeout=30000)
        p.wait_for_function("document.querySelector('#hub-market-tools')?.dataset.pgState === 'failed'", timeout=30000)
        p.wait_for_function("!document.querySelector('#hub-ev-body .ev-fail button').disabled")
        assert p.locator("#hub-ev-section").inner_text().count("Prices did not load") == 1
        shown = [b for b in p.locator("#hub-ev-section button").all() if b.is_visible()]
        assert len(shown) == 1
        n, p.mode["ev"], p.mode["sheet"] = dict(p.hits), "ok", "ok"
        shown[0].click()
        p.wait_for_selector("#hub-ev-body #ev-entry", timeout=30000)
        p.wait_for_function("document.querySelector('#hub-market-tools').dataset.pgState === ''", timeout=30000)
        assert {k: p.hits[k] - n[k] for k in n} == {"ev": 1, "sheet": 1}
        assert not p.errors, p.errors
    finally:
        c.close()


def aged_doc(p, seconds):
    """The Handler's own Underdog answer, built `seconds` ago, two sportsbooks on every leg (42 s and 300 s old then) and a left-out one."""
    d = p.evaluate("fetch('/api/upgrade/pickem-ev?app=underdog').then(r => r.json())")
    d.update(as_of=(NOW() - timedelta(seconds=seconds)).isoformat(), sports=["nba", "nfl"])
    assert d["rows"]
    for r in d["rows"]:
        s = r["sources"][0]
        r.update(ev=0.05, sources=[dict(s, id=b, label=b, kind="sportsbook", age_s=a) for b, a in (("One", 42), ("Two", 300))],
                 left_out=[{"label": "Three", "line": 1.5, "reason": "stale", "age_s": 30}])
    return d


def test_a_kept_first_answer_tells_its_own_age_and_its_prices_age_now(browser, env, ev_on, monkeypatch):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, PHONE, "/#/ev")
    try:
        p.wait_for_selector("#hub-ev-body #ev-entry", timeout=30000)
        p.mode["ev"] = aged_doc(p, 540)
        p.locator("[data-ev=refresh]").click()
        p.wait_for_function("document.querySelector('[data-ev-at]').textContent === 'Checked 9 min ago'")
        p.locator("[data-ev=books]").first.click()
        src = p.locator(".ev-src").first.inner_text()
        assert re.search(r"One\b.*\b10m\b", src) and re.search(r"Two\b.*\b14m\b", src) and "10m old" in src and "42s" not in src, src
        # nothing beat the entry in an answer 9 min old: told as of that check; in a new answer as of now
        shown = p.locator("#hub-ev-body section[aria-label='Market priced legs']")
        for old, words in ((540, "No leg beat the entry at that check"), (0, "No leg beats the entry right now")):
            d = aged_doc(p, old)
            for r in d["rows"]:
                r["ev"] = -0.05
            p.mode["ev"] = d
            p.locator("[data-ev=refresh]").click()
            p.wait_for_function("t => document.querySelector(\"#hub-ev-body section[aria-label='Market priced legs']\").innerText.includes(t)", arg=words, timeout=8000)
            assert ("right now" in shown.inner_text()) == (old == 0), shown.inner_text()
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("field", ["#ev-q", "#ev-sport"])
def test_the_age_goes_on_while_a_field_holds_the_minute_read_back(browser, env, ev_on, monkeypatch, field):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, PHONE, "/#/ev")
    try:
        p.wait_for_selector("#hub-ev-body #ev-entry", timeout=30000)
        p.mode["ev"] = aged_doc(p, 0)
        p.locator("[data-ev=refresh]").click()
        p.wait_for_selector("#ev-sport", state="attached")
        if not p.locator("#ev-sport").is_visible():                                     # evtop: search and sport stand in the filters
            p.locator("#hub-ev-body details:has(#ev-sport) > summary").click()
        p.wait_for_selector("#ev-sport")
        p.locator("[data-ev=books]").first.click()
        assert p.locator("[data-ev-at]").inner_text() == "Checked just now · updates every minute"
        if field == "#ev-sport":
            p.locator(field).select_option("nba")
        p.locator(field).focus()
        asked = []
        p.route("**/api/**", lambda r: (asked.append(r.request.url), r.abort()))        # no answer resets the page's clock (its Date header)
        p.evaluate("window.__row = document.querySelector('#hub-ev-body .ev-row')")
        for _ in range(9):
            p.clock.run_for(60000)
        p.clock.run_for(20000)                                       # the age is written every 15 s
        p.wait_for_timeout(200)
        assert p.locator("[data-ev-at]").inner_text() == "Checked 9 min ago · paused while you search or filter"
        src = p.locator(".ev-src").first.inner_text()
        assert re.search(r"One\b.*\b10m\b", src) and re.search(r"Two\b.*\b14m\b", src), src
        # written in place: no request, the list and the field are the same elements
        assert not [u for u in asked if "pickem-ev" in u], asked
        assert p.evaluate("window.__row.isConnected") and p.evaluate("document.activeElement.id") == field[1:]
        # the field is left: the next minute asks again
        p.evaluate("document.activeElement.blur()")
        p.clock.run_for(61000)
        p.wait_for_timeout(200)
        assert [u for u in asked if "pickem-ev" in u], asked
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("path", ["/#/ev", "/#/arb"])
def test_one_checking_message_while_the_first_prices_come(browser, env, monkeypatch, path):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, PHONE, path, ev="hang", sheet="hang")
    try:
        p.wait_for_selector("#hub-market-tools" if path == "/#/arb" else "#hub-ev-body .ev-state", state="attached", timeout=30000)
        p.wait_for_timeout(500)
        text = p.locator("#hub-arb-section" if path == "/#/arb" else "#hub-ev-section").inner_text()
        assert text.count("Checking") == 1, text
        assert not p.errors, p.errors
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------------------------ words that can be read
READ = """root => { const S = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const P = c => { S.clearRect(0, 0, 1, 1); S.fillStyle = 'rgba(0,0,0,0)'; S.fillStyle = c; S.fillRect(0, 0, 1, 1); const d = S.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const over = (a, b) => [0, 1, 2].map(i => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
  const L = c => { const f = c.slice(0, 3).map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
  const R = (a, b) => { a = L(a); b = L(b); return (Math.max(a, b) + .05) / (Math.min(a, b) + .05); };
  const out = new Map(), w = document.createTreeWalker(document.querySelector(root), NodeFilter.SHOW_TEXT); let n, seen = 0;
  while (n = w.nextNode()) { const t = n.data.trim(), e = n.parentElement; if (!t || e.closest('[disabled],option,.sc-sr')) continue;
    const r = document.createRange(); r.selectNodeContents(n); const q = r.getBoundingClientRect(); if (q.width < 2 || q.height < 2) continue;
    const s = getComputedStyle(e); if (s.visibility === 'hidden') continue; seen++;
    let op = 1; const ch = []; for (let x = e; x; x = x.parentElement) { const c = getComputedStyle(x); op *= +c.opacity;
      const z = c.backgroundSize.split(','), b = c.backgroundImage.split(/,\\s*(?=(?:repeating-)?(?:linear|radial|conic)-gradient)/).filter((_, k) => !/\\s[1-3]px$/.test((z[k % z.length] || '').trim())).join(',');   /* a 2 px line on top is not behind the words */
      ch.push([c.backgroundColor, b.includes('gradient') ? b.match(/(rgba?|color|oklab|oklch|hsl)\\([^()]*\\)|#[0-9a-f]{3,8}/gi) || [] : []]); }
    let bgs = [[255, 255, 255, 1]];
    for (const [c, st] of ch.reverse()) { const p = P(c); bgs = bgs.map(b => over(p, b)); if (st.length) { const m = []; for (const b of bgs) for (const x of st) m.push(over(P(x), b)); bgs = m.slice(0, 12); } }
    const f = P(s.color); f[3] *= op; const m = Math.min(...bgs.map(b => R(over(f, b), b))), px = parseFloat(s.fontSize);
    if (m < 4.5 || px < 11) out.set((e.className || e.tagName) + '|' + m.toFixed(2) + '|' + px, [t.slice(0, 40), +m.toFixed(2), px]); }
  return [seen, [...out.entries()]]; }"""


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_every_word_is_at_least_11_px_and_has_contrast(browser, env, monkeypatch, size, theme):  # noqa: F811
    c, p, _ = ml_page(browser, env, monkeypatch, size, theme=theme)
    try:
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml")
        seen, bad = p.evaluate(READ, "#v3-ml-section")
        assert seen > 20 and not bad, bad
    finally:
        c.close()
    for path, root, ready in (("/#/ev", "#hub-ev-section", "#hub-ev-body #ev-entry"), ("/#/arb", "#hub-arb-section", "#hub-arb-body .h-pc-list")):
        c, p = edge_page(browser, env, monkeypatch, size, path, theme=theme)
        try:
            p.wait_for_selector(ready, timeout=30000)
            p.wait_for_selector("#hub-market-results .h-pc-section, #hub-market-results .h-pc-none", timeout=30000)
            seen, bad = p.evaluate(READ, root)
            assert seen > 20 and not bad, (path, bad)
            dashed = p.evaluate("r => [...document.querySelectorAll(r + ' *')].filter(e => e.offsetParent && e.textContent.trim() && getComputedStyle(e).borderTopStyle === 'dashed').map(e => e.className)", root)
            assert not dashed, (path, dashed)
        finally:
            c.close()
