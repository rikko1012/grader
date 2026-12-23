"""ui-qol-1216: a display-only fix batch on the member site (v3 shell, card layout 3, the member-default flags). No chance, letter,
side, stake, projection or payload changes: every check below is about where something is drawn or how big its tap area is.

1 logo: the Prop Grader meter mark (the site icon) replaces the old text tile        6 phone tap targets reach 40px
2 a card still reading its line draws chance / grade / stake like the loaded card   7 an empty search says it is the search, one clear action
3 phone dock: one 56px row (dock-1222), both buttons 44px                            8 a board hold reason carries its full text
4 phone tab strip: the active tab is scrolled into view                             9 "Market edge" heading has room above it
5 table values do not break mid-number
Batch 2: A the older landing variants and the sport pages draw the same mark        C desktop: Board / My picks / Slips / POTD / Edge share one left edge
         B classic page under the v3 header: one brand, one slip counter            D EV selects carry the board's chevron; no Edge pill is left cut
Real Handler, fixture data only."""
import json
import re
from pathlib import Path

import pytest

import server
import workspace_api
from tests.test_upgrade_browser import browser, env, context, DESK, PHONE  # noqa: F401
from tests.test_card_factors_browser import WANT, FLAGS
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_ui_v3_player_browser import setup, search
from tests.test_ui_v3_card_layout3_browser import ready3
from tests.test_pickem_ev_browser import ev_on  # noqa: F401
from tests.test_landing_v3 import srv, seed as landing_seed, board as landing_board, JOIN  # noqa: F401

WEB = Path(__file__).resolve().parents[1] / "web"
ROW = "#hub-rows tr[data-record]"
SKIP_FLAGS = {"SCOUT_AUTOBUILD_WARM", "SCOUT_ADMIN_COVERAGE", "SCOUT_SEO"}


@pytest.fixture(autouse=True)
def member_flags(monkeypatch):
    """What a member gets today: the v3 shell, every default-on flag, card layout 3 (no override)."""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("UI_NEXT", "1")
    monkeypatch.delenv("SCOUT_CARD_LAYOUT", raising=False)
    for k in list(server.DEFAULT_ON) + list(FLAGS):
        if k not in SKIP_FLAGS:
            monkeypatch.setenv(k, "1")


def member(browser, env, size, reduced=False):
    c = context(browser, env, size, user="the-owner")
    c.add_init_script("try{localStorage.setItem('scout-theme','dark')}catch(e){}")
    p = c.new_page()
    if reduced:
        p.emulate_media(reduced_motion="reduce")
    p.set_default_timeout(25000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + "/#all-sports")
    p.wait_for_selector(ROW, timeout=30000)
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    p.wait_for_timeout(500)
    return c, p


def pick_sport(p, sport):
    p.locator(f"#hub-sports [data-id={sport}]").click()
    p.wait_for_function(f"[...document.querySelectorAll('{ROW}')].length && [...document.querySelectorAll('{ROW}')].every(r => r.dataset.record.startsWith('{sport}'))")
    p.wait_for_timeout(300)


def open_card(p, sport):
    search(p, "")
    pick_sport(p, sport)
    search(p, WANT[sport][0])
    p.wait_for_timeout(400)
    p.locator(f"{ROW} .h-player").first.click()
    ready3(p)
    p.wait_for_timeout(700)


def card_tab(p, t):
    p.locator(f'#hub-detail .v3p-tabs3 [data-v3p-tab="{t}"]').click()
    p.wait_for_function(f"document.querySelector('#hub-detail').dataset.v3tab === '{t}'")
    p.wait_for_timeout(700)


def h_scroll(p):
    return p.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")


# one line of text = one line box: a wrapped cell is taller than 1.7 line-heights
ONE_LINE = """els => els.filter(e => e.getClientRects().length).map(e => { const cs = getComputedStyle(e), lh = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.4;
  const r = document.createRange(); r.selectNodeContents(e); return [e.textContent.trim(), r.getClientRects().length ? Math.round((r.getBoundingClientRect().height / lh) * 10) / 10 : 0]; })"""

# the tap area of a control: from its centre, how far a finger can land in each direction and still hit it (scanned to 24px)
HIT = """sel => [...document.querySelectorAll(sel)].filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.top > 80 && r.bottom < innerHeight - 90; }).slice(0, 6).map(e => {
  const r = e.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2, at = (x, y) => { const h = document.elementFromPoint(x, y); return !!h && (h === e || e.contains(h)); };
  const reach = (dx, dy) => { let n = 0; while (n < 24 && at(cx + dx * (n + 1), cy + dy * (n + 1))) n++; return n; };
  return {t: (e.getAttribute('aria-label') || e.textContent).trim().slice(0, 30), c: at(cx, cy), w: reach(-1, 0) + reach(1, 0) + 1, h: reach(0, -1) + reach(0, 1) + 1}; })"""


# ------------------------------------------------------------------ 1 logo
def test_logo_is_the_meter_mark(browser, env, expansion, monkeypatch):  # noqa: F811
    setup(env, monkeypatch, "dark")
    for size in (PHONE, DESK):
        c, p = member(browser, env, size)
        try:
            p.wait_for_function("(() => { const i = document.querySelector('.sc-v3-bar .sc-brand img'); return i && i.complete; })()")
            got = p.evaluate("""(() => { const a = document.querySelector('.sc-v3-bar .sc-brand'), i = a.querySelector('img'), m = a.querySelector('.sc-brand__mark').getBoundingClientRect();
              return {text: a.textContent.trim(), nat: i.naturalWidth, alt: i.getAttribute('alt'), w: i.getAttribute('width'), h: i.getAttribute('height'), box: [Math.round(m.width), Math.round(m.height)],
                      img: [Math.round(i.getBoundingClientRect().width), Math.round(i.getBoundingClientRect().height)], hidden: a.querySelector('.sc-brand__mark').getAttribute('aria-hidden')}; })()""")
            assert got["text"] == "Prop Grader" and got["nat"] > 0 and got["alt"] == "" and got["hidden"] == "true", got
            assert got["w"] and got["h"] and got["box"] == [30, 30] == got["img"], got       # the old tile's box: no layout shift
            assert not p.errors, p.errors
        finally:
            c.close()
    # the member pages and the multi-sport landing pages (the live default): the tile is drawn from the site icon, the old text is gone
    for rel in ("v3/shell.js", "v3/record.js", "index.html", "lol.html", "v3/landing-multi2.html", "v3/landing-multi.html", "v3/landing-demo.html"):
        assert not re.search(r">1T<|'1T'", (WEB / rel).read_text(encoding="utf-8")), rel
    for rel in ("v3/landing-multi.css", "v3/landing-multi2.css", "v3/landing-demo.css"):
        assert "url(/favicon-96.png)" in (WEB / rel).read_text(encoding="utf-8"), rel
    assert "content:'1T'" not in (WEB / "scout-ui.css").read_text(encoding="utf-8") and "url(/favicon-96.png)" in (WEB / "scout-ui.css").read_text(encoding="utf-8")
    assert "/favicon-96.png" in server.SITE_ICONS                                            # served publicly, cached a week


# ------------------------------------------------------------------ 2 a card still reading its line / whose read failed
@pytest.mark.parametrize("kind", ["loading", "error"])
def test_reading_card_draws_chance_grade_stake_apart(browser, env, expansion, monkeypatch, kind):  # noqa: F811
    setup(env, monkeypatch, "dark")
    c, p = member(browser, env, PHONE)
    try:
        p.route("**/api/upgrade/line?*", (lambda r: None) if kind == "loading" else (lambda r: r.abort()))
        pick_sport(p, "cs2")
        p.locator(f"{ROW} .h-player").first.click()
        p.wait_for_selector("#hub-decision .h-dec-chance > b")
        p.wait_for_timeout(2000)
        got = p.evaluate("""(() => { const ch = document.querySelector('#hub-decision > .h-dec-chance'), box = s => { const e = ch.querySelector(s); if (!e || !e.getClientRects().length) return null;
            const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)]; };
          return {painted: ch.classList.contains('v3p-cgs'), b: box(':scope > b'), pick: box(':scope > .h-dec-pick'), stake: box(':scope > .h-dec-stake'), text: ch.innerText}; })()""")
        assert not got["painted"], got                                                             # the line read is held / aborted above: the labelled cells are not there yet
        b, pick, stake = got["b"], got["pick"], got["stake"]
        assert b and pick and stake, got
        assert stake[0] >= b[2] and pick[0] >= b[2] and stake[0] >= pick[2], got                   # chance | grade | stake, left to right
        assert stake[1] >= b[1] - 2 and abs(stake[3] - pick[3]) <= 3, got                          # never above the chance; grade and stake share a baseline row
        lab = p.evaluate("""(() => { const s = document.querySelector('#hub-decision > .h-dec-chance > .h-dec-stake'), r = document.createRange(); r.selectNodeContents(s);
          return [r.getClientRects().length, getComputedStyle(s, '::first-line').fontSize, getComputedStyle(s).fontSize]; })()""")
        assert lab[0] == 2 and lab[1] == "13px" and lab[2] == "17px", lab                          # "Stake" label over the figure, as on the loaded card
        assert "Stake" in got["text"] and "0.5U" in got["text"] and h_scroll(p) <= 0, got
    finally:
        c.close()


# ------------------------------------------------------------------ 3-5, 9 the open card on a phone
def test_phone_card_dock_tabs_tables(browser, env, expansion, monkeypatch):  # noqa: F811
    setup(env, monkeypatch, "dark")
    c, p = member(browser, env, PHONE)
    try:
        open_card(p, "cs2")
        # 4: every tab, once active, sits wholly inside the strip
        tabs = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-tabs3 [data-v3p-tab]')].map(b => b.dataset.v3pTab)")
        assert len(tabs) >= 5
        for t in tabs[1:] + tabs[:1]:
            card_tab(p, t)
            p.wait_for_timeout(500)
            g = p.evaluate("""(() => { const s = document.querySelector('#hub-detail .v3p-tabs3__in'), b = s.querySelector('[aria-selected="true"]'), sr = s.getBoundingClientRect(), br = b.getBoundingClientRect();
              return {tab: b.dataset.v3pTab, l: br.left - sr.left, r: sr.right - br.right, focus: document.activeElement === b}; })()""")
            assert g["tab"] == t and g["l"] >= -0.5 and g["r"] >= -0.5 and g["focus"], g
        last = p.evaluate("""(() => { const s = document.querySelector('#hub-detail .v3p-tabs3__in'); s.scrollLeft = 1e5; const b = s.lastElementChild; return s.getBoundingClientRect().right - b.getBoundingClientRect().right; })()""")
        assert last >= 8, last                                                                     # room after the last tab: not cut flush at the edge
        # 5 + 9: the Lines tab
        card_tab(p, "lines")
        seen = p.evaluate("(" + ONE_LINE + ")([...document.querySelectorAll('#hub-detail .h-line-shop tbody td:last-child, #hub-detail .h-odds-table time, #hub-detail .h-odds-seen-m')])")
        assert seen and all(n <= 1.7 for _, n in seen), seen
        gap = p.evaluate("""(() => { const h = [...document.querySelectorAll('#hub-detail .h-sec-head')].filter(e => e.getClientRects().length), top = e => e.getBoundingClientRect().top;
          const prev = e => { let x = e.previousElementSibling; while (x && !x.getClientRects().length) x = x.previousElementSibling; return x; };
          return h.map(e => [e.textContent.trim().slice(0, 24), prev(e) ? Math.round(top(e) - prev(e).getBoundingClientRect().bottom) : null]); })()""")
        me = [g for t, g in gap if t.startswith("Market edge")]
        assert me and me[0] is not None and me[0] >= 12, gap
        fits = p.evaluate("[...document.querySelectorAll('#hub-detail .h-line-shop .h-scroll-x, #hub-detail .h-odds .h-scroll-x')].filter(e => e.getClientRects().length).map(e => e.scrollWidth - e.clientWidth)")
        assert fits and max(fits) <= 1, fits                                                       # at 390px these tables still fit without their own scroll
        assert h_scroll(p) <= 0
        # 5: CS2 "Last N HLTV maps": date and score cells stay on one line
        card_tab(p, "stats")
        p.evaluate("document.querySelectorAll('#hub-detail details:not([open]) > summary').forEach(s => s.click())")
        p.wait_for_timeout(600)
        cells = p.evaluate("(" + ONE_LINE + ")([...document.querySelectorAll('#hub-detail .h-fx-table .h-nw')])")
        assert cells and all(n <= 1.7 for _, n in cells), cells
        assert any(re.fullmatch(r"\d+–\d+", t) for t, _ in cells) and any(re.fullmatch(r"[A-Z][a-z]{2} \d+", t) for t, _ in cells), cells
        assert h_scroll(p) <= 0
        # 3: the bottom dock
        card_tab(p, "results")
        p.evaluate("(() => { const d = document.getElementById('hub-detail'); const s = [d, ...d.querySelectorAll('*')].find(e => e.scrollHeight > e.clientHeight + 40 && /auto|scroll/.test(getComputedStyle(e).overflowY)); if (s) s.scrollTop = s.scrollHeight; else scrollTo(0, 1e6); })()")
        p.wait_for_function("document.documentElement.classList.contains('v3p-dock-on')", timeout=8000)
        p.wait_for_timeout(400)
        # dock-1222: one row - the pick (no player name: it is the card's own), the slip, one Add (geometry: test_card_dock_1222_browser.py)
        d = p.evaluate("""(() => { const k = document.querySelector('#hub-detail > .v3p-dock'), w = k.querySelector('.v3p-dock-pick > span');
          return {text: w.textContent, h: k.getBoundingClientRect().height, cut: w.scrollWidth - w.clientWidth,
                  btn: [...k.querySelectorAll('button')].map(b => Math.round(b.getBoundingClientRect().height)), in: k.getBoundingClientRect().right <= innerWidth + 0.5}; })()""")
        assert "38.5" in d["text"] and d["h"] <= 56.5 and d["cut"] <= 1, d
        assert len(d["btn"]) == 2 and min(d["btn"]) >= 44 and d["in"], d
        assert not p.errors, p.errors
    finally:
        c.close()


def test_tab_strip_reduced_motion_and_nba_splits(browser, env, expansion, monkeypatch):  # noqa: F811
    setup(env, monkeypatch, "dark")
    c, p = member(browser, env, PHONE, reduced=True)
    try:
        open_card(p, "nba")
        card_tab(p, "stats")                                                                       # the last tab; with reduced motion it is in place at once
        g = p.evaluate("""(() => { const s = document.querySelector('#hub-detail .v3p-tabs3__in'), b = s.querySelector('[aria-selected="true"]'), sr = s.getBoundingClientRect(), br = b.getBoundingClientRect();
          return [b.dataset.v3pTab, br.left - sr.left, sr.right - br.right]; })()""")
        assert g[0] == "stats" and g[1] >= -0.5 and g[2] >= -0.5, g
        p.evaluate("document.querySelectorAll('#hub-detail details:not([open]) > summary').forEach(s => s.click())")
        p.wait_for_timeout(600)
        cells = p.evaluate("(" + ONE_LINE + ")([...document.querySelectorAll('#hub-detail .h-fx-table .h-nw')])")
        assert cells and all(n <= 1.7 for _, n in cells), cells
        assert any(re.fullmatch(r"sd \d+\.\d", t) for t, _ in cells) and any(re.fullmatch(r"\d+–\d+", t) for t, _ in cells), cells
        assert h_scroll(p) <= 0 and not p.errors, p.errors
    finally:
        c.close()


def test_desktop_card_line_meta_does_not_break_mid_phrase(browser, env, expansion, monkeypatch):  # noqa: F811
    setup(env, monkeypatch, "dark")
    c, p = member(browser, env, DESK)
    try:
        open_card(p, "cs2")
        meta = p.evaluate("(" + ONE_LINE + ")([...document.querySelectorAll('#hub-decision > .v3p-lmeta > span')])")
        assert len(meta) == 2 and all(n <= 1.7 for _, n in meta), meta
        fit = p.evaluate("(() => { const m = document.querySelector('#hub-decision > .v3p-lmeta'), d = document.querySelector('#hub-decision'); return m.getBoundingClientRect().right <= d.getBoundingClientRect().right + 0.5 && m.scrollWidth <= m.clientWidth + 1; })()")
        assert fit
    finally:
        c.close()


# ------------------------------------------------------------------ 6 phone tap targets
@pytest.mark.usefixtures("old_card")
def test_phone_tap_targets(browser, env, expansion, monkeypatch):  # noqa: F811
    setup(env, monkeypatch, "dark")
    c, p = member(browser, env, PHONE)
    try:
        before = p.evaluate("""[...document.querySelectorAll('#hub-rows tr[data-record]')].slice(0, 3).map(r => Math.round(r.getBoundingClientRect().height))""")
        sizes = {}
        for sel in ("#hub-rows .h-star", "#hub-rows .h-add", "#hub-rows .h-compare", "#hub-rows .h-prop-toggle", "#hub-platform > button"):
            if sel == "#hub-platform > button":                 # the app strip scrolls sideways (bugfix-1216: Refresh keeps its place on the row)
                hits = []
                for i in range(p.locator(sel + ":visible").count()):
                    p.locator(sel + ":visible").nth(i).evaluate("b => { const s = b.parentElement; s.scrollLeft = b.offsetLeft - s.offsetLeft - (s.clientWidth - b.offsetWidth) / 2; }")
                    p.wait_for_timeout(120)
                    name = p.locator(sel + ":visible").nth(i).evaluate("b => b.getAttribute('aria-label') || b.textContent.trim()")
                    one = [h for h in p.evaluate(HIT, sel) if h["t"] == name or name.startswith(h["t"])]
                    assert one, name
                    hits += one
                p.evaluate("document.querySelector('#hub-platform').scrollLeft = 0")
            else:
                hits = p.evaluate(HIT, sel)
            assert hits and all(h["c"] for h in hits), (sel, hits)                                 # its own centre is still its own
            sizes[sel] = (min(h["w"] for h in hits), min(h["h"] for h in hits))
        assert all(h >= 40 for _, h in sizes.values()), sizes                                      # 40px tall everywhere
        # 40px wide too, the star included (batch 2 F: 2px more room each side of it; its hit area ends where "+N props" and + Add begin)
        assert all(w >= 40 for w, _ in sizes.values()), sizes
        # the row's own tap (the player name opens the card) still lands on the row, and the visual sizes did not move
        vis = p.evaluate("""(() => { const q = s => { const r = document.querySelector(s).getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; };
          return {star: q('#hub-rows .h-star'), add: q('#hub-rows .h-add'), chip: q('#hub-platform > button')[1], cmp: q('#hub-rows .h-compare')[1], more: q('#hub-rows .h-prop-toggle')[1]}; })()""")
        assert vis == {"star": [26, 28], "add": [34, 30], "chip": 32, "cmp": 24, "more": 20}, vis
        assert before == p.evaluate("""[...document.querySelectorAll('#hub-rows tr[data-record]')].slice(0, 3).map(r => Math.round(r.getBoundingClientRect().height))""")
        assert h_scroll(p) <= 0
        # a slip leg's remove button
        added = 0
        for i in range(p.locator(f"{ROW} [data-hub=add]").count()):
            b = p.locator(f"{ROW} [data-hub=add]").nth(i)
            if b.is_visible():
                b.click()
                p.wait_for_timeout(300)
                added += 1
            if added >= 2:
                break
        p.goto(env.url + "/#/slips")
        p.wait_for_selector("#hub-studio-section:not([hidden])")
        p.locator("[role=tab][data-hub=studio-tab][data-id=slip]").click()
        p.wait_for_selector("#hub-studio-body .u-leg .u-x, #hub-slip-content .u-leg .u-x")
        p.wait_for_timeout(500)
        legs = p.evaluate(HIT, "#u-hub .u-leg .u-x")
        assert legs and all(h["c"] and h["w"] >= 40 and h["h"] >= 40 for h in legs), legs
        assert not p.errors, p.errors
    finally:
        c.close()


def test_landing_small_links_have_tap_room():
    """the hero's "All plans" / "Sign in" text links: 40px tall hit boxes on a phone, drawn the same (inline padding moves nothing)"""
    css = (WEB / "v3/landing-multi.css").read_text(encoding="utf-8")
    assert re.search(r"@media \(max-width:640px\)\{body\.multi \.mu-micro a\{padding:11px 4px;margin:0 -4px\}\}", css)


# ------------------------------------------------------------------ 7 an empty search
def test_empty_search_says_search_once(browser, env, expansion, monkeypatch):  # noqa: F811
    setup(env, monkeypatch, "dark")
    for size in (PHONE, DESK):
        c, p = member(browser, env, size)
        try:
            total = p.evaluate("document.querySelector('#hub-count').textContent")
            search(p, "zzzz-no-such-player")
            p.wait_for_selector("#hub-empty:not([hidden]) .h-empty-title")
            p.wait_for_timeout(400)
            text = p.locator("#hub-empty").inner_text()
            assert re.search(r"\d+ lines hidden by your search “zzzz-no-such-player”", text) and "Clear search" in text and "hidden by filters" not in text, text
            clears = p.evaluate("[...document.querySelectorAll('#u-hub [data-hub=clear-filters]')].filter(e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden').map(e => e.textContent.trim())")
            assert clears == ["Clear search"], clears
            p.locator("#hub-empty [data-hub=clear-filters]").click()
            p.wait_for_selector(ROW)
            assert p.evaluate("document.querySelector('#hub-count').textContent") == total
            assert not p.errors, p.errors
        finally:
            c.close()


# ------------------------------------------------------------------ 8 board hold reasons
NBA_ROWS = """[...document.querySelectorAll('#hub-rows tr[data-record]')].map(r => { const g = r.querySelector('.h-scout-grade'), t = e => e ? e.innerText.replace(/\\s+/g, ' ').trim() : '';
  return {id: r.dataset.record, side: t(r.querySelector('.h-direction')), grade: t(g), cut: [...r.querySelectorAll('.h-scout-grade *')].some(e => e.getClientRects().length && e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX !== 'visible'),
          hold: t(r.querySelector('.h-hold-why'))}; })"""


def test_every_line_has_a_side_a_grade_and_a_stake_where_it_was_held(browser, env, expansion, monkeypatch):  # noqa: F811
    """Owner, Dec 23 2026: every prop carries a model grade and a stake. The lines the model holds (they said "Projection far below
    line") now read as a side with a chance, a letter or a Lean, and a stake: no reason chip, nothing cut."""
    setup(env, monkeypatch, "dark")
    c, p = member(browser, env, DESK)
    try:
        pick_sport(p, "nba")
        got = {r["id"]: r for r in p.evaluate(NBA_ROWS)}
        records = json.loads(workspace_api._sport_snap(server, "nba")["body"])["records"]          # what the model itself says, before every line gets its grade
        held = [f"nba|{r['offer']['platform']}|{r['offer']['offer_id']}" for r in records if ((r["scout"].get("hold") or {}).get("short") or "").startswith("Projection far")]
        shown = [got[i] for i in held if i in got]
        assert shown, (held, sorted(got))
        for r in shown:
            assert re.search(r"(Over|Under)\s*\d+\.\d%", r["side"]) and re.search(r"(A|B|C|D|Lean)", r["grade"]) and re.search(r"Stake \d", r["grade"]) and not r["hold"] and not r["cut"], r
        assert not any(r["hold"] for r in got.values()), got
        assert not p.errors, p.errors
    finally:
        c.close()


def test_board_hold_reason_has_full_text(browser, env, expansion, monkeypatch):  # noqa: F811
    """With every-line grading switched off (its rollback) a held row still says why, in full; the same chip carries a ruled-out player."""
    setup(env, monkeypatch, "dark")
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "0")
    c, p = member(browser, env, DESK)
    try:
        pick_sport(p, "nba")
        holds = p.evaluate("""[...document.querySelectorAll('#hub-rows .h-hold-why')].filter(e => e.getClientRects().length).map(e => { const r = document.createRange(); r.selectNodeContents(e);
          return [e.textContent.trim(), e.title, e.scrollWidth - e.clientWidth, Math.round(e.closest('tr').getBoundingClientRect().height), r.getBoundingClientRect().height / parseFloat(getComputedStyle(e).lineHeight)]; })""")
        rows = p.evaluate("""[...document.querySelectorAll('#hub-rows tr[data-record]')].filter(r => !r.querySelector('.h-hold-why')).slice(0, 4).map(r => Math.round(r.getBoundingClientRect().height))""")
        far = [h for h in holds if h[0].startswith("Projection far")]
        assert far and all(t and title for t, title, *_ in holds), holds
        assert all(over <= 1 and 1.5 < lines <= 2.1 for _, _, over, _, lines in far), far          # the whole reason shows, on two lines, not "Projection far ..."
        assert rows and max(h[3] for h in holds) <= max(rows) + 20, (holds, rows)                  # only the held row takes the second line (one text line more); the others are untouched
    finally:
        c.close()


# ================================================================== batch 2
SEEN = "e => { const r = e.getBoundingClientRect(), cs = getComputedStyle(e); return r.width > 4 && r.height > 4 && cs.visibility !== 'hidden' && cs.display !== 'none' && !e.closest('[hidden]'); }"


# ------------------------------------------------------------------ A the logo on the older landing variants and the sport pages
@pytest.mark.parametrize("variant", ["story-pro", "story", "page", "sport"])
def test_landing_variants_draw_the_meter_mark(browser, srv, monkeypatch, variant):  # noqa: F811
    import landing_v3
    import seo
    for k in ("SCOUT_LANDING_FEATURES", "SCOUT_LANDING_HERO", "SCOUT_LANDING_PRO", "SCOUT_LANDING_AD", "SCOUT_LANDING_MULTI", "SCOUT_LANDING_MULTI2"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SCOUT_LANDING_STORY", "0" if variant == "page" else "1")
    if variant == "story":
        monkeypatch.setenv("SCOUT_LANDING_PRO", "0")
    landing_seed(srv, monkeypatch, landing_board())
    landing_v3.reset()
    try:
        html = seo.sport_page("cs2", JOIN) if variant == "sport" else landing_v3.build(srv, JOIN, fetch=False)
        html = html.decode("utf-8") if isinstance(html, bytes) else html
        c = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark")
        try:
            c.route("https://fonts.*/**", lambda r: r.abort())
            c.route("http://pg.test/**", lambda r: r.fulfill(status=200, content_type="text/html", body=html) if r.request.url == "http://pg.test/" else r.abort())
            p = c.new_page()
            p.goto("http://pg.test/", wait_until="load")
            p.wait_for_timeout(900)
            got = p.evaluate("""() => { const tiles = [...document.querySelectorAll('.mark, .hx-brand i, .fx-brand i, .demo-nav strong i, .v3-ph__brand > span')];
              const own = e => [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join('').trim();
              return {tiles: tiles.map(e => [e.textContent.trim(), getComputedStyle(e).backgroundImage, Math.round(e.getBoundingClientRect().width), Math.round(e.getBoundingClientRect().height)]),
                      old: [...document.querySelectorAll('body *')].filter(e => own(e) === '1T').map(e => e.outerHTML.slice(0, 120)), imgs: [...document.images].map(i => i.getAttribute('src'))}; }""")
            assert len(got["tiles"]) >= 2 and not got["old"], got
            for text, bg, w, h in got["tiles"]:
                assert text == "" and "/favicon-96.png" in bg, got["tiles"]
                assert (w, h) == (0, 0) or (w == h and 20 <= w <= 34), got["tiles"]            # the old tile's own square box (0 = a block not on screen at this width)
            assert all("favicon" not in (i or "") for i in got["imgs"])                        # drawn from CSS: the pages' <img> lists are unchanged
            low = p.evaluate("document.body.innerText").lower()
            assert "hit rate" not in low and "hard rock" not in low
        finally:
            c.close()
    finally:
        landing_v3.reset()


# ------------------------------------------------------------------ B the classic page under the v3 header
@pytest.mark.parametrize("size", [DESK, {"width": 1000, "height": 800}, PHONE], ids=["desktop", "tablet", "phone"])
def test_classic_page_has_one_brand_and_one_slip_counter(browser, env, monkeypatch, size):
    c = context(browser, env, size, user="member1")
    c.add_init_script("try{localStorage.setItem('scout-theme','dark')}catch(e){}")
    p = c.new_page()
    p.set_default_timeout(25000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    try:
        p.goto(env.url + "/?view=classic#board")
        p.wait_for_selector("#boardout .brow2.crow")
        p.wait_for_selector("#u-tray-btn")
        p.wait_for_timeout(800)
        p.locator("#boardout button:has-text('Slip')").first.click()                       # the page's own slip takes a pick
        p.wait_for_function("/Slip tray · 1/.test(document.querySelector('#u-tray-btn').textContent)")
        p.evaluate("window.scrollTo(0, 0)")
        p.wait_for_timeout(400)
        got = p.evaluate("""() => { const seen = """ + SEEN + """, q = s => [...document.querySelectorAll(s)].filter(seen), box = e => { const r = e.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)]; };
          const tray = document.querySelector('#u-tray-btn'), bar = document.querySelector('.sc-v3-bar'), tabs = q('.sc-v3-tabs')[0], rail = q('.scout-rail')[0], hdr = document.querySelector('.wrap>header');
          return {brands: q('.sc-v3-bar .sc-brand, .wrap>header>.logo, .wrap>header>h1, .rail-brand, .rail-mark, .rail-word, .rail-edition').map(e => e.className),
            counters: q('#u-tray-btn, [data-v3-count=slip]').map(e => e.id || 'v3'), tray: box(tray), trayText: tray.textContent, bar: box(bar), tabs: tabs ? box(tabs) : null, rail: rail ? box(rail) : null, hdr: box(hdr),
            h1: !!document.querySelector('.wrap>header>h1'), sportsw: q('.wrap>header .sportsw a').length, nav: q('#mode button, .scout-rail .rail-link').map(e => [e.textContent.trim(), box(e)]),
            railTop: rail ? document.elementFromPoint(rail.getBoundingClientRect().left + 30, rail.getBoundingClientRect().top + 40) !== null && rail.contains(document.elementFromPoint(rail.getBoundingClientRect().left + 30, rail.getBoundingClientRect().top + 40)) : null,
            hscroll: document.documentElement.scrollWidth - document.documentElement.clientWidth}; }""")
        assert got["brands"] == ["sc-brand"], got                                             # the v3 header's brand is the only one drawn
        assert got["counters"] == ["u-tray-btn"] and "Slip tray · 1" in got["trayText"], got   # one counter, and it is the one that counts this page's slip
        assert got["h1"] and got["sportsw"] >= 2, got                                         # the heading stays in the page; the game switch is still there
        bar_bottom = got["bar"][3]
        assert got["hdr"][1] >= bar_bottom, got                                               # the classic header starts below the v3 header
        if got["rail"]:
            assert got["rail"][1] >= bar_bottom and got["railTop"], got                       # so does the rail: nothing of it under the bar
        assert len(got["nav"]) >= 4, got                                                      # the classic section links are on screen
        for name, b in got["nav"]:
            hit = p.evaluate("([x, y]) => { const e = document.elementFromPoint(x, y); return e ? (e.closest('#mode button, .rail-link') || e).textContent.trim() : null; }", [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2])
            assert hit == name, (name, hit, b)                                                # and each one takes its own tap (none sits under the v3 tab bar)
        if got["tabs"]:
            assert got["tray"][3] <= got["tabs"][1], got                                      # the Slip tray button ends where the v3 tab bar begins
            if size["width"] <= 640:
                assert got["tray"][3] == got["tabs"][1], got                                  # phone: resting on it, no strip of page between them
        assert got["hscroll"] <= 0 and not p.errors, (got["hscroll"], p.errors)
        p.locator("#u-tray-btn").click()                                                      # and it still opens the tray
        p.wait_for_selector("#u-tray[open]")
    finally:
        c.close()


# ------------------------------------------------------------------ C one left edge across the sections (desktop)
LEFT_EDGE = """() => { const seen = """ + SEEN + """; const c = document.querySelector('#hub-center');
  const e = [...c.querySelectorAll('h1, h2, .h-section-head, .pd-head, .sb-band .sc-lit__title')].filter(seen).filter(e => e.getBoundingClientRect().top < innerHeight)[0];
  return e ? Math.round(e.getBoundingClientRect().left) : null; }"""


@pytest.mark.usefixtures("old_card")
def test_sections_share_the_boards_left_edge(browser, env, expansion, ev_on, monkeypatch):  # noqa: F811
    import potd
    from tests.test_potd_browser import pick as potd_pick
    setup(env, monkeypatch, "dark")
    potd.reset()
    potd.freeze("cs2", potd_pick())
    pages = {"board": "/#all-sports", "picks": "/#/picks", "slips": "/#/slips", "potd": "/#/tools?v3=potd", "ev": "/#/ev", "record": "/#/record"}
    try:
        edges = {}
        for name, size in (("1440", DESK), ("1920", {"width": 1920, "height": 1000}), ("390", PHONE)):
            c, p = member(browser, env, size)
            try:
                for k, path in pages.items():
                    p.goto(env.url + path)
                    p.wait_for_timeout(1500)
                    edges[(name, k)] = p.evaluate(LEFT_EDGE)
                    assert h_scroll(p) <= 0, (name, k)
                if name == "1440":
                    p.goto(env.url + "/#/slips")
                    p.wait_for_selector("#hub-studio-section:not([hidden]) .sb-band")
                    band = p.evaluate("(() => { const r = document.querySelector('#hub-studio-section .sb-band').getBoundingClientRect(); return [Math.round(r.left), Math.round(innerWidth - r.right)]; })()")
                    assert band == [0, 0], band                                               # the Slips header band runs edge to edge, like the Board's
                assert not p.errors, p.errors
            finally:
                c.close()
        for name in ("1440", "1920"):
            assert {edges[(name, k)] for k in pages} == {24}, edges                           # the Board's gutter, everywhere
        assert [edges[("390", k)] for k in pages] == [16, 16, 16, 24, 16, 16], edges              # phone: as it was
    finally:
        potd.reset()


# ------------------------------------------------------------------ D EV selects and the Edge strip
def test_ev_selects_and_edge_strip(browser, env, ev_on, monkeypatch):  # noqa: F811
    setup(env, monkeypatch, "dark")
    for size in (DESK, PHONE):
        c, p = member(browser, env, size)
        try:
            board_chevron = p.evaluate("getComputedStyle(document.querySelector('#hub-sort')).backgroundImage")
            assert "svg" in board_chevron
            p.goto(env.url + "/#scout/ev")
            p.wait_for_selector("#hub-ev-body #ev-entry")
            p.wait_for_timeout(600)
            sel = p.evaluate("""[...document.querySelectorAll('#hub-ev-section select')].filter(e => e.getClientRects().length).map(e => { const cs = getComputedStyle(e); return [e.id, cs.appearance, cs.backgroundImage, parseFloat(cs.paddingRight), Math.round(e.getBoundingClientRect().height)]; })""")
            assert {"ev-entry", "ev-slip-count"} <= {s[0] for s in sel}, sel
            for sid, appearance, bg, pr, h in sel:
                assert appearance == "none" and bg == board_chevron and pr >= 30 and h >= 40, (sid, appearance, bg[:40], pr, h)   # the board filters' chevron, with room for it
            p.locator("#ev-entry").focus()
            assert p.evaluate("getComputedStyle(document.querySelector('#ev-entry')).backgroundImage") == board_chevron      # focus keeps it
            if size is PHONE:
                # every Edge pill can be brought fully into the strip's clear part (inside the fade at each end)
                pills = p.evaluate("""(() => { const l = document.querySelector('#u-hub .sc-v3-edge__list'), out = [], lr = () => l.getBoundingClientRect();
                  for (const b of l.querySelectorAll('.sc-pill')) { l.scrollLeft = b.offsetLeft - l.offsetLeft - 8; const r = b.getBoundingClientRect(); out.push([b.textContent.trim(), r.left - lr().left >= 8 - .5, lr().right - r.right >= 20 - .5 || l.scrollLeft < l.scrollWidth - l.clientWidth - 1]); }
                  l.scrollLeft = l.scrollWidth; const last = l.querySelector('.sc-pill:last-child').getBoundingClientRect(); l.scrollLeft = 0; const first = l.querySelector('.sc-pill').getBoundingClientRect();
                  return {pills: out, lastClear: lr().right - last.right, firstClear: first.left - lr().left, scrolls: l.scrollWidth > l.clientWidth, ov: getComputedStyle(l).overflowX}; })()""")
                assert len(pills["pills"]) >= 4 and pills["scrolls"] and pills["ov"] == "auto", pills
                assert pills["lastClear"] >= 20, pills                                             # scrolled to the end, the last pill is clear of the fade
            assert h_scroll(p) <= 0 and not p.errors, p.errors
        finally:
            c.close()


@pytest.mark.usefixtures("old_card")
def test_phone_sort_row_stays_one_line_and_add_icon_is_centred(browser, env, expansion, monkeypatch):  # noqa: F811
    """List / By game sits beside Sort at 390px, and the icon-only add button keeps its icon in the middle."""
    c, p = member(browser, env, PHONE)
    try:
        tops = p.evaluate("['.h-sortbar', '.h-viewmode'].map(s => Math.round(document.querySelector('#hub-board-section ' + s).getBoundingClientRect().top))")
        assert abs(tops[0] - tops[1]) <= 2, tops
        row1 = p.evaluate(f"(b => [getComputedStyle(b).alignContent, getComputedStyle(b).gridTemplateRows, b.clientHeight])(document.querySelector('{ROW} .h-add'))")
        rows = [float(x) for x in re.findall(r"[\d.]+", row1[1])]
        assert row1[0] == "center" and rows[0] <= 16 and sum(rows) <= 17, row1   # 15px icon row + an empty text row, packed in the middle
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not p.errors, p.errors
    finally:
        c.close()
