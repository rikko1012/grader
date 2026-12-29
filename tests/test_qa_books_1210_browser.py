"""QA 2026-12-10 books fixes in a real browser (real Handler, fixture data, 390x844 and 1280x900).

books-1: the layout-3 card (the member default) is a dark surface in every theme. In the light theme (a saved "light", or the OS light
scheme with no saved theme) its tables, headers, back link, date line and stat chips read the light theme's ink on that dark surface
(contrast ~1.0: "FanDuel 23.5 · 1.82 · 1.93" invisible). Every text on every card tab must read at WCAG AA (4.5, large text 3) in
light and in dark."""
import json
import re
import os
import time
from pathlib import Path

import pytest

from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_card_factors_browser import WANT, FLAGS
from tests.test_ui_v3_player_browser import PHONE, DESK, setup, search
from tests.test_ui_v3_card_layout3_browser import ready3
from tests import test_upgrade_browser as tub

SHOTS = Path(os.environ.get("QA_SHOTS") or "")

# every visible element that owns a text node: its colour against the first opaque background up its ancestors (alpha blended)
CONTRAST = r"""(sel) => {
  const P = s => {
    // Chrome returns color-mix(in srgb, ...) as color(srgb ...). Skipping
    // that layer measures the label against a hidden ancestor.
    const space = s.match(/^color\(srgb\s+([^)]+)\)$/);
    if (space) {
      const v = space[1].split(/[\s/]+/).filter(Boolean).map(Number);
      return [v[0]*255,v[1]*255,v[2]*255,v[3] ?? 1];
    }
    const m = s.match(/rgba?\(([^)]+)\)/); if (!m) return null; const v = m[1].split(/[ ,\/]+/).filter(Boolean).map(Number);
    return [v[0], v[1], v[2], v.length > 3 ? v[3] : 1]; };
  const lum = c => { const f = x => { x /= 255; return x <= .03928 ? x / 12.92 : Math.pow((x + .055) / 1.055, 2.4); };
    return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2]); };
  const mix = (top, under) => { const a = top[3]; return [0, 1, 2].map(i => top[i] * a + under[i] * (1 - a)).concat(1); };
  const bgOf = el => { const layers = []; for (let e = el; e; e = e.parentElement) { const c = P(getComputedStyle(e).backgroundColor);
      if (c && c[3] > 0) { layers.push(c); if (c[3] >= 1) break; } }
    let b = [255, 255, 255, 1]; if (layers.length && layers[layers.length - 1][3] >= 1) b = layers.pop();
    for (let i = layers.length - 1; i >= 0; i--) b = mix(layers[i], b); return b; };
  const out = [], box = document.querySelector(sel);
  for (const el of box.querySelectorAll('*')) {
    if (!el.getClientRects().length) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || +cs.opacity === 0 || el.closest('svg,[aria-hidden="true"],.v3p-dock,.sr-only,.u-sr')) continue;
    const own = [...el.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim()).map(n => n.textContent.trim()).join(' ');
    if (!own) continue;
    const r = el.getBoundingClientRect(); if (r.width < 2 || r.height < 2) continue;
    let fg = P(cs.color); if (!fg) continue;
    // A partially clipped research tab uses a border chevron in place of
    // its label. Test that visible mark. Focused tabs must show their text.
    const arrow = fg[3] === 0 && el.matches('.v3p-tabs3__in button[data-v3p-tab][data-tab-edge][aria-selected="false"]:not(:focus-visible)');
    if (arrow) {
      const mark = getComputedStyle(el,'::after');
      const strip = getComputedStyle(el.parentElement);
      if ((strip.maskImage || strip.webkitMaskImage) !== 'none')
        throw Error('Navigation mark is faded on ' + own);
      if (!mark.content || ['none','normal'].includes(mark.content) || mark.display === 'none' ||
          mark.visibility !== 'visible' || !(parseFloat(mark.borderTopWidth) > 0 && parseFloat(mark.borderRightWidth) > 0) ||
          !(parseFloat(mark.width) > 0 && parseFloat(mark.height) > 0) || !P(mark.borderTopColor))
        throw Error('Missing tab chevron on ' + own);
      fg = P(mark.borderTopColor); fg[3] *= +mark.opacity;
    }
    const bg = bgOf(el); fg = mix(fg, bg);
    const L1 = lum(fg), L2 = lum(bg), ratio = (Math.max(L1, L2) + .05) / (Math.min(L1, L2) + .05);
    const px = parseFloat(cs.fontSize), large = px >= 24 || (px >= 18.66 && +cs.fontWeight >= 700);
    if (ratio < (large || arrow ? 3 : 4.5)) out.push({text: own.slice(0, 50), tag: el.tagName, cls: String(el.className).slice(0, 60), ratio: +ratio.toFixed(2),
      fg: cs.color, bg: 'rgb(' + bg.slice(0, 3).map(Math.round).join(',') + ')'});
  }
  return out; }"""


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.setenv(k, "1")


def themed_page(browser, env, size, mode):
    """mode: 'light' (saved), 'dark' (saved), 'os-light' (no saved theme, the OS light scheme)."""
    c = browser.new_context(viewport=size, color_scheme="light" if mode == "os-light" else "dark")
    c.route("https://fonts.*/**", lambda r: r.abort())
    c.route("https://a.espncdn.com/**", lambda r: r.abort())
    c.add_cookies([{"name": tub.whop_auth.COOKIE, "value": f"good-{tub.OWNER}", "url": env.url}])
    saved = "" if mode == "os-light" else f"localStorage.setItem('scout-theme','{mode}');"
    c.add_init_script("try{" + saved + "localStorage.setItem('scout-card-layout','3')}catch(e){}")
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + "/#all-sports")
    p.wait_for_selector("#hub-rows tr[data-record]", timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    return c, p


def open_l3(p, sport, q):
    search(p, "")
    p.wait_for_timeout(200)
    p.locator(f"#hub-sports [data-id={sport}]").click()
    p.wait_for_function(f"[...document.querySelectorAll('#hub-rows tr[data-record]')].length && [...document.querySelectorAll('#hub-rows tr[data-record]')].every(r => r.dataset.record.startsWith('{sport}'))")
    search(p, q)
    p.wait_for_timeout(300)
    p.locator("#hub-rows tr[data-record] .h-player").first.click()
    ready3(p)


def low_cells(p, name):
    """every card tab in turn: the texts under AA on each"""
    bad = {}
    tabs = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-tabs3 [data-v3p-tab]')].map(b => b.dataset.v3pTab)")
    assert tabs
    for t in tabs:
        p.locator(f'#hub-detail .v3p-tabs3 [data-v3p-tab="{t}"]').click()
        p.wait_for_function(f"document.querySelector('#hub-detail').dataset.v3tab === '{t}'", timeout=20000)
        p.wait_for_timeout(450)
        if SHOTS.parts:
            SHOTS.mkdir(parents=True, exist_ok=True)
            p.screenshot(path=str(SHOTS / f"{name}_{t}.png"))
        got = p.evaluate(CONTRAST, "#hub-detail")
        if got:
            bad[t] = got
    return bad


@pytest.fixture
def sleeper_tab(monkeypatch):
    """the Sleeper tab on CS2 (direct provider, graded with SCOUT_DFS_SLEEPER), on the v3 member board"""
    import time as _t
    import book_providers as bp
    import workspace_books as wb
    from tests.test_phase4_browser import offer
    bp.reset(); wb.reset()
    monkeypatch.setattr(bp, "start", lambda d: False)
    for k in ("SCOUT_BOOK_SLEEPER", "SCOUT_DFS_SLEEPER", "SCOUT_MARKET_EDGE", "SCOUT_PARITY_PLAYS", "SCOUT_UI_V3"):
        monkeypatch.setenv(k, "1")
    st = bp.state("sleeper")
    st.update(at=_t.time(), offers=[offer("vargo", "Halcyon", 38.5), offer("brandr", "Norrland", 33.5, sid="2")])
    yield st
    bp.reset()


def evidence(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(250)
        p.screenshot(path=str(SHOTS / f"{name}.png"))


ROW_TEXT = "[...document.querySelectorAll('#hub-rows tr[data-record]')].map(tr => tr.innerText)"


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "390"])
def test_book_tab_states_prices_and_labels(browser, env, sleeper_tab, monkeypatch, size):
    """books-3: while a book tab loads its empty state reads 'Reading Sleeper lines…' (never 'N lines hidden by filters' counted from
    the other books); a feed past its freshness limit says so once on the tab (health-1's words), with no count on the pill.
    books-7: a DFS row prints each side's own number (Sleeper 1.80x / 1.76x). books-10: printed once. books-12: a graded DFS pill is
    not labelled 'view only'; the Market edge column is left off a tab with no market edge."""
    import server
    c, p = themed_page(browser, env, size, "dark")
    held = []
    try:
        pill = '#hub-platform [data-hub="book"][data-id="sleeper"]'
        p.wait_for_function(f"(() => {{ const b = document.querySelector('{pill}'); return b && !b.hidden; }})()", timeout=30000)
        assert "view only" not in (p.locator(pill).get_attribute("aria-label") or "").lower()
        p.route("**/api/upgrade/book-board*", lambda route: held.append(route))
        p.evaluate(f"document.querySelector('{pill}').click()")
        p.wait_for_function("document.querySelector('#hub-empty') && document.querySelector('#hub-empty').innerText.includes('Reading Sleeper lines')", timeout=20000)
        assert "hidden by" not in p.locator("#hub-empty").inner_text()
        evidence(p, f"sleeper_tab_reading_{size['width']}")
        for r in held:
            r.continue_()
        p.unroute("**/api/upgrade/book-board*")
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length === 2", timeout=20000)
        # rel-1210b: on a phone the prices print in the meta line the v3 board adds after the row paints (the hub's own price lines are
        # hidden there); read once that line is in (read right after the paint it flaked on the branch alone too)
        p.wait_for_function(f"{ROW_TEXT}.some(t => t.includes('vargo') && t.includes('1.80x'))", timeout=10000)
        rows = p.evaluate(ROW_TEXT)
        v = next(t for t in rows if "vargo" in t)
        # each side's own number, printed once; the phone card (cards-1223) prints the one for Grader's side
        # Both quotes fit on the current phone card. Check each price once,
        # and that neither quote is clipped by the card or the viewport.
        assert v.count("1.80x") == v.count("1.76x") == 1, v
        assert p.evaluate("""() => {
          const tr = [...document.querySelectorAll('#hub-rows tr[data-record]')].find(r=>r.innerText.includes('vargo'));
          const card = tr.getBoundingClientRect();
          return ['1.80x','1.76x'].every(price=>{
            const walker = document.createTreeWalker(tr, NodeFilter.SHOW_TEXT);
            while(walker.nextNode()){
              const n=walker.currentNode, i=n.textContent.indexOf(price);
              if(i<0)continue;
              const range=document.createRange(); range.setStart(n,i);range.setEnd(n,i+price.length);
              const box=range.getBoundingClientRect();
              if(box.width>0 && box.left>=Math.max(0,card.left)-1 &&
                  box.right<=Math.min(innerWidth,card.right)+1)return true;
            }
            return false;
          });
        }""")
        assert p.locator("#hub-table th.h-c-medge").count() == 0                    # no market edge on this tab: no column of dashes
        assert "Books—" not in v.replace(" ", "").replace("\n", "")
        # the feed goes past its freshness limit: the tab says so and the pill prints no count
        sleeper_tab["at"] = time.time() - 3600                                  # past its freshness limit (0 reads as never read: "starting")
        server._RESULTS.clear()
        import workspace_books as wb
        wb.reset()
        p.evaluate("document.querySelector('#hub-platform [data-hub=\"book\"][data-id=\"all\"]').click()")
        p.wait_for_timeout(300)
        p.evaluate(f"document.querySelector('{pill}').click()")
        p.wait_for_function("document.querySelector('#hub-empty') && document.querySelector('#hub-empty').innerText.includes(\"Sleeper's freshness limit\")", timeout=20000)   # rel-1210b: the read's own state, said once (health-1 words)
        assert "hidden by" not in p.locator("#hub-empty").inner_text()
        evidence(p, f"sleeper_tab_stale_{size['width']}")
        assert p.locator(pill + " .h-plays").count() == 0
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "390"])
def test_card_books_rows_banner_and_pill_row(browser, env, sleeper_tab, size):
    """books-4: the card's Books and lines row for a Sleeper line prints that tab's read and seen time (it read Grader "—", Seen "—").
    books-9: the Sleeper banner reads one period per sentence, no field names or hedges, the CS2 sentence on a CS2 tab.
    books-11: on the phone the book row fades on the right while books sit past its edge."""
    c, p = themed_page(browser, env, size, "dark")
    try:
        pill = '#hub-platform [data-hub="book"][data-id="sleeper"]'
        p.wait_for_function(f"(() => {{ const b = document.querySelector('{pill}'); return b && !b.hidden; }})()", timeout=30000)
        if size is PHONE:                                              # books-11: the row overflows on a phone: the fade is on
            more = p.evaluate("(() => { const e = document.querySelector('#hub-platform'); return [e.scrollWidth > e.clientWidth + 4, e.classList.contains('h-more-right')]; })()")
            assert more[0] == more[1], more
            if more[0]:
                p.evaluate("document.querySelector('#hub-platform').scrollLeft = 1e6")
                p.wait_for_function("!document.querySelector('#hub-platform').classList.contains('h-more-right')", timeout=5000)
        p.locator("#hub-sports [data-id=cs2]").click()
        search(p, "vargo")
        p.wait_for_timeout(300)
        p.locator("#hub-rows tr[data-record] .h-player").first.click()
        ready3(p)
        tabs = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-tabs3 [data-v3p-tab]')].map(b => b.dataset.v3pTab)")
        row = None
        for t in tabs:
            p.locator(f'#hub-detail .v3p-tabs3 [data-v3p-tab="{t}"]').click()
            p.wait_for_function(f"document.querySelector('#hub-detail').dataset.v3tab === '{t}'", timeout=20000)
            p.wait_for_timeout(300)
            row = p.evaluate("""[...document.querySelectorAll('#hub-detail .h-line-shop tbody tr')].filter(tr => tr.getClientRects().length)
              .map(tr => [...tr.cells].map(td => td.innerText.trim())).find(c => /Sleeper|^SL/.test(c[0]))""")
            if row:
                break
        assert row, "no Sleeper row in Books and lines"
        assert row[3] not in ("", "—") and row[4] not in ("", "—"), row          # its read and its seen time
        evidence(p, f"card_books_lines_{size['width']}")
        p.locator('#hub-detail [data-hub="card-close"]').first.click()
        search(p, "")
        p.evaluate(f"document.querySelector('{pill}').click()")
        p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length === 2", timeout=20000)
        banner = p.locator("#hub-health .h-extra-state").evaluate("d => d.textContent")       # collapsed <details>: its whole text
        assert ".." not in banner and "does not document" not in banner.lower() and not re.search(r"\b[a-z]+_[a-z_]+\b", banner), banner
        assert "CS2" in banner, banner
        assert not p.errors, p.errors
    finally:
        c.close()


def test_tools_empty_title_reads_in_the_light_theme(browser, env, monkeypatch):
    """books-14: 'No arbitrage right now' took the dark theme's near-white on the light theme's white card; it reads at AA now"""
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c, p = themed_page(browser, env, DESK, "light")
    try:
        p.evaluate("location.hash = '#/arb'")
        p.wait_for_function("[...document.querySelectorAll('#hub-market-tools .h-empty-title')].some(e => e.getClientRects().length)", timeout=30000)
        got = p.evaluate(CONTRAST, "#u-hub")
        titles = [x for x in got if "h-empty-title" in str(x)]
        assert not titles, titles
        evidence(p, "tools_arb_empty_light_1280")
        assert not p.errors, p.errors
    finally:
        c.close()


PRICE_ONCE = r"""() => {
  // a sportsbook row as upgrade-hub.js row() writes it: the meta line's .sc-seen-px and the line cell's two summaries
  const tr = document.querySelector('#hub-rows>tr[data-record]');
  const seen = tr.querySelector('.sc-seen'), cell = tr.querySelector('td.h-c-line');
  seen.querySelectorAll('.sc-seen-px').forEach(x => x.remove()); cell.querySelectorAll('.h-book-price-summary').forEach(x => x.remove());
  const s = document.createElement('span'); s.className = 'sc-seen-px'; s.textContent = ' · Over -114 · Under -114'; seen.appendChild(s);
  for (const t of ['Over -114', 'Under -114']) { const m = document.createElement('small'); m.className = 'h-book-price-summary'; m.textContent = t; cell.appendChild(m); }
  const shown = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
  return [...cell.querySelectorAll('.sc-seen-px, .h-book-price-summary')].filter(shown).map(e => e.textContent.trim());
}"""


@pytest.mark.usefixtures("old_card")
@pytest.mark.parametrize("width", [1440, 1280, 1000, 390])
def test_sportsbook_row_prints_its_prices_once(browser, env, monkeypatch, width):
    """books-10: a FanDuel row on desktop printed 'checked 10 h ago · Over -114 · Under -114' and then 'Over -114' / 'Under -114'
    again; each width now shows the prices once (desktop: their own lines; up to 1100px: the meta line)"""
    from tests.test_ui_v3_board_browser import open_board
    c, p = open_board(browser, env, monkeypatch, "/sports#/board", {"width": width, "height": 900 if width > 500 else 844}, "dark")
    try:
        p.wait_for_timeout(200)
        got = p.evaluate(PRICE_ONCE)
        text = " ".join(got)
        assert text.count("Over -114") == 1 and text.count("Under -114") == 1, (width, got)
        evidence(p, f"price_once_{width}")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("width", [1440, 1280, 390])
def test_draftkings_reported_odds_are_never_cut_off(browser, env, monkeypatch, width):
    """books-5: NBA DraftKings rows read 'Reported -170 / +…' and 'Reported odds · sid…' on desktop: both now wrap, whole."""
    import json as _j
    from datetime import datetime, timedelta, timezone
    import book_providers
    import workspace_api
    import workspace_game_books
    for k in ("SCOUT_WORKSPACE_V2", "SCOUT_BOOK_LINES", "SCOUT_BOOK_DRAFTKINGS", "SCOUT_PARITY_PLAYS", "SCOUT_UI_V3"):
        monkeypatch.setenv(k, "1")
    book_providers.reset()
    now = datetime.now(timezone.utc)
    doc = {"league": "nba", "events": [{"id": "espn:1", "start_utc": (now + timedelta(hours=3)).isoformat(), "reference_props": [
        {"player_id": "301", "player": "Karl Anders", "market": "points", "period": "game", "line": 31.5, "kind": "line", "revision_id": 99,
         "seen_at": now.isoformat(), "reported_prices": [-170, 140]},
        {"player_id": "302", "player": "Jay Brown", "market": "points", "period": "game", "line": 24.5, "kind": "line", "revision_id": 98,
         "seen_at": now.isoformat(), "reported_prices": []}]}]}          # no odds: left off (books-5)
    monkeypatch.setattr(workspace_game_books, "shared", lambda srv, lg: (200, _j.dumps(doc if lg == "nba" else {"league": lg, "events": []}).encode()))
    workspace_api.reset()
    try:
        c, p = themed_page(browser, env, {"width": width, "height": 900 if width > 500 else 844}, "dark")
        try:
            pill = '#hub-platform [data-hub="book"][data-id="draftkings"]'
            p.locator("#hub-sports [data-id=nba]").click()
            p.wait_for_function(f"(() => {{ const b = document.querySelector('{pill}'); return b && !b.hidden; }})()", timeout=30000)
            p.evaluate(f"document.querySelector('{pill}').click()")
            p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length >= 1", timeout=20000)
            rows = p.evaluate(ROW_TEXT)
            assert len(rows) == 1 and "Karl" in rows[0] and "Jay Brown" not in " ".join(rows), rows
            cut = p.evaluate("""[...document.querySelectorAll('#hub-rows .h-reported-odds, #hub-rows .h-grade-text.h-reported')]
              .filter(e => e.getClientRects().length && e.scrollWidth > e.clientWidth + 1).map(e => e.textContent)""")
            assert not cut, cut
            evidence(p, f"dk_reported_{width}")
            no_h_scroll(p)
            assert not p.errors, p.errors
        finally:
            c.close()
    finally:
        book_providers.reset()


@pytest.mark.parametrize("size", [DESK, PHONE], ids=["1280", "390"])
@pytest.mark.parametrize("mode", ["light", "os-light", "dark"])
def test_layout3_card_text_reads_at_aa_in_every_theme(browser, env, monkeypatch, size, mode):
    setup(env, monkeypatch, "dark")
    c, p = themed_page(browser, env, size, mode)
    try:
        bad = {}
        for sport in ("nba", "cs2"):
            open_l3(p, sport, WANT[sport][0])
            got = low_cells(p, f"{sport}_{mode}_{size['width']}")
            if got:
                bad[sport] = got
            p.keyboard.press("Escape")
            p.wait_for_timeout(300)
        if SHOTS.parts:
            (SHOTS / f"contrast_{mode}_{size['width']}.json").write_text(json.dumps(bad, indent=1), encoding="utf-8")
        assert not bad, bad
        assert not p.errors, p.errors
    finally:
        c.close()
