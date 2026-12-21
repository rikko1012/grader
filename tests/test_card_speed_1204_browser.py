"""ct-1204 (card speed) in a real browser (fixture data, real Handler, 1280x900 and 390x844): a short hover over a row reads that
row's card before the click and the click reuses the read (one /line request per card); a press (touch / mouse down) starts the read
too; the card still opens on the same doc. No script errors."""
import pytest

from tests.test_upgrade_browser import browser, env, context  # noqa: F401
from tests.test_ui_v3_card_layout3_browser import l3_page, ready3, flags  # noqa: F401
from tests.test_ui_v3_player_browser import PHONE, DESK, search, setup


def _lines(p):
    return p.evaluate("performance.getEntriesByType('resource').map(e => e.name).filter(n => n.includes('/api/upgrade/line?'))")


def _cs2(p):
    search(p, "")
    p.locator("#hub-sports [data-id=cs2]").click()
    p.wait_for_function("[...document.querySelectorAll('#hub-rows tr[data-record]')].length > 1 && "
                        "[...document.querySelectorAll('#hub-rows tr[data-record]')].every(r => r.dataset.record.startsWith('cs2'))")
    p.wait_for_timeout(300)


def test_hover_prefetches_and_click_reuses_the_read(browser, env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, DESK)
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)))
    try:
        _cs2(p)
        p.evaluate("performance.clearResourceTimings()")
        row = p.locator("#hub-rows tr[data-record] .h-player").first
        row.hover()
        p.wait_for_function("performance.getEntriesByType('resource').some(e => e.name.includes('/api/upgrade/line?'))", timeout=5000)
        p.wait_for_timeout(600)
        before = _lines(p)
        assert len(before) == 1, before
        row.click()
        ready3(p)
        assert _lines(p) == before                   # the click reused the hover read
        assert p.locator("#hub-detail .v3p-tabs3").count() == 1     # the v3 layout-3 card, on the prefetched doc
        # a quick pass over rows (under the dwell) reads nothing
        p.locator('#hub-card [data-hub="card-close"]').first.click()
        p.wait_for_timeout(300)
        p.evaluate("performance.clearResourceTimings()")
        rows = p.locator("#hub-rows tr[data-record] .h-player")
        n = min(rows.count(), 4)
        for i in range(n):
            rows.nth(i).hover()
            p.wait_for_timeout(30)
        p.mouse.move(2, 2)
        p.wait_for_timeout(400)
        assert len(_lines(p)) == 0, _lines(p)
        assert not errs, errs
    finally:
        c.close()


def test_press_starts_the_read_on_a_phone(browser, env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, PHONE)
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)))
    try:
        _cs2(p)
        p.evaluate("performance.clearResourceTimings()")
        rid = p.locator("#hub-rows tr[data-record]").nth(1).get_attribute("data-record")
        p.evaluate("""rid => { const el = document.querySelector(`#hub-rows tr[data-record="${CSS.escape(rid)}"] .h-player`);
          el.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, pointerType: 'touch'})); }""", rid)
        p.wait_for_function("performance.getEntriesByType('resource').some(e => e.name.includes('/api/upgrade/line?'))", timeout=5000)
        p.wait_for_timeout(500)
        before = _lines(p)
        assert len(before) == 1
        p.locator(f'#hub-rows tr[data-record="{rid}"] .h-player').click()
        ready3(p)
        assert _lines(p) == before
        assert not errs, errs
    finally:
        c.close()


def _series(p):
    return p.evaluate("performance.getEntriesByType('resource').map(e => e.name).filter(n => n.includes('/api/upgrade/player-series?'))")


def test_prefetches_never_blank_the_open_card(browser, env, monkeypatch):  # noqa: F811
    """30 docs arriving while a card is open (more than the 24 kept) never drop the open card's doc: it stays painted, and still
    repaints on a tab change."""
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, DESK)
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)))
    try:
        _cs2(p)
        p.locator("#hub-rows tr[data-record] .h-player").first.click()
        ready3(p)
        n = p.evaluate("""(async () => {
          const ids = []; for (const sp of ['cs2', 'lol', 'nba', 'nfl']) { try { const b = await (await fetch('/api/upgrade/board' + (sp === 'cs2' ? '' : '?sport=' + sp))).json();
            (b.records || []).forEach(r => ids.push([r.sport, r.offer.platform, r.offer.offer_id])); } catch (e) {} }
          let got = 0;
          for (let i = 0; got < 30 && i < 60; i++) { const [sp, bk, id] = ids[i % ids.length];
            const r = await fetch('/api/upgrade/line?' + (sp === 'cs2' ? '' : 'sport=' + sp + '&') + 'book=' + encodeURIComponent(bk) + '&id=' + encodeURIComponent(id) + '&n=' + i);
            if (r.ok) got++; }
          return [got, new Set(ids.map(x => x.join('|'))).size]; })()""")
        assert n[0] >= 25 and n[1] >= 25, n
        p.wait_for_timeout(500)
        assert p.evaluate("document.querySelector('#hub-detail').dataset.v3tab") != "error"
        assert p.locator("#hub-detail .v3p-tabs3").count() == 1
        tabs = p.evaluate("[...document.querySelectorAll('#hub-detail .v3p-tabs3 [data-v3p-tab]')].map(b => b.dataset.v3pTab)")
        other = [t for t in tabs if t != p.evaluate("document.querySelector('#hub-detail').dataset.v3tab")][0]
        p.locator(f'#hub-detail .v3p-tabs3 [data-v3p-tab="{other}"]').click()
        p.wait_for_function(f"document.querySelector('#hub-detail').dataset.v3tab === '{other}'", timeout=10000)
        assert not errs, errs
    finally:
        c.close()


@pytest.mark.parametrize("tmh", ["1", "0"])
def test_hover_never_reads_the_bo3_list_and_the_switch_holds(browser, env, monkeypatch, tmh):  # noqa: F811
    """A hover prefetch reads the card doc (and its HLTV totals) only - never player-series; with SCOUT_TWO_MAP_HISTORY=0 opening the
    card reads no player-series either."""
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    monkeypatch.setenv("SCOUT_TWO_MAP_HISTORY", tmh)
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, DESK)
    try:
        _cs2(p)
        p.evaluate("performance.clearResourceTimings()")
        row = p.locator("#hub-rows tr[data-record] .h-player").nth(1)
        row.hover()
        p.wait_for_function("performance.getEntriesByType('resource').some(e => e.name.includes('/api/upgrade/line?'))", timeout=5000)
        p.wait_for_timeout(1200)
        assert _series(p) == []
        row.click()
        ready3(p)
        p.wait_for_timeout(800)
        if tmh == "0":
            assert _series(p) == []
    finally:
        c.close()


def test_open_and_close_mark_rows_without_rebuilding_the_board(browser, env, monkeypatch):  # noqa: F811
    """ct-1204d: opening, switching and closing a card marks the open row in place (the board's rows are the same elements
    after) and every row reads open exactly when its card is up - as the full board repaint drew it."""
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, DESK)
    errs = []
    p.on("pageerror", lambda e: errs.append(str(e)))
    state = """() => [...document.querySelectorAll('#hub-rows tr[data-record]')].map(tr => [tr.dataset.id,
        tr.classList.contains('is-expanded'), tr.querySelector('.h-player')?.getAttribute('aria-expanded')])"""
    try:
        _cs2(p)
        p.evaluate("window.__rows = [...document.querySelectorAll('#hub-rows tr[data-record]')]")
        ids = [r[0] for r in p.evaluate(state)]
        assert len(ids) > 2
        for k in (0, 2):
            p.evaluate("k => document.querySelectorAll('#hub-rows tr[data-record] .h-player')[k].click()", k)
            p.wait_for_function("id => document.querySelector('#hub-detail')?.dataset.id === id", arg=ids[k])
            ready3(p)
            for rid, cls, aria in p.evaluate(state):
                want = rid == ids[k]
                assert cls == want and aria == str(want).lower(), (rid, cls, aria, ids[k])
        p.locator('#hub-card [data-hub="card-close"]').first.click()
        p.wait_for_timeout(200)
        assert not any(cls or aria == "true" for _, cls, aria in p.evaluate(state))
        # the same row elements: nothing rebuilt the board on open, switch or close
        assert p.evaluate("window.__rows.every((tr, i) => tr.isConnected && document.querySelectorAll('#hub-rows tr[data-record]')[i] === tr)")
        # A late navigation event can repaint the now-closed board. The open markers were already undone.
        p.evaluate("window.dispatchEvent(new PopStateEvent('popstate', {state: history.state}))")
        assert p.evaluate("window.__rows.every((tr, i) => tr.isConnected && document.querySelectorAll('#hub-rows tr[data-record]')[i] === tr)")
        assert not errs, errs
    finally:
        c.close()
