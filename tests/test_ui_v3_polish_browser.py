"""Section 7 polish (2026-11-30) in a real browser against the real Handler with FIXTURE data only (no network, no production read):
the source-health line follows the server's own feed state (never a client offer-age rule) with one text on the board and on Slips;
a board read that failed says so; board numbers use the loaded tabular fonts and the desktop columns line up; OS light with no
saved theme keeps each sport's light accent; the accent marks selection and state only; the rarer filters sit behind one "More
filters" disclosure (same ids, remembered); the first load shows skeleton rows; reduced motion stops the refresh spin. Display only:
no grade, chance, stake or request changes."""
import re
from datetime import datetime, timedelta, timezone

import pytest

import whop_auth
from tests.conftest import board_tools
from tests.test_upgrade_browser import browser, env, context  # noqa: F401
from tests.test_ui_v3_board_browser import open_board, ROW
from tests.test_ui_v3_browser import PHONE, DESK

SOURCES = "#hub-sources"
WHY_ONE = "Its lines stay off the board and out of Auto-build until it updates. Slip legs are rechecked before tracking."


def ago(**kw):
    return (datetime.now(timezone.utc) - timedelta(**kw)).strftime("%Y-%m-%dT%H:%M:%SZ")


def tamper(p, fn):
    """Every board answer passes through fn(sport, doc) before the page reads it (the server's body, edited as a feed would be)."""
    def handle(route):
        h = dict(route.request.headers)
        h.pop("if-none-match", None)
        response = route.fetch(headers=h)
        try:
            d = response.json()
        except Exception:                      # a board the fixture does not serve as JSON passes through as it is
            return route.fulfill(response=response)
        m = re.search(r"sport=(\w+)", route.request.url)
        fn(m.group(1) if m else "cs2", d)
        route.fulfill(response=response, json=d)
    p.unroute("**/api/upgrade/board*")
    p.route("**/api/upgrade/board*", handle)


def refresh(p):
    board_tools(p)
    p.locator(".h-toolbar [data-hub=refresh]").click()
    board_tools(p, shut=True)
    p.wait_for_timeout(200)
    p.wait_for_function("document.querySelector('.h-toolbar .h-refresh').getAttribute('aria-busy') !== 'true'", timeout=20000)
    p.wait_for_timeout(300)


def words(p, sel=SOURCES):
    """The element's text as one line (its parts are flex items, so innerText breaks between them)."""
    return " ".join(p.locator(sel).text_content().split())


def src(p, sel=SOURCES):
    return words(p, sel)


def tab(p, sport):
    p.locator(f"#hub-sports [data-id={sport}]").click()
    p.wait_for_selector(f"{ROW}[data-record^='{sport}|']", timeout=20000)


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_source_line_names_the_delayed_book_from_the_server_state_and_slips_say_the_same(browser, env, monkeypatch, size):
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", size, "dark")
    try:
        tab(p, "cs2")
        assert src(p) == ""

        def stale_pp(sport, d):
            if sport == "cs2":
                d["feeds"]["prizepicks"].update(state="stale", at=ago(hours=3, minutes=5))
        tamper(p, stale_pp)
        refresh(p)
        text = words(p)
        assert text.startswith("Source updates: CS2 · PrizePicks · checked 3 h ago. " + WHY_ONE), text
        assert "Underdog" not in text and "stale" not in text.lower() and "failed" not in text.lower()
        assert not any("|prizepicks|" in k for k in p.locator(ROW).evaluate_all("rs=>rs.map(r=>r.dataset.record)"))
        btn = p.locator(f"{SOURCES} [data-hub=refresh]")
        assert btn.is_visible() and btn.bounding_box()["height"] >= (40 if size is PHONE else 32) - 0.5
        # the whole text is on screen (no hover-only ellipsis on a touch phone)
        assert p.evaluate("(()=>{const e=document.querySelector('#hub-sources p');return e.scrollWidth<=e.clientWidth+1&&getComputedStyle(e).whiteSpace!=='nowrap'})()")
        board_text = text[:-len(" Refresh")] if text.endswith(" Refresh") else text
        # Slips: the same text, from the boards already read (no extra board read on opening Slips)
        n = p.evaluate("performance.getEntriesByType('resource').filter(e=>/\\/api\\/upgrade\\/board/.test(e.name)).length")
        p.evaluate("document.querySelector('#u-hub [data-hub=\"section\"][data-id=\"studio\"]').click()")
        p.wait_for_selector("#hub-studio-section:not([hidden]) #hub-studio-sources p", timeout=10000)
        slips = words(p, "#hub-studio-sources")
        # Slips covers every board this page has read (the board line covers the tab on screen): with V3_PROD the fixture's soccer /
        # tennis reads fail and are named there too; otherwise the two texts are the same
        assert slips.startswith("Source updates: CS2 · PrizePicks · checked 3 h ago"), slips
        if ";" not in slips:
            assert slips == board_text
        assert p.locator("#hub-studio-sources").is_visible()
        assert p.evaluate("performance.getEntriesByType('resource').filter(e=>/\\/api\\/upgrade\\/board/.test(e.name)).length") == n
        assert not p.errors, p.errors
    finally:
        c.close()


def test_source_line_ignores_offer_age_and_empty_or_loading_feeds(browser, env, monkeypatch):
    """The dropped client rule: an old offer read time under a feed the server calls ok draws no line (and its rows stay); a feed that
    is 'empty' (nothing listed) or 'loading' (first read after a restart) is not a delay."""
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", DESK, "dark")
    try:
        tab(p, "cs2")
        before = p.locator(f"{ROW}[data-record*='|underdog|']").count()
        assert before > 0

        def old_offers(sport, d):
            if sport == "cs2":
                for r in d["records"]:
                    r["offer"]["seen_at"] = ago(hours=3)
                for f in d["feeds"].values():
                    f.update(state="ok", at=ago(seconds=20))
        tamper(p, old_offers)
        refresh(p)
        assert src(p) == ""
        assert p.locator(f"{ROW}[data-record*='|underdog|']").count() == before
        for state in ("empty", "loading"):
            def quiet(sport, d, state=state):
                if sport == "cs2":
                    d["feeds"]["prizepicks"].update(state=state, at=ago(hours=5))
            tamper(p, quiet)
            refresh(p)
            assert src(p) == "", state
        assert not p.errors, p.errors
    finally:
        c.close()


def test_failed_feed_time_is_its_newest_line_not_the_failed_attempt(browser, env, monkeypatch):
    """A 'failed' feed's at can be the failed attempt itself (soccer / tennis stamp it); the line then dates the book by the newest
    line read from it, never 'checked just now'. A feed key with no member label is never printed."""
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", DESK, "light")
    try:
        tab(p, "cs2")

        def failed_ud(sport, d):
            if sport == "cs2":
                d["feeds"]["underdog"].update(state="failed", at=ago(seconds=5), error="HttpError 502 upstream")
                d["feeds"]["prizepicks_mls"] = {"state": "stale", "at": ago(hours=9), "error": None}
                for r in d["records"]:
                    if r["offer"]["platform"] == "underdog":
                        r["offer"]["seen_at"] = ago(minutes=50, seconds=10)
        tamper(p, failed_ud)
        refresh(p)
        text = words(p)
        assert "CS2 · Underdog · checked 50 min ago." in text, text
        assert "just now" not in text and "prizepicks_mls" not in text and "502" not in text and "HttpError" not in text
        assert not p.errors, p.errors
    finally:
        c.close()


def test_books_behind_at_one_shared_board_time_are_listed_together(browser, env, monkeypatch):
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", DESK, "dark")
    try:
        tab(p, "nba")
        at = ago(minutes=42, seconds=5)

        def stale_nba(sport, d):
            if sport == "nba":
                for f in d["feeds"].values():
                    f.update(state="stale", at=at)
        tamper(p, stale_nba)
        refresh(p)
        text = words(p)
        m = re.match(r"^Source updates: NBA · ([A-Za-z]+(?:, [A-Za-z]+)+) · checked 42 min ago\. " + re.escape(WHY_ONE.replace("Its", "Their").replace("until it updates", "until they update")), text)
        assert m and "PrizePicks" in m.group(1) and "Underdog" in m.group(1), text
        assert text.count(" · checked ") == 1, text                                       # one time for the books that share it
        # a sportsbook row (no pick'em feed of its own) is not part of the named books and stays on the board
        left = p.evaluate("[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(t=>t.dataset.record)")
        assert all(k.split("|")[1] not in ("prizepicks", "underdog") for k in left), left
        assert p.evaluate("Object.keys(window.ScoutV3.boardRecs()).some(k=>k.startsWith('nba|'))")       # the NBA board was read
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_a_failed_board_read_says_so_instead_of_no_current_lines(browser, env, monkeypatch, size):
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", size, "dark")
    try:
        tab(p, "cs2")
        p.route("**/api/upgrade/board*", lambda r: r.fulfill(status=500, body="{}", content_type="application/json"))
        refresh(p)
        p.wait_for_selector("#hub-empty:not([hidden]) .h-empty-title", timeout=20000)
        assert p.locator("#hub-empty .h-empty-title").inner_text() == "CS2 did not load"          # launch 2.2: one message, one button
        assert p.locator("#hub-empty [data-hub=refresh]").inner_text() == "Try again"
        assert words(p) == ""
        p.unroute("**/api/upgrade/board*")
        p.locator("#hub-empty [data-hub=refresh]").click()
        p.wait_for_selector(f"{ROW}[data-record^='cs2|']", timeout=20000)
        p.wait_for_function("document.querySelector('#hub-sources').textContent === ''", timeout=10000)
        assert not p.errors, p.errors
    finally:
        c.close()


# the L5 / L10 / L20 strip keeps proportional figures: tabular "12/20" beside "6/10" filled its 150-168px column edge to edge at
# 1280-1440 (measured with Outfit loaded: gap -1.3px vs 4.6px), so the strip is left as it was (see the column test below)
NUMS = ["#hub-count", "td.h-c-line>b", "td.h-c-proj", ".h-direction>span", "td.h-c-edge .h-edge b", ".sc-stake b", "#hub-sports>button span"]


@pytest.mark.usefixtures("old_card")
@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_board_numbers_are_tabular_figures(browser, env, monkeypatch, size, theme):
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", size, theme)
    try:
        got = p.evaluate("""async sels => {
          await document.fonts.ready;
          return sels.map(selector => {
            const el = document.querySelector('#hub-board-section ' + selector);
            if (!el) return null;
            const style = getComputedStyle(el), face = style.fontFamily.split(',')[0];
            const loaded = [...document.fonts].some(f => f.family === face && f.status === 'loaded');
            const probe = document.createElement('span');
            probe.style.cssText = 'position:fixed;left:-1000px;visibility:hidden;width:max-content;white-space:pre';
            for (const k of ['fontFamily','fontWeight','fontStyle','fontSize','fontVariantNumeric','fontFeatureSettings'])
              probe.style[k] = style[k];
            document.body.appendChild(probe);
            const widths = [...'0123456789'].map(d => {
              probe.textContent = d.repeat(8);
              return probe.getBoundingClientRect().width;
            });
            probe.remove();
            return {selector, face, loaded, numeric:style.fontVariantNumeric, widths};
          }).filter(Boolean);
        }""", NUMS)
        assert len(got) >= 6, got
        strong = {"td.h-c-line>b", "td.h-c-proj", ".h-direction>span"} if size["width"] <= 1100 else set()
        for cell in got:
            expected = "PGBoardStrong" if cell["selector"] in strong else "Inter"
            assert cell["loaded"] and cell["face"] == expected, cell
            assert "tabular-nums" in cell["numeric"], cell
            widths = cell["widths"]
            assert min(widths) > 0 and max(widths) - min(widths) < .05, cell
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("width", [1110, 1280, 1440])
def test_desktop_number_columns_line_up(browser, env, monkeypatch, width):
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", {"width": width, "height": 900}, "dark")
    try:
        p.evaluate("document.fonts.ready.then(() => 1)")        # measure using the shipped, locally hosted type
        m = p.evaluate("""() => {
          const al = s => [...document.querySelectorAll('#hub-table ' + s)].map(e => getComputedStyle(e).textAlign);
          const rows = [...document.querySelectorAll('#hub-rows>tr[data-record]')].slice(0, 10);
          const chanceX = rows.map(tr => tr.querySelector('.h-scout>.h-direction>span')).filter(Boolean).map(e => Math.round(e.getBoundingClientRect().left));
          const projR = rows.map(tr => tr.querySelector('td.h-c-proj')).filter(e => e && e.textContent.trim()).map(e => {
            const r = document.createRange(); r.selectNodeContents(e); return Math.round(r.getBoundingClientRect().right); });
          const clipped = rows.map(tr => tr.querySelector('.h-scout>.h-direction')).filter(Boolean).filter(d => {
            const s = d.querySelector('span'), td = d.closest('td').getBoundingClientRect(); if (!s) return false;
            return d.scrollWidth > d.clientWidth + 1 || s.getBoundingClientRect().right > td.right + 0.5; }).length;
          const hitGaps = [];
          rows.forEach(tr => { const hs = [...tr.querySelectorAll('.h-strip-cell .h-hit')].filter(e => e.getClientRects().length).map(e => {
            const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect(); });
            for (let i = 1; i < hs.length; i++) if (Math.abs(hs[i].top - hs[i - 1].top) < 4) hitGaps.push(hs[i].left - hs[i - 1].right); });
          return {proj: al('th.h-c-proj').concat(al('td.h-c-proj')), edge: al('th.h-c-edge').concat(al('td.h-c-edge')), chanceX, projR, clipped,
                  hitGap: hitGaps.length ? Math.min(...hitGaps) : null};
        }""")
        assert set(m["proj"]) == {"right"}, m
        assert set(m["edge"]) == {"right"}, m
        assert len(m["chanceX"]) >= 3 and max(m["chanceX"]) - min(m["chanceX"]) <= 1, m          # every chance starts in one place
        assert len(m["projR"]) >= 3 and max(m["projR"]) - min(m["projR"]) <= 1, m              # projections end in one place
        assert m["clipped"] == 0, m                                                             # no chance is cut by its cell
        assert m["hitGap"] is None or m["hitGap"] >= 2, m   # L5 / L10 / L20 never touch (Outfit 4.6px; fallback face 2.7px; tabular was -1.3px)
        wrap = p.evaluate("(()=>{const w=document.querySelector('#hub-board-section .h-table-wrap');return [w.scrollWidth,w.clientWidth]})()")
        assert wrap[0] <= wrap[1] + 1, wrap
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_os_light_without_a_saved_theme_keeps_the_sport_accent(browser, env, monkeypatch, size):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = browser.new_context(viewport=size, color_scheme="light")
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-the-owner", "url": env.url}])
    p = c.new_page()
    try:
        p.goto(env.url + "/sports#/board")
        p.wait_for_selector(ROW, timeout=30000)
        tab(p, "nba")
        p.wait_for_function("document.documentElement.dataset.scSport === 'nba'")
        assert p.evaluate("document.documentElement.hasAttribute('data-theme')") is False
        accent = p.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--sc-accent').trim()")
        assert accent.upper() == "#B4500F", accent
        pressed = p.evaluate("getComputedStyle(document.querySelector('#hub-platform>button[aria-pressed=\"true\"]')).backgroundColor")
        assert pressed == "rgb(14, 19, 32)", pressed                                   # the light pressed pill, as with data-theme=light
    finally:
        c.close()


def test_accent_marks_selection_not_decoration(browser, env, monkeypatch):
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", DESK, "dark")
    try:
        accent = p.evaluate("""(() => { const d = document.createElement('i'); d.style.color = 'var(--sc-accent)'; document.body.appendChild(d);
          const c = getComputedStyle(d).color; d.remove(); return c; })()""")
        arrows = p.evaluate("[...document.querySelectorAll('#hub-rows .h-direction .sc-dir')].map(e => getComputedStyle(e).color)")
        assert arrows and accent not in arrows, (accent, arrows)
        nums = accent.replace("rgb(", "").replace(")", "")
        differ = p.evaluate("[...document.querySelectorAll('#hub-rows .h-compare.differ')].map(e => getComputedStyle(e).boxShadow)")
        assert all(nums not in s for s in differ), differ
        # selection keeps the accent: the picked row's add tick
        p.locator(f"{ROW} .h-add:not(.h-add-info):not(.selected)").first.click()
        p.wait_for_selector(f"{ROW} .h-add.is-on")
        assert p.evaluate("getComputedStyle(document.querySelector('#hub-rows .h-add.is-on')).color") == accent
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_more_filters_disclosure_keeps_ids_opens_when_used_and_is_remembered(browser, env, monkeypatch, size):
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", size, "dark")
    try:
        board_tools(p)
        p.locator("#hub-filters-toggle").click()
        p.wait_for_selector("#hub-filter-pop:not([hidden])")
        more = p.locator("#hub-filter-pop details.sc-more-filters")
        assert more.count() == 1 and more.evaluate("d => d.open") is False
        assert p.locator("#hub-stat").is_visible() and p.locator("#hub-side").is_visible()
        for sel in ("#hub-minGrade", "#hub-diff", "#hub-watch"):
            assert p.locator(f"#hub-filter-pop .sc-more-filters {sel}").count() == 1, sel      # the hub's own nodes, ids kept
            assert not p.locator(sel).is_visible(), sel
        summary = more.locator("summary")
        assert summary.bounding_box()["height"] >= 39.5
        # a quick filter switched on from elsewhere (the shell's Edge strip presses it by id) opens the disclosure and counts it
        p.evaluate("document.getElementById('hub-diff').click()")
        p.wait_for_function("document.querySelector('#hub-filter-pop .sc-more-filters').open === true")
        assert more.locator(".sc-more-n").inner_text() == "1"
        p.evaluate("document.getElementById('hub-diff').click()")
        p.wait_for_function("document.getElementById('hub-diff').getAttribute('aria-pressed') === 'false'")
        # the member's own close is remembered across a reload
        summary.click()
        p.wait_for_function("document.querySelector('#hub-filter-pop .sc-more-filters').open === false")
        summary.click()
        p.wait_for_function("document.querySelector('#hub-filter-pop .sc-more-filters').open === true")
        p.reload()
        p.wait_for_selector(ROW, timeout=30000)
        board_tools(p)
        p.locator("#hub-filters-toggle").click()
        p.wait_for_selector("#hub-filter-pop:not([hidden]) .sc-more-filters")
        assert p.locator("#hub-filter-pop .sc-more-filters").evaluate("d => d.open") is True
        assert p.locator("#hub-diff").is_visible()
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_first_load_shows_skeleton_rows_then_the_board(browser, env, monkeypatch, size):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = context(browser, env, size)
    c.add_init_script("try{localStorage.setItem('scout-theme','dark')}catch(e){}")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    held = []
    try:
        p.route("**/api/upgrade/board*", lambda r: held.append(r))
        p.goto(env.url + "/#all-sports")
        p.wait_for_selector("#sc-bd-skel .k, #sc-bd-skel .sc-skrow", timeout=20000)          # a phone: the cards' shape
        assert p.locator("#sc-bd-skel").is_visible()
        assert p.locator("#sc-bd-skel").get_attribute("aria-hidden") == "true"
        assert not re.search(r"\d", p.locator("#sc-bd-skel").inner_text())              # skeletons carry no digits
        assert p.locator("#hub-empty").inner_text().startswith("Loading")               # the hub's own text stays for screen readers
        p.unroute("**/api/upgrade/board*")
        for r in held:
            r.fallback()
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_selector("#sc-bd-skel", state="detached", timeout=10000)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_roles_show_on_board_rows_where_the_record_has_one(browser, env, monkeypatch):
    for size in (PHONE, DESK):
        c, p = open_board(browser, env, monkeypatch, "/#all-sports", size, "dark")
        try:
            m = p.evaluate("""() => { const recs = window.ScoutV3.boardRecs(); return [...document.querySelectorAll('#hub-rows>tr[data-record]')].map(tr => {
              const r = recs[tr.dataset.record], chip = tr.querySelector('.h-row-role, .pc-role');   /* cards-1223: the phone card says it in its second line */
              return [r && r.player && r.player.role || '', chip ? chip.title || chip.textContent : '', chip ? chip.getClientRects().length > 0 : false]; }); }""")
            with_role = [x for x in m if x[0]]
            assert with_role, m
            assert all(x[1] == x[0] and x[2] for x in with_role), m
            assert all(not x[1] for x in m if not x[0]), m
        finally:
            c.close()


def test_reduced_motion_stops_the_refresh_spin_and_the_shimmer(browser, env, monkeypatch):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = browser.new_context(viewport=DESK, reduced_motion="reduce")
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": "good-the-owner", "url": env.url}])
    p = c.new_page()
    try:
        p.goto(env.url + "/#all-sports")
        p.wait_for_selector(ROW, timeout=30000)
        m = p.evaluate("""() => { const b = document.querySelector('.h-toolbar .h-refresh'); b.setAttribute('aria-busy', 'true');
          const s = getComputedStyle(b), out = {anim: s.animationName, op: s.opacity}; b.setAttribute('aria-busy', 'false');
          const k = document.createElement('span'); k.className = 'sc-sk'; document.getElementById('u-hub').appendChild(k);
          out.sk = getComputedStyle(k).animationName; k.remove(); return out; }""")
        assert m["anim"] == "none" and float(m["op"]) < 1, m
        assert m["sk"] == "none", m
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_a_refresh_keeps_the_page_scroll_picked_lines_open_filters_and_focus(browser, env, monkeypatch, size):
    """Preserved state: a refresh (the minute poll runs the same load) repaints the rows in place. The member's page of the list,
    scroll position, picked lines, open More filters and the focused control all stay where they were."""
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", size, "dark")
    try:
        nxt = p.locator("#hub-pagination [data-hub=page][data-id='1']")
        paged = nxt.count() == 1 and not nxt.is_disabled()
        if paged:
            nxt.click()
            p.wait_for_function("/^\D*\d+\D+\d+/.test(document.querySelector('#hub-pagination span').textContent) && !document.querySelector('#hub-pagination span').textContent.startsWith('1')")
        page_text = p.locator("#hub-pagination span").text_content() if p.locator("#hub-pagination span").count() else ""
        p.locator(f"{ROW} .h-add:not(.h-add-info):not(.selected)").first.click()
        p.wait_for_selector(f"{ROW} .h-add.is-on")
        picked = p.evaluate("[...document.querySelectorAll('#hub-rows>tr[data-record]:has(.h-add.is-on)')].map(t=>t.dataset.record)")
        board_tools(p)
        p.locator("#hub-filters-toggle").click()
        p.wait_for_selector("#hub-filter-pop:not([hidden])")
        more = p.locator("#hub-filter-pop .sc-more-filters")
        if not more.evaluate("d => d.open"):
            more.locator("summary").click()
        p.locator("#hub-filter-pop .h-pop-foot [data-hub=filters]").click()     # close the pop-over (the details keeps its state)
        p.evaluate("window.scrollTo(0, Math.min(600, document.documentElement.scrollHeight - innerHeight))")
        p.wait_for_timeout(200)
        y = p.evaluate("scrollY")
        p.locator(f"{ROW} .h-player").nth(2).focus()
        focused = p.evaluate("document.activeElement.closest('tr[data-record]')?.dataset.record")
        assert focused
        p.evaluate("document.querySelector('.h-toolbar [data-hub=refresh]').click()")
        p.wait_for_timeout(200)
        p.wait_for_function("document.querySelector('.h-toolbar .h-refresh').getAttribute('aria-busy') !== 'true'", timeout=20000)
        p.wait_for_timeout(400)
        assert abs(p.evaluate("scrollY") - y) <= 2, (y, p.evaluate("scrollY"))
        assert p.evaluate("[...document.querySelectorAll('#hub-rows>tr[data-record]:has(.h-add.is-on)')].map(t=>t.dataset.record)") == picked
        if page_text:
            assert p.locator("#hub-pagination span").text_content() == page_text
        assert p.locator("#hub-filter-pop .sc-more-filters").evaluate("d => d.open") is True
        assert p.evaluate("document.activeElement.closest('tr[data-record]')?.dataset.record") == focused
        assert not p.errors, p.errors
    finally:
        c.close()
