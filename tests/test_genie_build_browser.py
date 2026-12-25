"""Genie in Auto-build and on the current slip (launch part genieall), in a real browser against the real server with fixture boards.
Every request that leaves this machine is refused. GENIE_SHOTS=<folder> keeps pictures."""
import json
import os
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import distinct_api
import whop_auth
import workspace_genie as genie
from tests.test_app_feel_1222_browser import APP
from tests.test_build_modes_browser import fx  # noqa: F401
from tests.test_distinct_1220_browser import BANNED
from tests.test_launch_board_browser import CONTRAST
from tests.test_upgrade_browser import OWNER, browser, env, no_h_scroll  # noqa: F401

SHOTS = os.environ.get("GENIE_SHOTS")
SIZES = """s => [...document.querySelectorAll(s)].filter(e => e.getClientRects().length).map(e => [e.innerText.trim() || e.tagName, e.getBoundingClientRect().height, parseFloat(getComputedStyle(e).fontSize)])"""


@pytest.fixture
def member(browser, env, monkeypatch):  # noqa: F811
    """member(path, theme, w, h) -> a member page in the app"""
    for k in ("SCOUT_WORKSPACE_V2", "SCOUT_GENIE", "SCOUT_UI_V3"):
        monkeypatch.setenv(k, "1")
    distinct_api.reset()
    genie.reset()
    made = []

    def open_(path, theme="dark", w=402, h=778):
        phone = w < 900
        c = browser.new_context(viewport={"width": w, "height": h}, color_scheme=theme, **({"has_touch": True, "is_mobile": True, "user_agent": APP, "device_scale_factor": 2} if phone else {}))
        c.route("**/*", lambda r: r.fallback() if r.request.url.startswith((env.url, "data:", "blob:")) else r.abort())
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        c.add_init_script(f"try {{ localStorage.setItem('scout-tour-v1', 'seen'); localStorage.setItem('scout-theme', '{theme}'); }} catch (e) {{}}")
        p = c.new_page()
        p.set_default_timeout(25000)
        p.errors, p.sent = [], []
        p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
        p.on("request", lambda r: p.sent.append((r.url.split("/api/upgrade/")[1].split("?")[0], r.url, json.loads(r.post_data or "null")))
             if "/api/upgrade/" in r.url and r.method == "POST" else None)
        made.append((c, p))
        p.goto(env.url + path)
        p.wait_for_function("!!window.ScoutV3 && !!window.GraderDistinct")
        return p
    yield open_
    errors = [e for _, p in made for e in p.errors]
    for c, _ in made:
        c.close()
    distinct_api.reset()
    genie.reset()
    assert not errors, errors


def shot(p, name):
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(350)
        p.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


def big_enough(p, text, taps):
    small = [x for x in p.evaluate(SIZES, text) if x[2] < 15]
    low = [x for x in p.evaluate(SIZES, taps) if x[1] < 59]
    assert not small and not low, (small, low)


def two_picks(p):
    p.wait_for_selector("#hub-rows tr[data-record]")
    p.evaluate("document.querySelector('#hub-sports [data-id=cs2]')?.click()")
    for i in range(2):
        p.evaluate("""() => { document.querySelector('#hub-rows .h-add:not([disabled]):not(.is-on):not(.selected)').click(); }""")
        p.wait_for_timeout(300)
        if p.locator("#hub-card").is_visible():
            p.evaluate("document.querySelector('#hub-detail [data-hub=history-side][data-id=over]').click()")
            p.evaluate("document.querySelector('#hub-detail [data-hub=detail-add]:not([disabled])').click()")
            p.evaluate("document.querySelector('#hub-detail [data-hub=card-close]')?.click()")
        p.wait_for_function(f"window.GraderDistinct.legs().length === {i + 1}")


SLIP = "#dx-slip-studio"


def ask(p, words):
    n = len([x for x in p.sent if x[0] == "genie-slip"])
    p.locator(f"{SLIP} .dx-ask input").fill(words)
    p.locator(f"{SLIP} .dx-ask [type=submit]").tap()
    p.wait_for_function(f"!/Checking/.test(document.querySelector('{SLIP} .dx-ask').innerText) && document.querySelector('{SLIP} :is(.dx-genie-a,.dx-gem)')")
    assert len([x for x in p.sent if x[0] == "genie-slip"]) == n + 1
    return p.locator(f"{SLIP} :is(.dx-genie-a,.dx-gem)").inner_text()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_a_typed_question_about_the_slip(member, theme):
    p = member("/#/board?sport=all", theme)
    two_picks(p)
    p.evaluate("location.hash = '#/slips'")
    p.wait_for_selector(f"{SLIP}:not([hidden]) [data-dx=explain]")
    assert not p.locator(f"{SLIP} .dx-ask").is_visible()                     # nothing new stands on the slip until it is opened
    p.locator(f"{SLIP} [data-dx=explain]").tap()
    p.wait_for_selector(f"{SLIP} .dx-ask input")
    said = ask(p, "which pick is weakest")
    assert "Lowest-chance leg here" in said and not BANNED.search(said), said
    assert p.locator(f"{SLIP} .dx-ask input").input_value() == "which pick is weakest"
    said = ask(p, "are any in the same game")
    assert "match" in said and "outside my lamp" not in said, said
    p.locator(f"{SLIP} .dx-ask input").fill("half a quest")                   # the page repaints by itself: the words and the cursor stay
    p.evaluate(f"document.querySelector('{SLIP}').__dx = ''")
    p.wait_for_timeout(1800)
    assert p.evaluate(f"(() => {{ const i = document.querySelector('{SLIP} .dx-ask input'); return [i.value, document.activeElement === i]; }})()") == ["half a quest", True]
    big_enough(p, f"{SLIP} .dx-ask :is(input,button,p,small)", f"{SLIP} .dx-ask :is(input,button)")
    assert min(p.evaluate(CONTRAST, f"{SLIP} .dx-ask :is(input,button,p,small)")) >= 4.5
    no_h_scroll(p)
    p.locator(f"{SLIP} .dx-ask").scroll_into_view_if_needed()
    shot(p, f"slip-ask-{theme}")


def test_the_switch_brings_the_four_questions_back(member, monkeypatch):
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "genieall")
    p = member("/#/board?sport=all")
    two_picks(p)
    p.evaluate("location.hash = '#/slips'")
    p.locator(f"{SLIP} [data-dx=explain]").tap()
    p.wait_for_selector(f"{SLIP} .dx-genie [data-q^='Which leg']")
    assert not p.locator(f"{SLIP} input").count() and p.locator(f"{SLIP} .dx-genie [data-dx=genie]").count() == 4
