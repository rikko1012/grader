"""Audit 2026-12-31: three suspected dead ends on the way to a finished slip. Each test states what a member should get."""
from tests.test_journey_share_browser import MODE, PHONE, ROW, board, page, site  # noqa: F401
from tests.test_qol_1223_browser import tab, wait_count  # noqa: F401
from tests.test_upgrade_browser import browser, env  # noqa: F401

LEGS = "[...document.querySelectorAll('#hub-rows>tr[data-record]')].map(r => r.dataset.record)"


def test_add_one_more_pick_shows_other_players_after_a_search(tab, site):  # noqa: F811
    """search a player, add the pick, open Slips, tap "Add 1 more pick": the board must offer another player"""
    p = tab()
    board(p, site, "/#/board?sport=cs2")
    first = p.evaluate("""() => { const all = ScoutV3.boardRecs(), id = Object.keys(all).find(k => all[k].offer.platform === 'prizepicks' && document.querySelector(`#hub-rows>tr[data-record="${CSS.escape(k)}"] [data-hub=add]:not(.h-add-info)`));
      return [id, all[id].player.name]; }""")
    p.evaluate("n => { const q = document.getElementById('hub-q'); q.value = n; q.dispatchEvent(new Event('input', {bubbles: true})); }", first[1])
    p.wait_for_timeout(900)
    p.locator(f'{ROW}[data-record="{first[0]}"] [data-hub=add]').first.click()
    wait_count(p, 1)
    p.evaluate("location.hash = '#/slips'")
    more = p.locator("#hub-studio-body .u-progress [data-hub=slip-more]")
    more.wait_for(timeout=20000)
    more.click()
    p.wait_for_function("!document.getElementById('hub-board-section').hidden")
    p.wait_for_timeout(1200)
    names = p.evaluate("""() => { const all = ScoutV3.boardRecs(); return [...new Set([...document.querySelectorAll('#hub-rows>tr[data-record]')].map(r => all[r.dataset.record]?.player.name))]; }""")
    q = p.evaluate("document.getElementById('hub-q').value")
    assert [n for n in names if n != first[1]], f"search left on: {q!r}; players listed: {names}"


def test_check_a_slip_finds_a_player_of_another_sport(tab, site):  # noqa: F811
    """the box says "Enter 1-6 player names to find their open lines": a LoL player with an open line is found while only CS2 was opened"""
    p = tab()
    board(p, site, "/#/board?sport=cs2")
    lol = p.evaluate("""async () => { const d = await (await fetch('/api/upgrade/board?sport=lol')).json();
      const r = (d.records || []).find(x => ['prizepicks', 'underdog'].includes(x.offer.platform) && x.market.line_type === 'standard' && x.scout && x.scout.side); return r && r.player.name; }""")
    assert lol, "fixture has no LoL line"
    loaded = p.evaluate("[...new Set(Object.keys(ScoutV3.boardRecs()).map(k => k.split('|')[0]))]")
    p.evaluate("location.hash = '#/slips?tab=slip'")
    p.wait_for_function("!document.getElementById('hub-studio-section').hidden")
    p.evaluate("document.querySelector('[data-hub=studio-tab][data-id=slip]').click()")
    p.locator(".sb-check > summary").click()
    p.locator(".sb-check__in").fill(lol)
    p.locator(".sb-check__go").click()
    p.wait_for_timeout(4000)
    out = p.locator(".sb-check__out").inner_text()
    assert p.locator(".sb-check__add").count(), f"loaded boards {loaded}; asked for {lol}; answer: {out}"


def test_auto_build_setup_is_there_after_a_reload(tab, site):  # noqa: F811
    p = tab()
    board(p, site, "/#/board?sport=cs2")
    p.evaluate("location.hash = '#/slips?tab=build'")
    p.wait_for_selector("#hub-generation-book", state="attached")
    p.wait_for_timeout(500)
    p.evaluate("""() => { const set = (id, v) => { const e = document.getElementById(id); e.value = v; e.dispatchEvent(new Event('change', {bubbles: true})); };
      set('hub-generation-book', 'underdog'); set('hub-generation-slips', '2'); set('hub-generation-count', '3'); }""")
    p.wait_for_timeout(2500)
    p.reload()
    p.wait_for_selector("#hub-generation-book", state="attached", timeout=30000)
    p.wait_for_timeout(2500)
    got = p.evaluate("['book', 'slips', 'count'].map(k => document.getElementById('hub-generation-' + k).value)")
    assert got == ["underdog", "2", "3"], got
