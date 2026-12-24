"""Auto-build page bugs 2026-12-17 (owner: "Fix all auto-build bugs"), one check per bug found, in a real browser on fixture data."""
import re
import time

import pytest

import server
import workspace_api
from tests.test_autobuild_saved_status_browser import reopen, state
from tests.test_build_modes_browser import WIDE, button, done, fx, names, pick, pressed, saved, studio  # noqa: F401
from tests.test_ui_v3_browser import PHONE, v3_page
from tests.test_upgrade_browser import browser, context, env, no_h_scroll  # noqa: F401

SIZES = pytest.mark.parametrize("size", [PHONE, WIDE], ids=["390", "1440"])
STATUS = "#hub-generation-status"
SETTLED = "!document.querySelector('#hub-generate').disabled && /\\w/.test(document.querySelector('#hub-generation-status').textContent)"


def sent(p):
    out = []
    p.on("request", lambda r: out.append(r.url.split("/api/upgrade/")[1]) if "/api/upgrade/generate?" in r.url else None)
    return out


def val(p, what):
    return p.locator(f"#hub-generation-{what}").input_value()


def fixes(p, box="#hub-generation-why"):
    return p.locator(box + " .h-gen-act").evaluate_all("e=>e.map(x=>x.dataset.id)")


def tick(p, sport, on=True):
    p.locator(f"#hub-generation-sports input[value={sport}]").evaluate("(e,on)=>{e.checked=on;e.dispatchEvent(new Event('change',{bubbles:true}))}", on)


def fresh_tap(p):
    p.evaluate("()=>{document.querySelector('#hub-generated').insertAdjacentHTML('beforeend','<button class=t-fresh data-hub=\"fresh-batch\">x</button>');[...document.querySelectorAll('.t-fresh')].pop().click()}")


def star(p, name):
    p.evaluate("()=>location.hash='#/board?sport=cs2'")
    r = p.locator("#hub-rows tr.h-row", has_text=name).first
    r.wait_for()
    p.evaluate("id=>document.querySelector('#u-hub').insertAdjacentHTML('beforeend','<button class=t-star data-hub=watch data-id=\"'+id+'\">x</button>')", r.get_attribute("data-record"))
    p.locator(".t-star").last.dispatch_event("click")
    p.evaluate("()=>{document.querySelectorAll('.t-star').forEach(x=>x.remove());location.hash='#/slips?tab=build'}")
    p.wait_for_selector(".bm-b[data-id=watch]")


def slow(p, what, seconds):
    def go(r):
        time.sleep(seconds)
        r.fallback()
    p.route(what, go)


@SIZES
def test_build_around_from_a_card_ends_on_the_new_slips(browser, fx, monkeypatch, size):          # noqa: F811
    c, p = v3_page(browser, fx, monkeypatch, "slips", size, "dark")
    try:
        p.wait_for_selector('[data-hub=studio-tab][data-id=build][aria-selected=true]')               # opened by the page, not by a tap
        p.goto(fx.url + "/#/board?sport=cs2")
        row = p.locator("#hub-rows tr.h-row", has_text="plr30x").first
        row.wait_for()
        row.click()
        p.locator("#hub-card [data-hub=detail-add]").first.click()
        p.wait_for_timeout(300)
        done(p, lambda: p.locator("#hub-card [data-hub=build-around]").first.click())
        p.wait_for_timeout(400)
        assert p.locator('[data-hub=studio-tab][aria-selected=true]').get_attribute("data-id") == "build" and p.locator("#hub-generated").is_visible()
    finally:
        c.close()


def test_a_saved_batchs_buttons_change_that_batch(browser, fx, monkeypatch):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        for k, v in (("book", "underdog"), ("count", 4), ("repeats", "players"), ("slips", 12)):
            pick(p, k, v)
        done(p, lambda: button(p, "corr").click())
        saved(p, "corr")
        reopen(p, fx)
        p.wait_for_timeout(600)
        got = sent(p)
        done(p, lambda: p.locator("#hub-generated [data-id='size:3']").first.evaluate("e=>e.click()"))
        assert all(x in got[0] for x in ("platform=underdog", "mode=corr", "picks=3", "slips=12", "repeats=players", "sports=cs2&")), got
        assert pressed(p) == ["corr"] and not p.errors
    finally:
        c.close()


def test_the_summary_card_after_a_reload_and_every_reuse_rule(browser, fx, monkeypatch):          # noqa: F811
    monkeypatch.setenv("SCOUT_GEN_ALL_SPORTS", "0")          # gen-1 offers standard lines only; Any lines is the page with the switch off
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        for k, v in (("lines", "all"), ("awphs", "allow"), ("repeats", "players")):
            pick(p, k, v)
        p.wait_for_timeout(100)
        card = p.locator(".sb-rail .sb-sum")
        assert "No repeat players" in card.inner_text()
        done(p, lambda: p.locator("#hub-generate").click())
        p.wait_for_timeout(600)
        reopen(p, fx)
        p.wait_for_function("document.querySelector('#hub-generation-lines').value==='all'")
        p.wait_for_timeout(300)
        assert "No goblins" not in card.inner_text() and "AWPer" not in card.inner_text()
    finally:
        c.close()


CONTRAST = """([sel,bgsel])=>{const L=c=>{const v=c.match(/[\\d.]+/g).slice(0,3).map(x=>{x/=255;return x<=.03928?x/12.92:((x+.055)/1.055)**2.4});return .2126*v[0]+.7152*v[1]+.0722*v[2]};
 const e=document.querySelector(sel),b=document.querySelector(bgsel),x=L(getComputedStyle(e).color),y=L(getComputedStyle(b).backgroundColor);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)}"""


@SIZES
def test_light_theme_lists_are_readable(browser, fx, monkeypatch, size):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, size, "light")
    try:
        button(p, "game").click()
        p.wait_for_selector("[data-hub=build-game]")
        g = "[data-hub=build-game]"
        for act in (lambda: None, lambda: p.locator(g).first.hover()):
            act()
            p.wait_for_timeout(250)
            assert p.evaluate(CONTRAST, [g + " small", g]) >= 4.5 and p.evaluate(CONTRAST, [g + " b", g]) >= 4.5
        button(p, "around").click()
        assert p.evaluate(CONTRAST, ["#hub-build-q", "#hub-build-q"]) >= 4.5
        button(p, "soon").hover()
        p.wait_for_timeout(250)
        light = p.evaluate("()=>getComputedStyle(document.querySelector('.bm-b[data-id=soon]')).backgroundColor")
        assert min(int(x) for x in re.findall(r"\d+", light)[:3]) > 200, light
        no_h_scroll(p)
    finally:
        c.close()


def test_the_phone_shows_the_whole_reason(browser, fx, monkeypatch):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, PHONE)
    try:
        text = done(p, lambda: button(p, "mixed").click())
        assert p.locator("#hub-generation-why .h-elig-short").inner_text() == text and p.locator("#hub-generation-why .h-elig-short").is_visible()
        for k, v in (("count", 6), ("slips", 12), ("repeats", "players")):
            pick(p, k, v)
        assert p.locator(STATUS).text_content() == ""                                     # a changed setting clears the last result
        text = done(p, lambda: button(p, "soon").click())
        box = p.locator("#hub-generation-why .h-elig-short, #hub-generated .h-elig-short").first
        assert box.inner_text() in text and box.is_visible() and p.evaluate("e=>e.scrollWidth<=e.clientWidth+1", box.element_handle())
        assert "Starting soon" in p.locator(".sb-rail .sb-big").text_content()
    finally:
        c.close()


def test_mixed_sports_gives_the_members_own_mix_back(browser, fx, monkeypatch):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        for s in ("nba", "nfl"):
            tick(p, s)
        pick(p, "book", "prizepicks")
        done(p, lambda: button(p, "mixed").click())
        done(p, lambda: button(p, "top").click())
        assert val(p, "mix") == "any"
        pick(p, "mix", "single")
        done(p, lambda: button(p, "mixed").click())
        pick(p, "book", "underdog")
        done(p, lambda: button(p, "top").click())
        assert val(p, "mix") == "single"
        pick(p, "book", "prizepicks")
        pick(p, "mix", "any")
        said = done(p, lambda: button(p, "mixed").click())
        if "generated" in said:
            done(p, lambda: fresh_tap(p))
            done(p, lambda: button(p, "top").click())
            assert val(p, "mix") == "any"
    finally:
        c.close()


def test_only_fixes_that_can_work_and_no_leans_to_build_around(browser, fx, monkeypatch):          # noqa: F811
    data = getattr(fx, "fx", None) or fx
    data.by("plr23x", "prizepicks").update(grade="LEAN", model_grade="LEAN", p=0.52, units=0.0)
    server._GB.clear()
    workspace_api.reset()
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        star(p, "plr00x")
        pick(p, "count", 4)
        pick(p, "repeats", "none")
        text = done(p, lambda: button(p, "watch").click())
        assert "fewer" not in text and "right now" not in text and not [x for x in fixes(p) if x.startswith(("size", "repeats"))], (text, fixes(p))
        button(p, "around").click()
        p.locator("#hub-build-q").fill("plr23")
        p.wait_for_timeout(500)
        assert "Lean" not in " ".join(p.locator("#hub-build-hits button").all_inner_texts()) and not p.locator("#hub-build-hits button", has_text="PrizePicks").count()
        # a pick on the other app: said on the change, and one tap goes back
        p.locator("#hub-build-q").fill("plr20")
        h = p.locator("#hub-build-hits button", has_text="Underdog").first
        h.wait_for()
        h.focus()
        done(p, lambda: p.keyboard.press("Enter"))
        assert p.evaluate("document.activeElement.dataset.id") == "around"
        pick(p, "book", "prizepicks")
        assert "That pick is on Underdog" in p.locator("#hub-build-note").inner_text()
        done(p, lambda: p.locator("#hub-generate").click())
        assert fixes(p) == ["platform:underdog", "mode:around", "mode:top"]
        done(p, lambda: p.locator("#hub-generation-why [data-id='platform:underdog']").click())
        assert all("plr20x" in s for s in names(p)) and val(p, "book") == "underdog"
    finally:
        c.close()


def test_the_watchlist_waits_for_the_account_and_a_late_one_never_replaces_a_new_batch(browser, fx, monkeypatch):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        star(p, "plr00x")
        star(p, "plr10x")
        pick(p, "book", "underdog")
        done(p, lambda: button(p, "corr").click())
        saved(p, "corr")
        slow(p, "**/api/upgrade/state", 1.5)
        p.reload()
        p.wait_for_selector(".bm-b")
        for s in ("nba", "nfl", "lol"):
            if p.locator(f"#hub-generation-sports input[value={s}]").count():
                tick(p, s, False)
        button(p, "watch").click()
        assert "not starred" not in p.locator("#hub-build-note").inner_text()
        p.wait_for_function(SETTLED, timeout=30000)
        assert {n for s in names(p) for n in s} == {"plr00x", "plr10x"}
        p.reload()
        p.wait_for_selector(".bm-b")
        for s in ("nba", "nfl", "lol"):
            if p.locator(f"#hub-generation-sports input[value={s}]").count():
                tick(p, s, False)
        pick(p, "slips", 1)
        done(p, lambda: button(p, "top").click())
        p.wait_for_timeout(4000)
        assert p.locator("#hub-generated .h-batch-head h2").inner_text() == "1 separate slip"
        assert "1 of 1 slip generated" in p.locator(STATUS).inner_text() and len(state(p)["studio"]["slips"]) == 1
    finally:
        c.close()


def test_plain_words_for_a_dropped_connection_and_the_limit(browser, fx, monkeypatch):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        p.route("**/api/upgrade/generate?*", lambda r: r.abort())
        assert done(p, lambda: p.locator("#hub-generate").click()).startswith("Could not verify current offers")
        p.unroute("**/api/upgrade/generate?*")
        monkeypatch.setattr(workspace_api, "GEN_PER_MIN", 1)
        monkeypatch.setattr(workspace_api, "BUILD_GAMES_PER_MIN", 1000)
        workspace_api._HITS["generate"].clear()
        for _ in range(3):                                                                 # opening the list never uses up a build
            button(p, "game").click()
            p.wait_for_selector("[data-hub=build-game]")
            button(p, "game").click()
        assert "generated" in done(p, lambda: button(p, "top").click())
        assert "Wait a minute" in done(p, lambda: button(p, "top").click())
    finally:
        c.close()


def test_one_build_at_a_time_and_the_run_keeps_its_settings(browser, fx, monkeypatch):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        pick(p, "book", "underdog")
        done(p, lambda: button(p, "corr").click())
        saved(p, "corr")
        slow(p, "**/api/upgrade/board*", 0.8)
        got = sent(p)
        p.evaluate("()=>{document.querySelector('#hub-generation-status').textContent='';}")
        button(p, "top").click()
        assert button(p, "corr").get_attribute("aria-disabled") == "true"
        button(p, "corr").evaluate("e=>e.click()")
        fresh_tap(p)
        pick(p, "count", 5)
        assert "Still building" in p.locator("body").inner_text()
        p.wait_for_function(SETTLED, timeout=30000)
        assert pressed(p) == ["top"] and "mode=" not in got[0] and "picks=2" in got[0], got
        assert button(p, "corr").get_attribute("aria-disabled") is None
    finally:
        c.close()


def test_the_open_game_list_follows_the_settings_and_the_card_names_its_sport(browser, fx, monkeypatch):          # noqa: F811
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        button(p, "game").click()
        p.wait_for_selector("[data-hub=build-game]")
        with p.expect_request("**/build-games?*side=over*"):
            pick(p, "side", "over")
        pick(p, "side", "any")
        p.wait_for_timeout(900)
        g = p.locator("[data-hub=build-game]").nth(1)
        g.focus()
        done(p, lambda: p.keyboard.press("Enter"))
        assert p.evaluate("document.activeElement.dataset.id") == "game"
        tick(p, "nfl")
        tick(p, "cs2", False)
        p.wait_for_timeout(100)
        assert re.search(r"Sports\s*CS2", p.locator(".sb-rail .sb-sum").inner_text()), p.locator(".sb-rail .sb-sum").inner_text()
    finally:
        c.close()


def test_a_named_pick_shows_its_current_line(browser, fx, monkeypatch):          # noqa: F811
    data = getattr(fx, "fx", None) or fx
    c, p = studio(browser, fx, monkeypatch, WIDE)
    try:
        button(p, "around").click()
        p.locator("#hub-build-q").fill("plr20")
        h = p.locator("#hub-build-hits button", has_text="Underdog").first
        h.wait_for()
        done(p, lambda: h.click())
        old = float(data.by("plr20x", "underdog")["line"])
        data.by("plr20x", "underdog")["line"] = old + 1
        server._GB.clear()
        workspace_api.reset()
        said = done(p, lambda: p.locator("#hub-generate").click())
        if "generated" in said:
            assert f"{old + 1:g}" in p.locator("#hub-generated .h-batch-head").inner_text() and f"Over {old:g} " not in p.locator("#hub-generated .h-batch-head").inner_text()
    finally:
        c.close()
