"""Phone row card footer (web/v3/board.css, line 4 of the card): the meta text (.sc-seen: book, checked N min ago, and a sportsbook's
"· Over -108 · Under -122" prices in .sc-seen-px) and the controls beside it (Compare chip "5 books", "+52 props", watch star, add)
never draw on top of each other, and never squeeze the player name (line 1 shares their tracks) under 44px. Live bug 2026-11-29 (b29c5d69, NBA board at 375px): the price span overflowed its grid area under
the "5 books" chip.

Every board (CS2, LoL, NBA, NFL, soccer, tennis) at 320 / 360 / 375 / 390 / 414 px (and 213 / 240px: 320 / 360 at 150% zoom), dark and light, against the real Handler with
fixture data, one page load per board and theme, every width on it, three passes (see CHECK): the fixture's own footers; the widest
controls live data has ("5 books", "+52 props", the wider "Side" / "Info" add buttons) with a wide line 3 and a long book name but no
prices (the one-line footer); the same with a sportsbook's prices on every row. No two footer items' drawn boxes may overlap and none may leave the row.
Text is measured per line box (Range.getClientRects), so text that spills out of its own box is caught."""
import pytest

from tests.test_upgrade_browser import browser, env, context, no_h_scroll  # noqa: F401
from tests.test_ui_v3_board_browser import open_board, ROW

WIDTHS = (320, 360, 375, 390, 414)
ZOOM = (213, 240)          # 320 / 360px at 150% text zoom (the v3 names matrix's narrowest CSS viewports)
PAGES = (("cs2", "/#all-sports"), ("lol", "/lol#all-sports"), ("nba", "/sports#/board"), ("nfl", "/sports#/board"),
         ("soccer", "/#all-sports"), ("tennis", "/#all-sports"))

# Footers as the board writes them (board.js decorateLine and its prop toggle; upgrade-hub.js row(), compareCell and the add cell's
# wider "Side" / "Info" buttons), then every row's footer items measured in the same evaluate (no repaint in between). mode:
#   'fixture'   the fixture rows as served;
#   'controls'  no prices (rows keep the one-line footer up to 480px) with the widest controls and a wide line 3 ("245.5", a line tag
#               and a moved-from value: line 3 shares its tracks with the footer), a long book name on every other row;
#   'prices'    the same plus a sportsbook's prices on every row (live: "· Over -108 · Under -122").
#   'fit'       'controls' with a line wider than live data has ("12345.5"): the one-line footer cannot fit at 360px, so board.js
#               fitFooters must move those rows to the two-line footer (.sc-foot2). 360px and up (at 320 line 3 alone is too wide).
# The board's own footer fit then runs (a resize, as on a real repaint), then the boxes are read.
# The meta's boxes are its text line boxes (they show any spill past .sc-seen's own box); a control's box is its border box.
CHECK = r"""async (mode) => {
  const rowsAll = [...document.querySelectorAll('#hub-rows>tr[data-record]')];
  if (mode !== 'fixture') rowsAll.forEach((tr, i) => {
    const seen = tr.querySelector('.sc-seen');
    if (seen) seen.querySelectorAll('.sc-seen-px').forEach(x => x.remove());
    if (seen && mode === 'prices') {
      const s = document.createElement('span'); s.className = 'sc-seen-px'; s.textContent = ' · Over -108 · Under -122'; seen.appendChild(s);
    }
    if (seen && i % 2) seen.querySelector('b').textContent = 'Thunderpick';
    const line = tr.querySelector('td.h-c-line>b');
    if (line) {
      if (line.firstChild && line.firstChild.nodeType === 3) line.firstChild.textContent = mode === 'fit' ? '12345.5' : '245.5';
      if (!line.querySelector('em')) { const e = document.createElement('em'); e.className = 'u-lt u-lt-standard'; e.textContent = 'Standard'; line.appendChild(e); }
      if (!line.querySelector('.sc-was')) { const w = document.createElement('s'); w.className = 'sc-was'; w.textContent = '238.5'; line.appendChild(w); }
    }
    const cmp = tr.querySelector('td.h-c-compare .h-compare>b'); if (cmp) cmp.textContent = '5 books';
    const cell = tr.querySelector('td.h-c-market .h-mcell');
    if (cell && !cell.querySelector('.h-prop-toggle')) { const t = document.createElement('button'); t.className = 'h-prop-toggle'; cell.appendChild(t); }
    const t = tr.querySelector('.h-prop-toggle'); if (t) t.innerHTML = '+52<span class="sc-w-more"> more</span> props';
    const add = tr.querySelector('td.h-c-add>button.h-add');
    if (add && i % 3 === 0) { add.className = 'h-add selected'; add.textContent = 'Side'; }
    if (add && i % 3 === 1) { add.className = 'h-add h-add-info'; add.textContent = 'Info'; }
  });
  // the board re-fits its rows on resize (board.js fitFooters), as it does when it paints them
  dispatchEvent(new Event('resize'));
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  const shown = e => e && e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
  const textRects = el => { const out = []; const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n; (n = w.nextNode());) { if (!n.textContent.trim() || !shown(n.parentElement)) continue;
      const r = document.createRange(); r.selectNodeContents(n); out.push(...[...r.getClientRects()].filter(x => x.width > 0.5 && x.height > 0.5)); }
    return out; };
  const hit = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 0.5 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 0.5;
  const fmt = r => [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)];
  const bad = []; let rows = 0, withPx = 0, metaLines = 0;
  rowsAll.forEach(tr => {
    if (!shown(tr)) return; rows++;
    const items = [];
    const seen = tr.querySelector('.sc-seen');
    if (shown(seen)) {
      const rs = textRects(seen); items.push(['meta', rs]);
      if (shown(seen.querySelector('.sc-seen-px'))) withPx++;
      metaLines = Math.max(metaLines, new Set(rs.map(r => Math.round(r.top))).size);
    }
    for (const [name, sel] of [['compare', 'td.h-c-compare>*'], ['props', '.h-prop-toggle'], ['watch', '.h-star'], ['add', 'td.h-c-add>*']]) {
      tr.querySelectorAll(sel).forEach(e => { if (shown(e) && getComputedStyle(e).display !== 'contents') items.push([name, [e.getBoundingClientRect()]]); });
    }
    const row = tr.getBoundingClientRect();
    // the footer's controls share tracks with line 1: they may never squeeze the name (the card's tap target, 44px or more)
    const name = tr.querySelector('.h-player');
    if (shown(name) && name.getBoundingClientRect().width < 43.5) bad.push([tr.dataset.record, 'name squeezed', fmt(name.getBoundingClientRect())]);
    for (let i = 0; i < items.length; i++) {
      for (const r of items[i][1]) if (r.right > row.right + 1 || r.left < row.left - 1) bad.push([tr.dataset.record, items[i][0], 'outside row', fmt(r), fmt(row)]);
      for (let j = i + 1; j < items.length; j++)
        for (const a of items[i][1]) for (const b of items[j][1])
          if (hit(a, b)) bad.push([tr.dataset.record, items[i][0], items[j][0], fmt(a), fmt(b)]);
    }
  });
  return {rows, withPx, metaLines, two: rowsAll.filter(tr => tr.classList.contains('sc-foot2')).length, bad: bad.slice(0, 8)};
}"""


def _to_sport(p, sport):
    tab = p.locator(f"#hub-sports [data-hub=sport][data-id={sport}]")
    if not tab.count():
        return False
    tab.click()
    p.wait_for_function(f"document.documentElement.dataset.scSport==='{sport}'")
    p.wait_for_function("!document.querySelector('#hub-rows>tr[data-record]:not([data-sc=\"1\"])')")
    p.wait_for_timeout(200)
    return True


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("sport,path", PAGES, ids=[s for s, _ in PAGES])
def test_phone_row_footer_items_never_overlap(browser, env, monkeypatch, sport, path, theme):
    if sport in ("soccer", "tennis"):
        import workspace_expansion as adapter
        import workspace_sports
        from tests.test_expansion_main_board import source
        monkeypatch.setenv("SCOUT_SOCCER_ENABLED", "1")
        monkeypatch.setenv("SCOUT_TENNIS_ENABLED", "1")
        original = workspace_sports.call
        docs = {s: source(s) for s in adapter.SPORTS}
        monkeypatch.setattr(workspace_sports, "call", lambda srv, path_, query=None, **kw: (docs[query["sport"]], None)
                            if path_ == "/api/sports/expansion/board" else original(srv, path_, query, **kw))
    c, p = open_board(browser, env, monkeypatch, path, {"width": WIDTHS[0], "height": 812}, theme)
    try:
        assert _to_sport(p, sport), f"no {sport} tab"
        assert p.locator(ROW).count(), f"no {sport} rows"
        # the fixture's own footers at every width, then the wide footer without and with prices
        for mode in ("fixture", "controls", "prices", "fit"):
            for width in (WIDTHS + ZOOM) if mode != "fit" else WIDTHS[1:]:
                p.set_viewport_size({"width": width, "height": 812})
                p.wait_for_timeout(150)
                p.wait_for_function("!document.querySelector('#hub-rows>tr[data-record]:not([data-sc=\"1\"])')")
                out = p.evaluate(CHECK, mode)
                assert out["rows"], (mode, width, out)
                # at 150% zoom line 3 and the edge cell alone are wider than the card (origin/main 7157e405: the add button ends 5px
                # past a 213px CS2 row); not the footer's doing, so there only overlaps and a squeezed name count
                bad = [x for x in out["bad"] if width not in ZOOM or x[2] != "outside row"]
                assert not bad, (sport, theme, mode, width, bad)
                assert out["withPx"] == (out["rows"] if mode == "prices" else 0) or mode == "fixture", (mode, width, out)
                if mode == "fit" and width == 360:
                    assert out["two"], out                                  # the fit path ran
                if mode != "fit" and width not in ZOOM:
                    assert not out["two"], (mode, width, out)               # live-sized rows keep the layout CSS gives them
                if width not in ZOOM:                                       # at 213 / 240px the app bar's own buttons run off screen
                    no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()
