"""tour-update-1221 in a real browser, against the real Handler with fixture data only (tests/test_tour_1220_browser.py's setup, plus
SCOUT_WB_POLISH=1 as production runs it: the bell, What's new and the "?" button are in the bundle).

- The guide, opened by its own link (no board paint first), shows the new sections on a 390 px phone (WebKit, touch) and on desktop,
  with no sideways scroll and none of the words a member page must not use.
- The walkthrough's new steps (Research views, Notifications and help) anchor to the real element on desktop and on the phone.
- A shared research view link never opens the tour by itself.
TOUR_SHOTS=<folder> keeps element screenshots of each new guide section (phone + desktop)."""
import re

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_tour_1220_browser import (  # noqa: E402,F401
    ROW, SHOTS, DESK, board, browser, env, flags, member, pw, walk, webkit)
from tests.test_upgrade_browser import no_h_scroll  # noqa: E402

PHONE390 = {"width": 390, "height": 844}
NEW = ("research", "notify")
BANNED = (r"hit\s*rate", r"\bwins? more\b", r"\bprofit", r"\bguaranteed?\b", r"\bNo bet\b", r"\bunsure\b", r"\bupdating\b",
          r"\bpick ?finder\b", r"\b(?:he|she|him|her|his|hers)\b")


def polish(monkeypatch, on="1"):
    flags(monkeypatch, on)
    monkeypatch.setenv("SCOUT_WB_POLISH", "1")
    monkeypatch.setenv("SCOUT_WB_ALERTS", "1")


def overlap(a, b):
    ox = max(0, min(a["right"], b["right"]) - max(a["left"], b["left"]))
    oy = max(0, min(a["bottom"], b["bottom"]) - max(a["top"], b["top"]))
    return ox * oy


def guide_checks(p, tag):
    p.wait_for_selector("#sc-guide:not([hidden])", timeout=30000)
    p.wait_for_timeout(400)
    hs = p.evaluate("[...document.querySelectorAll('#sc-guide h2')].map(h => h.textContent)")
    for h in ("Board", "Research views", "Player card", "Slips", "My picks", "Notifications, What\u2019s new and Community", "More, account and help"):
        assert h in hs, (h, hs)
    toc = p.evaluate("[...document.querySelectorAll('#sc-guide [data-guide-jump]')].map(b => b.getAttribute('data-guide-jump'))")
    assert "research" in toc and "notify" in toc, toc
    sec = lambda sid: p.evaluate(f"document.getElementById('sc-guide-{sid}').innerText")       # noqa: E731
    assert "open lines" in sec("sports")
    assert "Model grade" in sec("grades") and "0U" in sec("grades")
    research = sec("research")
    for t in ("Props", "Form", "Model vs. market", "Line gaps", "Games", "Players", "Defense", "Community", "Refine", "Copy link",
              "Since you last looked", "never change a grade"):
        assert t in research, (t, research)
    card = sec("card")
    for t in ("Matchup", "Line history", "Odds", "Role", "Splits and Test line", "never change the grade"):
        assert t in card, (t, card)
    slips = sec("slips")
    assert "Slip check" in slips and "Explain this slip" in slips and "Sportsbook slip" in slips, slips
    assert "never places a bet" in slips
    picks = sec("picks")
    for t in ("Updates on your tracked picks", "Line seen vs close", "My tendencies", "Review this slip", "Share", "Sportsbook picks"):
        assert t in picks, (t, picks)
    notify = sec("notify")
    assert "Bell" in notify and "What\u2019s new" in notify and "Never a win, loss or money total" in notify and "?" in notify, notify
    assert "? button in the header" in sec("more")
    assert "Price research" in sec("edge") and "In Arbitrage, a Stake calculator" in sec("edge") and "In EV: Advanced EV" not in sec("edge")
    text = p.evaluate("document.getElementById('sc-guide').innerText")
    for bad in BANNED:
        assert not re.search(bad, text, re.I), bad
    no_h_scroll(p)
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        for sid in ("research", "card", "slips", "picks", "edge", "notify", "more"):
            # the guide scrolls inside #hub-center under a fixed header: put the section's heading just under it, then the viewport
            p.evaluate("""sid => { const s = document.getElementById('sc-guide-' + sid), c = document.getElementById('hub-center');
              s.scrollIntoView({block: 'start'}); const bar = document.querySelector('.sc-v3-bar');
              const top = bar ? bar.getBoundingClientRect().bottom : 0, d = s.getBoundingClientRect().top - top - 12;
              if (c && c.scrollHeight > c.clientHeight) c.scrollTop += d; else window.scrollBy(0, d); }""", sid)
            p.wait_for_timeout(300)
            p.screenshot(path=str(SHOTS / f"{tag}-guide-{sid}.png"))


def test_guide_new_sections_desktop(browser, env, monkeypatch):
    polish(monkeypatch)
    c, p = member(browser, env, DESK)
    try:
        p.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}")
        p.goto(env.url + "/#/tools?v3=guide")                                         # its own link: no board paint first
        p.wait_for_function("!!window.scoutTour && !!window.scoutBell", timeout=30000)
        guide_checks(p, "desktop")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_guide_new_sections_phone_390(webkit, env, monkeypatch):
    polish(monkeypatch)
    c, p = member(webkit, env, PHONE390, phone=True)
    try:
        p.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch(e){}")
        p.goto(env.url + "/#/tools?v3=guide")
        p.wait_for_function("!!window.scoutTour && !!window.scoutBell", timeout=30000)
        guide_checks(p, "phone390")
        assert not p.errors, p.errors
    finally:
        c.close()


ANCHOR = {"research": "#hub-board-section .rx-bar", "notify": ".sc-v3-bar [data-v3-bell]"}


def step_anchors(p, tap, tag):
    """Walk from the first step; at each new step its spotlight sits on the real element."""
    got = {}
    for _ in range(16):
        p.wait_for_function("(() => { const c = document.querySelector('.sc-tour__card'); return c && !c.hasAttribute('aria-busy') && c.getAttribute('data-step'); })()", timeout=20000)
        p.wait_for_timeout(500)
        step = p.evaluate("document.querySelector('.sc-tour__card').getAttribute('data-step')")
        if step in NEW and step not in got:
            spot = p.evaluate("document.querySelector('.sc-tour__spot').getBoundingClientRect().toJSON()")
            el = p.evaluate(f"(() => {{ const e = [...document.querySelectorAll({ANCHOR[step]!r})].find(x => x.getClientRects().length); return e ? e.getBoundingClientRect().toJSON() : null; }})()")
            assert el and el["width"] > 8 and el["height"] > 8, (step, el)
            assert overlap(spot, el) >= 0.5 * min(el["width"] * el["height"], spot["width"] * spot["height"]), (step, spot, el)
            got[step] = p.evaluate("document.getElementById('sc-tour-b').textContent")
            if SHOTS.parts:
                SHOTS.mkdir(parents=True, exist_ok=True)
                p.screenshot(path=str(SHOTS / f"{tag}-step-{step}.png"))
        if p.locator(".sc-tour__card [data-tour=next]").count() == 0:
            break
        loc = p.locator(".sc-tour__card [data-tour=next]").first
        loc.tap() if tap else loc.click()
    return got


@pytest.mark.parametrize("engine, size", [("chromium", DESK), ("webkit", PHONE390)])
def test_new_steps_anchor_to_real_elements(browser, webkit, env, monkeypatch, engine, size):
    polish(monkeypatch)
    phone = engine == "webkit"
    c, p = member(webkit if phone else browser, env, size, phone=phone)
    try:
        board(p, env)
        p.wait_for_function("!!window.scoutBell && !!document.querySelector('.sc-v3-bar [data-v3-bell]')", timeout=15000)
        p.wait_for_selector(".sc-tour:not([hidden])", timeout=15000)                   # still opens by itself on the plain board
        got = step_anchors(p, phone, "phone390" if phone else "desktop")
        assert set(got) == set(NEW), got
        assert "research views" in got["research"] and "Refine" in got["research"], got["research"]
        assert ("Explore" in got["research"]) is phone, got["research"]
        assert "bell" in got["notify"] and "What\u2019s new" in got["notify"], got["notify"]
        p.keyboard.press("Escape") if not phone else p.locator(".sc-tour__card .sc-tour__x").tap()
        p.wait_for_selector(".sc-tour", state="hidden")
        assert not p.errors, p.errors
    finally:
        c.close()


def test_full_walk_with_polish_still_passes_every_step_check(browser, env, monkeypatch):
    """The 1220 walk checks (spotlight on a real element, card on screen, 44 px targets, announced, focus kept) on every step,
    the new ones included."""
    polish(monkeypatch)
    c, p = member(browser, env, DESK)
    try:
        board(p, env)
        p.wait_for_selector(".sc-tour:not([hidden])", timeout=15000)
        seen = walk(p, False, "desktop-1221")
        assert seen[:2] == ["sports", "row"] and seen[-1] == "more", seen
        assert seen.index("research") < seen.index("card") and seen.index("notify") == len(seen) - 2, seen
        p.keyboard.press("Escape")
        p.wait_for_selector(".sc-tour", state="hidden")
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("path", ["/?research=eyJ2IjoxfQ#/board?sport=cs2", "/?research=nope#/board?sport=all", "/#/board?research=nope"])
def test_never_opens_by_itself_over_a_shared_research_view(browser, env, monkeypatch, path):
    polish(monkeypatch)
    c, p = member(browser, env, DESK)
    try:
        p.goto(env.url + path)
        p.wait_for_function("!!window.scoutTour", timeout=30000)
        p.wait_for_selector(ROW, timeout=30000)
        p.wait_for_timeout(4500)
        assert p.locator(".sc-tour:not([hidden])").count() == 0
        assert p.evaluate("localStorage.getItem('scout-tour-v1')") is None
        assert not p.errors, p.errors
    finally:
        c.close()


@pytest.mark.parametrize("engine, size", [("chromium", DESK), ("webkit", PHONE390)])
def test_first_step_explains_and_highlights_the_active_sport_picker(browser, webkit, env, monkeypatch, engine, size):
    """The catalog may include empty leagues. Teach the actual control, without promising one tab per league."""
    polish(monkeypatch)
    phone = engine == "webkit"
    c, p = member(webkit if phone else browser, env, size, phone=phone)
    try:
        board(p, env)
        p.wait_for_selector(".sc-tour:not([hidden]) [data-step=sports]:not([aria-busy])", timeout=15000)
        p.wait_for_selector(".rx-sport-list:visible", timeout=10000)
        p.wait_for_timeout(400)
        if SHOTS.parts:
            SHOTS.mkdir(parents=True, exist_ok=True)
            p.screenshot(path=str(SHOTS / f"{engine}-sports-intro.png"), scale="css")
        b = p.locator("#sc-tour-b").inner_text()
        assert "sport count" in b and "open lines" in b and "Your board covers" not in b, b
        target = p.locator(".sc-tour__spot").bounding_box()
        for selector in (".rx-sport-list", "#hub-sports"):
            tab = p.locator(selector).bounding_box()
            assert target and tab and target["x"] <= tab["x"] + 1
            assert target["x"] + target["width"] >= min(size["width"] - 4, tab["x"] + tab["width"]) - 1
        p.locator(".sc-tour__card .sc-tour__skip").click()
        p.locator(".rx-sport-list").click()
        p.wait_for_selector(".rx-sports-menu", timeout=5000)
        assert p.locator(".rx-sports-menu [data-rx=chooseSport]").count() == p.locator(
            '#hub-sports button[data-hub="sport"][data-id]:not([hidden]):not(:disabled)').count()
        no_h_scroll(p)
        assert not p.errors, p.errors
    finally:
        c.close()
