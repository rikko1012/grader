"""qa-1210 tools fixes in a real browser (the real Handler, fixture data only, no network), 1440x900 and 390x844, the v3 interface
and the classic hub, dark and the OS light theme (no saved choice, html without data-theme - what a member whose phone is in light
mode gets). QA_SHOTS=<folder> keeps a screenshot of each check.
  tools-1  Record never asks for a Dota 2 record (404 -> "Record unavailable" for every member) and its menu has no Dota 2.
  tools-2  Sportsbooks: one coverage table of every enabled book (audit-books-1210); a book with props opens the board on it.
  tools-3  EV with no rateable sportsbook price: the reason once, no permanently disabled "Generate best bet slip".
  tools-5/11 light theme: empty-state titles and helper text are readable (>= 3:1).
  tools-9  POTD: an empty sport says when its next pick is chosen.
  tools-10 the slip count reads "1 slip".
  tools-15 the Record link writes #/record."""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import potd
import whop_auth
from tests.test_upgrade_browser import browser, env, no_h_scroll, DESK, PHONE  # noqa: F401 (fixtures)
from tests.test_hub_shell_browser import market_doc
from tests.test_ui_v3_picks_browser import CONTRAST_JS

SHOTS = Path(os.environ.get("QA_SHOTS") or "")


@pytest.fixture(autouse=True)
def live_workspace(monkeypatch):
    """The member pages as live serves them: the workspace routes (#/record, #/books ...) are on (SCOUT_WORKSPACE_V2)."""
    monkeypatch.setenv("SCOUT_WORKSPACE_V2", "1")


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(300)
        p.screenshot(path=str(SHOTS / f"{name}.png"))


def ctx(browser, env, size, scheme="dark", user="member1"):
    c = browser.new_context(viewport=size, color_scheme=scheme)
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{user}", "url": env.url}])
    return c


def opened(c, env, path, failed=None):
    p = c.new_page()
    p.set_default_timeout(25000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    if failed is not None:
        p.on("response", lambda r: failed.append(f"{r.status} {r.url}") if r.status >= 400 and "/api/upgrade/" in r.url else None)
    p.goto(env.url + path)
    return p


def readable(p, sel):
    bad = p.evaluate(CONTRAST_JS, sel)
    assert not bad, bad


@pytest.mark.parametrize("v3", ["1", "0"], ids=["v3", "classic"])
@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "390"])
def test_record_never_asks_for_a_dota_record_and_links_as_record(browser, env, monkeypatch, size, v3):
    monkeypatch.setenv("SCOUT_UI_V3", v3)
    monkeypatch.setenv("UI_NEXT", "1")
    monkeypatch.setenv("SCOUT_DOTA_ENABLED", "1")
    c = ctx(browser, env, size)
    failed, asked = [], []
    try:
        p = opened(c, env, "/#/board", failed)
        p.on("request", lambda r: asked.append(r.url) if "/api/upgrade/results" in r.url or "/api/upgrade/stated" in r.url else None)
        p.wait_for_selector('#u-hub [data-hub="section"][data-id="record"]', state="attached")
        p.evaluate("document.querySelector('#u-hub [data-hub=\"section\"][data-id=\"record\"]').click()")
        p.wait_for_function("location.hash==='#/record'")                          # tools-15: never #/results
        p.wait_for_selector("#hub-record-body .h-record-card, #hub-record-body .h-muted", timeout=30000)
        p.wait_for_timeout(800)
        body = p.locator("#hub-record-body").inner_text()
        assert "Dota" not in body and "Record unavailable" not in body.split("CS2")[0], body[:400]
        assert not any("sport=dota" in u for u in asked), asked
        # a failed RECORD read for Dota (the Dota board's own read may 503 in this offline fixture, as on the branch alone: not a record)
        assert not any("sport=dota" in u and ("/api/upgrade/results" in u or "/api/upgrade/stated" in u) for u in failed), failed
        assert "dota" not in p.locator("#hub-record-sport option").evaluate_all("os=>os.map(o=>o.value)")
        no_h_scroll(p)
        shot(p, f"record-{'v3' if v3 == '1' else 'classic'}-{size['width']}")
        assert not p.errors, p.errors
    finally:
        c.close()


AT = (datetime.now(timezone.utc) - timedelta(minutes=4)).isoformat(timespec="seconds")
BOOK_LINES = {"as_of": "2026-12-10T04:00:00Z", "books": {"fanduel": {"nba": 1018, "nfl": 322}, "betrivers": {"nba": 625, "nfl": 352},
                                                         "unibet_au": {"nba": 0, "nfl": 0}, "draftkings": {"nba": 0}},
              "feeds": {"fanduel": {"nba": {"state": "ok", "at": AT}, "nfl": {"state": "ok", "at": AT}},
                        "betrivers": {"nba": {"state": "ok", "at": AT}, "nfl": {"state": "ok", "at": AT}},
                        "unibet_au": {"nba": {"state": "empty", "at": AT}, "nfl": {"state": "empty", "at": AT}},
                        "draftkings": {"nba": {"state": "empty", "at": AT}, "nfl": {"state": "stale", "at": AT}}},
              "about": {"fanduel": {"group": "sportsbook", "priced": ["nba", "nfl"]}, "betrivers": {"group": "sportsbook", "priced": ["nba", "nfl"]},
                        "unibet_au": {"group": "sportsbook", "priced": []}, "draftkings": {"group": "reference", "priced": []}}}
BOOKS_ON = ("SCOUT_BOOK_FANDUEL", "SCOUT_BOOK_BETRIVERS", "SCOUT_BOOK_UNIBET_AU", "SCOUT_BOOK_DRAFTKINGS")


def cov_rows(p):
    return p.evaluate("""[...document.querySelectorAll('#hub-cov-table tbody[data-cov-group]')].map(tb => [tb.dataset.covGroup,
      [...tb.querySelectorAll('tr[data-cov]')].filter(tr => !tr.hidden).map(tr => tr.dataset.covId)])""")


@pytest.mark.parametrize("scheme", ["dark", "light"])
@pytest.mark.parametrize("v3", ["1", "0"], ids=["v3", "classic"])
@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "390"])
def test_sportsbooks_page_is_one_coverage_table_and_opens_a_book(browser, env, monkeypatch, size, v3, scheme):
    """audit-books-1210: one searchable coverage table, three kinds kept apart (sportsbook prices / DFS pick'em multipliers /
    reference feeds); every enabled book has a row (open props, tools, last check), and a book with nothing says why. DraftKings is
    a reference feed: research only, never EV or Arbitrage. Hard Rock (flag off) never appears. A book with props opens the board."""
    monkeypatch.setenv("SCOUT_UI_V3", v3)
    monkeypatch.setenv("UI_NEXT", "1")
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    monkeypatch.delenv("SCOUT_BOOK_HARDROCK", raising=False)
    for k in BOOKS_ON:
        monkeypatch.setenv(k, "1")
    c = ctx(browser, env, size, scheme)
    try:
        c.route("**/api/upgrade/book-lines*", lambda r: r.fulfill(json=BOOK_LINES))
        c.route("**/api/upgrade/book-board?**", lambda r: r.fulfill(json={"records": [], "feed": {"state": "ok", "at": AT}}))
        p = opened(c, env, "/#/books")
        strip = p.locator("#hub-books-strip:not([hidden])")
        strip.wait_for(timeout=30000)
        p.wait_for_function("document.querySelector('#hub-cov-table tr[data-cov-id=\"fanduel\"] .h-cov-open')", timeout=30000)
        active = dict(cov_rows(p))
        assert "fanduel" in active["sportsbook"] and "unibet_au" not in active["sportsbook"]
        assert not active.get("reference")
        p.locator("#hub-cov-toggle").click()
        groups = dict(cov_rows(p))
        assert {"unibet_au", "fanduel", "betrivers"} <= set(groups["sportsbook"]), groups     # (+ Bovada: on by default, server.DEFAULT_ON)
        assert groups["reference"] == ["draftkings"] and "prizepicks" in groups["pickem"] and "underdog" in groups["pickem"], groups
        assert not any("hardrock" in i for g in groups.values() for i in g)
        row = lambda i: p.locator(f'#hub-cov-table tr[data-cov-id="{i}"]').inner_text()
        fd = row("fanduel")
        assert "1,340" in fd and "1,018 NBA · 322 NFL" in fd and "EV · Arbitrage" in fd and "min ago" in fd, fd
        ub = row("unibet_au")
        assert "Research only" in ub and "lists no open lines for NBA or NFL right now" in ub, ub
        dk = row("draftkings")
        assert "Reference · side not supplied" in dk and "Research only" in dk and "EV" not in dk.replace("never in EV", ""), dk
        assert "freshness limit" in dk, dk                                    # its NFL feed is stale: the reason, never a bare 0
        txt = strip.inner_text()
        for head in ("Sportsbook prices", "DFS pick'em multipliers", "Reference feeds"):
            assert head.lower() in txt.lower(), head
        for bad in ("undefined", "NaN", "null", "unconfirmed", "coming soon", "beta", "hit rate"):
            assert bad not in txt.lower().replace("betrivers", ""), bad
        p.locator("#hub-cov-q").fill("rivers")                                # search: one book left, the count says so
        assert dict(cov_rows(p)).get("sportsbook") == ["betrivers"] and "1 book match" in p.locator("#hub-cov-count").inner_text()
        p.locator("#hub-cov-q").fill("reference")
        assert [g for g, ids in cov_rows(p) if ids] == ["reference"]
        p.locator("#hub-cov-q").fill("")
        readable(p, "#hub-books-strip")
        no_h_scroll(p)
        shot(p, f"books-{'v3' if v3 == '1' else 'classic'}-{size['width']}-{scheme}")
        strip.locator('[data-hub="book-open"][data-id="fanduel"]').click()
        p.wait_for_function("!document.getElementById('hub-board-section').hidden")
        p.wait_for_function("document.querySelector('#hub-platform [data-hub=\"book\"][data-id=\"fanduel\"]')?.getAttribute('aria-pressed')==='true'")
        p.wait_for_function("performance.getEntriesByType('resource').some(e=>e.name.includes('book-board')&&e.name.includes('book=fanduel'))")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_sportsbooks_page_kept_count_shows_the_reason_not_the_old_number(browser, env, monkeypatch):  # noqa: F811
    """rel-1210b review (tools-2 x boards-3) + audit-books-1210: a sportsbook whose feed went stale keeps its last good count under
    "books" and is named under "kept". Its row stays (every book is listed) but prints no count: the reason and the last check only."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("UI_NEXT", "1")
    for k in ("SCOUT_BOOK_FANDUEL", "SCOUT_BOOK_BETRIVERS"):
        monkeypatch.setenv(k, "1")
    c = ctx(browser, env, DESK)
    try:
        doc = {**BOOK_LINES, "kept": {"betrivers": ["nba", "nfl"]}}
        c.route("**/api/upgrade/book-lines*", lambda r: r.fulfill(json=doc))
        c.route("**/api/upgrade/book-board?**", lambda r: r.fulfill(json={"records": [], "feed": {"state": "ok", "at": AT}}))
        p = opened(c, env, "/#/books")
        p.wait_for_function("document.querySelector('#hub-cov-table tr[data-cov-id=\"fanduel\"] .h-cov-open')", timeout=30000)
        assert not p.locator('#hub-cov-table tr[data-cov-id="betrivers"]').count()
        p.locator("#hub-cov-toggle").click()
        br = p.locator('#hub-cov-table tr[data-cov-id="betrivers"]').inner_text()
        assert "625" not in br and "352" not in br and "freshness limit" in br and "min ago" in br, br
        assert p.locator('[data-hub="book-open"][data-id="betrivers"]').count() == 0
        assert "1,018 NBA · 322 NFL" in p.locator('#hub-cov-table tr[data-cov-id="fanduel"]').inner_text()
        assert not p.errors, p.errors
    finally:
        c.close()


def test_hard_rock_on_is_a_sportsbook_row_off_is_absent(browser, env, monkeypatch):
    """hardrock-1210: Hard Rock is off by default; off = no row anywhere on the page. Its flag on = a sportsbook row."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_BOOK_FANDUEL", "1")
    monkeypatch.setenv("SCOUT_BOOK_HARDROCK", "1")
    c = ctx(browser, env, DESK)
    try:
        doc = {**BOOK_LINES, "books": {**BOOK_LINES["books"], "hardrockbet": {"nfl": 12}},
               "about": {**BOOK_LINES["about"], "hardrockbet": {"group": "sportsbook", "priced": ["nfl"]}}}
        c.route("**/api/upgrade/book-lines*", lambda r: r.fulfill(json=doc))
        p = opened(c, env, "/#/books")
        p.wait_for_function("document.querySelector('#hub-cov-table tr[data-cov-id=\"hardrockbet\"]')", timeout=30000)
        assert "hardrockbet" in dict(cov_rows(p))["sportsbook"]
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("path", ["/#/results", "/sports#/results", "/#/record"])
def test_old_results_links_land_on_the_public_record(browser, env, monkeypatch, path):
    """audit-books-1210: one name, "Public Record" (nav, heading, title); the old #/results deep link still lands on it."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("UI_NEXT", "1")
    c = ctx(browser, env, DESK)
    try:
        p = opened(c, env, path)
        p.wait_for_function("!document.getElementById('hub-record-section')?.hidden", timeout=30000)
        assert p.locator("#hub-title").inner_text() == "Public Record"
        assert p.locator("#hub-record-section h2").first.inner_text() == "Public Record"
        nav = p.locator(".sc-v3-bar .sc-nav").inner_text()
        assert "Public Record" in nav and "Results" not in nav, nav
        assert not p.errors, p.errors
    finally:
        c.close()


def impossible_doc():
    doc = market_doc(empty=True)
    for s in ("nba", "nfl"):
        doc["sports"][s]["sections_possible"] = {"ev": False, "arb": False}
        doc["sports"][s]["priced_by"] = [{"books": [{"label": "FanDuel"}, {"label": "BetRivers"}]}]
        doc["sports"][s]["min_books"] = 2
    return doc


@pytest.mark.parametrize("scheme", ["dark", "light"])
@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "390"])
def test_ev_without_rateable_books_says_why_once_and_has_no_dead_generator(browser, env, monkeypatch, size, scheme):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    doc = impossible_doc()
    c = ctx(browser, env, size, scheme)
    try:
        c.route("**/api/upgrade/market-tools", lambda r: r.fulfill(json=doc))
        p = opened(c, env, "/#/ev")
        p.wait_for_selector("#hub-market-results .h-ev-impossible", timeout=30000)
        res = p.locator("#hub-market-results")
        assert res.locator(".h-ev-impossible").count() == 1
        assert "Sportsbook EV cannot be computed with these books" in res.inner_text()
        assert p.get_by_role("button", name="Generate best bet slip", exact=True).count() == 0
        assert p.locator('[aria-label="Sportsbook slip generator"]').count() == 0
        readable(p, "#hub-market-results")                                         # tools-5: the title was 1.17:1 in light
        no_h_scroll(p)
        shot(p, f"ev-impossible-{size['width']}-{scheme}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "390"])
def test_os_light_theme_empty_states_are_readable(browser, env, monkeypatch, size):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    monkeypatch.setenv("SCOUT_WORKSPACE_V2", "1")
    doc = market_doc(empty=True)
    c = ctx(browser, env, size, "light")
    try:
        c.route("**/api/upgrade/market-tools", lambda r: r.fulfill(json=doc))
        p = opened(c, env, "/#/arb")
        p.wait_for_selector("#hub-market-results .h-empty-title", timeout=30000)
        assert p.evaluate("document.documentElement.dataset.theme") is None             # the OS theme, no saved choice
        assert "No arbitrage right now" in p.locator("#hub-market-results").inner_text()
        readable(p, "#hub-arb-section")
        shot(p, f"light-arb-{size['width']}")
        p.goto(env.url + "/#/picks")
        p.wait_for_selector("#hub-picks-section:not([hidden]) .h-empty p", timeout=30000)
        readable(p, "#hub-picks-section")                                          # tools-11: the hint was 1.94:1
        shot(p, f"light-picks-{size['width']}")
        p.goto(env.url + "/#/slips?tab=build")
        p.wait_for_selector("#hub-generate", state="attached")
        p.evaluate("document.querySelectorAll('#hub-studio-section details').forEach(d=>d.open=true)")
        readable(p, "#hub-studio-section details")
        assert "1 slip" in p.locator("#hub-generation-slips option").all_inner_texts()          # tools-10
        assert "1 slips" not in p.locator("#hub-generation-slips").inner_text()
        shot(p, f"light-autobuild-{size['width']}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.fixture
def potd_next(env, monkeypatch):     # noqa: F811
    monkeypatch.setenv("SCOUT_POTD", "1")
    potd.reset()
    now = datetime.now(timezone.utc)
    tomorrow = (datetime.fromisoformat(potd.ct_day(now)) + timedelta(days=1)).date()
    first = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 19, 0, tzinfo=potd._tz()).astimezone(timezone.utc)
    with potd._LOCK:
        doc = potd._copy(potd._load())
        doc["first"]["nba"] = {tomorrow.isoformat(): first.isoformat()}
        potd._save(doc)
    yield env, first
    potd.reset()


@pytest.mark.parametrize("scheme", ["dark", "light"])
@pytest.mark.parametrize("v3", ["1", "0"], ids=["v3", "classic"])
@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1440", "390"])
def test_potd_empty_sport_says_when_its_pick_is_chosen(browser, potd_next, monkeypatch, size, v3, scheme):
    env, first = potd_next
    monkeypatch.setenv("SCOUT_UI_V3", v3)
    monkeypatch.setenv("UI_NEXT", "1")
    c = ctx(browser, env, size, scheme)
    try:
        p = opened(c, env, "/#/tools?v3=potd")
        p.wait_for_selector('#potd-section:not([hidden]) [data-potd-sport="nba"]')
        p.click('#potd-section [data-potd-sport="nba"]')
        txt = p.locator("#potd-section .pd-empty").inner_text()
        at = p.evaluate("iso => new Date(iso).toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'})", (first - timedelta(hours=2)).isoformat())
        assert "No Pick of the Day for NBA right now." in txt and "We check eligible lines from" in txt and at in txt, txt
        assert "two hours before the first game with standard lines" in txt
        assert "pick is chosen" not in txt  # a withdrawal or a zero allocation can still leave the pool empty
        p.click('#potd-section [data-potd-sport="nfl"]')                           # nothing recorded: the fixed rule
        message = p.locator("#potd-section .pd-empty").inner_text()
        assert "No Pick of the Day for NFL right now." in message and at not in message
        assert "We check for a qualified line from two hours before the first game with standard lines." in message
        no_h_scroll(p)
        shot(p, f"potd-empty-{'v3' if v3 == '1' else 'classic'}-{size['width']}-{scheme}")
        for part in ("#potd-section .pd-head", "#potd-section .pd-list"):          # tools-9: the eyebrow was 1.81:1 on the OS light theme
            readable(p, part)
        # the pressed tab: its ink against its own fill. rel-1210b: polled (up to 5 s) - read once, right after the click repainted the
        # tabs, it intermittently measured 1:1 on the branch alone too (a fresh button before its styles applied)
        p.wait_for_function("""() => { const b = document.querySelector('#potd-section [data-potd-sport="nfl"][aria-pressed="true"]'); if (!b) return false;
          const c = document.createElement('canvas').getContext('2d');
          const rgb = v => { c.clearRect(0, 0, 1, 1); c.fillStyle = '#000'; c.fillStyle = v; c.fillRect(0, 0, 1, 1); return [...c.getImageData(0, 0, 1, 1).data].slice(0, 3); };
          const L = a => { const [r, g, b2] = a.map(v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); }); return .2126 * r + .7152 * g + .0722 * b2; };
          const s = getComputedStyle(b), x = L(rgb(s.color)), y = L(rgb(s.backgroundColor));
          return (Math.max(x, y) + .05) / (Math.min(x, y) + .05) >= 4.5; }""", timeout=5000)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("scheme", ["dark", "light"])
@pytest.mark.parametrize("size", [{"width": 360, "height": 780}, PHONE, DESK], ids=["360", "390", "1440"])
def test_public_record_header_fits_and_names_the_product(browser, env, monkeypatch, size, scheme):
    """tools-12: on a phone 'Reviews' sat clipped at the top edge above 'Open Prop Grader' (two links wrapped inside a 56px bar);
    the wordmark read 'Grader'."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_PUBLIC_RECORD", "1")
    c = browser.new_context(viewport=size, color_scheme=scheme)
    c.route("https://fonts.*/**", lambda r: r.abort())
    try:
        p = c.new_page()
        p.errors = []
        p.on("pageerror", lambda e: p.errors.append(str(e)))
        p.goto(env.url + "/record")
        p.wait_for_selector("main > header a.v3-brand .v3-brand-word", timeout=30000)
        assert p.locator("main > header .v3-brand-word").inner_text() == "Prop Grader"
        boxes = p.evaluate("""() => [...document.querySelectorAll('main > header a')].map(a => { const r = a.getBoundingClientRect();
          return {t: a.textContent.trim(), top: r.top, bottom: r.bottom, left: r.left, right: r.right}; })""")
        head = p.evaluate("(() => { const r = document.querySelector('main > header').getBoundingClientRect(); return {top: r.top, bottom: r.bottom}; })()")
        for b in boxes:                                   # every link wholly inside the header and the screen
            assert b["top"] >= head["top"] - 0.5 and b["bottom"] <= head["bottom"] + 0.5 and b["left"] >= 0 and b["right"] <= size["width"] + 0.5, (b, head)
        links = [b for b in boxes if b["t"] == "Reviews" or b["t"].startswith("Open Prop Grader")]
        assert len(links) == 2 and abs(links[0]["top"] - links[1]["top"]) < 12      # the two links share one row
        no_h_scroll(p)
        shot(p, f"public-record-{size['width']}-{scheme}")
        assert not p.errors, p.errors
    finally:
        c.close()

