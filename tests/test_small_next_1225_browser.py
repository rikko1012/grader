"""small-next-1225: four small faults on the member's pages, each reproduced first. The notes in the tables of the player card have one size in both
themes, no word of the website's board at 1440 px is under 11 px, and the tour's third step stands clear of the part of the pick it points at.
SMALL_SHOTS=<folder> keeps pictures."""
import os
from pathlib import Path

import pytest

from tests.test_app_frame_1222_browser import APP, SAFARI
from tests.test_cards_1223_browser import nba, v3  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_player_splits_browser import open_fixture, switches, tab3, tabs3  # noqa: F401
from tests.test_tour5_1225_browser import READY, press, visit  # noqa: F401
from tests.test_ui_v3_board_browser import PROD_FLAGS
from tests.test_upgrade_browser import browser, context, env, no_h_scroll  # noqa: F401

SHOTS = os.environ.get("SMALL_SHOTS")
ROW = "#hub-rows>tr[data-record]"


def shot(p, name, **more):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(300)
        p.screenshot(path=str(Path(SHOTS) / f"{name}.png"), **more)


# ------------------------------------------------------------------------------------------------ 1. the notes in the card's tables
NOTES = r"""() => { const out = {};
  for (const e of document.querySelectorAll('#hub-card-body :is(table,.h-tile,.h-odds-table,.h-stat-groups) small, #hub-card-body .h-lh-chart text')) { const r = e.getBoundingClientRect(); if (r.width < 3 || !e.textContent.trim()) continue;
    const at = [e.parentElement.parentElement, e.parentElement, e].map(n => n.tagName.toLowerCase() + '.' + (n.getAttribute('class') || '')).join('>'); (out[at] = out[at] || new Set()).add(parseFloat(getComputedStyle(e).fontSize)); }
  return Object.fromEntries(Object.entries(out).map(([k, v]) => [k, [...v].sort()])); }"""


@pytest.mark.parametrize("sport", ["cs2", "nba", "nfl"])
def test_a_note_in_the_cards_tables_has_one_size_in_both_themes(browser, env, monkeypatch, sport):  # noqa: F811
    got = {}
    for theme in ("dark", "light"):
        c, p = open_fixture(browser, env, monkeypatch, {"width": 402, "height": 778}, theme, sport, "source")
        try:
            sizes = got[theme] = {}
            for name, _ in tabs3(p):
                tab3(p, name)
                p.evaluate("document.querySelectorAll('#hub-card-body details').forEach(d => d.open = true)")
                p.wait_for_timeout(400)
                sizes.update({f"{name} {k}": v for k, v in p.evaluate(NOTES).items()})
                if SHOTS and name == "stats":
                    p.evaluate("(document.querySelector('#hub-card-body table td small') || document.body).closest('table,body').scrollIntoView({block: 'start'})")
                    shot(p, f"1-notes-{sport}-{theme}")
            if theme == "light":                                     # a phone set to light, with no theme picked here
                p.emulate_media(color_scheme="light")
                p.evaluate("document.documentElement.removeAttribute('data-theme')")
                p.wait_for_timeout(200)
                own = p.evaluate(NOTES)
                assert all(sizes[f"{name} {k}"] == v for k, v in own.items()), (own, sizes)
            assert not p.errors, p.errors
        finally:
            c.close()
    assert got["dark"] and got["light"] == got["dark"], {k: (got["dark"].get(k), got["light"].get(k)) for k in {*got["dark"], *got["light"]} if got["dark"].get(k) != got["light"].get(k)}
    assert min(min(v) for v in got["light"].values()) >= 11, got["light"]


# ------------------------------------------------------------------------------------------------ 2. the website's board at 1440
# words under 11 px, drawn ones (::before, ::after) too. Not a word: the small arrow beside a side, and the two letters in the circle of a player without a picture
TINY = r"""() => { const out = {}, tell = (e, s, t) => { const px = parseFloat(s.fontSize); if (px && px < 11) (out[e.className + ' ' + s.fontSize] = out[e.className + ' ' + s.fontSize] || new Set()).add(t); };
  for (const e of document.querySelectorAll('#u-hub *, .sc-v3-bar *')) { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    if (r.width < 3 || r.height < 3 || s.visibility !== 'visible' || e.closest('.sc-bd-orig, .u-sr, .sc-dir, .u-face, svg')) continue;
    for (const n of e.childNodes) if (n.nodeType === 3 && n.data.trim()) tell(e, s, n.data.trim());
    for (const q of ['::before', '::after']) { const x = getComputedStyle(e, q); if (x.display !== 'none' && /["'][^"']*[A-Za-z0-9][^"']*["']/.test(x.content)) tell(e, x, q + x.content); } }
  return Object.fromEntries(Object.entries(out).map(([k, v]) => [k, [...v].slice(0, 4)])); }"""
# what must stand still: every row and head, and how many lines the raised words and their neighbours take
STILL = r"""() => { const lines = e => { const g = document.createRange(); g.selectNodeContents(e); let n = 0, at = -99;
    for (const y of [...g.getClientRects()].filter(r => r.width > 1).map(r => (r.top + r.bottom) / 2).sort((a, b) => a - b)) if (y - at > 7) { n++; at = y; } return n; };
  return {rows: [...document.querySelectorAll('#hub-table tr')].map(e => Math.round(e.getBoundingClientRect().height * 10) / 10),
    cells: [...document.querySelectorAll('#hub-table>thead>tr>th')].map(e => Math.round(e.getBoundingClientRect().width)),
    lines: [...document.querySelectorAll('#hub-table .h-hit, #hub-table .h-edge-books, #hub-table td.h-c-line>b, #hub-table .h-th-sort')].map(lines),
    out: [...document.querySelectorAll('#hub-table .h-strip-cell, #hub-table td.h-c-edge, #hub-table td.h-c-line, #hub-table th')].filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.className)}; }"""
WAS = """html[data-ui-v3][data-v3-page] #u-hub #hub-table#hub-table .h-strip .h-hit em{font-size:10px!important}html[data-ui-v3] #u-hub #hub-table#hub-table.h-has-edge td.h-c-edge .h-edge-books>i{font-size:8.5px!important}
html[data-ui-v3] #u-hub #hub-table#hub-table td.h-c-line .u-lt,html[data-ui-v3] #u-hub #hub-table#hub-table .h-th-sort small,html[data-ui-v3] #u-hub #hub-table#hub-table th small{font-size:10.5px!important}"""


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("which", ["all", "nba"])
def test_no_word_of_the_wide_board_is_under_11_px_and_no_row_moves(browser, v3, monkeypatch, which, theme):  # noqa: F811
    for flag in PROD_FLAGS:
        monkeypatch.setenv(flag, "1")
    if which == "nba":
        c, p = nba(browser, v3, 1440, 900, theme, wait=ROW)
    else:
        c = context(browser, v3, {"width": 1440, "height": 900})
        c.add_init_script(f"try{{localStorage.setItem('scout-theme','{theme}')}}catch(e){{}}")
        p = c.new_page()
        p.errors = []
        p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
        p.goto(v3.url + "/#all-sports")
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    try:
        p.wait_for_timeout(1200)
        shot(p, f"2-board-1440-{which}-{theme}")
        shot(p, f"2-rows-1440-{which}-{theme}", clip={"x": 690, "y": 405, "width": 740, "height": 330})
        for sort in ("edge", "chance", "start"):
            p.locator("#hub-sort").select_option(sort)
            p.wait_for_timeout(500)
            if sort == "start":                                      # every line of a prop, and a player's other props
                p.evaluate("document.querySelectorAll('#hub-rows [data-hub=ladder], #hub-rows [data-hub=\"player-props\"]').forEach(b => b.click())")
                p.wait_for_timeout(500)
            assert p.evaluate(TINY) == {}, sort
            now = p.evaluate(STILL)
            p.evaluate("css => { const s = document.createElement('style'); s.id = 'was'; s.textContent = css; document.head.append(s); }", WAS)
            was = p.evaluate(STILL)
            p.evaluate("document.querySelector('#was').remove()")
            assert now == was, sort
        if which == "nba":                                           # a two-digit "Books" number still keeps clear of the column before it
            gap = p.evaluate("""() => { const b = [...document.querySelectorAll('#hub-table .h-edge-books>b')].find(x => x.getClientRects().length); b.textContent = '\u2197+12.3';
              const x = b.previousElementSibling.getBoundingClientRect().left; return x - b.closest('tr').querySelector('.h-strip-cell:last-child .h-hit').getBoundingClientRect().right; }""")
            assert gap >= 4, gap
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ 3. the tour's third step on a phone
STEP = r"""() => { const at = e => { const r = e.getBoundingClientRect(); return [r.top, r.bottom]; }, q = s => document.querySelector(s), d = q('#hub-decision'), hit = (a, b) => a[0] < b[1] - 1 && b[0] < a[1] - 1;
  const card = at(q('.sc-tour__card')), spot = at(q('.sc-tour__spot')), rows = [...d.children].filter(e => e.getBoundingClientRect().height > 8);
  return {card, spot, pick: at(d), bars: [at(q('.sc-v3-bar'))[1], at(q('.sc-v3-tabs'))[0]], clash: hit(card, spot),
    lit: rows.filter(e => hit(at(e), spot)).map(e => [e.className.split(' ')[0], hit(at(e), card), at(e)[0] >= spot[0] - 1 && at(e)[1] <= spot[1] + 1]),
    app: document.documentElement.hasAttribute('data-pg-iphone')}; }"""


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("size", [(390, 844), (402, 874), (402, 778), (320, 568)], ids=lambda s: f"{s[0]}x{s[1]}")
@pytest.mark.parametrize("ua", [SAFARI, APP], ids=["site", "app"])
def test_the_third_step_stands_clear_of_the_pick_it_points_at(visit, ua, size, theme):  # noqa: F811
    p = visit(size, theme, ua)
    for step in ("sports", "read"):
        p.wait_for_function(READY % step)
        press(p, "next")
    p.wait_for_function(READY % "open")
    p.wait_for_timeout(600)
    shot(p, f"3-tour-{'app' if ua is APP else 'site'}-{size[0]}x{size[1]}-{theme}")
    s = p.evaluate(STEP)
    assert s["app"] == (ua is APP), s
    assert not s["clash"], s                                         # the card and the highlight never share a point
    assert s["bars"][0] <= s["spot"][0] and s["spot"][1] <= s["bars"][1], s
    lit = [r[0] for r in s["lit"]]
    assert {"v3p-sel3", "h-dec-chance"} <= set(lit) and all(not under and whole for _, under, whole in s["lit"]), s       # line, chance and stake, each row whole
    room = s["bars"][1] - s["bars"][0] - (s["card"][1] - s["card"][0]) - 40
    if s["pick"][1] - s["pick"][0] <= room:                          # where all of it fits, all of it is shown
        assert s["spot"][0] <= s["pick"][0] and s["spot"][1] >= s["pick"][1], s
    press(p, "next")
    p.wait_for_function(READY % "slip")
