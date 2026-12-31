"""The board and the Slips page for the launch (PLAN 2.1a, 2.2, 2.4, 2.7, 2.8, 2.9 and the part of 2.11 in web/upgrade-hub.js) in a real
browser at the app's size (402x778, touch, the iPhone app's user agent) against the real server with fixture data. Each part has its mark
on <html data-launch>; SCOUT_LAUNCH_OFF=<mark> gives the page as it was."""
import json
import os
import re
from pathlib import Path

import pytest

import whop_auth
from tests.test_app_frame_1222_browser import APP
from tests.test_every_track_1223 import setup
from tests.test_every_track_1223_browser import env  # noqa: F401
from tests.test_gen_board_letters_1224 import put, rows
from tests.test_ui_v3_board_browser import PROD_FLAGS
from tests.test_upgrade_browser import OWNER, no_h_scroll
from tests.test_upgrade_browser import env as page_env  # noqa: F401
from tests.workspace_fixture import row

sync_api = pytest.importorskip("playwright.sync_api")
ROW = "#hub-rows>tr[data-record]"
PHONE = {"width": 402, "height": 778}
FLAGS = ("SCOUT_UI_V3", "SCOUT_WORKSPACE_V2", "SCOUT_RESEARCH_1220", "SCOUT_APP_FEEL", "SCOUT_WB_POLISH", "SCOUT_WB_ALERTS", "SCOUT_PUBLIC_RECORD", *PROD_FLAGS)
CLIP = "window.__copied = []; Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText: async (t) => { window.__copied.push(t); }}});"
SHOT = os.environ.get("BOARD_SHOTS")                                         # "C:/.../{}-402-after.png": a picture of the states only a test reaches
SHEET = """window.__shared = []; window.__sheet = 'ok'; navigator.share = async (d) => { window.__shared.push(d);
  if (window.__sheet !== 'ok') throw new DOMException('x', window.__sheet); };"""
TOAST = "document.getElementById('u-toast').textContent"
BUILT = ("!document.querySelector('#hub-generate').disabled && (document.querySelector('#hub-generated .h-generated-card li')"
         " || /\\w/.test(document.querySelector('#hub-generation-status').textContent))")


@pytest.fixture(scope="module")
def chrome():
    with sync_api.sync_playwright() as pw:
        try:
            b = pw.chromium.launch()
        except sync_api.Error as e:
            pytest.skip(f"browser missing: {e}")
        yield b
        b.close()


@pytest.fixture
def phone(chrome, env, monkeypatch):  # noqa: F811
    """phone(path, ...) -> a member page; every page is closed at the end and must have had no script error"""
    for flag in FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    made = []

    def open_(path="/#/board?sport=cs2", wait=ROW, theme="dark", size=PHONE, ua=APP, touch=True, script="", setup=None):
        c = chrome.new_context(user_agent=ua, viewport=size, has_touch=touch)
        c.route("https://**/*", lambda r: r.abort())
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        c.add_init_script(f"try {{ localStorage.setItem('scout-tour-v1', 'seen'); localStorage.setItem('scout-theme', '{theme}'); }} catch (e) {{}}")
        c.add_init_script(f"{{const m = window.matchMedia; window.matchMedia = q => q === '(pointer: coarse)' ? {{matches: {str(touch).lower()}}} : m.call(window, q);}}")
        c.add_init_script(CLIP + script)
        p = c.new_page()
        p.errors, p.asked = [], []
        p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
        p.on("request", lambda r: p.asked.append(r.url.split("/api/upgrade/")[1]) if "/api/upgrade/" in r.url else None)
        if setup:
            setup(p)
        p.goto(env.url + path)
        made.append((c, p))
        p.wait_for_function("!!window.ScoutV3")
        if wait:
            p.wait_for_selector(wait, timeout=30000)
        return p
    yield open_
    errors = [e for _, p in made for e in p.errors]
    for c, _ in made:
        c.close()
    assert not errors, errors


@pytest.fixture
def nba(env, monkeypatch):  # noqa: F811
    """an NBA board Auto-build can use: eight players in eight games on both apps, each with a letter and a stake"""
    import grade_every
    import league_ready
    league_ready.reset()
    setup(env, monkeypatch)
    env.src = {"books": []}
    monkeypatch.setenv("SLIP_QUALITY_V2", "1")
    put(env, rows(8, own=0))
    yield env
    grade_every.reset()


def more_rows(env, *extra):  # noqa: F811
    env.rows.extend(extra)
    env.seed(extra)


def many(env, n=62):  # noqa: F811
    """n more CS2 players, two lines a page apart"""
    late = env.rows[-1]["start"]
    more_rows(env, *[row(f"pp:88{i:02d}", "prizepicks", f"player{i:02d}", f"Team{i}", f"Other{i}", 20.5 + i / 2, "More", 0.62, 2000 + i, late) for i in range(n)])


def refuse(p, sport=None, status=503):
    """from now on the board answers `status` (all sports, or one)"""
    p.route("**/api/upgrade/board*", lambda r: r.fulfill(status=status, body="{}", content_type="application/json")
            if sport is None or f"sport={sport}" in r.request.url else r.continue_())


def build(p, slips=2):
    """Auto-build makes a batch from the NBA board"""
    p.evaluate("location.hash = '/slips?tab=build'")
    p.wait_for_selector("[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]")
    p.evaluate("""n => { document.querySelectorAll('#hub-generation-sports input').forEach(x => { const on = x.value === 'nba'; if (x.checked !== on) { x.checked = on; x.dispatchEvent(new Event('change', {bubbles: true})); } });
      const s = document.getElementById('hub-generation-slips'); s.value = String(n); s.dispatchEvent(new Event('change', {bubbles: true}));
      document.getElementById('hub-generate').click(); }""", slips)
    p.wait_for_function(BUILT, timeout=30000)
    assert p.locator("#hub-generated .h-generated-card").count(), p.locator("#hub-generation-status").inner_text()
    p.wait_for_function("/Saved to your account/.test(document.querySelector('#hub-generated .h-batch-head').textContent)", timeout=20000)


def still(p, ms=700):
    """what is on screen stays there: the list has come to rest"""
    p.wait_for_function("""ms => { const c = document.getElementById('hub-center'), y = c.scrollTop, t = performance.now(), w = window.__still || {};
      if (w.y !== y) { window.__still = {y, t}; return false; } return t - w.t >= ms; }""", arg=ms, timeout=15000)


# ------------------------------------------------------------------------------------------------ 2.11: Slips
TOP = "s => document.querySelector(s).getBoundingClientRect().top"
DOT = "getComputedStyle(document.getElementById('hub-studio-sync'), '::before').backgroundColor"
WAITS = "rgb(217, 138, 18)"


def test_built_slips_come_first(phone, nba):
    p = phone("/#/board?sport=nba")
    build(p)
    still(p)
    assert p.evaluate(TOP, "#hub-generated .h-generated-card") < 500
    about = p.locator("#hub-generated .h-batch-about")
    assert about.count() == 1 and about.get_attribute("open") is None and about.locator("> summary").inner_text() == "About this batch"
    assert about.locator("> summary").bounding_box()["height"] >= 44
    for sel in (".h-batch-status", ".h-history-note", ".h-batch-exposure", ".h-elig", ".h-batch-coverage", "p.h-batch-note"):
        assert p.locator(f"#hub-generated {sel}").count() == p.locator(f"#hub-generated .h-batch-about {sel}").count() == 1, sel
    about.locator("> summary").click()
    assert p.locator("#hub-generated .h-elig").is_visible()
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.locator("[role=tab][data-hub=studio-tab][data-id=tracked]").click()                              # drawn again: it stays open
    p.locator("[role=tab][data-hub=studio-tab][data-id=build]").click()
    assert p.locator("#hub-generated .h-batch-about").get_attribute("open") is not None
    no_h_scroll(p)


def test_without_the_mark_the_batch_is_as_it_was(phone, nba, monkeypatch):
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "slip slippic")
    p = phone("/#/board?sport=nba")
    build(p)
    assert p.locator(".h-batch-about").count() == 0 and p.locator("#hub-generated .h-elig").is_visible()
    assert p.locator("[data-hub=share-card]").text_content().strip() == "Download lineup image"


def test_fewer_slips_than_asked_says_why_in_the_open(phone, nba):
    """what the member can act on is never behind the quiet line: here a player may stand in one slip only and there are eight"""
    p = phone("/#/board?sport=nba")
    p.evaluate("location.hash = '/slips?tab=build'")
    p.wait_for_selector("#hub-generation-repeats", state="attached")
    p.evaluate("(() => { const s = document.getElementById('hub-generation-repeats'); s.value = 'players'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
    build(p, 12)
    n = p.locator("#hub-generated .h-generated-card").count()
    assert 0 < n < 12
    why = p.locator("#hub-generated .h-elig[open] .h-elig-short")
    assert why.count() == 1 and why.is_visible() and p.locator(".h-batch-about .h-elig").count() == 0
    assert p.evaluate(TOP, "#hub-generated .h-generated-card") < p.evaluate(TOP, "#hub-generated .h-elig")


@pytest.mark.parametrize("w,h", [(402, 778), (402, 700), (390, 763), (320, 568)])
def test_open_in_my_slip_lands_on_the_first_pick(phone, nba, w, h):
    p = phone("/#/board?sport=nba", size={"width": w, "height": h})
    build(p)
    p.evaluate("[...document.querySelectorAll('#hub-generated [data-hub=use-generated]')].pop().scrollIntoView({block: 'center'})")
    still(p, 300)
    card = p.evaluate("[...[...document.querySelectorAll('#hub-generated .h-generated-card')].pop().querySelectorAll('li')].map(e => e.textContent.match(/Player \\d+/)[0]).sort()")
    p.evaluate("[...document.querySelectorAll('#hub-generated [data-hub=use-generated]')].pop().click()")
    p.wait_for_selector("#hub-studio-body .u-leg .sb-src", timeout=20000)
    p.wait_for_timeout(1300)
    still(p)
    box = p.evaluate("""() => { const r = document.querySelector('#hub-studio-body .u-leg').getBoundingClientRect(), c = document.getElementById('hub-center').getBoundingClientRect(),
      t = document.getElementById('u-toast').getBoundingClientRect(), b = document.querySelector('.sc-v3-tabs').getBoundingClientRect();
      return {top: r.top, foot: r.bottom, from: c.top, to: Math.min(b.top, t.height ? t.top : 9999)}; }""")
    assert box["from"] <= box["top"] and box["foot"] <= box["to"] + 1, box
    assert p.locator("#hub-studio-section [data-studio-panel=slip]").is_visible()
    assert p.evaluate("[...document.querySelectorAll('#hub-studio-body .u-leg')].map(e => e.textContent.match(/Player \\d+/)[0]).sort()") == card      # the very picks of that card


def test_a_touch_ends_the_landing(phone, nba):
    p = phone("/#/board?sport=nba")
    build(p)
    p.evaluate("document.querySelector('#hub-generated [data-hub=use-generated]').click()")
    p.wait_for_selector("#hub-studio-body .u-leg", timeout=20000)
    p.evaluate("(() => { window.dispatchEvent(new Event('touchstart')); document.getElementById('hub-center').scrollTop = 300; })()")
    p.wait_for_timeout(1200)
    assert p.evaluate("document.getElementById('hub-center').scrollTop") >= 260                        # rows above may still take their height; it is not pulled back to the top


def test_the_sync_line_and_its_dot_tell_the_truth(phone, nba):
    p = phone("/#/board?sport=nba")
    build(p, 1)
    p.evaluate("document.querySelector('#hub-generated [data-hub=use-generated]').click()")
    p.wait_for_function("document.getElementById('hub-studio-sync').textContent.startsWith('Saved to your account')", timeout=20000)
    line = p.locator("#hub-studio-sync")
    good = p.evaluate(DOT)
    assert good != WAITS
    p.context.set_offline(True)
    p.wait_for_function("document.getElementById('hub-studio-sync').textContent.startsWith('Saved on this phone')", timeout=5000)
    assert p.evaluate(DOT) == WAITS and "account" not in line.inner_text()
    p.context.set_offline(False)
    p.wait_for_function("document.getElementById('hub-studio-sync').textContent.startsWith('Saved to your account')", timeout=5000)
    assert p.evaluate(DOT) == good
    p.wait_for_selector("#hub-studio-body [data-u=leg-x]")
    p.route("**/api/upgrade/state", lambda r: r.fulfill(status=503, body="{}", content_type="application/json"))
    p.evaluate("document.querySelector('#hub-studio-body [data-u=leg-x]').click()")
    p.wait_for_function("document.getElementById('hub-studio-sync').textContent.startsWith('Sync failed')", timeout=15000)
    assert p.evaluate(DOT) == WAITS
    p.unroute("**/api/upgrade/state")
    p.wait_for_function("document.getElementById('hub-studio-sync').textContent.startsWith('Saved to your account')", timeout=15000)
    assert p.evaluate(DOT) == good


def test_the_picture_button_says_what_it_does(phone, nba):
    p = phone("/#/slips?tab=slip", wait="#hub-studio-section:not([hidden])")
    assert p.locator("[data-hub=share-card]").text_content().strip() == "Share slip picture"


def test_a_refused_slip_is_told_in_whole_sentences(chrome):
    """it read "You already tracked this pick.: Player 15." """
    with open(os.path.join(os.path.dirname(__file__), "..", "web", "upgrade-hub.js"), encoding="utf-8") as f:
        fn = re.search(r"const changedLine=(res=>\{.*?\});\s*\n\s*function slipAnswer", f.read(), re.S)[1]
    p = chrome.new_page()
    got = p.evaluate(f"({fn})({{changed: [{{state: 'other', text: 'You already tracked this pick.', player: 'A'}}, {{state: 'other', text: 'You already tracked this pick.', player: 'B'}}, {{state: 'other', player: 'C'}}]}})")
    p.close()
    assert got == "You already tracked this pick: A, B. Did not pass recheck: C."


# ------------------------------------------------------------------------------------------------ 2.2: a load that fails
FAILED = "#hub-empty:not([hidden]) [data-failed]"
SAID = """() => { const on = s => [...document.querySelectorAll(s)].filter(e => e.getClientRects().length && e.textContent.trim());
  return {boxes: on('#hub-sources, #hub-studio-sources, #hub-empty, #hub-health').length, buttons: on('#hub-board-section [data-hub=refresh]').filter(b => !b.closest('.h-toolbar')).length}; }"""


@pytest.mark.parametrize("how", ["503", "offline"])
def test_a_board_that_did_not_load_is_one_message_with_one_button(phone, env, how):
    p = phone("/#/board?sport=cs2")
    left = p.evaluate(f"document.querySelector('{ROW}').getBoundingClientRect().left")
    if how == "offline":
        p.route("**/api/upgrade/board*", lambda r: r.abort("internetdisconnected"))
    else:
        refuse(p, "nba")
    p.wait_for_selector("#hub-sports [data-id=nba]", state="attached", timeout=20000)
    p.evaluate("document.querySelector('#hub-sports [data-id=nba]').click()")
    p.wait_for_selector(FAILED, timeout=20000)
    assert p.locator("#hub-empty").inner_text().split("\n") == ["NBA did not load", "Try again"]
    assert p.evaluate(SAID) == {"boxes": 1, "buttons": 1}
    box = p.locator("#hub-empty").bounding_box()
    assert abs(box["x"] - left) <= 1 and abs(402 - box["x"] - box["width"] - left) <= 1                 # the cards' own margin
    assert p.locator("#hub-empty button").bounding_box()["height"] >= 44
    seen = p.evaluate("""() => new Promise(done => { const all = new Set(); const o = new MutationObserver(() => all.add(document.getElementById('hub-empty').textContent));
      o.observe(document.getElementById('hub-empty'), {childList: true, subtree: true, characterData: true}); setTimeout(() => done([...all]), 4500); })""")
    assert not [t for t in seen if "Loading" in t], seen                                                  # a try by itself does not blink
    p.evaluate("location.hash = '/slips?tab=slip'")
    p.wait_for_selector("#hub-studio-section:not([hidden])")
    p.wait_for_timeout(500)
    assert p.locator("#hub-studio-sources").count() == 0 or not p.locator("#hub-studio-sources").inner_text().strip()
    p.evaluate("location.hash = '/board?sport=nba'")
    p.wait_for_selector(FAILED)
    p.unroute("**/api/upgrade/board*")
    p.wait_for_selector(ROW + "[data-record^='nba|']", timeout=45000)                                     # heals by itself
    assert p.evaluate(SAID)["boxes"] == 0 and p.locator("#hub-empty").is_hidden()


def test_try_again_answers_the_tap(phone, env):
    p = phone("/#/board?sport=nba", wait=FAILED, setup=refuse)
    p.unroute("**/api/upgrade/board*")
    p.route("**/api/upgrade/board*", lambda r: (p.wait_for_timeout(600), r.continue_()))
    p.locator("#hub-empty [data-hub=refresh]").click()
    assert p.locator("#hub-empty button, #hub-rows tr").first.inner_text().startswith(("Trying", "RE", "Reed"))
    p.wait_for_selector(ROW, timeout=20000)


def test_lines_on_screen_stay_when_a_refresh_fails(phone, env):
    p = phone("/#/board?sport=nba")
    rows_ = p.locator(ROW).count()
    refuse(p)
    p.evaluate("document.querySelector('.h-toolbar [data-hub=refresh]').click()")
    p.wait_for_function("/did not refresh/.test(document.getElementById('hub-sources')?.textContent)", timeout=20000)
    assert p.locator(ROW).count() == rows_ and p.evaluate(SAID) == {"boxes": 1, "buttons": 1}
    tap = p.evaluate("""() => { const b = document.querySelector('#hub-sources button'), r = b.getBoundingClientRect(), x = r.left + r.width / 2, on = y => b.contains(document.elementFromPoint(x, y));
      let a = r.top, z = r.bottom - 1; while (on(a - 1)) a--; while (on(z + 1)) z++; return z - a + 1; }""")
    assert 44 <= tap <= 60, tap                              # and no further: it once lay over the whole page
    note, card = p.locator("#hub-sources p").bounding_box(), p.locator(ROW).first.bounding_box()
    assert note["y"] + note["height"] + 4 <= card["y"] and abs(note["x"] - card["x"]) <= 1, (note, card)      # clear of the first card, as wide as it
    p.screenshot(path=SHOT.format("did-not-refresh")) if SHOT else None
    assert "NBA did not refresh. You see the last lines we have." in " ".join(p.locator("#hub-sources").inner_text().split())


def test_by_game_says_the_same_one_message(phone, env):
    """it said "No upcoming games" under "NBA did not load": nothing was read, so that was not known"""
    p = phone("/#/board?sport=nba", wait=FAILED, setup=refuse)
    p.evaluate("location.hash = '/games'")
    p.wait_for_selector("#hub-games-body:not([hidden]) [data-failed]", timeout=20000)
    p.screenshot(path=SHOT.format("games-failed")) if SHOT else None
    assert p.locator("#hub-games-body").inner_text().split("\n") == ["NBA did not load", "Try again"]
    assert p.evaluate(SAID) == {"boxes": 0, "buttons": 1} and p.locator("#hub-games-body button").bounding_box()["height"] >= 44
    p.unroute("**/api/upgrade/board*")
    p.wait_for_selector("#hub-games-body .h-game-card", timeout=45000)
    assert not p.locator("#hub-games-body [data-failed]").count()


def test_the_keyboard_stays_on_try_again(phone, env):
    p = phone("/#/board?sport=nba", wait=FAILED, setup=refuse, touch=False)
    p.locator("#hub-empty [data-hub=refresh]").focus()
    # A local refusal can complete between two browser paint frames. Observe
    # the actual pending state without slowing down a member's retry.
    p.evaluate("""() => {
        const obs = new MutationObserver(() => {
          const retry = document.querySelector('#hub-empty [data-hub=refresh]');
          if (retry?.textContent !== 'Trying…') return;
          window.__pendingRetry = [retry === document.activeElement, retry.getAttribute('aria-disabled')];
          obs.disconnect();
        });
        obs.observe(document.body, {subtree:true, childList:true, characterData:true});
    }""")
    p.keyboard.press("Enter")
    p.wait_for_function("window.__pendingRetry")
    assert p.evaluate("window.__pendingRetry") == [True, "true"]
    p.wait_for_function("document.querySelector('#hub-empty button')?.textContent === 'Try again'", timeout=20000)
    assert p.evaluate("document.activeElement === document.querySelector('#hub-empty button')"), p.evaluate("document.activeElement.outerHTML.slice(0, 200)")


def test_one_sport_that_failed_is_named_over_the_others(phone, env):
    p = phone("/#/board?sport=all", setup=lambda q: refuse(q, "nfl"))
    p.wait_for_function("/NFL did not load/.test(document.getElementById('hub-sources')?.textContent)", timeout=20000)
    assert p.locator(ROW).count() and p.evaluate(SAID) == {"boxes": 1, "buttons": 1}


# An enlarged tap area (::before, ::after with a negative inset) belongs to its own control. On a control without a position it spreads over the
# next box that has one, here the whole page, and takes every tap (Dec 24: "Try again" and "Refresh" over the board).
SPILL = """() => { const out = [], px = v => parseFloat(v) || 0;
  for (const e of document.querySelectorAll('#u-hub *, .sc-v3-bar *, .sc-v3-tabs *')) { const r = e.getBoundingClientRect(); if (!r.width || !r.height) continue;
    for (const ps of ['::before', '::after']) { const c = getComputedStyle(e, ps), h = getComputedStyle(e);
      if (c.content === 'none' || c.content === 'normal' || c.position !== 'absolute' || c.pointerEvents === 'none' || h.position !== 'static' || h.transform !== 'none') continue;
      if (px(c.width) > r.width + 60 && px(c.height) > r.height + 60) out.push([e.tagName, e.id, e.className, e.textContent.slice(0, 20), ps, c.width, c.height].join(' ')); } }
  return [...new Set(out)]; }"""


@pytest.mark.parametrize("size, touch", [(PHONE, True), ({"width": 1280, "height": 860}, False)], ids=["phone", "computer"])
def test_a_sport_that_failed_leaves_every_other_button_alone(phone, env, size, touch):
    p = phone("/#/board?sport=all", size=size, touch=touch, setup=lambda q: refuse(q, "nfl"))
    p.wait_for_function("/NFL did not load/.test(document.getElementById('hub-sources')?.textContent)", timeout=20000)
    assert p.evaluate(SPILL) == []
    lost = p.evaluate("""() => { const b = document.querySelector('#hub-sources button'), r = b.getBoundingClientRect(), out = [];
      for (let y = 4; y < innerHeight; y += 12) for (let x = 4; x < innerWidth; x += 12)
        if (b.contains(document.elementFromPoint(x, y)) && (x < r.left - 7 || x > r.right + 7 || y < r.top - 9 || y > r.bottom + 9)) out.push([x, y]);
      return out.length; }""")
    assert lost == 0
    p.evaluate("window.ScoutV3.views.openView('differ')")
    p.wait_for_selector(".sc-v3-edge:not([hidden]) [data-v3-edge=moves]")
    for key, on in (("moves", "hub-movedOnly"), ("differ", "hub-diff"), ("moves", "hub-movedOnly")):
        p.locator(f".sc-v3-edge [data-v3-edge={key}]").scroll_into_view_if_needed()          # the row scrolls sideways on a phone
        p.wait_for_timeout(300)
        box = p.locator(f".sc-v3-edge [data-v3-edge={key}]").bounding_box()
        p.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        p.mouse.down()
        p.wait_for_timeout(60)                               # a finger, not a robot
        p.mouse.up()
        p.wait_for_function("id => document.getElementById(id).getAttribute('aria-pressed') === 'true'", arg=on, timeout=5000)


def test_a_failed_board_asks_no_more_often_than_before(phone, env, monkeypatch):
    """sixty seconds of a server that is starting: the same tries with the mark and without it"""
    def asks():
        p = phone("/#/board?sport=nba", wait=None, script="Math.random = () => .5;", setup=lambda q: (q.clock.install(), refuse(q)))
        p.wait_for_function("document.querySelector('#hub-empty .h-empty-title')", timeout=20000)
        for _ in range(60):
            p.clock.run_for(1000)
            p.wait_for_timeout(15)
        return [a for a in p.asked if a.startswith("board?")]
    on = asks()
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "failed")
    off = asks()
    assert 3 <= len(on) <= len(off), (len(on), len(off))


def test_without_the_mark_a_failed_board_reads_as_it_did(phone, env, monkeypatch):
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "failed")
    p = phone("/#/board?sport=nba", wait="#hub-empty:not([hidden]) .h-empty-title", setup=refuse)
    assert p.locator("#hub-empty .h-empty-title").inner_text() == "Reconnecting to NBA" and p.evaluate(SAID)["buttons"] == 2


def test_an_empty_search_keeps_the_cards_margin(phone, env):
    p = phone()
    left = p.evaluate(f"document.querySelector('{ROW}').getBoundingClientRect().left")
    p.evaluate("(() => { const q = document.getElementById('hub-q'); q.value = 'zzzzz'; q.dispatchEvent(new Event('input', {bubbles: true})); })()")
    p.wait_for_selector("#hub-empty:not([hidden])")
    box = p.locator("#hub-empty").bounding_box()
    assert abs(box["x"] - left) <= 1 and abs(402 - box["x"] - box["width"] - left) <= 1


# ------------------------------------------------------------------------------------------------ 2.4: a sport without lines
def no_lines(sport, start=None, books=()):
    """this sport's board answers with no line; `start`: it still holds rows of a game at that time whose app has stopped answering"""
    def on(p):
        def go(r):
            if f"sport={sport}" not in r.request.url and not (sport == "cs2" and "sport=" not in r.request.url):   # CS2's own board is asked for without its name
                return r.continue_()
            a = r.fetch(headers={k: v for k, v in r.request.headers.items() if k != "if-none-match"})
            d = a.json()
            if "records" in d:
                if start:
                    for x in d["records"]:
                        x["event"]["start_utc"] = x["event"]["lock_utc"] = start
                    for f in d["feeds"].values():
                        f["state"] = "stale"
                else:
                    d["records"] = []
            if "books" in d:
                d["books"] = list(books)
            r.fulfill(response=a, json=d)
        p.route("**/api/upgrade/board*", go)
        p.route("**/api/upgrade/sport-lines*", go)
    return on


LIT = "[...document.querySelectorAll('#hub-sports [aria-pressed=true]')].map(b => b.dataset.id).join()"


@pytest.mark.parametrize("sport,name", [("lol", "LoL"), ("nfl", "NFL"), ("cs2", "CS2")])
def test_a_sport_without_lines_stays_and_says_so(phone, env, sport, name):
    p = phone(f"/#/board?sport={sport}", wait="#hub-empty:not([hidden]) .h-empty-title", setup=no_lines(sport))
    p.wait_for_function("/right now/.test(document.getElementById('hub-empty')?.textContent)", timeout=20000)
    p.wait_for_timeout(1500)
    assert p.locator("#hub-empty").inner_text().split("\n") == [f"No {name} lines right now", "Show all sports"]      # no start is held: no second line
    assert f"sport={sport}" in p.url and p.evaluate(LIT) == sport and p.title() == f"Prop Grader · {name}"
    assert p.locator("#hub-empty button").bounding_box()["height"] >= 44
    p.locator("#hub-empty [data-hub=sport]").click()
    p.wait_for_selector(ROW)
    assert p.evaluate(LIT) == "all" and "sport=" + sport not in p.url
    no_h_scroll(p)


def test_the_next_games_are_named_when_their_start_is_held(phone, env):
    from datetime import datetime, timedelta, timezone
    at = (datetime.now(timezone.utc) + timedelta(days=3)).replace(minute=0, second=0, microsecond=0)
    p = phone("/#/board?sport=lol", wait=None, setup=no_lines("lol", at.strftime("%Y-%m-%dT%H:%M:%SZ")))
    p.wait_for_function("/right now/.test(document.getElementById('hub-empty')?.textContent)", timeout=20000)
    want = p.evaluate("t => { const d = new Date(t); return d.toLocaleDateString([], {weekday: 'long'}) + ' ' + d.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}); }", at.isoformat())
    p.screenshot(path=SHOT.format("next-games")) if SHOT else None
    late, card = p.locator("#hub-sources p").bounding_box(), p.locator("#hub-empty").bounding_box()
    assert abs(late["x"] - card["x"]) <= 1 and abs(late["width"] - card["width"]) <= 1 and late["y"] + late["height"] <= card["y"], (late, card)      # the two boxes line up
    assert p.locator("#hub-empty .q-empty-note").inner_text() == f"Next LoL games: {want}" and p.evaluate(LIT) == "lol"


def test_a_plain_opening_still_goes_on_to_all(phone, env):
    p = phone("/", wait=ROW, setup=no_lines("cs2"))
    p.wait_for_function(f"({LIT}) === 'all'", timeout=20000)
    assert "sport=cs2" not in p.url


def test_my_sports_still_go_on_to_the_next_of_theirs(phone, env):
    keep = "try { localStorage.setItem('scout-my-sports', JSON.stringify({m: '%s', v: ['lol', 'nba'], at: Date.now()})); } catch (e) {}" % OWNER
    p = phone("/", wait=ROW, script=keep, setup=no_lines("lol"))
    p.wait_for_function(f"({LIT}) !== 'lol'", timeout=20000)
    assert "No LoL" not in p.locator("#hub-empty").text_content()


def test_a_sport_that_is_not_on_leaves_the_address_true(phone, env):
    p = phone("/#/board?sport=dota", wait=ROW)
    p.wait_for_timeout(500)
    assert p.evaluate(LIT) == "all" and "sport=dota" not in p.url


def test_without_the_mark_an_empty_sport_goes_to_all(phone, env, monkeypatch):
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "empty")
    p = phone("/#/board?sport=lol", wait=ROW, setup=no_lines("lol"))
    p.wait_for_function(f"({LIT}) === 'all'", timeout=20000)
    assert "sport=lol" not in p.url


# ------------------------------------------------------------------------------------------------ 2.7: small words, contrast, tap areas
@pytest.mark.parametrize("label,scope,want", [
    ("Kills on Maps 1+2", "maps1_2", "Kills"), ("MAPS 1-2 Kills", "maps1_2", "Kills"), ("MAP 1 Kills", "map1", "Kills"), ("Kills on Maps 1+2+3", "maps1_3", "Kills"),
    ("First Bloods in Map 1", "map1", "First Bloods"), ("Kills on Maps 1+2", "map1", "Kills on Maps 1+2"), ("Headshots", "maps1_2", "Headshots"), ("MAPS 1-2 Kills (Combo)", "maps1_2", "Kills (Combo)")])
def test_an_esports_stat_reads_without_its_maps(monkeypatch, label, scope, want):
    import workspace_newsports as ns
    o = {"sport": "valorant", "stat": "kills", "label": label, "scope": scope, "role": "Gamer", "match": "FUT @ EF", "team": "EF", "opponent": "FUT"}
    assert (ns._stat_label(o), ns._role(o), ns._event_label(o)) == (want, "", "FUT vs EF")
    assert ns._role({**o, "role": "Duelist"}) == "Duelist" and o["stat"] == "kills"
    other = {**o, "sport": "mlb", "role": "G"}                                                             # the other sports keep the feed's words
    assert (ns._stat_label(other), ns._role(other), ns._event_label(other)) == (label, "G", "FUT @ EF")
    monkeypatch.setenv("SCOUT_ESPORTS_WORDS", "0")
    assert (ns._stat_label(o), ns._role(o), ns._event_label(o)) == (label, "Gamer", "FUT @ EF")


CONTRAST = """s => { const rgb = c => c.match(/[\\d.]+/g).map(Number), lum = c => { const [r, g, b] = c.map(v => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  return [...document.querySelectorAll(s)].filter(e => e.getClientRects().length).map(e => { let bg = [255, 255, 255];
    for (let x = e; x; x = x.parentElement) { const c = rgb(getComputedStyle(x).backgroundColor); if (c.length === 3 || c[3] > .99) { bg = c.slice(0, 3); break; } }
    const a = lum(rgb(getComputedStyle(e).color).slice(0, 3)), b = lum(bg); return (Math.max(a, b) + .05) / (Math.min(a, b) + .05); }); }"""


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_counts_and_the_x_of_a_filter_are_read_easily(phone, nba, theme):
    p = phone("/#/board?sport=all", theme=theme)
    p.wait_for_function("document.querySelector('#hub-sports>button>span:not(.h-n-wait)')", timeout=20000)
    counts = p.evaluate(CONTRAST, "#hub-sports>button>span:not(.h-n-wait)")
    p.evaluate("(() => { const s = document.getElementById('hub-side'); s.value = 'over'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
    p.wait_for_selector("#hub-chips .h-chip b")
    x = p.evaluate(CONTRAST, "#hub-chips .h-chip b")
    assert counts and x and min(counts) >= 4.5 and min(x) >= 4.5, (counts, x)


@pytest.mark.parametrize("w,h", [(402, 778), (390, 763), (320, 568)])
def test_the_heads_five_controls_answer_just_outside_their_drawing(phone, nba, w, h):
    p = phone("/#/board?sport=nba", size={"width": w, "height": h})
    p.wait_for_selector("#hub-board-section .rx-book-list:not([hidden])")
    got = p.evaluate("""() => { const all = ['.rx-sport-list', '#hub-board-section>.rx-book-list', '.rx-actions>[data-rx=use-view]', '.pg-board-tools', '.rx-actions>[data-rx=filters]'].map(s => document.querySelector(s));
      return all.map(e => { const r = e.getBoundingClientRect(), x = r.left + r.width / 2, hit = (a, b) => e.contains(document.elementFromPoint(a, b));
        return {name: e.dataset.rx || e.className, tall: r.height, box: [r.left, r.top, r.right, r.bottom].join(), above: hit(x, r.top - 5), below: hit(x, r.bottom + 5), own: [[r.left + 1, r.top + r.height / 2], [r.right - 1, r.top + r.height / 2], [x, r.top + 1], [x, r.bottom - 1]].filter(q => !hit(...q)).map(q => { const o = document.elementFromPoint(...q); return q + ' ' + (o && (o.dataset.rx || o.className)); }).join()}; }); }""")
    assert len(got) == 5 and all(g["above"] and g["below"] and not g["own"] and g["tall"] <= 36 for g in got), json.dumps(got)


FACTS = """let kept; Object.defineProperty(window, 'ScoutResearch', {configurable: true, get: () => kept, set(v) { const make = v.create;
  kept = {...v, create(...a) { const o = make(...a), card = o.card; return {...o, card: r => ({...card(r), win: .614})}; }}; }});"""


def test_two_apps_are_apps_and_a_team_has_one_name(phone, env):
    def espn(p):                                                             # as live: the logo's own short name differs from the name on the card
        def go(r):
            a = r.fetch(headers={k: v for k, v in r.request.headers.items() if k != "if-none-match"})
            d = a.json()
            for x in d.get("records") or []:
                if x["player"]["team"] == "NYK":
                    x["player"]["team_abbr"] = "NY"
            r.fulfill(response=a, json=d)
        p.route("**/api/upgrade/board*", go)
    p = phone("/#/board?sport=nba", script=FACTS, setup=espn)
    p.wait_for_function("/ win/.test(document.getElementById('hub-rows').textContent)", timeout=20000)
    wins = p.evaluate("[...document.querySelectorAll('#hub-rows .pc-n small')].map(e => e.textContent).filter(t => / win$/.test(t))")
    assert "NYK win" in wins and "NY win" not in wins, wins
    said = p.evaluate("[...document.querySelectorAll('#hub-rows .pc-books strong')].map(e => e.textContent)")
    assert any(t.startswith("2 apps") for t in said) and not any(t.startswith("2 books") for t in said), said
    p.evaluate("[...document.querySelectorAll('#hub-rows tr[data-record]')].find(r => /^2 apps/.test(r.querySelector('.pc-books strong')?.textContent || '')).querySelector('.h-player').click()")
    p.wait_for_selector(".v3p-lines .bl header span", timeout=20000)
    assert p.locator(".v3p-lines .bl header span").first.inner_text() == "2 apps"                    # the card counts the same places


def test_the_card_and_the_board_know_the_same_apps():
    hub, card = ((Path(__file__).resolve().parent.parent / "web" / n).read_text(encoding="utf-8") for n in ("upgrade-hub.js", "v3/book-lines.js"))
    ids = lambda s: re.findall(r"'([a-z]+)'", s)
    pickem = ids(re.search(r"const PICKEM=\[(.*?)\]", hub).group(1))
    assert pickem + ids(re.search(r"const APP_IDS=new Set\(\[(.*?)\]\)", hub).group(1)) == ids(re.search(r"var APP_IDS = \[(.*?)\]", card).group(1))


# ------------------------------------------------------------------------------------------------ 2.1a: the next page
@pytest.mark.parametrize("w,h", [(402, 778), (320, 568)])
def test_the_next_page_opens_with_the_head_in_view(phone, env, w, h):
    many(env)
    p = phone(size={"width": w, "height": h})
    for step in (1, -1):
        first = p.locator(ROW).first.get_attribute("data-record")
        p.evaluate("(() => { const c = document.getElementById('hub-center'); c.scrollTop = c.scrollHeight; })()")
        p.evaluate(f"document.querySelector('#hub-pagination [data-hub=page][data-id=\"{step}\"]').click()")
        p.wait_for_function("k => document.querySelector('#hub-rows>tr[data-record]').dataset.record !== k", arg=first)
        still(p, 400)
        seen = p.evaluate(f"""() => {{ const c = document.getElementById('hub-center').getBoundingClientRect(), s = document.querySelector('#hub-board-section .rx-sport-list').getBoundingClientRect(),
          r = document.querySelector('{ROW}').getBoundingClientRect(); return [s.top - c.top, r.top - c.top, c.height]; }}""")
        assert seen[0] >= 0 and 0 < seen[1] < seen[2] - 120, seen


def test_the_keyboard_goes_on_at_the_next_pages_first_card(phone, env):
    many(env)
    p = phone(touch=False)
    p.locator('#hub-pagination [data-hub=page][data-id="1"]').focus()
    p.keyboard.press("Shift+Tab")
    p.keyboard.press("Tab")
    p.keyboard.press("Enter")
    p.wait_for_function("document.querySelector('#hub-pagination span').textContent.startsWith('1–') === false")
    still(p, 400)
    assert p.evaluate(f"document.activeElement === document.querySelector('{ROW} .h-player')"), p.evaluate("document.activeElement.outerHTML.slice(0, 200)")
    assert p.evaluate("document.getElementById('hub-center').scrollTop") == 0                                     # and the head is still in view


def test_without_the_mark_the_next_page_starts_at_its_rows(phone, env, monkeypatch):
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "more")
    many(env)
    p = phone()
    p.evaluate("document.querySelector('#hub-pagination [data-hub=page][data-id=\"1\"]').click()")
    still(p, 400)
    assert p.evaluate("document.getElementById('hub-center').scrollTop") > 40


# ------------------------------------------------------------------------------------------------ 2.8: Share
def share_button(phone, **kw):
    p = phone("/#/board?sport=nba", **kw)
    p.locator(f"{ROW} .h-player").first.click()
    p.wait_for_selector("#hub-detail .h-share", timeout=20000)
    return p, p.locator("#hub-detail .h-share")


def test_share_opens_the_phones_sheet(phone, env):
    p, b = share_button(phone, script=SHEET)
    assert b.get_attribute("aria-label").startswith("Share ") and b.get_attribute("title") == "Share"
    b.click()
    p.wait_for_function("window.__shared.length === 1")
    got = p.evaluate("window.__shared[0]")
    assert re.fullmatch(r"[\w .'-]+, (Over|Under) \d+(\.\d)? [A-Z][\w +-]*", got["title"]), got
    assert got["url"].startswith(env.url + "/?") and "sport=nba" in got["url"] and "line=" in got["url"] and set(got) == {"title", "url"}
    p.evaluate("window.__sheet = 'AbortError'")                              # the member closes it: nothing is said, nothing is copied
    b.click()
    p.wait_for_function("window.__shared.length === 2")
    p.wait_for_timeout(300)
    assert p.evaluate("window.__copied.length") == 0 and "copied" not in p.evaluate(TOAST).lower()
    p.evaluate("window.__sheet = 'NotAllowedError'")                         # the sheet is refused: the link is copied
    b.click()
    p.wait_for_function("window.__copied.length === 1")
    assert p.evaluate("window.__copied[0]") == got["url"]


def test_a_second_tap_while_the_sheet_comes_up_copies_nothing(phone, env):
    p, b = share_button(phone, script="""window.__open = 0; window.__refused = 0; window.__shared = []; navigator.share = d => { if (window.__open) { window.__refused++;
      return Promise.reject(new DOMException('x', 'InvalidStateError')); } window.__open = 1; window.__shared.push(d); return new Promise(() => {}); };""")
    b.evaluate("b => { b.click(); b.click(); }")
    p.wait_for_function("window.__refused === 1")
    p.wait_for_timeout(300)
    assert p.evaluate("[window.__shared.length, window.__copied.length]") == [1, 0] and "copied" not in p.evaluate(TOAST).lower()
    p.wait_for_timeout(3000)                                                  # a phone that still says so later has no sheet up: the link is copied
    b.click()
    p.wait_for_function("window.__copied.length === 1")


@pytest.mark.parametrize("how", ["no sheet", "a computer", "switched off"])
def test_share_copies_the_link_where_there_is_no_sheet(phone, env, monkeypatch, how):
    if how == "switched off":
        monkeypatch.setenv("SCOUT_LAUNCH_OFF", "share")
    p, b = share_button(phone, script="navigator.share = undefined;" if how == "no sheet" else SHEET, touch=how != "a computer")
    assert b.get_attribute("aria-label").startswith("Copy a link to ")
    b.click()
    p.wait_for_function("/Link copied/.test(document.getElementById('u-toast').textContent)")
    assert len(p.evaluate("window.__copied")) == 1 and not p.evaluate("window.__shared || []")


# ------------------------------------------------------------------------------------------------ 2.9: Ask
EMOJI = "s => /\\p{Extended_Pictographic}/u.test(document.querySelector(s).textContent)"
ANSWER = "document.querySelector('#hub-ask-out').textContent"


def ask_tab(phone, monkeypatch, persona="1", **kw):
    monkeypatch.setenv("SCOUT_GENIE", "1")
    monkeypatch.setenv("SCOUT_GENIE_PERSONA", persona)
    p = phone(**kw)
    p.locator(f"{ROW} .h-player").first.click()
    p.wait_for_selector("#hub-detail [data-hub=card-tab][data-id=ask]", state="attached", timeout=20000)
    p.evaluate("document.querySelector('#hub-detail [data-hub=card-tab][data-id=ask]').click()")
    p.wait_for_selector("#hub-ask")
    return p


def ask(p, words):
    p.locator("#hub-ask-q").fill(words)
    p.evaluate("document.querySelector('#hub-ask [type=submit]').click()")
    p.wait_for_function(f"{ANSWER} && !/Checking/.test({ANSWER})", timeout=20000)
    return p.evaluate(ANSWER)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_ask_tab_is_plain_and_its_questions_are_quiet(phone, env, monkeypatch, theme):
    p = ask_tab(phone, monkeypatch, theme=theme)
    text = p.locator("#hub-ask").evaluate("e => e.closest('#hub-card-body').textContent")
    assert "wish" not in text.lower() and "Ask Genie" in text and not p.evaluate(EMOJI, "#hub-card-body")
    q = p.locator("#hub-ask-q")
    assert q.get_attribute("placeholder") == q.get_attribute("aria-label") == "Ask about this line, team, or board"
    chips = p.locator("#hub-ask .h-ask-sugg button")
    assert chips.all_inner_texts() == ["Grader’s pick", "Past results", "Best on team", "Head-to-head", "Better line", "Top on board", "Projection"]
    for i in range(7):
        assert chips.nth(i).bounding_box()["height"] >= 44
    assert min(p.evaluate(CONTRAST, "#hub-ask .h-ask-sugg button")) >= 4.5
    blue = p.evaluate("getComputedStyle(document.querySelector('#hub-ask [type=submit]')).backgroundColor")
    assert p.evaluate("getComputedStyle(document.querySelector('#hub-ask .h-ask-sugg button')).backgroundColor") != blue
    said, help_ = ask(p, "What is the projection?"), ask(p, "zzz")
    assert "projected" in said and "forecast, past results, or another line?" in help_
    assert not p.evaluate(EMOJI, "#hub-card-body")
    no_h_scroll(p)


def test_the_answers_are_the_ones_without_the_mark(phone, env, monkeypatch):
    new = ask(ask_tab(phone, monkeypatch), "What is the projection?")
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "ask")
    p = ask_tab(phone, monkeypatch)
    assert "Make a wish about this line" in p.locator("#hub-ask").inner_text()
    p.locator("#hub-ask-q").fill("What is the projection?")
    old = ask(p, "What is the projection?")
    # Plain answers now lead with a sentence and show the projection again on
    # the chart. Match the actual projected value, never the map or the line.
    value = re.search(r"projected for (\d+(?:\.\d+)?)\s", new).group(1)
    saved = re.search(r"saved projection of (\d+(?:\.\d+)?)\s", old).group(1)
    assert saved == value
    assert "Grader forecast" + value + "projected" in new and "lamp" not in new.lower()
