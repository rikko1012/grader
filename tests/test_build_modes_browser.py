"""bm-1 in a real browser against the real Handler with fixture data only (v3 pages), at 390x844 and desktop: the build buttons, each
build, keyboard use, a saved batch and its build, the entry points on a card and on a slip pick, and the flag off = today's page.
Every request that leaves this machine is refused. BM_SHOTS=<folder> keeps a screenshot per state."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import server
import workspace_api
import workspace_build_modes as bm
from tests.slip_modes_fixture import table_doc
from tests.test_autobuild_saved_status_browser import iso, reopen, save_studio, state
from tests.test_build_modes_api import board
from tests.test_slip_modes import BANNED
from tests.test_ui_v3_browser import DESK, PHONE, v3_page
from tests.test_upgrade_browser import browser, context, env, no_h_scroll  # noqa: F401

SHOTS = Path(os.environ.get("BM_SHOTS") or "")
WIDE = {"width": 1440, "height": 900}
SIZES = pytest.mark.parametrize("size", [PHONE, WIDE], ids=["390", "1440"])


def shot(p, name, full=False):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(350)
        p.screenshot(path=str(SHOTS / f"{name}-{p.viewport_size['width']}.png"), full_page=full)


@pytest.fixture
def fx(env, monkeypatch, tmp_path):                       # noqa: F811
    f = tmp_path / "corr.json"
    f.write_text(json.dumps(table_doc()))
    monkeypatch.setattr(bm, "TABLE_PATH", f)
    monkeypatch.setattr(workspace_api, "GEN_PER_MIN", 10000)
    data = getattr(env, "fx", None) or env
    data.rows[:] = board()
    data.seed()
    server._GB.clear()
    server._RESULTS.clear()
    workspace_api.reset()
    return env


def studio(browser, fx, monkeypatch, size, theme="dark"):          # noqa: F811
    c, p = v3_page(browser, fx, monkeypatch, "slips", size, theme)
    c.route("**/*", lambda r: r.fallback() if r.request.url.startswith((fx.url, "data:", "blob:")) else r.abort())
    p.goto(fx.url + "/#/slips?tab=build")
    p.wait_for_selector('[role=tab][data-hub=studio-tab][data-id=build][aria-selected=true]')
    for s in ("lol", "nba", "nfl"):
        x = p.locator(f"#hub-generation-sports input[value={s}]")
        if x.count() and x.is_checked():
            x.uncheck()
    pick(p, "slips", 4)
    return c, p


def pick(p, what, v):
    p.evaluate("([id,v])=>{const s=document.getElementById(id);s.value=String(v);s.dispatchEvent(new Event('change',{bubbles:true}))}", [f"hub-generation-{what}", v])


def done(p, act):
    """act(), then the batch that act asked for (the status is empty while a build runs)."""
    p.evaluate("()=>{document.querySelector('#hub-generation-status').textContent='';}")
    act()
    p.wait_for_function(
        "!document.querySelector('#hub-generate').disabled && /\\w/.test(document.querySelector('#hub-generation-status').textContent)", timeout=30000)
    return p.locator("#hub-generation-status").inner_text()


def pressed(p):
    return p.locator(".bm-b[aria-pressed=true]").evaluate_all("els=>els.map(e=>e.dataset.id)")


def button(p, mode):
    return p.locator(f".bm-b[data-id={mode}]")


def names(p):
    return p.locator("#hub-generated .h-generated-card").evaluate_all("cs=>cs.map(c=>[...c.querySelectorAll('li strong')].map(x=>x.textContent))")


def saved(p, mode):
    for _ in range(60):
        st = state(p).get("studio") or {}
        if (st.get("options") or {}).get("mode") == mode:
            return st
        p.wait_for_timeout(100)
    pytest.fail("batch not saved with its build")


@SIZES
def test_the_buttons_and_a_correlated_batch(browser, fx, monkeypatch, size):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, size)
    try:
        assert p.locator(".bm-b").evaluate_all("e=>e.map(x=>x.dataset.id)") == ["corr", "top", "game", "around", "soon", "watch", "mixed"]
        assert pressed(p) == ["top"] and p.locator(".bm-b small").count() == 7
        box = p.locator(".bm-b").evaluate_all("e=>e.map(x=>{const r=x.getBoundingClientRect();return [r.width,r.height,x.scrollWidth-x.clientWidth]})")
        assert all(w >= 44 and h >= 44 and over <= 1 for w, h, over in box)
        assert p.evaluate("()=>{const a=document.querySelector('#hub-build-modes').getBoundingClientRect(),b=document.querySelector('.sb-bcols').getBoundingClientRect();return a.bottom<=b.top}")
        assert p.locator(".sb-seg").count() >= 8 and not p.locator(".bm .sb-seg").count()       # the settings underneath are unchanged
        no_h_scroll(p)
        button(p, "corr").scroll_into_view_if_needed()
        shot(p, "after-buttons")
        assert p.locator("#hub-generation-book").input_value() == "prizepicks"
        pick(p, "count", 3)
        text = done(p, lambda: button(p, "corr").click())
        assert text.startswith("4 of 4 slips generated and rechecked"), text
        assert pressed(p) == ["corr"] and p.locator("#hub-generation-book").input_value() == "underdog"
        assert "Platform is now Underdog" in p.locator("#hub-build-note").inner_text()
        cards = p.locator("#hub-generated .h-generated-card")
        assert cards.count() == 4
        for i in range(4):
            t = cards.nth(i).inner_text()
            assert "Why these go together" in t and "tend to" in t and "The app sets the payout for same-game picks" in t and "No all-hit chance" in t
            assert "payout 3" not in t.lower() and "All-hit payout" not in t and not BANNED.search(t.replace("No all-hit chance", "")), t
        assert "Correlated" in p.locator("#hub-generated .h-batch-head").inner_text()
        no_h_scroll(p)
        shot(p, "after-correlated")
        cards.first.evaluate("e=>e.scrollIntoView({block:'start'})")
        shot(p, "after-correlated-slip")
        assert "Same-game picks" in p.locator(".sb-rail .sb-sum").text_content() and "One per match" not in p.locator(".sb-rail .sb-sum").text_content()
        batch = saved(p, "corr")
        assert batch["slips"][0]["pairs"] and batch["slips"][0]["payout_note"]
        # a generated slip still opens in My slip, with its recheck
        p.locator("#hub-generated [data-hub=use-generated]").first.click()
        p.wait_for_selector("#hub-studio-body .u-leg")
        assert p.locator("#hub-studio-body .u-leg").count() == 3
        # Age the saved fixture so we can use the real fresh-batch control.
        now = datetime.now(timezone.utc)
        batch["built_at"] = iso(now - timedelta(hours=6))
        for slip in batch["slips"]:
            for leg in slip["legs"]:
                leg["start_utc"] = iso(now - timedelta(hours=5))
        save_studio(p, batch)
        reopen(p, fx)
        assert "Correlated" in p.locator("#hub-generated .h-batch-head").text_content() and pressed(p) == ["top"]
        done(p, lambda: p.locator("#hub-generated .h-batch-status [data-hub=fresh-batch]").click())
        assert pressed(p) == ["corr"] and p.locator(".bm-pairs").count() == 4
        assert not p.errors, p.errors
    finally:
        c.close()


@SIZES
def test_one_game_soon_watch_around_and_top(browser, fx, monkeypatch, size):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, size)
    try:
        button(p, "game").click()
        p.wait_for_selector("#hub-build-panel [data-hub=build-game]")
        assert p.locator("#hub-build-panel [data-hub=build-game]").count() == 4 and "up to 6 picks" in p.locator("#hub-build-panel").inner_text()
        assert button(p, "game").get_attribute("aria-expanded") == "true" and button(p, "around").get_attribute("aria-expanded") == "false"
        shot(p, "after-one-game")
        done(p, lambda: p.locator("#hub-build-panel [data-hub=build-game]").nth(1).click())
        assert pressed(p) == ["game"] and len(names(p)) == 4 and all(n.startswith("plr1") for s in names(p) for n in s)
        text = done(p, lambda: button(p, "soon").click())
        assert pressed(p) == ["soon"] and p.locator(".bm-seg [aria-pressed=true]").inner_text() == "3 hours", text
        assert all(n[:4] in ("plr0", "plr1") for s in names(p) for n in s)
        text = done(p, lambda: p.locator(".bm-seg [data-id='1']").click())
        assert "1 match" in text and p.locator("#hub-generation-why [data-id='window:3']").count() == 1, text
        shot(p, "after-soon-short")
        done(p, lambda: p.locator("#hub-generation-why [data-id='window:3']").click())
        assert p.locator(".bm-seg [aria-pressed=true]").inner_text() == "3 hours" and len(names(p)) == 4
        button(p, "watch").click()
        assert "not starred any players" in p.locator("#hub-build-note").inner_text()
        # build around a pick: search
        button(p, "around").click()
        p.locator("#hub-build-q").fill("plr20")
        p.wait_for_selector("#hub-build-hits [data-hub=build-around]")
        shot(p, "after-around")
        done(p, lambda: p.locator("#hub-build-hits [data-hub=build-around]").first.click())
        assert pressed(p) == ["around"] and len(names(p)) == 4 and all("plr20x" in s for s in names(p))
        assert "Built around plr20x Over" in p.locator("#hub-generated .h-batch-why").first.inner_text()
        saved(p, "around")
        text = done(p, lambda: button(p, "top").click())
        assert pressed(p) == ["top"] and "mode" not in state(p)["studio"]["options"] or p.wait_for_timeout(500) is None
        assert p.locator("#hub-build-panel").is_hidden()
        text = done(p, lambda: button(p, "mixed").click())                    # one sport ticked: the server says what is missing
        assert "at least two sports" in text and p.locator("#hub-generation-mix").input_value() == "mixed"
        done(p, lambda: button(p, "top").click())
        assert p.locator("#hub-generation-mix").input_value() == "any"
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()


@SIZES
def test_build_around_from_a_card_and_a_slip_pick_and_the_watchlist(browser, fx, monkeypatch, size):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, size)
    try:
        p.goto(fx.url + "/#/board?sport=cs2")
        row = p.locator("#hub-rows tr.h-row", has_text="plr30x").first
        row.wait_for()
        row.click()
        p.wait_for_selector("#hub-detail [data-hub=build-around], #hub-card [data-hub=build-around]")
        b = p.locator("#hub-card [data-hub=build-around]").first
        assert b.inner_text() == "Build around this"
        # The card can repaint as its prices arrive. Wait for the current
        # visible and actionable control instead of holding its old element.
        b.click(trial=True)
        shot(p, "after-card-button")
        done(p, lambda: b.click())
        assert len(names(p)) >= 1 and all("plr30x" in s for s in names(p)) and pressed(p) == ["around"]
        p.locator("#hub-generated [data-hub=use-generated]").first.click()
        p.wait_for_selector("#hub-studio-body .u-leg [data-hub=build-around]")
        shot(p, "after-slip-pick")
        name = p.locator("#hub-studio-body .u-leg-name").last.inner_text()
        done(p, lambda: p.locator("#hub-studio-body .u-leg [data-hub=build-around]").last.click())
        assert all(any(n in name for n in s) for s in names(p))
        # watch two players on the board, then build straight away
        p.evaluate("()=>location.hash='#/board?sport=cs2'")
        for n in ("plr00x", "plr10x"):
            r = p.locator("#hub-rows tr.h-row", has_text=n).first
            r.wait_for()
            p.evaluate("id=>document.querySelector('#u-hub').insertAdjacentHTML('beforeend','<button class=t-star data-hub=watch data-id=\"'+id+'\">x</button>')", r.get_attribute("data-record"))
            p.locator(".t-star").last.dispatch_event("click")
        p.evaluate("()=>{document.querySelectorAll('.t-star').forEach(x=>x.remove());location.hash='#/slips?tab=build'}")
        p.wait_for_selector(".bm-b[data-id=watch]")
        done(p, lambda: button(p, "watch").click())
        assert names(p) and {n for s in names(p) for n in s} == {"plr00x", "plr10x"}, p.locator("#hub-generation-status").inner_text()
        assert "plr" not in json.dumps(saved(p, "watch")["options"])
        assert not p.errors, p.errors
    finally:
        c.close()


def test_keyboard_and_screen_reader(browser, fx, monkeypatch):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        assert p.get_by_role("group", name="One tap to build").count() == 1
        button(p, "corr").focus()
        p.keyboard.press("Tab")
        assert p.evaluate("document.activeElement.dataset.id") == "top"
        assert p.evaluate("getComputedStyle(document.activeElement).outlineStyle") == "solid"
        p.keyboard.press("Shift+Tab")
        done(p, lambda: p.keyboard.press("Enter"))
        assert pressed(p) == ["corr"] and p.evaluate("document.activeElement.dataset.id") == "corr"
        assert p.locator("#hub-build-note").get_attribute("role") == "status"
    finally:
        c.close()


def test_a_build_never_becomes_another_one(browser, fx, monkeypatch):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        done(p, lambda: button(p, "corr").click())
        kept = names(p)
        pick(p, "book", "prizepicks")
        assert "built on Underdog" in p.locator("#hub-build-note").inner_text() and pressed(p) == ["corr"]
        assert "Choose Underdog" in done(p, lambda: p.locator("#hub-generate").click()) and names(p) == kept
        monkeypatch.setenv("SCOUT_BUILD_MODES", "0")                            # switched off while the page is open
        text = done(p, lambda: button(p, "corr").click())
        assert "not available right now" in text and names(p) == kept
        saved(p, "corr")
        reopen(p, fx)                                                            # the page without the builds: a saved Correlated batch
        assert not p.locator("#hub-build-modes").count()
        p.evaluate("()=>(document.querySelector('#hub-generated').insertAdjacentHTML('beforeend','<button id=t-fresh data-hub=\"fresh-batch\">x</button>'),document.querySelector('#t-fresh').click())")
        assert "nothing was built" in p.locator("#hub-generation-status").inner_text()
        assert not p.errors, p.errors
    finally:
        c.close()


@SIZES
def test_flag_off_and_no_table(browser, fx, monkeypatch, size, tmp_path):          # noqa: F811
    monkeypatch.setenv("SCOUT_BUILD_MODES", "0")
    c, p = studio(browser, fx, monkeypatch, size)
    try:
        assert not p.locator("[class^=bm]").count() and not p.locator("[data-hub=build-around]").count()
        shot(p, "before-page")
        assert done(p, lambda: p.locator("#hub-generate").click()).startswith("4 of 4 slips")
        assert "mode" not in state(p).get("studio", {}).get("options", {}) and not p.errors
        shot(p, "before-batch")
    finally:
        c.close()
    monkeypatch.delenv("SCOUT_BUILD_MODES")
    monkeypatch.setattr(bm, "TABLE_PATH", tmp_path / "none.json")
    c, p = studio(browser, fx, monkeypatch, size)
    try:
        assert p.locator(".bm-b").evaluate_all("e=>e.map(x=>x.dataset.id)") == ["top", "around", "soon", "watch", "mixed"]
        no_h_scroll(p)
        shot(p, "after-no-table")
        assert done(p, lambda: button(p, "top").click()).startswith("4 of 4 slips") and not p.errors
    finally:
        c.close()


def test_light_theme(browser, fx, monkeypatch):          # noqa: F811
    for size in (PHONE, WIDE):
        c, p = studio(browser, fx, monkeypatch, size, "light")
        try:
            button(p, "corr").scroll_into_view_if_needed()
            shot(p, "after-buttons-light")
            assert not p.errors
        finally:
            c.close()


@SIZES
def test_the_correlated_tap_moves_to_the_app_that_has_linked_picks(browser, fx, monkeypatch, size):          # noqa: F811
    """CS2 and NFL ticked on PrizePicks, as the page opens: PrizePicks has no linked NFL picks, Underdog has CS2 ones."""
    c, p = studio(browser, fx, monkeypatch, size)
    try:
        p.locator("#hub-generation-sports input[value=nfl]").evaluate("e=>{e.checked=true;e.dispatchEvent(new Event('change',{bubbles:true}))}")
        pick(p, "book", "prizepicks")
        said = done(p, lambda: p.locator("#hub-generate").click())                                      # Top picks first: stays on PrizePicks
        assert p.locator("#hub-generation-book").input_value() == "prizepicks", said
        button(p, "corr").click()
        p.wait_for_function("document.querySelector('#hub-generation-book').value==='underdog' && !document.querySelector('#hub-generate').disabled && /4 of 4/.test(document.querySelector('#hub-generation-status').textContent)", timeout=30000)
        assert p.locator("#hub-build-note").inner_text() == "Platform is now Underdog: PrizePicks has no linked picks for your sports right now."
        assert pressed(p) == ["corr"] and p.locator(".bm-pairs").count() == 4
        # Generate slips on PrizePicks again never moves: it names Underdog and offers it
        pick(p, "book", "prizepicks")
        said = done(p, lambda: p.locator("#hub-generate").click())
        assert "choose Underdog under Platform" in said and p.locator("#hub-generation-book").input_value() == "prizepicks"
        shot(p, "after-other-app")
        done(p, lambda: p.locator("[data-hub=gen-fix][data-id='platform:underdog']").click())
        assert p.locator("#hub-generation-book").input_value() == "underdog"
        no_h_scroll(p)
    finally:
        c.close()
