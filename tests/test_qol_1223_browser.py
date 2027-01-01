"""qol-1223 in a real browser: the app survives one bad answer or one lost file, phone Back closes a sheet, nothing a member did is lost
without a retry, and the small helps on the board, the slip and My picks (SCOUT_QOL_1223). Fixture data and the real server only.
QOL_SHOTS=<folder> keeps a picture per state."""
import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import picklog
import server
import workspace_api
from tests.test_journey_share_browser import DESK, MODE, PHONE, ROW, board, card_open, page, site  # noqa: F401
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401

SHOTS = os.environ.get("QOL_SHOTS") or ""
TOAST = "document.getElementById('u-toast')"


def pic(p, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(350)
        p.screenshot(path=str(Path(SHOTS) / f"fixture-{name}-{p.viewport_size['width']}.png"))


def toast(p, words):
    p.wait_for_function(f"w => new RegExp(w).test({TOAST}?.textContent || '')", arg=words)


def count(p):
    return int(p.evaluate("document.getElementById('hub-slip-count').textContent") or 0)


def wait_count(p, n):
    p.wait_for_function(f"+document.getElementById('hub-slip-count').textContent === {n}")


@pytest.fixture
def tab(browser, site):  # noqa: F811
    """open(size, user, theme) -> page; every page closed at the end, and no script error on any of them"""
    made = []

    def open_(size=PHONE, user="good-q1", theme="dark", **kw):
        c, p = page(browser, site, size, user, theme, **kw)
        made.append((c, p))
        return p
    yield open_
    errors = [e for _, p in made for e in p.errors]
    for c, _ in made:
        c.close()
    assert not errors, errors


# ------------------------------------------------------------------------------------------------ the app opens
def test_a_failed_account_answer_keeps_the_app(tab, site):  # noqa: F811
    p, bad = tab(), [3]                                              # early ask counts as i=0, then i=1 (button) and i=2 before recovery

    def me(route):
        bad[0] -= 1
        route.fulfill(status=502, body="") if bad[0] >= 0 else route.continue_()
    p.route("**/api/upgrade/me", me)
    p.goto(site.url + "/")
    p.wait_for_selector("#u-boot-note button", timeout=20000)
    assert "could not reach the server" in p.locator("#u-boot-note").inner_text()
    assert p.evaluate("!document.querySelector('#boardout') && !window.scoutClassic")          # the old page was never built
    assert p.locator("#u-boot-note button").bounding_box()["height"] >= 44
    pic(p, "app-could-not-reach")
    p.locator("#u-boot-note button").click()
    p.wait_for_selector(ROW, timeout=30000)
    assert p.locator("#u-boot-note").count() == 0 and p.locator("#u-hub").is_visible()


def test_someone_who_is_not_a_member_still_gets_the_old_page_at_once(tab, site):  # noqa: F811
    p = tab()
    p.route("**/api/upgrade/me", lambda r: r.fulfill(status=404, content_type="application/json", body='{"error":"not found"}'))
    p.goto(site.url + "/")
    p.wait_for_function("!document.documentElement.classList.contains('scout-boot')")
    p.wait_for_selector("#boardout", state="attached", timeout=7000)
    assert p.locator("#u-boot-note").count() == 0


def test_a_lost_app_file_is_asked_for_again(tab, site):  # noqa: F811
    p, lost = tab(), [2]                                             # the head's preload and the page's first import

    def hub(route):
        lost[0] -= 1
        route.abort() if lost[0] >= 0 else route.continue_()
    p.route("**/upgrade/hub.js*", hub)
    p.goto(site.url + "/")
    p.wait_for_selector(ROW, timeout=30000)
    assert p.locator("#u-hub").is_visible()


def test_an_app_file_that_stays_lost_says_so_with_a_reload(tab, site):  # noqa: F811
    p, loads = tab(), []
    p.on("framenavigated", lambda f: loads.append(f.url))
    p.route("**/upgrade/cards.js*", lambda r: r.abort())
    p.goto(site.url + "/")
    p.wait_for_selector("#u-boot-note button", timeout=30000)
    assert p.locator("#u-boot-note p").inner_text() == "The app did not load." and p.locator("#u-boot-note button").inner_text() == "Reload"
    assert len(loads) == 2, loads                                    # one reload by itself, never a loop
    pic(p, "app-did-not-load")
    p.unroute("**/upgrade/cards.js*")
    p.locator("#u-boot-note button").click()
    p.wait_for_selector(ROW, timeout=30000)


@pytest.mark.parametrize("path,ok", [("/upgrade/upgrade.js", "!!document.querySelector('#u-hub:not([hidden])')"), ("/v3/member.js", "!!window.ScoutV3"),
                                     ("/upgrade/hub.css", "[...document.querySelectorAll('link')].some(l => /hub\\.css\\?(v=\\w+&)?r=/.test(l.href) && l.sheet)")])
def test_a_script_or_sheet_lost_once_is_fetched_once_more(tab, site, monkeypatch, path, ok):  # noqa: F811
    monkeypatch.setattr(server, "BUILD_ID", "0123456789ab")          # as deployed: the notice script is in the page
    p, asked = tab(), []

    def one(route):
        asked.append(route.request.url)
        route.abort() if len(asked) == 1 else route.continue_()
    p.route("**" + path + "*", one)
    p.goto(site.url + "/")
    p.wait_for_selector(ROW, timeout=30000)
    p.wait_for_function(ok, timeout=10000)
    assert len(asked) == 2 and re.search(r"[?&]r=", asked[1]), asked
    assert p.locator("#u-boot-note").count() == 0


# ------------------------------------------------------------------------------------------------ phone Back
def test_back_closes_the_sheet_and_only_the_sheet(tab, site):  # noqa: F811
    p = tab()
    board(p, site, "/#/board?sport=cs2")
    start = p.evaluate("[location.hash, history.length]")
    p.locator("#hub-more-toggle, .sc-v3-tabs [data-v3=more], [data-act=more]").locator("visible=true").first.click()
    p.wait_for_selector("#sc-v3-more:not([hidden])")
    p.wait_for_function("history.state && history.state.qSheet")
    p.go_back()
    p.wait_for_selector("#sc-v3-more", state="hidden")
    assert p.evaluate("location.hash") == start[0] and p.locator(ROW).first.is_visible()
    # closed with the scrim: the entry is gone too, so nothing is left to press Back through
    p.locator("#hub-more-toggle, .sc-v3-tabs [data-v3=more], [data-act=more]").locator("visible=true").first.click()
    p.wait_for_selector("#sc-v3-more:not([hidden])")
    p.wait_for_function("history.state && history.state.qSheet")
    p.evaluate("document.querySelector('.sc-v3-scrim').click()")
    p.wait_for_function("!(history.state && history.state.qSheet)")
    assert p.locator(ROW).first.is_visible()


def test_back_inside_a_card_closes_the_dialog_before_the_card(tab, site):  # noqa: F811
    p = tab()
    board(p, site, "/#/board?sport=cs2")
    p.locator(f"{ROW} .h-player").first.click()
    card_open(p)
    p.evaluate("(() => { const d = document.createElement('dialog'); d.id = 'q-test'; d.textContent = 'x'; document.body.append(d); d.showModal(); })()")
    p.wait_for_function("history.state && history.state.qSheet && history.state.hubCard")
    p.go_back()
    p.wait_for_function("!document.getElementById('q-test').open")
    assert p.locator("#hub-card").is_visible()
    p.go_back()
    p.wait_for_selector("#hub-card", state="hidden")
    assert p.locator(ROW).first.is_visible()


def test_a_sheet_item_that_goes_somewhere_leaves_no_dead_back_press(tab, site):  # noqa: F811
    p = tab()
    board(p, site, "/#/board?sport=cs2")
    p.locator("#hub-more-toggle, .sc-v3-tabs [data-v3=more], [data-act=more]").locator("visible=true").first.click()
    p.wait_for_selector("#sc-v3-more:not([hidden])")
    p.wait_for_function("history.state && history.state.qSheet")
    p.locator("#sc-v3-more .sc-more__a", has_text="Tools").first.click()
    p.wait_for_function("!document.getElementById('hub-tools-section').hidden")
    p.go_back()
    p.wait_for_function("!document.getElementById('hub-board-section').hidden && !(history.state && history.state.qSheet)")
    assert p.locator(ROW).first.is_visible() and p.locator("#sc-v3-more").is_hidden()


# ------------------------------------------------------------------------------------------------ nothing is lost
def test_a_double_tap_adds_once_and_stays_on_the_board(tab, site):  # noqa: F811
    p = tab()
    board(p, site, "/#/board?sport=cs2")
    p.evaluate(f"(() => {{ const at = () => document.querySelector('{ROW} [data-hub=add]'); at().click(); setTimeout(() => at().click(), 120); }})()")
    wait_count(p, 1)
    p.wait_for_timeout(500)
    assert p.locator("#hub-board-section").is_visible() and count(p) == 1
    p.wait_for_timeout(600)
    p.locator(f"{ROW} [data-hub=add]").first.click()                  # a later press still shows where the pick is
    p.wait_for_function("!document.getElementById('hub-studio-section').hidden")


def test_the_slip_check_asks_again_when_the_phone_is_back_online(tab, site):  # noqa: F811
    p, down = tab(), [True]
    p.route("**/api/upgrade/recheck", lambda r: r.abort() if down[0] else r.continue_())
    board(p, site, "/#/board?sport=cs2")
    p.locator(f"{ROW} [data-hub=add]").first.click()
    wait_count(p, 1)
    p.evaluate("location.hash = '#/slips'")
    p.wait_for_function("/The check did not answer/.test(document.getElementById('hub-studio-body').textContent)", timeout=20000)
    down[0] = False
    p.evaluate("dispatchEvent(new Event('online'))")
    p.wait_for_function("!/The check did not answer|Checking/.test(document.getElementById('hub-studio-body').textContent)", timeout=8000)


def test_a_star_set_offline_is_saved_when_back(tab, site):  # noqa: F811
    p, down, sent = tab(), [True], []

    def state(route):
        if down[0] and p.evaluate_ready:
            return route.abort()
        if route.request.method == "POST":
            sent.append(json.loads(route.request.post_data))
        route.continue_()
    p.evaluate_ready = False
    p.route("**/api/upgrade/state", state)
    board(p, site, "/#/board?sport=cs2")
    p.wait_for_timeout(500)
    p.evaluate_ready = True
    p.locator(f"{ROW} .h-player").first.click()
    card_open(p)
    p.locator("#hub-detail .h-star").click()
    toast(p, "Not saved yet")
    down[0] = False
    p.evaluate("dispatchEvent(new Event('online'))")
    p.wait_for_timeout(1500)
    assert any((s.get("prefs") or {}).get("researchHub", {}).get("watch") for s in sent), sent


def test_my_picks_that_could_not_be_read_have_a_button(tab, site):  # noqa: F811
    p, down = tab(), [True]
    p.route("**/api/upgrade/mine*", lambda r: r.fulfill(status=500, body="") if down[0] else r.continue_())
    p.goto(site.url + "/#/picks")
    b = p.locator("#hub-picks-body [data-u=mine-retry]")
    b.wait_for(timeout=20000)
    assert b.bounding_box()["height"] >= 40
    pic(p, "my-picks-try-again")
    down[0] = False
    b.click()
    p.wait_for_function("/No tracked picks yet/.test(document.getElementById('hub-picks-body').textContent)", timeout=10000)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_ended_sign_in_covers_neither_the_page_nor_back(tab, site, theme):  # noqa: F811
    p = tab(PHONE, "good-q8", theme)
    board(p, site, "/#/board?sport=cs2")
    MODE["q8"] = "gone"
    p.evaluate("document.querySelector('#u-hub [data-hub=refresh]')?.click()")
    p.wait_for_selector("#u-session[role=alert]", timeout=20000)
    p.wait_for_timeout(400)
    box, h = p.locator("#u-session").bounding_box(), p.viewport_size["height"]
    assert box["y"] > h * .6 and box["height"] < 130, box
    tabs = p.evaluate("document.querySelector('.sc-v3-tabs').getBoundingClientRect().top")
    assert box["y"] + box["height"] <= tabs + 1, (box, tabs)
    pic(p, f"sign-in-ended-{theme}")
    p.evaluate("location.hash = '#/slips'")
    p.wait_for_timeout(300)
    p.evaluate("document.addEventListener('click', e => e.preventDefault())")
    link = p.locator("#u-session a[href^='/auth/login']")
    link.click()
    assert link.get_attribute("href").endswith("%23%2Fslips"), link.get_attribute("href")       # the page they are on now
    no_h_scroll(p)


def test_a_card_keeps_its_past_games_when_the_new_line_cannot_be_read(tab, site):  # noqa: F811
    p, down = tab(DESK), [False]
    p.route("**/api/upgrade/line?*", lambda r: r.abort() if down[0] else r.continue_())
    board(p, site, "/#/board?sport=cs2")
    p.locator(f"{ROW} .h-player").first.click()
    title = card_open(p)
    bars = "document.querySelectorAll('#hub-card svg rect, #hub-card [class*=bar]').length"
    p.wait_for_function(f"{bars} > 4", timeout=20000)
    down[0] = True
    key = p.evaluate("document.querySelector('#hub-rows .h-player[aria-expanded=true]').dataset.id.split('|').slice(2).join('|')")
    for r in site.rows:
        if r["id"] == key:
            r["line"] = r["graded_line"] = r["line"] + 1
            line = r["line"]
    site.updated += 5
    with sqlite3.connect(picklog.DB, timeout=10) as con:
        con.execute("UPDATE picks SET line=? WHERE market_id=?", (line, key))
        con.execute("UPDATE forecasts SET line=? WHERE pick_id IN (SELECT id FROM picks WHERE market_id=?)", (line, key))
    workspace_api.reset()
    p.locator("#u-hub [data-hub=refresh]").first.evaluate("b => b.click()")
    p.wait_for_function(f"new RegExp('{line}').test(document.getElementById('hub-card').textContent)", timeout=20000)
    p.wait_for_timeout(1500)
    assert p.locator("#hub-card-title").inner_text() == title
    assert p.evaluate(bars) > 4 and p.locator("#hub-card [data-hub=detail-retry]").count() == 0
    text = p.locator("#hub-card").inner_text()
    assert not re.search(r"undefined|NaN|null", text), text
    pic(p, "card-kept-past-games")
    asked = len([u for u in p.api if "/line?" in u])
    down[0] = False
    p.locator("#u-hub [data-hub=refresh]").first.evaluate("b => b.click()")
    p.wait_for_function("n => performance.getEntriesByType('resource').filter(e => e.name.includes('/upgrade/line?')).length >= n", arg=asked, timeout=20000)


# ------------------------------------------------------------------------------------------------ the small helps
def test_a_removed_pick_comes_back_to_its_place(tab, site):  # noqa: F811
    p = tab()
    board(p, site, "/#/board?sport=cs2")
    for n in range(2):
        p.locator(f"{ROW} [data-hub=add]:not(.is-on)").nth(n).click()
        wait_count(p, n + 1)
        p.wait_for_timeout(750)
    p.evaluate("location.hash = '#/slips'")
    names = "[...document.querySelectorAll('#hub-studio-body .u-leg [data-u=leg-x]')].map(b => b.dataset.id).sort().join()"
    p.wait_for_function("document.querySelectorAll('#hub-studio-body .u-leg').length === 2")
    before = p.evaluate(names)
    x = p.locator("#hub-studio-body .u-leg [data-u=leg-x]").first
    p.wait_for_function("""() => { const n = document.querySelector('#hub-studio-body .u-leg [data-u=leg-x]'), r = n && n.getClientRects().length && n.getBoundingClientRect(), k = r ? [r.left, r.top, r.width].join() : '';
      window.__still = k && window.__was === k && window.__leg === n ? (window.__still || 0) + 1 : 0; window.__was = k; window.__leg = n; return window.__still > 15; }""", polling="raf")      # the slip is drawn again when its answer comes
    box = x.bounding_box()
    assert box["width"] >= 44 and box["height"] >= 44, box
    x.click()
    toast(p, "^Removed ")
    pic(p, "removed-undo")
    p.locator("#u-toast .u-toast-undo").click()
    p.wait_for_function("document.querySelectorAll('#hub-studio-body .u-leg').length === 2")
    assert p.evaluate(names) == before


def test_add_more_picks_opens_that_apps_board(tab, site):  # noqa: F811
    p = tab()
    board(p, site, "/#/board?sport=cs2")
    p.locator(f"{ROW}[data-record*='|prizepicks|'] [data-hub=add]").first.click()
    wait_count(p, 1)
    p.evaluate("location.hash = '#/slips'")
    more = p.locator("#hub-studio-body .u-progress [data-hub=slip-more]")
    more.wait_for(timeout=20000)
    assert more.inner_text().startswith("Add ") and more.bounding_box()["height"] >= 44
    pic(p, "add-one-more")
    more.click()
    p.wait_for_function("!document.getElementById('hub-board-section').hidden")
    p.wait_for_function("[...document.querySelectorAll('#hub-rows>tr[data-record]')].every(r => r.dataset.record.includes('|prizepicks|')) && document.querySelector('#hub-rows>tr[data-record]')")


def test_a_second_pick_on_one_player_offers_a_swap(tab, site):  # noqa: F811
    from tests.workspace_fixture import row
    extra = [row("pp:7400", "prizepicks", "vargo", "Halcyon", "Norrland", 15.5, "More", .62, 900, site.rows[0]["start"], prop="hs")]
    site.rows.extend(extra)
    site.seed(extra)
    p = tab(DESK)
    board(p, site, "/#/board?sport=cs2")
    rows = p.evaluate("[...document.querySelectorAll('#hub-rows>tr[data-record]')].length")
    assert rows
    p.evaluate("document.querySelector('#hub-platform [data-id=prizepicks]')?.click()")
    p.locator("#hub-q").fill("vargo")
    p.wait_for_function("document.querySelectorAll('#hub-rows>tr[data-record]').length > 0")
    ids = [x for x in p.evaluate("Object.keys(ScoutV3.boardRecs()).filter(k => { const r = ScoutV3.boardRecs()[k]; return r.player.name === 'vargo' && r.offer.platform === 'prizepicks' && r.market.line_type !== 'goblin' && r.market.line_type !== 'demon'; })")]
    stat = {i: p.evaluate("k => ScoutV3.boardRecs()[k].market.stat_label", i) for i in ids}
    first, second = next(i for i in ids if stat[i] == "Kills"), next(i for i in ids if stat[i] != "Kills")
    for i in (first, second):
        p.evaluate("id => { const b = document.createElement('button'); b.dataset.hub = 'add'; b.dataset.id = id; document.getElementById('hub-rows').after(b); b.click(); b.remove(); }", i)
        p.wait_for_timeout(300)
    toast(p, "already on your PrizePicks entry")
    assert p.locator("#u-toast .u-toast-undo").inner_text() == "Swap"
    pic(p, "swap-offered")
    p.locator("#u-toast .u-toast-undo").click()
    toast(p, f"^Swapped Kills for {stat[second]}")
    assert count(p) == 1
    p.locator("#u-toast .u-toast-undo").click()
    p.wait_for_function("/Kills/.test(document.getElementById('hub-slip-content').textContent)")
    assert count(p) == 1


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1280"])
def test_an_empty_board_names_the_cause_and_keeps_the_app(tab, site, size):  # noqa: F811
    p = tab(size)
    board(p, site, "/#/board?sport=cs2")
    p.evaluate("document.querySelector('#u-hub [data-hub=book][data-id=prizepicks]').click()")
    p.evaluate("(() => { const s = document.getElementById('hub-minGrade'); s.insertAdjacentHTML('beforeend', '<option value=\"A+\">A+</option>'); s.value = 'A+'; s.dispatchEvent(new Event('change')); })()")
    p.wait_for_selector("#hub-empty:not([hidden])")
    e = p.locator("#hub-empty")
    assert "No A+ or better on PrizePicks right now" in e.inner_text() and re.search(r"\d+ lines? hidden by filters", e.inner_text()), e.inner_text()
    way = e.locator("[data-hub=filter-remove][data-id=minGrade]")
    assert "Show all grades" in way.inner_text() and way.bounding_box()["height"] >= 44
    pic(p, "empty-board-grade")
    no_h_scroll(p)
    e.locator("[data-hub=clear-filters]").click()
    p.wait_for_selector(ROW)
    assert p.evaluate("[...document.querySelectorAll('#hub-rows>tr[data-record]')].every(r => r.dataset.record.includes('|prizepicks|'))")


def test_an_empty_search_names_the_player_and_the_other_sport(tab, site):  # noqa: F811
    p = tab(DESK)
    board(p, site)                                                    # All sports: every board is read
    other = p.evaluate("(() => { const all = Object.values(ScoutV3.boardRecs()), cs = new Set(all.filter(r => r.sport === 'cs2').map(r => r.player.name)); const r = all.find(x => x.sport === 'nba' && !cs.has(x.player.name)); return r && r.player.name; })()")
    p.locator("#hub-sports [data-id=cs2]").click()
    p.wait_for_function("[...document.querySelectorAll('#hub-rows>tr[data-record]')].every(r => r.dataset.record.startsWith('cs2|'))")
    p.locator("#hub-q").fill("zzzz-nobody")
    p.wait_for_selector("#hub-empty [data-hub=sport][data-id=all]")
    assert "No CS2 player matches “zzzz-nobody”" in p.locator("#hub-empty").inner_text()
    pic(p, "empty-search")
    assert other
    p.locator("#hub-q").fill(other)
    b = p.locator("#hub-empty [data-hub=sport][data-id=nba]")
    b.wait_for()
    assert other in b.inner_text()
    b.click()
    p.wait_for_selector(ROW)
    assert p.evaluate("[...document.querySelectorAll('#hub-rows>tr[data-record]')].every(r => r.dataset.record.startsWith('nba|'))") and p.locator("#hub-q").input_value() == other


def test_an_alert_is_named_and_lists_its_filters(tab, site):  # noqa: F811
    p = tab(DESK)
    board(p, site, "/#/board?sport=cs2")
    p.evaluate("document.querySelector('#u-hub [data-hub=save-alert]').click()")
    p.wait_for_selector("#hub-save-dialog[open]")
    assert p.locator("#hub-save-name").input_value() == "CS2" and "Filters: CS2" in p.locator("#q-save-list").inner_text()
    pic(p, "alert-dialog")
    p.locator("#hub-save-confirm").click()
    toast(p, "saved")
    p.locator("#u-toast .u-toast-undo", has_text="Open Alerts").click()
    p.wait_for_function("!document.getElementById('hub-alerts-section').hidden")


def test_market_and_grade_lists_hold_what_is_there(tab, site):  # noqa: F811
    p = tab(DESK)
    board(p, site)
    names = p.evaluate("[...document.getElementById('hub-stat').options].map(o => o.textContent)")
    assert len(names) == len(set(names)), names
    listed = p.evaluate("[...document.getElementById('hub-minGrade').options].map(o => o.value).slice(1)")
    letters = set(p.evaluate("Object.values(ScoutV3.boardRecs()).map(r => r.scout.grade)"))
    assert listed and set(listed) <= letters, (listed, letters)


def test_market_and_game_come_back_after_a_reload(tab, site):  # noqa: F811
    p = tab(DESK)
    board(p, site, "/#/board?sport=cs2")
    value = p.evaluate("(() => { const s = document.getElementById('hub-stat'); s.value = s.options[1].value; s.dispatchEvent(new Event('change')); return s.value; })()")
    p.wait_for_timeout(300)
    n = p.locator(ROW).count()
    p.reload()
    p.wait_for_selector(ROW, timeout=30000)
    p.wait_for_function("v => document.getElementById('hub-stat').value === v", arg=value)
    assert p.locator(ROW).count() == n


def test_the_tab_names_the_open_card_and_a_new_tab_opens_the_prop(tab, site):  # noqa: F811
    p = tab(DESK)
    board(p, site, "/#/board?sport=cs2")
    was = p.title()
    name = p.locator(f"{ROW} .h-player").first
    with p.context.expect_page() as other:
        name.click(modifiers=["Control"])
    assert "player=" in other.value.url and "stat=" in other.value.url
    other.value.close()
    assert p.locator("#hub-card").is_hidden()
    name.click()
    title = card_open(p)
    assert p.title().startswith(title.split("\n")[0]) and p.title().endswith("· Prop Grader"), p.title()
    p.keyboard.press("Escape")
    p.wait_for_selector("#hub-card", state="hidden")
    assert p.title() == was


def test_a_pick_on_the_slip_opens_its_card_and_back_returns(tab, site):  # noqa: F811
    p = tab()
    board(p, site, "/#/board?sport=cs2")
    p.locator(f"{ROW} [data-hub=add]").first.click()
    wait_count(p, 1)
    p.evaluate("location.hash = '#/slips'")
    p.locator("#hub-studio-body .u-leg-name[data-hub]").click()
    card_open(p)
    p.go_back()
    p.wait_for_function("document.getElementById('hub-card').hidden && !document.getElementById('hub-studio-section').hidden")
    assert p.locator("#hub-studio-body .u-leg").count() == 1


def test_my_picks_starts_with_what_settled_since_yesterday(tab, site):  # noqa: F811
    p, now = tab(), datetime.now(timezone.utc)
    me = {}

    def mine(route):
        r = route.fetch()
        me.update(r.json())
        rec = lambda i, st, at: {"id": f"r{i}", "slip_id": "s1", "leg_no": i, "sport": "cs2", "platform": "prizepicks", "platform_label": "PrizePicks", "side": "over", "line": 38.5,
                                 "player": f"player{i}", "nick": f"player{i}", "team": "Halcyon", "matchup": "Halcyon vs Norrland", "stat_label": "Kills", "period_label": "Maps 1-2", "status": st,
                                 "final": 41 if st != "pending" else None, "tracked_at": (now - timedelta(days=3)).isoformat(), "displayed_p": .6, "grade": "B",
                                 "timeline": [{"at": (now - timedelta(days=3)).isoformat(), "kind": "tracked", "text": "Tracked"}] + ([{"at": at.isoformat(), "kind": "settled", "text": "Won"}] if st != "pending" else [])}
        me["receipts"] = [rec(1, "hit", now - timedelta(hours=1)), rec(2, "miss", now - timedelta(hours=2)), rec(3, "hit", now - timedelta(days=4)), rec(4, "pending", now)]
        me["slips"] = [{"slip_id": "s1", "platform": "prizepicks", "entry_type": "power", "tracked_at": now.isoformat(), "counts": {}}]
        route.fulfill(status=200, content_type="application/json", body=json.dumps(me))
    p.route("**/api/upgrade/mine*", mine)
    p.goto(site.url + "/#/picks")
    p.wait_for_selector("#q-recent", timeout=20000)
    text = p.locator("#q-recent").inner_text()
    assert "Settled since yesterday" in text and "1 won · 1 lost" in text and "player1" in text and "player3" not in text and "player4" not in text, text
    pic(p, "my-picks-since-yesterday")
    no_h_scroll(p)


def test_the_switch_takes_the_helps_away(tab, site, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_QOL_1223", "0")
    p = tab(DESK)
    board(p, site, "/#/board?sport=cs2")
    assert p.evaluate("fetch('/api/upgrade/me').then(r => r.json()).then(d => d.features.qol === undefined)")
    assert p.locator("#q-page-top").count() == 0
    p.locator("#hub-q").fill("zzzz-nobody")
    p.wait_for_function("/hidden by your search/.test(document.getElementById('hub-empty').textContent)")
    assert p.locator("#hub-empty .q-ways").count() == 0
