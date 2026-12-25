"""Genie in Auto-build and on the current slip (launch part genieall), in a real browser against the real server with fixture boards.
Every request that leaves this machine is refused. GENIE_SHOTS=<folder> keeps pictures."""
import json
import os
import re
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import distinct_api
import genie_ai
import whop_auth
import workspace_genie as genie
from tests.genie_stub import Stub, http_bytes, topics, wait_free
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


# ---------------------------------------------------------------------------------------------------------------- Auto-build

BUILD = "/#/slips?tab=build"


def tell(p, words, tap=True):
    p.locator("#gb-q").fill(words)
    p.locator("#gb-go").tap() if tap else p.locator("#gb-go").click()
    return result(p)


def result(p):
    p.wait_for_function("document.querySelector('#gb-out p')")                  # the last answer went when the words changed
    p.wait_for_function("!document.querySelector('#gb-go').hasAttribute('aria-disabled') && document.querySelector('#gb-out p')", timeout=40000)
    return p.locator("#gb-out").inner_text()


def val(p, what):
    return p.locator(f"#hub-generation-{what}").input_value()


def ticked(p):
    return p.locator("#hub-generation-sports input:checked").evaluate_all("e => e.map(x => x.value)")


def teams_on_batch(p):
    return p.evaluate("""() => fetch('/api/upgrade/state').then(r => r.json()).then(d => d.studio.slips.map(s => s.legs.map(l => [l.sport, l.book, l.player, l.team])))""")


def built(p):
    return [x for x in p.sent if x[0] in ("generate", "generate-view")]


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_a_request_sets_the_forms_own_controls_and_builds(member, fx, theme):  # noqa: F811
    p = member(BUILD, theme)
    p.wait_for_selector("#gb-ask")
    assert p.evaluate("document.querySelector('.h-generator').firstElementChild.id") == "gb-ask" and p.locator("#gb-out .gb-chip").count() == 3
    big_enough(p, "#gb-ask :is(input,button,p)", "#gb-ask :is(input,button)")
    assert min(p.evaluate(CONTRAST, "#gb-ask :is(input,button)")) >= 4.5
    no_h_scroll(p)
    shot(p, f"build-{theme}")
    asked = []
    p.on("request", lambda r: asked.append(r.url) if "/api/upgrade/generate?" in r.url else None)
    said = tell(p, "build me a 3-pick cs2 slip on Underdog, unders only")
    assert "3 picks" in said and "Under" in said and "Underdog" in said, said
    assert (val(p, "book"), val(p, "count"), val(p, "side"), ticked(p)) == ("underdog", "3", "under", ["cs2"])
    assert len(asked) == 1 and "picks=3" in asked[0] and "side=under" in asked[0] and "platform=underdog" in asked[0], asked
    assert p.evaluate("window.GraderDistinct.legs().length") == 0              # the member's own slip stays as it is
    assert not BANNED.search(said), said
    assert min(p.evaluate(CONTRAST, "#gb-ask p")) >= 4.5
    p.evaluate("document.querySelector('#gb-ask').scrollIntoView({block: 'center'})")
    shot(p, f"build-said-{theme}")


def test_leaving_a_team_out_narrows_the_pool_and_says_so(member, fx):  # noqa: F811
    p = member(BUILD)
    p.wait_for_selector("#gb-ask")
    said = tell(p, "2-pick cs2 slips on Underdog")
    assert "rechecked" in said, said
    teams = sorted({l[3] for s in teams_on_batch(p) for l in s if l[3]})
    assert teams, teams_on_batch(p)
    out = teams[0]
    said = tell(p, f"2-pick cs2 slips on Underdog, no {out}")
    assert "without" in said and "Left out: " in said and out.lower() in said.lower(), said
    view = [x for x in p.sent if x[0] == "generate-view"]
    assert view and view[-1][2]["rows"]
    legs = [l for s in teams_on_batch(p) for l in s]
    assert legs and out not in {l[3] for l in legs}, legs
    assert p.evaluate("window.GraderDistinct.legs().length") == 0


def test_a_refusal_is_the_builders_own_and_an_unknown_name_builds_nothing(member, fx):  # noqa: F811
    p = member(BUILD)
    p.wait_for_selector("#gb-ask")
    asked = []
    p.on("request", lambda r: asked.append(r.url) if "/api/upgrade/generate" in r.url else None)
    before = [val(p, k) for k in ("book", "count", "type", "side")]
    assert "Flex needs at least 3 picks." in tell(p, "2 pick flex cs2")
    said = tell(p, "3-pick cs2 slip with Zzyzxqa")
    assert "Not on the board right now" in said and "zzyzxqa" in said.lower() and p.locator("#gb-out .gb-chip").count() == 3, said
    assert not re.search(r"\d+ open|on the board \u00b7", " ".join(p.locator("#gb-out .gb-chip").all_inner_texts()))      # a sport's name, not its count
    said = tell(p, "same game cs2 slip on underdog")
    assert "nothing was built" in said, said
    assert not asked and [val(p, k) for k in ("book", "count", "type", "side")] == before
    p.locator("#gb-q").fill("safest 2 pick cs2")                              # Enter works like the button
    p.locator("#gb-q").press("Enter")
    said = result(p)
    assert "highest chance first" in said.lower() and "safest" not in said.lower(), said
    assert asked and val(p, "count") == "2"


def test_a_team_that_does_not_play_today_is_said_and_one_tap_builds_the_rest(member, fx):  # noqa: F811
    p = member(BUILD)
    p.wait_for_selector("#gb-ask")
    said = tell(p, "build me a 2-pick CS2 slip on Underdog, no Lakers")      # a team we know: built at once, and said
    assert "No Los Angeles Lakers lines on the board right now, so nothing had to be left out." in said and "slips generated and rechecked" in said, said
    assert (val(p, "book"), val(p, "count"), ticked(p)) == ("underdog", "2", ["cs2"])
    n = len(built(p))
    said = tell(p, "3-pick CS2 slip with the Lakers")
    assert "No Los Angeles Lakers lines on the board right now, so nothing was built." in said and len(built(p)) == n, said
    p.evaluate("() => { const s = document.getElementById('hub-generation-book'); s.value = 'prizepicks'; s.dispatchEvent(new Event('change', {bubbles: true})); }")
    said = tell(p, "build me a 2-pick CS2 slip on Underdog, no Arsenal")     # a word we do not know
    assert "nothing to leave out" in said and len(built(p)) == n and val(p, "book") == "prizepicks", said
    p.locator("#gb-out [data-gb-rest]").tap()
    said = result(p)
    assert "slips generated and rechecked" in said and "Left out" not in said and (val(p, "book"), val(p, "count"), ticked(p)) == ("underdog", "2", ["cs2"]), said


def test_the_example_builds_and_the_desktop_shows_the_same_field(member, fx):  # noqa: F811
    p = member(BUILD, w=1440, h=900)
    p.wait_for_selector("#gb-ask")
    chip = p.locator("#gb-out .gb-chip").first
    words = chip.inner_text()
    chip.click()
    assert "3 picks" in result(p) and p.locator("#gb-q").input_value() == words and val(p, "count") == "3"
    p.evaluate("scrollTo(0,0)")
    shot(p, "build-desktop")
    no_h_scroll(p)


def test_the_switch_takes_the_field_away(member, fx, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SCOUT_LAUNCH_OFF", "genieall")
    p = member(BUILD)
    p.wait_for_selector("#hub-generate")
    p.wait_for_timeout(600)
    assert not p.locator("#gb-ask").count() and not p.evaluate("!!window.GraderGenie")


# ---------------------------------------------------------------------------------------------------------------- Google, only after Allow

@pytest.fixture
def google(env, monkeypatch):  # noqa: F811
    s = Stub().install(monkeypatch)
    s.reply = lambda c, r: c.sendall(http_bytes(topics("weakest")))
    yield s
    s.close()
    wait_free()
    genie_ai.reset()


def answer_panel(p, panel, word):
    p.wait_for_selector(panel)
    assert "Let Google\u2019s Gemini read your questions?" in p.locator(panel).inner_text()
    p.wait_for_timeout(800)                                                   # a tap in the first moments is the finger that sent it
    p.locator(f"{panel} button", has_text=word).tap()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_not_now_sends_nothing_and_builds_nothing(member, fx, google, theme):  # noqa: F811
    p = member(BUILD, theme)
    p.wait_for_selector("#gb-ask")
    p.locator("#gb-q").fill("3-pick cs2 slip, no Zzyzxqa")
    p.locator("#gb-go").tap()
    p.wait_for_selector("#gb-out .h-gem")
    big_enough(p, "#gb-out .h-gem :is(h4,p,button,a)", "#gb-out .h-gem :is(button,a)")
    assert min(p.evaluate(CONTRAST, "#gb-out .h-gem :is(h4,p,button,a)")) >= 4.5
    shot(p, f"build-panel-{theme}")
    answer_panel(p, "#gb-out .h-gem", "Not now")
    assert "zzyzxqa" in result(p).lower() and not google.requests and not built(p)


def test_allow_on_the_slip_asks_google_with_the_question_only(member, google):  # noqa: F811
    p = member("/#/board?sport=all")
    two_picks(p)
    p.evaluate("location.hash = '#/slips'")
    p.locator(f"{SLIP} [data-dx=explain]").tap()
    said = ask(p, "wich one shud i ditch")
    assert "Gemini" in said and not google.requests
    big_enough(p, f"{SLIP} .dx-gem :is(h4,p,button,a)", f"{SLIP} .dx-gem :is(button,a)")
    shot(p, "slip-panel")
    answer_panel(p, f"{SLIP} .dx-gem", "Allow")
    p.wait_for_selector(f"{SLIP} .dx-genie-a")
    assert "Lowest-chance leg here" in p.locator(f"{SLIP} .dx-genie-a").inner_text()
    sent = json.dumps([r["body"] for r in google.requests])
    assert len(google.requests) == 1 and "wich one shud i ditch" in sent and "brandr" not in sent and "vargo" not in sent
