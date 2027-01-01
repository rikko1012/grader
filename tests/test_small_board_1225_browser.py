"""small-board-1225: small known faults on the member pages, each reproduced first. Recents under the search field and a small finger move, the arrow
of "Search and filters" on Edge, the card's folded row read aloud, pictures that failed once, the slip dialog's error text, the heads of the table
under "Players who faced", the old tray's own tab, and the two counts of sports on Auto-build. SMALL_SHOTS=<folder> keeps pictures (402 x 778)."""
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

import research_focus as focus
import whop_auth
import tests.test_player_splits_browser as splits
from tests.test_app_feel_1222_browser import APP, SAFARI, Finger
from tests.test_cs2_matchups_browser import comparison
from tests.test_edge_truth_1224_browser import edge_page
from tests.test_ev_arb_states_browser import _draftable
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_hub_shell_browser import market_doc
from tests.test_img_cache import png
from tests.test_launch_feel_browser import engines  # noqa: F401
from tests.test_pickem_ev_browser import ev_on  # noqa: F401
from tests.test_player_splits_browser import open_fixture, switches, tab3  # noqa: F401
from tests.test_recents_1224_browser import FIVE, STRIP, kept, search, tab  # noqa: F401
from tests.test_research_focus_browser import fake_source
from tests.test_ui_qol_1216_browser import member_flags, ROW  # noqa: F401
from tests.test_ui_v3_card_layout3_browser import l3_page, open3
from tests.test_ui_v3_faces_browser import ic, ix, nba_index, seed_pictures
from tests.test_ui_v3_player_browser import setup
from tests.test_upgrade_browser import add_two_on_underdog, cs2_board, ctx, env, no_h_scroll, OWNER  # noqa: F401

WEB = Path(__file__).resolve().parent.parent / "web"
SHOTS = os.environ.get("SMALL_SHOTS")
UA = {"site": SAFARI, "app": APP}


@pytest.fixture
def browser(engines):  # noqa: F811
    """one Playwright for the whole file (a second one cannot start beside it)"""
    return engines("chromium")


def shot(p, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(350)
        p.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


def phone(browser, env, kind="site", w=402, h=778):  # noqa: F811
    c = browser.new_context(viewport={"width": w, "height": h}, has_touch=True, is_mobile=True, device_scale_factor=2, color_scheme="dark", user_agent=UA[kind])
    c.route("https://**/*", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    c.add_init_script("try{localStorage.setItem('scout-theme','dark');localStorage.setItem('scout-tour-v1','seen')}catch(e){}")
    return c


def page(c, url, wait=ROW):
    p = c.new_page()
    p.set_default_timeout(20000)
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
    p.goto(url)
    p.wait_for_selector(wait, timeout=30000)
    return p


# ------------------------------------------------------------------------------------------------ recents
@pytest.mark.parametrize("which", ["chromium", "webkit"])
@pytest.mark.parametrize("size", ["phone", "app"])
def test_a_tap_that_moves_a_few_pixels_still_picks_the_recent_name(tab, size, which):
    p = tab(size, which)
    kept(p, FIVE)
    search(p)
    seen = p.evaluate("""() => { const n = document.querySelectorAll('.sc-bd-recent-chip')[1], r = n.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
      const say = (kind, dy) => { const t = {clientX: x, clientY: y + dy, identifier: 1}, e = new Event(kind, {bubbles: true, cancelable: true}); e.touches = kind === 'touchend' ? [] : [t]; e.changedTouches = [t]; n.dispatchEvent(e); };
      say('touchstart', 0); say('touchmove', 6); say('touchmove', 14); say('touchend', 14);
      return [document.activeElement.id, n.getClientRects().length > 0]; }""")
    assert seen == ["hub-q", True], seen                                  # neither the keyboard nor the row has gone from under the finger
    p.wait_for_timeout(250)
    assert p.evaluate(STRIP)
    p.locator(".sc-bd-recent-chip").nth(1).click()
    p.wait_for_function("document.querySelector('#hub-q').value === 'Karl-Anthony Towns'")


def test_sliding_the_recent_names_leaves_them_open(tab):
    p = tab("app", "chromium")
    kept(p, FIVE)
    search(p)
    x, y = p.evaluate("() => { const r = document.querySelectorAll('.sc-bd-recent-chip')[1].getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }")
    Finger(p.context, p).drag(x, y, x - 90, y + 16)
    p.wait_for_timeout(500)
    assert p.evaluate(STRIP) and p.evaluate("document.activeElement.id") == "hub-q"
    assert p.evaluate("document.querySelector('.sc-bd-recent-row').scrollLeft") > 20


# ------------------------------------------------------------------------------------------------ Edge
def test_search_and_filters_on_ev_has_the_arrow_of_the_other_folds(browser, env, monkeypatch):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, {"width": 402, "height": 778}, "/#/ev")
    try:
        p.wait_for_selector(".ev-drawer>summary", timeout=30000)
        look = """() => { const s = document.querySelector('.ev-drawer>summary'), a = getComputedStyle(s, '::after'), r = s.getBoundingClientRect();
          return {on: a.content !== 'none' && parseFloat(a.width) > 4 && parseFloat(a.borderBottomWidth) > 0, turn: a.transform, h: r.height, words: s.textContent.trim()}; }"""
        shut = p.evaluate(look)
        assert shut["on"] and shut["words"] == "Search and filters", shut
        p.locator(".ev-drawer>summary").click()
        p.wait_for_function("document.querySelector('.ev-drawer').open")
        p.wait_for_timeout(400)
        wide = p.evaluate(look)
        assert wide["on"] and wide["turn"] != shut["turn"] and abs(wide["h"] - shut["h"]) < 1, (shut, wide)
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


STATUS = re.compile(r"\bapi \d{3}\b|\b[45]\d\d\b|busy|Failed to fetch|not found|_", re.I)


def test_the_arbitrage_dialog_says_what_happened_and_has_try_again(browser, env, monkeypatch):  # noqa: F811
    c, p = edge_page(browser, env, monkeypatch, {"width": 402, "height": 778}, "/#/arb", sheet=_draftable(market_doc()))
    try:
        said, answer = [], {"now": lambda r: r.fulfill(status=502, body="<html>Bad gateway</html>")}
        p.route("**/api/upgrade/market-slips?*", lambda r: (said.append(1), answer["now"](r)))
        p.locator('#hub-arb-section .h-pc-arb [data-hub="price-draft"]').first.click()
        alert, again = p.locator('#hub-price-draft [role="alert"]'), p.locator('#hub-price-draft [data-hub="price-draft"]')
        for n, reply in enumerate([None, lambda r: r.abort(), lambda r: r.fulfill(status=404, json={"error": "not found"})], 1):
            if reply:
                answer["now"] = reply
                again.click()
            p.wait_for_function("n => window.__said !== n", arg=n)
            alert.wait_for()
            p.wait_for_timeout(200)
            text = alert.inner_text()
            assert len(said) == n and text.endswith(".") and "prices" in text and not STATUS.search(text), (n, said, text)
            assert again.inner_text() == "Try again" and again.bounding_box()["height"] >= 44
        # the server's own sentence is printed as it is, and a price that moved has no second press on the old price
        answer["now"] = lambda r: r.fulfill(status=429, json={"error": "Too many requests. The limit is 6 a minute."})
        again.click()
        p.wait_for_function("document.querySelector('#hub-price-draft [role=alert]')?.textContent === 'Too many requests. The limit is 6 a minute.'")
        answer["now"] = lambda r: r.fulfill(status=409, json={"error": "The price changed. Refresh prices and generate again.", "reason": "price_changed", "legs": [{"book": "beta", "book_label": "Beta", "side": "under", "was": 2.05, "now": 2.01}]})
        again.click()
        p.wait_for_selector("#hub-price-draft .h-pd-moved")
        assert again.count() == 0 and "The price changed." in alert.inner_text()
        close = p.locator('#hub-price-draft form button').evaluate("b => { const r = document.createRange(); r.selectNodeContents(b); const t = r.getBoundingClientRect(), d = b.closest('dialog').getBoundingClientRect(), h = b.closest('dialog').querySelector('h2').getBoundingClientRect(); return [b.textContent, t.right <= d.right - 8 && h.right <= t.left, b.offsetHeight]; }")
        assert close == ["Close", True, 44], close                                   # the word is whole and clear of the title
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


def test_picture_of_the_arbitrage_dialog(browser, env, monkeypatch):  # noqa: F811
    if not SHOTS:
        pytest.skip("pictures only")
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    c = phone(browser, env)
    try:
        c.route("**/api/upgrade/market-tools", lambda r: r.fulfill(json=_draftable(market_doc())))
        c.route("**/api/upgrade/market-slips?*", lambda r: r.fulfill(status=502, body="x"))
        p = page(c, env.url + "/#/arb", "#hub-arb-section .h-pc-arb")
        p.locator('#hub-arb-section .h-pc-arb [data-hub="price-draft"]').first.click()
        p.wait_for_selector('#hub-price-draft [role="alert"]')
        shot(p, "6-arbitrage-dialog")
        p = page(c, env.url + "/#/ev", ".ev-drawer>summary")
        shot(p, "2-ev-search-and-filters")
        a = phone(browser, env, "app")
        p = page(a, env.url + "/#all-sports")
        p.wait_for_function("document.querySelector('.sc-bd-recent') && window.GraderBell && window.GraderBell().member")
        p.wait_for_timeout(1200)
        p.phone = True
        kept(p, FIVE)
        search(p)
        shot(p, "1-recents-open-app")
        x, y = p.evaluate("() => { const r = document.querySelectorAll('.sc-bd-recent-chip')[1].getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }")
        Finger(a, p).drag(x, y, x - 90, y + 16)
        p.wait_for_timeout(500)
        shot(p, "1-recents-after-a-slide-app")
        a.close()
        p = page(c, env.url + "/?view=classic#board", "#boardout .brow2.crow .u-hits")
        add_two_on_underdog(p)
        p.evaluate("document.querySelector('#u-tray-btn').click()")
        p.evaluate("document.querySelector('#u-tray-tabs [data-id=record]').click()")
        p.wait_for_selector("#u-tray .u-tiles")
        shot(p, "8-old-tray")
    finally:
        c.close()


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_an_api_error_reads_as_a_sentence_wherever_it_is_printed():
    line = next(x for x in (WEB / "upgrade.js").read_text(encoding="utf-8").splitlines() if "class ApiError extends" in x)
    out = subprocess.run([shutil.which("node"), "-e", line + "\nconsole.log(JSON.stringify([429, 500, 502, 503, 400, 404].map(s => [new ApiError(s, null).message, new ApiError(s, 1).status, new ApiError(s, 1).doc])))"],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    for (text, status, doc), want in zip(json.loads(out.stdout), [429, 500, 502, 503, 400, 404]):
        assert re.fullmatch(r"Grader [a-z ]+\. Try again[a-z ]*\.", text) and status == want and doc == 1, text


# ------------------------------------------------------------------------------------------------ the player card
@pytest.mark.parametrize("which", ["chromium", "webkit"])
@pytest.mark.parametrize("sport,want", [("cs2", r"vargo Over 38\.5 B 60\.8%"), ("nfl", r"Sam Field Lean Over 264\.5 \d\d\.\d%")])
def test_the_folded_row_is_read_with_its_spaces(engines, env, monkeypatch, sport, want, which):
    c, p = open_fixture(engines(which), env, monkeypatch, {"width": 402, "height": 778}, "dark", sport)
    try:
        p.evaluate("document.querySelector('#hub-detail').scrollTop = 900")
        p.wait_for_selector(".v3p-foldbar.is-on")
        assert re.search(want, p.locator(".v3p-foldbar").aria_snapshot()), p.locator(".v3p-foldbar").aria_snapshot()
        gaps = p.evaluate("(() => { const i = [...document.querySelectorAll('.v3p-foldbar p i')].map(n => n.getBoundingClientRect()); return i.slice(1).map((r, n) => r.left - i[n].right); })()")
        assert gaps and all(7 <= g <= 9 for g in gaps), gaps                          # it looks as it did: 8 px between the parts
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("which", ["chromium", "webkit"])
def test_the_fold_of_the_sportsbook_picks_is_read_with_its_spaces(engines, env, expansion, which):  # noqa: F811
    c = phone(engines(which), env)
    try:
        p = page(c, env.url + "/#/picks", ".rt-head:visible")
        said = p.locator(".rt-head:visible").first.aria_snapshot()
        assert "Sportsbook picks View records" in said, said            # it was right before too: kept so
    finally:
        c.close()


BROKEN = """root => { const out = [], w = document.createTreeWalker(document.querySelector(root), NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) { const re = /\\S+/g; let m; while (m = re.exec(n.data)) { const r = document.createRange(); r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
    if (new Set([...r.getClientRects()].filter(q => q.width > 0).map(q => Math.round(q.top))).size > 1) out.push(m[0]); } }
  return out; }"""


@pytest.mark.parametrize("kind", ["site", "app"])
@pytest.mark.parametrize("w", [320, 402])
def test_players_who_faced_keeps_its_words_whole(browser, env, monkeypatch, w, kind):  # noqa: F811
    monkeypatch.setattr(focus, "enabled", lambda: True)
    monkeypatch.delenv("SCOUT_APP_SCALE", raising=False)
    monkeypatch.setattr(splits, "context", lambda b, e, size, **kw: phone(b, e, kind, w))
    c, p = open_fixture(browser, env, monkeypatch, {"width": w, "height": 778}, "dark")
    try:
        r = p.evaluate("document.querySelector('#hub-detail .h-card-head').__v3Card.doc.record")
        a = focus._tag(r, dict(sport=r["sport"], book=r["offer"]["platform"], id=str(r["offer"]["offer_id"]), revision=r["offer"]["revision"]))
        p.route("**/research-focus?*", lambda q: q.fulfill(json=dict(anchor=a, tab="similar", data=fake_source(a, "similar"))))
        tab3(p, "matchup")
        p.locator(".rf-panel [data-rf-opt=role]").wait_for()
        assert p.locator(".rf-panel h4").first.inner_text().startswith("Players who faced ")
        p.wait_for_timeout(400)
        if w == 402:
            p.locator(".rf-panel h4").first.evaluate("e => e.scrollIntoView({block: 'start'})")
            shot(p, f"7-players-who-faced-{kind}")
        assert p.evaluate(BROKEN, ".rf-panel") == []
        box = p.evaluate("(() => { const s = document.querySelector('.rf-panel .rx-scroll'), r = s.getBoundingClientRect(); return [r.right <= document.documentElement.clientWidth, getComputedStyle(s).overflowX]; })()")
        assert box == [True, "auto"], box                                          # a table wider than the phone slides in its own box
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ pictures
@pytest.fixture
def pictures(monkeypatch, tmp_path):
    """the fixture's players with pictures, and the shared index empty again afterwards: the next test in this process has none"""
    seed_pictures(monkeypatch, tmp_path)
    yield
    ic.reset()
    ix.reset()


def rounds(asked, u, within):
    """how often a picture was asked for in the first seconds after its first request, by the clock (a slow machine paints late); two requests
    in one moment are one try: the picture started before its row fails just as the row asks"""
    at = [t for t, x in asked if x == u]
    at = [t for t in at if t - at[0] < within]
    return sum(1 for i, t in enumerate(at) if not i or t - at[i - 1] > 1)


def test_a_picture_that_failed_is_asked_for_once_more_and_then_seldom(browser, env, monkeypatch, pictures):  # noqa: F811
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    idx = nba_index()
    urls = [u for v in idx["p"].values() for u in v[:2] if u]
    faces = [u for u in urls if u.startswith("/img/p/")]
    team, crest = next((t, u) for t, u in idx["tn"].items() if u)
    back, gone = faces[0], faces[1]                                                # one comes with the second try, one never does
    c = phone(browser, env)
    try:
        asked = []

        def picture(r):
            u = "/img/" + r.request.url.split("/img/")[1]
            first = not any(x == u and t < time.monotonic() - 1 for t, x in asked)
            asked.append((time.monotonic(), u))
            return r.fulfill(status=502, body="") if u in (gone, crest) or (u == back and first) else r.continue_()
        c.route("**/img/p/nba/*", picture)
        c.route("**/img/t/nba/*", picture)
        c.add_init_script("Math.random = () => 0")                                 # 3 s, the shortest wait
        p = page(c, env.url + "/#scout/board?sport=nba")
        pid = {u: k for k, v in idx["p"].items() for u in v[:1]}
        p.wait_for_selector(f'#hub-rows .u-face[data-v3f-pid="{pid[back]}"]', state="attached")
        p.evaluate("t => { const s = document.createElement('span'); s.className = 'rx-club'; s.setAttribute('data-rx-sport', 'nba'); s.setAttribute('data-rx-club', t); document.querySelector('#u-hub').append(s); }", team)
        for _ in range(24):                                                        # the page keeps painting, as it does while prices move
            p.evaluate("() => { const i = document.createElement('i'); document.body.append(i); i.remove(); }")
            p.wait_for_timeout(400)
        n = {u: rounds(asked, u, 14) for u in (back, gone, crest)}                 # with the shortest waits the third try is 15 s after the first
        assert n == {back: 2, gone: 2, crest: 2}, (n, asked)
        look = "pid => { const b = document.querySelector(`#hub-rows .u-face[data-v3f-pid=\"${pid}\"]`); return [!!b.querySelector('.v3f-img.is-in'), !!b.querySelector('.v3f-img'), b.querySelector('i').textContent.trim().length > 0]; }"
        assert p.evaluate(look, pid[back]) == [True, True, True]
        assert p.evaluate(look, pid[gone]) == [False, False, True]                 # its two letters stand, nothing is missing on the card
        # back on the network after a gap (a tunnel, a phone that slept): the pictures get their two tries again
        n = len([1 for _, u in asked if u == gone])
        p.evaluate("window.dispatchEvent(new Event('online'))")
        p.wait_for_timeout(600)
        assert len([1 for _, u in asked if u == gone]) > n, asked
        assert not p.errors, p.errors
    finally:
        c.close()


MOVE = "() => { const i = document.createElement('i'); document.querySelector('#u-hub').append(i); i.remove(); }"      # the page paints, as it does while prices move


@pytest.mark.parametrize("wait", ["0", ".999"])
def test_the_pictures_come_back_by_themselves_after_a_restart_of_the_server(browser, env, monkeypatch, pictures, wait):  # noqa: F811
    """15 seconds without the server, longer than the first two tries: the letters stayed until the page was loaded again. Now every picture is
    there 20 seconds after it is back, with the shortest waits (3, 12 and 12 s) and with the longest (8, 24 and 24)"""
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    c = phone(browser, env)
    try:
        asked, down = [], [True]

        def picture(r):
            asked.append((time.monotonic(), r.request.url.split("/img/")[1]))
            return r.fulfill(status=502, body="") if down[0] else r.continue_()
        c.route("**/img/p/nba/*", picture)
        c.route("**/img/t/nba/*", picture)
        names = lambda: {u for _, u in asked}  # noqa: E731
        c.add_init_script(f"Math.random = () => {wait}")
        look = "['.v3f-img', '.v3f-badge'].map(q => document.querySelectorAll('#hub-rows .u-face > ' + q + '.is-in').length)"

        def run(ms):
            end = time.monotonic() + ms / 1000
            while time.monotonic() < end:
                p.evaluate(MOVE)
                p.wait_for_timeout(400)
        p = page(c, env.url + "/#scout/board?sport=nba")
        p.wait_for_selector("#hub-rows .u-face[data-v3f]", state="attached")
        run(14000)
        n = {u: rounds(asked, u, 14) for u in names()}
        assert n and set(n.values()) == {2} and p.evaluate(look) == [0, 0], n       # no flood while it is down
        down[0] = False
        run(21000)
        all_ = p.evaluate("[document.querySelectorAll('#hub-rows .u-face[data-v3f^=\"/img/\"]').length, document.querySelectorAll('#hub-rows .u-face[data-v3f*=\"|/img/\"]').length]")
        assert p.evaluate(look) == all_ and min(all_) > 0, (p.evaluate(look), all_)
        assert not p.errors, p.errors
        # and at once for a member who comes back to the page
        down[0] = True
        asked.clear()
        p = page(c, env.url + "/#scout/board?sport=nba")
        p.wait_for_selector("#hub-rows .u-face[data-v3f]", state="attached")
        run(9500)
        assert p.evaluate(look) == [0, 0] and {rounds(asked, u, 9) for u in names()} == {2}, asked
        down[0] = False
        p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        p.wait_for_function(f"n => JSON.stringify({look}) === JSON.stringify(n)", arg=all_, timeout=2400)          # the next try by itself is 3 s away or more
        assert not p.errors, p.errors
    finally:
        c.close()


def test_the_photos_of_the_two_player_card_follow_the_same_rule(browser, env, monkeypatch):  # noqa: F811
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, {"width": 390, "height": 844})
    try:
        asked, down = [], [True]

        def picture(r):
            asked.append((time.monotonic(), r.request.url.split("/img/")[1]))
            return r.fulfill(status=502, body="") if down[0] else r.fulfill(status=200, content_type="image/png", body=png(64, 64))
        p.route("**/img/p/cs2/*", picture)
        p.route("**/api/upgrade/player-compare?*", lambda r: r.fulfill(json=comparison()))
        p.add_init_script("Math.random = () => 0")
        p.reload()
        open3(p, "cs2", "vargo")
        p.evaluate("window.ScoutV3.duoPhoto = pid => ({portrait: '/img/p/cs2/' + pid + '.webp?v=1', logo: ''})")      # pictures only this card asks for
        tab3(p, "duo")
        box = p.locator("#hub-detail .d-person").first
        box.locator(".d-portrait").wait_for()
        for _ in range(20):
            p.evaluate("window.ScoutV3.duos.photosReady()")                         # as each new list of pictures does
            p.wait_for_timeout(400)
        mine = "p/cs2/" + box.locator(".d-portrait").get_attribute("data-face") + ".webp?v=1"
        assert rounds(asked, mine, 14) == 2, asked                                        # once more after 3 s, and no third time at once
        assert box.locator(".d-portrait[data-missing] span").count() == 1 and not box.locator(".d-portrait img").count()      # its letters stand
        down[0] = False
        box.locator(".d-portrait.d-ready img").wait_for(timeout=24000)               # nobody asks: the card paints itself with the third try
        assert not p.errors, p.errors
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ the tray and Auto-build
def test_the_old_tray_calls_the_members_own_picks_my_picks(ctx, env):  # noqa: F811
    p = cs2_board(ctx, env)
    add_two_on_underdog(p)
    p.locator("#u-tray-btn").click()
    p.wait_for_selector("#u-tray-tabs [data-id=record]")
    p.locator("#u-tray-tabs [data-id=record]").click()
    p.wait_for_selector("#u-tray .u-tiles")
    names = p.locator("#u-tray-tabs button").all_inner_texts()
    assert names[0].startswith("Slip") and names[1:] == ["Receipts", "My picks"], names
    assert "Hit, miss, push" in p.locator("#u-tray").inner_text() and "record" not in p.locator("#u-tray").inner_text().lower()
    up = (WEB / "upgrade.js").read_text(encoding="utf-8")
    assert "Your record is unavailable" not in up and "Loading your record" not in up
    assert not p.errors


COUNTS = """() => { const sum = document.querySelector('#hub-generation-summary').textContent.split(' · '), all = [...document.querySelectorAll('#hub-generation-sports>label')];
  const on = all.filter(l => l.querySelector('input').checked), named = sum.length > 2 ? sum[2].split(' + ') : [];
  return {chip: document.querySelector('.sb-qs-jump-n').textContent, named, seen: on.filter(l => l.getClientRects().length).length, hidden: on.filter(l => !l.getClientRects().length).length,
    foot: document.querySelector('.sb-big small').textContent, big: document.querySelector('.sb-big').textContent}; }"""


def test_the_chip_and_the_footer_count_the_same_sports(browser, env, expansion, monkeypatch):  # noqa: F811
    c = phone(browser, env)

    def no_lines(r):                                                               # a ticked sport between two match days
        d = r.fetch().json()
        r.fulfill(json=dict(d, records=[]))
    try:
        c.route(re.compile(r"/api/upgrade/board\?(.*&)?sport=nfl"), no_lines)
        p = page(c, env.url + "/#/slips?tab=build", ".sb-qs-jump-n")
        p.wait_for_function("document.querySelectorAll('#hub-generation-sports .h-gen-n').length >= 4")
        hid = 0
        for book in p.evaluate("[...document.querySelector('#hub-generation-book').options].filter(o => !o.disabled).map(o => o.value)"):
            p.evaluate("v => { const s = document.querySelector('#hub-generation-book'); s.value = v; s.dispatchEvent(new Event('change', {bubbles: true})); }", book)
            p.wait_for_timeout(400)
            s = p.evaluate(COUNTS)
            n = len(s["named"])
            if s["hidden"] and s["seen"] and SHOTS and book == "prizepicks":
                shot(p, "9-auto-build-chip")
                p.locator("#hub-generation-sports").scroll_into_view_if_needed()
                shot(p, "9-auto-build-footer")
                p.evaluate("document.querySelector('#hub-center').scrollTop = 0")
            assert s["chip"] == f"{n} sport{'' if n == 1 else 's'}" and n == s["seen"], (book, s)
            assert " + ".join(s["named"]) in s["foot"], (book, s)
            if s["hidden"]:
                hid += 1
            if not n:
                assert s["big"] == "No open lines on this platform right now.", s
        assert hid, "no app of the fixture hides a ticked sport"
        assert not p.errors, p.errors
    finally:
        c.close()


# ------------------------------------------------------------------------------------------------ the smallest words
SIZES = """q => [...document.querySelectorAll(q)].filter(e => e.getClientRects().length && e.textContent.trim()).map(e => parseFloat(getComputedStyle(e).fontSize))"""
CUT = """q => [...document.querySelectorAll(q)].filter(e => e.getClientRects().length).filter(e => { const r = document.createRange(); r.selectNodeContents(e); const a = r.getBoundingClientRect(), n = e.nextElementSibling && e.nextElementSibling.getBoundingClientRect();
  return a.right > document.documentElement.clientWidth || (n && n.width && Math.abs(n.top - a.top) < 4 && a.right > n.left + 1); }).map(e => e.textContent.trim())"""
BOXES = """q => [...document.querySelectorAll(q)].filter(e => e.getClientRects().length).map(e => { const r = e.getBoundingClientRect(); return [Math.round(r.top * 2) / 2, Math.round(r.height * 2) / 2, String(e.className || e.id || e.tagName).slice(0, 40), e.textContent.trim().slice(0, 24)]; })"""
PLAIN = "on => document.documentElement[on ? 'setAttribute' : 'removeAttribute']('data-pg-iphone', '')"


def same_boxes(p, q):
    """the page of the app and the same page without the app's own sizes: every box where it was, as tall as it was"""
    now = p.evaluate(BOXES, q)
    p.evaluate("document.head.insertAdjacentHTML('beforeend', '<style id=no-buttons>.pg-board-tools{display:none!important}</style>')")
    with_app = p.evaluate(BOXES, q)
    p.evaluate(PLAIN, False)
    without = p.evaluate(BOXES, q)
    p.evaluate(PLAIN, True)
    p.evaluate("document.querySelector('#no-buttons').remove()")
    moved = [(a, b[:2]) for a, b in zip(with_app, without) if abs(a[0] - b[0]) > .6 or abs(a[1] - b[1]) > .6]
    assert now and len(with_app) == len(without) and not moved, moved[:12]


@pytest.mark.parametrize("w", [375, 402, 440])
def test_the_app_shows_the_figures_of_board_and_edge_larger_and_no_card_grows(browser, env, expansion, ev_on, monkeypatch, w):  # noqa: F811
    monkeypatch.setenv("SCOUT_MARKET_TOOLS", "1")
    monkeypatch.delenv("SCOUT_APP_SCALE", raising=False)
    c = phone(browser, env, "app", w)
    try:
        c.route("**/api/upgrade/market-tools", lambda r: r.fulfill(json=_draftable(market_doc())))
        p = page(c, env.url + "/#all-sports")
        p.wait_for_timeout(1500)
        if w == 402:
            shot(p, "4-labels-app-board")
        for q, least in (("#hub-rows .pc-n>small", 13), ("#hub-rows .pc-n>b", 15), ("#hub-rows .pc-n .h-hit", 15)):
            got = p.evaluate(SIZES, q)
            assert got and min(got) >= least, (q, got)
        assert p.evaluate("[...document.querySelectorAll('#hub-rows .pc-n>small')].every(e => getComputedStyle(e).overflowY === 'visible')")      # no tail of a g is cut
        assert p.evaluate(CUT, "#hub-rows .pc-n>*") == []
        same_boxes(p, "#hub-rows tr.pg-card, #hub-rows .pc-n")
        no_h_scroll(p)
        for h, ready, labels, boxes in (
                ("ev", ".ev-bar>label", (".ev-bar>label", ".ev-chip", ".ev-elig>summary"), "#hub-ev-body, #hub-ev-body :is(section,details,.ev-bar,.ev-apps>button,label):not(.ev-drawer *)"),
                ("arb", "#hub-arb-section .h-pc-arb", (".h-market-filters>label", ".h-search>span", ".h-pc-stake", ".h-pc-age button"), "#hub-arb-section :is(.h-market-filters,label,.h-pc-section,.h-pc-row,.h-pc-age)")):
            p.evaluate("h => { location.hash = '#/' + h; }", h)
            p.wait_for_selector(ready)
            p.wait_for_timeout(700)
            if w == 402:
                shot(p, f"4-labels-app-{h}")
            for q in labels:
                got = p.evaluate(SIZES, q)
                assert got and min(got) >= 15, (q, got)
            same_boxes(p, boxes)                    # not the lower fields of the shut filters: one name takes two lines there (its own test below)
            no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("w", [375, 402, 440])
def test_every_name_in_the_open_filters_of_edge_has_one_size_in_the_app(browser, env, expansion, ev_on, monkeypatch, w):  # noqa: F811
    monkeypatch.delenv("SCOUT_APP_SCALE", raising=False)
    c = phone(browser, env, "app", w)
    try:
        p = page(c, env.url + "/#/ev", ".ev-drawer>summary")
        p.locator(".ev-drawer>summary").click()
        p.locator("#ev-preset").select_option("custom")                            # with a weight for each book
        p.wait_for_selector(".ev-weights>label")
        got = p.evaluate("""[...document.querySelectorAll('.ev-drawer :is(.ev-bar,.ev-grid,.ev-req,.ev-weights)>:is(label,legend)')].map(e => {
          const f = e.querySelector('select,input:not([type=checkbox])'), r = e.getBoundingClientRect(); return [e.textContent.trim().slice(0, 24), parseFloat(getComputedStyle(e).fontSize), Math.round(r.bottom), f && Math.round(f.getBoundingClientRect().top)]; })""")
        names = " ".join(x[0] for x in got)
        assert all(n in names for n in ("Search", "How books count", "Fewest independent", "Least money", "Largest book cut", "To hit from", "To hit up to", "How much each book")), got
        assert {x[1] for x in got} == {15}, got
        rows = {}
        for _, _, low, field in got:
            if field is not None:
                rows.setdefault(low, set()).add(field)
        assert all(len(v) == 1 for v in rows.values()), rows                       # a name on two lines moves no field out of its row
        if w == 402:
            shot(p, "4-labels-app-ev-filters")
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("w", [375, 402])
def test_the_app_reads_the_labels_around_the_big_chance_at_15px(browser, env, monkeypatch, w):  # noqa: F811
    monkeypatch.delenv("SCOUT_APP_SCALE", raising=False)
    monkeypatch.setattr(splits, "context", lambda b, e, size, **kw: phone(b, e, "app", w))
    c, p = open_fixture(browser, env, monkeypatch, {"width": w, "height": 778}, "dark", "nba")
    try:
        p.wait_for_timeout(600)
        if w == 402:
            shot(p, "4-labels-app-card")
        for q in (".h-dec-chance .h-below", ".v3p-sel3__eb", ".h-dec-chance .v3p-cl", ".h-dec-chance .v3p-gl", ".sc-matchup__clock"):
            got = p.evaluate(SIZES, "#hub-detail " + q)
            assert got and min(got) >= 15, (q, got)
        same_boxes(p, "#hub-decision, #hub-decision>*, .h-dec-chance>*, .v3p-match, .v3p-tabs3")
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("w", [320, 402])
def test_no_word_on_the_dark_card_of_the_site_is_under_11px(browser, env, monkeypatch, w):  # noqa: F811
    """the words that stood at 10 px on the dark card only (the light one had them at 11), and the line history, which was drawn 560 px wide while
    its tab was shut and then shown shrunk: 6.6 px"""
    monkeypatch.setattr(splits, "context", lambda b, e, size, **kw: phone(b, e, "site", w))
    small = """() => { const out = [], w = document.createTreeWalker(document.querySelector('#hub-detail'), NodeFilter.SHOW_TEXT);
      for (let n = w.nextNode(); n; n = w.nextNode()) { const e = n.parentElement, r = document.createRange(); r.selectNodeContents(n); const b = r.getBoundingClientRect(); if (!n.data.trim() || b.width < 2 || b.height < 2 || e.closest('option,select')) continue;
        const svg = e.closest('svg'), k = svg && svg.viewBox.baseVal && svg.viewBox.baseVal.width ? svg.getBoundingClientRect().width / svg.viewBox.baseVal.width : 1, px = parseFloat(getComputedStyle(e).fontSize) * k;
        if (px < 10.95) out.push([e.tagName, e.className.baseVal || e.className, n.data.trim().slice(0, 30), px]); } return out; }"""
    for sport in ("cs2", "nba"):
        c, p = open_fixture(browser, env, monkeypatch, {"width": w, "height": 778}, "dark", sport)
        try:
            for t in p.evaluate("[...document.querySelectorAll('.v3p-tabs3 [data-v3p-tab]')].map(n => n.dataset.v3pTab)"):
                p.evaluate("t => document.querySelector('.v3p-tabs3 [data-v3p-tab=\"' + t + '\"]').click()", t)
                p.wait_for_timeout(450)
                if w == 402 and (sport, t) in (("cs2", "evidence"), ("cs2", "lines")):
                    p.locator("#hub-detail .h-lh-chart svg" if t == "evidence" else "#hub-detail table small").first.scroll_into_view_if_needed()
                    shot(p, "4-line-history-site" if t == "evidence" else "4-lines-tab-site")
                assert p.evaluate(small) == [], (sport, t, p.evaluate(small))
                if sport == "cs2" and t == "evidence":
                    p.locator("#hub-detail .h-lh-chart svg").scroll_into_view_if_needed()
                    fit = p.evaluate("(() => { const s = document.querySelector('#hub-detail .h-lh-chart svg'), b = s.getBoundingClientRect(); return [s.viewBox.baseVal.width, b.width, [...s.querySelectorAll('text')].every(t => { const r = t.getBoundingClientRect(); return r.left >= b.left - 1 && r.right <= b.right + 1; })]; })()")
                    assert abs(fit[0] - fit[1]) < 2 and fit[2], fit
                no_h_scroll(p)
            assert not p.errors, p.errors
        finally:
            c.close()


LIFTED = """() => { const el = [...document.querySelectorAll('#hub-detail :is(small,text)')].filter(e => e.getClientRects().length && e.textContent.trim()), size = () => el.map(e => parseFloat(getComputedStyle(e).fontSize)), rules = [];
  for (const s of document.styleSheets) { let r; try { r = s.cssRules; } catch (e) { continue; } for (const q of r) if (/\\.h-tile\\b.*\\.h-stat-groups\\b/.test(q.selectorText || '') && !q.selectorText.includes('data-theme')) rules.push(q); }
  const now = size(); rules.forEach(q => { q.style.fontSize = ''; }); const before = size(); rules.forEach(q => { q.style.fontSize = '11px'; });
  return {rules: rules.length, up: before.filter((b, i) => now[i] > b).length, down: el.map((e, i) => [e.textContent.trim().slice(0, 30), before[i], now[i]]).filter(x => x[2] < x[1]),
    notes: el.map((e, i) => [e, now[i]]).filter(x => x[0].matches('#hub-card-body :is(.h-fx-table,.h-stat-groups) small')).map(x => x[1])}; }"""


@pytest.mark.parametrize("sport", ["cs2", "nba", "nfl"])
@pytest.mark.parametrize("kind", ["site", "app"])
def test_lifting_the_smallest_words_makes_no_note_of_the_dark_card_smaller(browser, env, monkeypatch, kind, sport):  # noqa: F811
    monkeypatch.setattr(splits, "context", lambda b, e, size, **kw: phone(b, e, kind, 402))
    c, p = open_fixture(browser, env, monkeypatch, {"width": 402, "height": 778}, "dark", sport)
    try:
        up, notes = 0, []
        for t in p.evaluate("[...document.querySelectorAll('.v3p-tabs3 [data-v3p-tab]')].map(n => n.dataset.v3pTab)"):
            p.evaluate("t => document.querySelector('.v3p-tabs3 [data-v3p-tab=\"' + t + '\"]').click()", t)
            p.wait_for_timeout(450)
            p.evaluate("document.querySelectorAll('#hub-detail details').forEach(d => { d.open = true; })")
            got = p.evaluate(LIFTED)
            assert got["rules"] and got["down"] == [], (sport, t, got)
            up += got["up"]
            notes += got["notes"]
            if t == "stats":
                p.locator("#hub-card-body :is(.h-fx-table,.h-stat-groups) small").first.evaluate("e => e.scrollIntoView({block: 'center'})")
                shot(p, f"4-stats-notes-{kind}-{sport}")
        assert (up or (kind == "app" and sport == "cs2")) and notes and min(notes) >= 13, (up, notes)  # the 10 px words are up (app-cs2 raises all notes >= 15 px via card table)
        assert not p.errors, p.errors
    finally:
        c.close()
