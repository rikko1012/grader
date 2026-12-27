"""genie-ai: the question of permission in both Ask sheets (Apple 5.1.2(i)), in a real browser against the real server. Google is the
stand-in of tests/genie_stub.py: what it received is counted, so "nothing was sent" is seen and not assumed."""
import json
import os
import re
import time
from pathlib import Path

import pytest

import genie_ai
import whop_auth
import workspace_api
import workspace_genie as genie
from tests.genie_stub import Stub, http_bytes, topics, wait_free
from tests.test_app_feel_1222_browser import APP
from tests.test_every_track_1223_browser import env  # noqa: F401
from tests.test_launch_board_browser import CONTRAST, FLAGS, ROW
from tests.test_launch_feel_browser import engines  # noqa: F401
from tests.test_upgrade_browser import OWNER, open_genie
from tests.test_upgrade_browser import env as page_env  # noqa: F401

SHOTS = os.environ.get("GENIE_SHOTS")                        # a folder: pictures of the states below
ASK = "wats up with this one"
TITLE = "Let Google’s Gemini read your questions?"
PANEL, OUT = "#hub-ask-perm", "#hub-ask-out"
READY = "s => { const e = document.querySelector(s); return e && e.innerText.trim() && !/Checking/.test(e.innerText) && !document.querySelector('.u-ask .u-skel'); }"

def open_settings(p):
    """The switch now lives in the evidence guide. Exercise the real disclosure."""
    guide = p.locator("#hub-card-body details.h-guide")
    p.wait_for_selector("#hub-ask-ai", state="attached")
    if not guide.evaluate("el => el.open"):
        assert not p.locator("#hub-ask-ai").is_visible()
        guide.locator("summary", has_text="AI settings").click()
    p.wait_for_selector("#hub-ask-ai", state="visible")

SIZES = """s => [...document.querySelectorAll(s)].filter(e => e.getClientRects().length).map(e => ({t: e.innerText.trim(), h: e.getBoundingClientRect().height,
  w: e.getBoundingClientRect().width, f: parseFloat(getComputedStyle(e).fontSize)}))"""


@pytest.fixture
def google(env, monkeypatch):  # noqa: F811
    genie.reset()
    s = Stub().install(monkeypatch)
    s.reply = lambda c, r: c.sendall(http_bytes(topics("projection")))
    yield s
    s.close()
    wait_free()
    genie_ai.reset()
    genie.reset()


@pytest.fixture
def card(engines, env, google, monkeypatch):  # noqa: F811
    """card(engine, width, height, theme, app) -> a member page with the Ask tab of the first prop open"""
    for flag in FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    monkeypatch.delenv("SCOUT_APP_SCALE", raising=False)
    made = []

    def open_(engine="chromium", w=402, h=778, theme="dark", app=True, ask=True):
        phone = w < 900
        c = engines(engine).new_context(viewport={"width": w, "height": h}, color_scheme=theme, device_scale_factor=2 if phone else 1,
                                        **({"has_touch": True, "is_mobile": True} if phone else {}), **({"user_agent": APP} if app else {}))
        c.route("https://**/*", lambda r: r.abort())
        c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
        c.add_init_script(f"try {{ localStorage.setItem('scout-tour-v1', 'seen'); localStorage.setItem('scout-theme', '{theme}'); }} catch (e) {{}}")
        p = c.new_page()
        p.set_default_timeout(25000)
        p.errors, p.sent = [], []
        p.on("pageerror", lambda e: p.errors.append(str(e)) if "ResizeObserver" not in str(e) else None)
        p.on("request", lambda r: p.sent.append(json.loads(r.post_data)) if r.url.endswith("/api/upgrade/genie") and r.method == "POST" else None)
        made.append((c, p))
        p.goto(env.url + "/#/board?sport=cs2")
        p.wait_for_selector(ROW, timeout=30000)
        if ask:
            ask_tab(p)
        return p
    yield open_
    errors = [e for _, p in made for e in p.errors]
    for c, _ in made:
        c.close()
    assert not errors, errors


def ask_tab(p):
    p.locator(f"{ROW} .h-player").first.click()
    p.wait_for_selector("#hub-detail [data-hub=card-tab][data-id=ask]", state="attached")
    p.evaluate("document.querySelector('#hub-detail [data-hub=card-tab][data-id=ask]').click()")
    p.wait_for_selector("#hub-ask")
    p.wait_for_function("document.querySelector('#hub-card').getBoundingClientRect().left <= 0 && !document.getAnimations().some(a => a.playState === 'running' && a.effect?.target?.contains?.(document.querySelector('#hub-ask')))")     # the app slides the card in


def typed(p, words=ASK):
    p.locator("#hub-ask-q").fill(words)
    p.locator("#hub-ask-q").press("Enter")


def press(p, word, panel=PANEL):
    """a member who has read the panel: a tap in its first moments is the finger that pressed Ask, and is no answer"""
    p.wait_for_selector(panel)
    p.wait_for_timeout(800)
    p.locator(f"{panel} button", has_text=word).click()


def answer(p, out=OUT):
    p.wait_for_function(READY, arg=out)
    return p.locator(out).inner_text()


def saved(env):  # noqa: F811
    con = genie._con(workspace_api.data_dir())
    try:
        return [r[0] for r in con.execute("SELECT allowed FROM ai_permission")]
    except genie.sqlite3.OperationalError:
        return []


def shot(p, name):
    if SHOTS:
        p.wait_for_timeout(500)
        p.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


def fits(p, root, scale):
    """nothing wider than the page, every tap and letter large enough on the glass"""
    assert p.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
    room = p.evaluate("s => { const e = document.querySelector(s), r = e.getBoundingClientRect(); return [r.left, document.documentElement.clientWidth - r.right, e.scrollWidth - e.clientWidth]; }", root)
    assert room[0] >= 0 and room[1] >= 0 and room[2] <= 1, room
    for x in p.evaluate(SIZES, f"{root} :is(button, a)"):
        assert x["h"] * scale >= 44 and x["f"] * scale >= 11, x
    for x in p.evaluate(SIZES, f"{root} :is(h4, p, span)"):
        assert x["f"] * scale >= 11, x


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("engine, w, h, app", [("chromium", 402, 778, True), ("webkit", 375, 667, True), ("webkit", 402, 778, False), ("chromium", 1280, 800, False)])
def test_the_card_asks_once_and_allow_sends_the_question(card, google, env, engine, w, h, app, theme):  # noqa: F811
    p, scale = card(engine, w, h, theme, app), .75 if app else 1
    if app:
        assert p.evaluate("document.documentElement.hasAttribute('data-pg-iphone')") and abs(p.evaluate("visualViewport.scale") - .75) < .01
    typed(p)
    p.wait_for_selector(PANEL)
    assert p.evaluate("document.activeElement.id") == "hub-ask-perm" and not google.requests and not saved(env)
    text = p.locator(PANEL).inner_text()
    assert TITLE in text and "It gets only the question, not your name, email, account or slips." in text
    assert "genie" not in text.lower() and p.locator(f"{PANEL} a").get_attribute("href") == "/privacy"
    assert p.locator(PANEL).get_attribute("role") == "dialog" and p.evaluate(
        "s => ['aria-labelledby', 'aria-describedby'].every(a => document.getElementById(document.querySelector(s).getAttribute(a)).textContent.trim())", PANEL)
    fits(p, PANEL, scale)
    no, yes = p.evaluate("""s => [...document.querySelectorAll(s)].map(e => { const c = getComputedStyle(e), r = e.getBoundingClientRect();
      return [c.backgroundColor, c.color, c.fontSize, c.fontWeight, c.boxShadow, c.borderTopColor, Math.round(r.width), Math.round(r.height), Math.round(r.top)]; })""", f"{PANEL} button")
    assert no == yes and p.locator(f"{PANEL} button").all_inner_texts() == ["Not now", "Allow"]            # equal in every way but the word
    assert min(p.evaluate(CONTRAST, f"{PANEL} :is(h4, p, button, a)")) >= 4.5
    assert p.evaluate("""s => [...document.querySelectorAll(s)].every(e => { const r = e.getBoundingClientRect(), x = (r.left + r.right) / 2;
      return [r.top + 3, r.bottom - 3].every(y => { const n = document.elementFromPoint(x, y); return n === e || e.contains(n); }); })""", f"{PANEL} :is(button, a)")     # in sight, nothing over it
    assert p.evaluate("s => getComputedStyle(document.querySelector(s)).outlineStyle", PANEL) == "none"
    shot(p, f"ask-{engine}-{w}-{theme}-{'app' if app else 'site'}")
    press(p, "Allow")
    said = answer(p)
    assert "projected" in said and p.evaluate("document.activeElement.id") == "hub-ask-out" and p.locator("#hub-ask-q").input_value() == ASK
    assert len(google.requests) == 1 and saved(env) == [1] and p.locator(OUT).get_attribute("data-left") == "24"       # charged once
    open_settings(p)
    assert "Google’s Gemini reads what you type here." in p.locator(".h-gem-line").inner_text()
    fits(p, ".h-gem-line", scale)
    shot(p, f"answered-{engine}-{w}-{theme}-{'app' if app else 'site'}")
    typed(p, "and this one then")
    p.wait_for_function("document.querySelector('#hub-ask-out').dataset.left === '23'")
    assert len(google.requests) == 2 and p.locator(PANEL).count() == 0


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_escape_is_not_now_and_the_answer_is_kept(card, google, env, engine):  # noqa: F811
    p = card(engine)
    typed(p, "so what is it projecting here")
    p.wait_for_selector(PANEL)
    p.keyboard.press("Tab")
    assert p.evaluate("document.activeElement.innerText") == "Not now" or engine == "webkit"
    p.keyboard.press("Escape")
    assert "projected" in answer(p) and p.locator("#hub-ask").count() == 1                         # the card is still open
    assert not google.requests and saved(env) == [0]
    typed(p, "what is it projecting then")
    p.wait_for_function("document.querySelector('#hub-ask-out').dataset.left === '23'")
    assert p.locator(PANEL).count() == 0 and not google.requests
    p.reload()                                                                                             # and by the server, not by the page
    p.wait_for_selector(ROW, timeout=30000)
    if not p.locator("#hub-ask").count():
        if not p.locator("#hub-detail [data-hub=card-tab][data-id=ask]").count():
            p.locator(f"{ROW} .h-player").first.click()
            p.wait_for_selector("#hub-detail [data-hub=card-tab][data-id=ask]", state="attached")
        p.evaluate("document.querySelector('#hub-detail [data-hub=card-tab][data-id=ask]').click()")
    open_settings(p)
    p.wait_for_selector(".h-gem-line")
    assert "does not read" in p.locator(".h-gem-line").inner_text()
    p.keyboard.press("Escape")
    p.wait_for_function("document.querySelector('#hub-card').hidden || !document.querySelector('#hub-ask')")           # without the panel Escape closes the card as before


def test_the_choice_can_be_changed_in_the_same_sheet(card, google, env):  # noqa: F811
    p = card()
    typed(p, "projecting please")
    p.wait_for_selector(PANEL)
    press(p, "Not now")
    answer(p)
    open_settings(p)
    p.locator("#hub-ask-ai", has_text="Change").click()
    p.wait_for_selector(PANEL)
    shot(p, "change-402-dark-app")
    press(p, "Allow")
    p.wait_for_function("document.querySelector('#hub-ask-ai')?.innerText === 'Turn off'")
    assert saved(env) == [1] and p.evaluate("document.activeElement.id") == "hub-ask-ai" and not google.requests           # no question was waiting
    typed(p)
    answer(p)
    assert len(google.requests) == 1
    p.locator("#hub-ask-ai").click()
    p.wait_for_function("document.querySelector('#hub-ask-ai')?.innerText === 'Change'")
    typed(p, "something else entirely")
    answer(p)
    assert saved(env) == [0] and len(google.requests) == 1
    p.locator("#hub-ask-ai").click()                                                                       # looked at, and left as it was
    p.wait_for_selector(PANEL)
    p.keyboard.press("Escape")
    p.wait_for_selector("#hub-ask-ai")
    assert saved(env) == [0] and p.evaluate("document.activeElement.id") == "hub-ask-ai" and p.locator("#hub-ask").count() == 1


def test_the_policy_opens_over_the_app_and_the_panel_is_still_there(card, google, env):  # noqa: F811
    p = card("webkit")
    typed(p)
    p.wait_for_selector(PANEL)
    p.locator(f"{PANEL} a").click()
    p.wait_for_selector("dialog.al-page[open] iframe.is-in")
    assert "Google's Gemini" in p.frame_locator("dialog.al-page iframe").locator("body").inner_text()
    p.keyboard.press("Escape")                                                                              # closes the policy only
    p.wait_for_function("!document.querySelector('dialog[open]')")
    assert p.locator(PANEL).is_visible() and p.locator("#hub-ask-q").input_value() == ASK and not google.requests and not saved(env)


def test_a_change_of_side_puts_the_panel_away(card, google, env):  # noqa: F811
    p = card()
    typed(p)
    p.wait_for_selector(PANEL)
    p.evaluate("[...document.querySelectorAll('#hub-decision button[data-hub]')].find(b => /Under/.test(b.innerText)).click()")
    p.wait_for_function("!document.querySelector('#hub-ask-perm')")
    assert p.locator("#hub-ask .h-ask-sugg button").count() == 7 and not google.requests and not saved(env)


def test_a_choice_that_was_not_saved_says_so(card, google, env):  # noqa: F811
    genie_ai.set_permission(workspace_api.data_dir(), workspace_api.member_key("m:x"), True)
    p = card(app=False)
    typed(p)
    p.wait_for_selector(PANEL)
    press(p, "Allow")
    answer(p)
    p.route("**/api/upgrade/genie", lambda r: r.fulfill(status=503, body='{"error": "busy"}', content_type="application/json"))
    open_settings(p)
    p.locator("#hub-ask-ai").click()
    p.wait_for_function("/not saved/.test(document.querySelector('#hub-ask-out').innerText)")
    assert p.locator("#hub-ask-ai").inner_text() == "Turn off" and 1 in saved(env)


def test_the_four_buttons_need_no_permission(card, google, env):  # noqa: F811
    p = card()
    p.locator("#hub-ask .h-ask-sugg button").last.click()
    assert "projected" in answer(p) and not google.requests and not saved(env)
    assert p.locator(PANEL).count() == 0 and p.locator(".h-gem-line").count() == 0


# where the finger still is when the panel opens: the panel's button or link in that place or so near that a phone would press it, and whether all of the panel is in sight
# (on a low screen the link to the policy, on its side the buttons too, may be a scroll away)
FINGER = """([q, at]) => { const b = [...document.querySelectorAll(q + ' :is(button, a)')], box = n => n.getBoundingClientRect();
  return {under: b.filter(n => { const r = box(n); return r.left - 24 < at[2] && r.right + 24 > at[0] && r.top - 24 < at[3] && r.bottom + 24 > at[1]; }).map(n => n.innerText).join(),
    seen: [document.querySelector(q + ' h4'), ...b.filter(n => innerHeight > 700 || innerHeight > 500 && n.tagName === 'BUTTON')].every(n => { const r = box(n), x = (r.left + r.right) / 2; return [r.top + 3, r.bottom - 3].every(y => n.contains(document.elementFromPoint(x, y))); })}; }"""
# seven places on the screen, first to last, where the whole button can be pressed
PLACES = """([s, box]) => { const b = document.querySelector(s), c = document.querySelector(box), was = c.scrollTop, ok = [],
  dock = c.querySelector('.v3p-dock'), [head, foot] = [c.getBoundingClientRect().top + (dock ? 140 : 0), c.getBoundingClientRect().bottom - (dock?.offsetHeight || 0)];     // clear of the bars that come up
  for (let y = 0; y <= c.scrollHeight - c.clientHeight; y += 6) { c.scrollTop = y; const r = b.getBoundingClientRect(), x = (r.left + r.right) / 2;
    if (r.top >= head && r.bottom <= foot && [r.top + 2, r.bottom - 2].every(y => b.contains(document.elementFromPoint(x, y)))) ok.push(y); }
  c.scrollTop = was; return ok.length ? [...new Set([0, 1, 2, 3, 4, 5, 6].map(i => ok[Math.round(i * (ok.length - 1) / 6)]))] : []; }"""


def second_taps(p, button, panel, box, scale, finger, again, unanswered):
    """at every place the button can have: one tap opens the panel, more taps on the same point answer nothing, however late they come"""
    tap = (lambda x, y: p.touchscreen.tap(x * scale, y * scale)) if finger else p.mouse.click
    p.wait_for_timeout(700)                                                                               # the card has come to rest
    places = p.evaluate(PLACES, [button, box])
    assert places
    bad = []
    for i, y in enumerate(places):
        again()
        p.evaluate("([box, y]) => { document.querySelector(box).scrollTop = y; }", [box, y])
        p.wait_for_timeout(120)
        at = p.evaluate("s => { const r = document.querySelector(s).getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }", button)
        x, y = (at[0] + at[2]) / 2, (at[1] + at[3]) / 2
        tap(x, y)
        p.wait_for_selector(panel)
        where = p.evaluate(FINGER, [panel, at])
        for wait in [(20,), (150, 250), (350,), (900,)][i % 4]:
            p.wait_for_timeout(wait)
            tap(x, y)
        p.wait_for_timeout(300)
        if where != {"under": "", "seen": True} or not p.locator(panel).count() or not unanswered():
            bad.append((round(y), where, p.locator(panel).count(), unanswered()))
        if not unanswered():
            break
    assert not bad, (len(places), bad)


@pytest.mark.parametrize("engine, w, h, app", [("chromium", 402, 778, True), ("webkit", 402, 778, True), ("chromium", 375, 667, True), ("webkit", 375, 667, True),
                                               ("webkit", 375, 667, False), ("chromium", 844, 390, False), ("chromium", 1280, 800, False)])
def test_a_second_tap_on_ask_is_not_an_answer(card, google, env, engine, w, h, app):  # noqa: F811
    p = card(engine, w, h, "dark", app)

    def again():                                                                                          # the panel away, a new question typed
        p.evaluate("[...document.querySelectorAll('#hub-decision button[data-hub]')].find(b => /Under|Over/.test(b.innerText) && b.getAttribute('aria-pressed') !== 'true').click()") if p.locator(PANEL).count() else None
        p.locator("#hub-ask-q").fill(ASK)
        p.evaluate("document.activeElement.blur()")
    second_taps(p, "#hub-ask button[type=submit]", PANEL, "#hub-detail", .75 if app and engine == "webkit" else 1, w < 900, again, lambda: not saved(env) and not google.requests)


@pytest.mark.parametrize("engine, w, h, app", [("webkit", 375, 667, True), ("chromium", 402, 778, True)])
def test_a_second_tap_on_change_is_not_an_answer(card, google, env, engine, w, h, app):  # noqa: F811
    p = card(engine, w, h, "dark", app)
    typed(p, "so what is it projecting here")
    press(p, "Not now")
    answer(p)
    open_settings(p)

    def again():
        if p.locator(PANEL).count():
            p.keyboard.press("Escape")
        open_settings(p)
    second_taps(p, "#hub-ask-ai", PANEL, "#hub-detail", .75 if engine == "webkit" else 1, True, again, lambda: saved(env) == [0] and not google.requests)


def too_soon(p, panel):
    """both buttons pressed as the panel opens, and again and again without a pause: no answer; the panel stays"""
    p.wait_for_selector(panel)
    for word in ("1", "0", "1", "0"):
        p.evaluate("([s, w]) => document.querySelector(`${s} [data-id=\"${w}\"]`).click()", [panel, word])
        p.wait_for_timeout(250)
    assert p.locator(panel).count() == 1


def test_a_press_in_the_first_moments_is_not_an_answer(card, google, env):  # noqa: F811
    p = card()
    typed(p)
    too_soon(p, PANEL)
    assert not saved(env) and not google.requests and len(p.sent) == 1
    press(p, "Allow")
    answer(p)
    assert saved(env) == [1] and len(google.requests) == 1


def test_a_question_that_waits_is_not_asked_twice(card, google, env):  # noqa: F811
    p = card()
    typed(p)
    p.wait_for_selector(PANEL)
    p.locator("#hub-ask-q").press("Enter")
    p.wait_for_timeout(300)
    assert len(p.sent) == 1 and p.locator(PANEL).count() == 1 and p.evaluate("document.activeElement.id") == "hub-ask-perm"
    typed(p, "another one")                                                                               # other words: the new question waits
    p.wait_for_timeout(300)
    press(p, "Allow")
    answer(p)
    assert [x["question"] for x in p.sent] == [ASK, "another one", "another one"] and len(google.requests) == 1


def test_the_switch_is_shown_when_the_side_changed_before_the_answer(card, google, env):  # noqa: F811
    p = card()
    typed(p)
    p.wait_for_selector(PANEL)
    p.route("**/api/upgrade/genie", lambda r: (p.wait_for_timeout(700), r.continue_()))
    press(p, "Allow")
    p.evaluate("[...document.querySelectorAll('#hub-decision button[data-hub]')].find(b => /Under/.test(b.innerText)).click()")
    open_settings(p)
    p.wait_for_function("document.querySelector('#hub-ask-ai')?.innerText === 'Turn off'")
    assert saved(env) == [1] and not p.locator(OUT).inner_text().strip()                                   # the answer to the other side is not shown


@pytest.mark.parametrize("on", [True, False], ids=["turn-off", "allow"])
def test_the_switch_itself_is_repainted_when_the_side_changed_before_its_answer(card, google, env, on):  # noqa: F811
    """small-next-1225: "Turn off" stood there after it had been turned off, because only the side that was asked painted its answer"""
    p = card()
    old, new = ("Turn off", "Change") if on else ("Change", "Turn off")
    typed(p)
    press(p, "Allow" if on else "Not now")
    answer(p)
    asked = len(google.requests)
    open_settings(p)
    assert p.locator("#hub-ask-ai").inner_text() == old
    p.route("**/api/upgrade/genie", lambda r: (p.wait_for_timeout(900), r.continue_()))
    p.locator("#hub-ask-ai").click()
    if not on:
        press(p, "Allow")
    with p.expect_response("**/api/upgrade/genie"):
        p.evaluate("[...document.querySelectorAll('#hub-decision button[data-hub]')].find(b => /Under/.test(b.innerText)).click()")
        p.locator("#hub-ask-q").fill("half a quest")
        assert p.locator("#hub-ask-ai").inner_text() == old
    p.wait_for_timeout(400)
    shot(p, f"switch-after-{'off' if on else 'on'}")
    assert p.locator("#hub-ask-ai").inner_text() == new and saved(env) == [int(not on)]
    assert ("does not read" if on else "Gemini reads") in p.locator("#hub-ask-ai-s").inner_text()
    assert p.evaluate("[document.activeElement.id, document.activeElement.value]") == ["hub-ask-q", "half a quest"]       # what is being typed stays, and so does the keyboard
    assert not p.locator(OUT).inner_text().strip() and len(google.requests) == asked


def lost(p, line):
    """the line that says a choice was not saved, and its button"""
    p.wait_for_function("s => /Your choice about Google.s Gemini was not saved/.test(document.querySelector(s)?.innerText || '')", arg=line)
    assert p.locator(line).count() == 1 and p.locator(f"{line} button").inner_text() == "Try again" and p.locator(line).get_attribute("role") == "alert"


LOST = "#hub-ask .h-gem-line[role=alert]"
UNDER = "[...document.querySelectorAll('#hub-decision button[data-hub]')].find(b => /Under/.test(b.innerText)).click()"


@pytest.mark.parametrize("what", ["allow", "not now", "turn off"])
def test_a_choice_that_was_not_saved_says_so_after_a_change_of_side(card, google, env, what):  # noqa: F811
    """afterreview-1225: the other side stood there as if nothing had happened, and the choice was gone"""
    p, yes = card(), what == "allow"
    typed(p)
    if what == "turn off":
        press(p, "Allow")
        answer(p)
    else:
        p.wait_for_selector(PANEL)               # the question is answered: nobody writes in genie.db while it is read here
    before, asked = saved(env), len(google.requests)
    p.route("**/api/upgrade/genie", lambda r: (p.wait_for_timeout(900), r.fulfill(status=503, body='{"error": "busy"}', content_type="application/json")))
    if what == "turn off":
        open_settings(p)
        p.locator("#hub-ask-ai").click()
    else:
        press(p, "Allow" if yes else "Not now")
    with p.expect_response("**/api/upgrade/genie"):
        p.evaluate(UNDER)
        p.locator("#hub-ask-q").fill("half a quest")
    lost(p, LOST)
    shot(p, f"lost-{what}")
    fits(p, LOST, .75)
    assert p.evaluate("[document.activeElement.id, document.activeElement.value]") == ["hub-ask-q", "half a quest"] and saved(env) == before
    p.locator(f"{LOST} button").click()                                                              # it fails once more: still there to tap again
    p.wait_for_function("/not saved/.test(document.querySelector('#hub-ask').innerText) && !document.querySelector('#hub-ask [aria-busy]')")
    assert p.locator(LOST).count() == 1 and saved(env) == before
    p.unroute("**/api/upgrade/genie")
    p.locator(f"{LOST} button").click()
    p.wait_for_function("w => document.querySelector('#hub-ask-ai')?.textContent === w", arg="Turn off" if yes else "Change")
    assert saved(env) == [int(yes)] and "not saved" not in p.locator("#hub-ask").inner_text() and p.locator("#hub-ask-q").input_value() == "half a quest"
    assert len(google.requests) == asked


def test_a_choice_the_server_answered_but_could_not_keep_is_told_too(card, google, env, monkeypatch):  # noqa: F811
    """with a question the server answers 200 and "ask" when the choice was not written down"""
    def full(*a):
        time.sleep(.9)
        raise genie_ai.genie.sqlite3.OperationalError("database or disk is full")
    p = card()
    typed(p)
    p.wait_for_selector(PANEL)
    monkeypatch.setattr(genie_ai, "set_permission", full)
    press(p, "Allow")
    with p.expect_response("**/api/upgrade/genie") as r:
        p.evaluate(UNDER)
    assert r.value.status == 200 and r.value.json()["ai_permission"] == "ask"
    lost(p, LOST)
    assert saved(env) == []


def test_an_older_choice_that_fails_late_does_not_cover_the_newer_one(card, google, env):  # noqa: F811
    p = card()
    typed(p)
    p.wait_for_selector(PANEL)
    slow = []
    p.route("**/api/upgrade/genie", lambda r: slow.append(r) if not slow else r.continue_())
    press(p, "Not now")
    p.evaluate(UNDER)
    typed(p)
    p.wait_for_selector(PANEL)
    press(p, "Allow")
    p.wait_for_function("document.querySelector('#hub-ask-ai')?.textContent === 'Turn off'")
    slow[0].fulfill(status=503, body='{"error": "busy"}', content_type="application/json")
    p.wait_for_timeout(400)
    assert saved(env) == [1] and p.locator(LOST).count() == 0


@pytest.mark.parametrize("code,error", [(409, "offer_changed"), (503, "line_unavailable"), (429, "daily_limit_reached")])
def test_a_choice_that_was_saved_is_never_called_lost(card, google, env, code, error):  # noqa: F811
    """the server keeps the choice before it looks at the line and at the day's questions: none of these is a lost choice"""
    p = card()
    typed(p)
    p.wait_for_selector(PANEL)
    p.route("**/api/upgrade/genie", lambda r: (p.wait_for_timeout(700), r.fulfill(status=code, body=json.dumps({"error": error}), content_type="application/json")))
    press(p, "Allow")
    with p.expect_response("**/api/upgrade/genie"):
        p.evaluate(UNDER)
    p.wait_for_timeout(400)
    assert "not saved" not in p.locator("#hub-ask").inner_text()


def test_the_research_sheet_says_it_too_when_the_line_changed(engines, env, google):  # noqa: F811
    c = engines("chromium").new_context(viewport={"width": 402, "height": 778}, color_scheme="dark")
    c.route("https://**/*", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    p, line = c.new_page(), "#u-ask .u-gem-line[role=alert]"
    p.set_default_timeout(25000)
    try:
        p.goto(env.url + "/?view=classic#board")
        p.wait_for_selector("#boardout .brow2.crow .u-hits")
        open_genie(p)
        p.locator("#u-ask-q").fill(ASK)
        p.locator("#u-ask-q").press("Enter")
        p.wait_for_selector("#u-ask-perm")
        p.route("**/api/upgrade/genie", lambda r: (p.wait_for_timeout(900), r.fulfill(status=503, body='{"error": "busy"}', content_type="application/json")))
        press(p, "Allow", "#u-ask-perm")
        with p.expect_response("**/api/upgrade/genie"):
            p.evaluate("document.querySelector('#u-drawer [data-u=pline][aria-pressed=false]').click()")
        lost(p, line)
        assert saved(env) == []
        p.unroute("**/api/upgrade/genie")
        p.locator(f"{line} button").click()
        p.wait_for_function("document.querySelector('#u-ask-ai')?.textContent === 'Turn off'")
        assert saved(env) == [1] and p.locator(line).count() == 0
    finally:
        c.close()


@pytest.mark.parametrize("off", ["no key", "switch"])
def test_while_it_is_not_active_nothing_of_it_is_there(card, google, env, monkeypatch, off):  # noqa: F811
    monkeypatch.delenv("GEMINI_API_KEY") if off == "no key" else monkeypatch.setenv("SCOUT_GENIE_AI", "0")
    p = card()
    typed(p, "so what is it projecting here")
    assert "projected" in answer(p)
    assert "Google" not in p.locator("#hub-card").inner_text() and not google.requests and not saved(env)


# ------------------------------------------------------------------------------------------- the research sheet
@pytest.mark.parametrize("engine, w, h, theme", [("chromium", 402, 778, "dark"), ("webkit", 375, 667, "light"), ("chromium", 1280, 800, "light")])
def test_the_research_sheet_asks_too(engines, env, google, engine, w, h, theme):  # noqa: F811
    c = engines(engine).new_context(viewport={"width": w, "height": h}, color_scheme=theme)
    c.route("https://**/*", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    p = c.new_page()
    p.set_default_timeout(25000)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    try:
        p.goto(env.url + "/?view=classic#board")
        p.wait_for_selector("#boardout .brow2.crow .u-hits")
        open_genie(p)
        p.locator("#u-ask-q").fill("so what is it projecting here")
        p.locator("#u-ask-q").press("Enter")
        p.wait_for_selector("#u-ask-perm")
        assert p.evaluate("document.activeElement.id") == "u-ask-perm" and not google.requests
        fits(p, "#u-ask-perm", 1)
        assert min(p.evaluate(CONTRAST, "#u-ask-perm :is(h4, p, button, a)")) >= 4.5
        shot(p, f"sheet-{engine}-{w}-{theme}")
        p.keyboard.press("Escape")
        assert "saved projection" in answer(p, "#u-ask-out") and p.evaluate("document.querySelector('#u-drawer').open")
        assert not google.requests and saved(env) == [0] and p.evaluate("document.activeElement.id") == "u-ask-out"
        assert not p.locator("#u-ask-ai").is_visible()
        p.locator("#u-ask .u-ai-settings summary").click()
        p.locator("#u-ask-ai", has_text="Change").click()
        press(p, "Allow", "#u-ask-perm")
        p.wait_for_function("document.querySelector('#u-ask-ai')?.textContent === 'Turn off'")
        p.locator("#u-ask-q").fill(ASK)
        p.locator("#u-ask button[type=submit]").click()
        p.wait_for_function("document.querySelector('#u-ask').innerText.includes('23 of 25')")
        assert len(google.requests) == 1 and saved(env) == [1] and "saved projection" in p.locator("#u-ask-out").inner_text()
        fits(p, ".u-gem-line", 1)
        p.locator("#u-ask-ai").click()
        p.wait_for_function("document.querySelector('#u-ask-ai')?.textContent === 'Change'")
        assert saved(env) == [0] and not errors, errors
    finally:
        c.close()


def test_the_research_sheets_switch_is_repainted_when_the_line_changed_before_its_answer(engines, env, google):  # noqa: F811
    c = engines("chromium").new_context(viewport={"width": 402, "height": 778}, color_scheme="dark")
    c.route("https://**/*", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    p = c.new_page()
    p.set_default_timeout(25000)
    try:
        p.goto(env.url + "/?view=classic#board")
        p.wait_for_selector("#boardout .brow2.crow .u-hits")
        open_genie(p)
        p.locator("#u-ask-q").fill(ASK)
        p.locator("#u-ask-q").press("Enter")
        press(p, "Allow", "#u-ask-perm")
        answer(p, "#u-ask-out")
        p.locator("#u-ask .u-ai-settings summary").click()
        assert p.locator("#u-ask-ai").inner_text() == "Turn off"
        p.route("**/api/upgrade/genie", lambda r: (p.wait_for_timeout(900), r.continue_()))
        p.locator("#u-ask-ai").click()
        with p.expect_response("**/api/upgrade/genie"):
            p.evaluate("document.querySelector('#u-drawer [data-u=pline][aria-pressed=false]').click()")
        p.wait_for_function("document.querySelector('#u-ask-ai')?.textContent === 'Change'", timeout=3000)
        assert saved(env) == [0]
    finally:
        c.close()


@pytest.mark.parametrize("engine, w, h", [("chromium", 402, 778), ("webkit", 375, 667), ("chromium", 1280, 800)])
def test_a_second_tap_in_the_research_sheet_is_not_an_answer(engines, env, google, engine, w, h):  # noqa: F811
    c = engines(engine).new_context(viewport={"width": w, "height": h}, color_scheme="dark", has_touch=w < 700)
    c.route("https://**/*", lambda r: r.abort())
    c.add_cookies([{"name": whop_auth.COOKIE, "value": f"good-{OWNER}", "url": env.url}])
    p = c.new_page()
    p.set_default_timeout(25000)
    try:
        p.goto(env.url + "/?view=classic#board")
        p.wait_for_selector("#boardout .brow2.crow .u-hits")
        open_genie(p)

        def again():
            if p.locator("#u-ask-perm").count():
                p.evaluate("document.querySelector('#u-drawer .u-tabs [data-id=books]').click()")
                p.evaluate("document.querySelector('#u-drawer .u-tabs [data-id=genie]').click()")
            p.locator("#u-ask-q").fill(ASK)
            p.evaluate("document.activeElement.blur()")
        second_taps(p, "#u-ask button[type=submit]", "#u-ask-perm", "#u-drawer-body", 1, w < 700, again, lambda: not saved(env) and not google.requests)
        again()
        p.locator("#u-ask-q").press("Enter")
        too_soon(p, "#u-ask-perm")
        assert not saved(env) and not google.requests
    finally:
        c.close()


def test_both_sheets_say_the_same():
    web = Path(genie_ai.__file__).parent / "web"
    say = []
    for name in ("upgrade-hub.js", "upgrade.js"):
        src = (web / name).read_text(encoding="utf-8")
        part = src[src.index("const permHtml"):]
        say.append(re.sub(r"\s+", " ", re.sub(r"<[^>]*>", "|", part[part.index("`"):part.index("</div>`;")])))
    assert say[0] == say[1] and TITLE in say[0]


@pytest.mark.parametrize("engine, theme", [("chromium", "dark"), ("webkit", "light")])
def test_a_plain_question_is_answered_at_once_and_drawn(card, google, env, engine, theme):  # noqa: F811
    """the owner's own question of 2026-12-25: no panel, nothing to Google, the count large and in sight"""
    p = card(engine, theme=theme)
    typed(p, "How many times has he cleared")
    said = answer(p)
    assert p.locator("#hub-ask-out .h-talk-a > p strong").inner_text() == "6 of 10" and "went Over" in said and "Position" not in said
    assert not google.requests and not saved(env) and p.locator(PANEL).count() == 0
    fits(p, "#hub-ask .h-ans", .75)
    assert min(p.evaluate(CONTRAST, "#hub-ask-out .h-ans :is(p, dt, dd, b)")) >= 4.5
    box, foot = p.locator("#hub-ask-out .h-ans").bounding_box(), p.evaluate("Math.min(...[...document.querySelectorAll('.v3p-dock, .sc-tabbar, #sc-tabs')].filter(e => e.getClientRects().length).map(e => e.getBoundingClientRect().top), innerHeight)")
    assert box["y"] > 100 and box["y"] + box["height"] <= foot + 1, (box, foot)
    shot(p, f"cleared-{engine}-{theme}")
    p.locator("#hub-ask .h-ask-sugg button", has_text="Better line").click()
    p.wait_for_function("document.querySelector('#hub-ask-out').dataset.left === '23'")
    comparison = answer(p)
    assert "also lists Over 38.5" in comparison and "easier main line" in comparison
    assert p.locator("#hub-ask .h-ask-sugg button[aria-pressed=true]").inner_text() == "Better line"
    shot(p, f"books-{engine}-{theme}")
    p.locator("#hub-ask .h-ask-sugg button", has_text="Grader").click()
    p.wait_for_function("document.querySelector('#hub-ask-out').innerText.includes('Stake')")
    shot(p, f"pick-{engine}-{theme}")
