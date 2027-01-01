"""Exercise the actual rendered member app. Synthetic test boards only."""
import os
from pathlib import Path

import pytest

from tests.conftest import board_tools
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401
from tests.test_ui_v3_board_browser import ROW, open_board

SCREEN = os.environ.get("RESEARCH_SHOTS")


def capture(page, name, locator=None):
    if SCREEN:
        out = Path(SCREEN)
        out.mkdir(parents=True, exist_ok=True)
        (locator or page).screenshot(path=str(out / (name + ".png")))


def select_view(page, name):
    button = page.locator(".rx-bar [data-rx=pane][data-rid=" + name + "]")
    if not button.is_visible():
        page.locator(".rx-bar [data-rx=more]").click(timeout=2000)
        button = page.locator("dialog.rx-sheet [data-rx=pane][data-rid=" + name + "]")
    button.click(timeout=3000)
    page.wait_for_timeout(110)


@pytest.mark.parametrize("width,theme", [(390, "dark"), (1280, "dark"), (320, "light"), (1024, "light")])
def test_research_modes(browser, env, monkeypatch, width, theme):
    c, page = open_board(browser, env, monkeypatch, "/#all-sports", {"width": width, "height": 844}, theme)
    page.set_default_timeout(3500)
    warnings = []
    page.on("console", lambda m: warnings.append(m.text) if m.type == "warning" and "board tools" in m.text else None)
    try:
        tag = f"{width}-{theme}-"
        page.wait_for_selector(".rx-bar")
        capture(page, tag + "start")
        for mode in ["form", "games", "players", "defense", "signals", "community", "gaps", "board", "form"]:
            select_view(page, mode)
            if mode != "board":
                pane = page.locator("#hub-board-section .rx-body:visible").first
                if not pane.is_visible():
                    capture(page, tag + "failed-" + mode)
                assert pane.is_visible(), (mode, warnings)
                assert pane.inner_text().strip(), mode
                assert "undefined" not in pane.inner_text()
                assert "NaN" not in pane.inner_text()
            else:
                assert page.locator(ROW).first.is_visible()
            capture(page, tag + mode)
            no_h_scroll(page)
            assert not page.errors, (mode, page.errors)
            assert not warnings
        assert page.locator(".rx-body:visible table tr").count() > 1
        page.click(".rx-bar [data-rx=filters]")
        page.wait_for_selector("dialog.rx-sheet[open]")
        capture(page, tag + "filters")
        page.locator("dialog.rx-sheet summary").filter(has_text="Recent results").click()
        numbers = page.locator("dialog.rx-sheet [data-range=l10] input[type=number]")
        numbers.first.fill("86")
        numbers.last.fill("45")
        page.click("dialog.rx-sheet [data-rx=apply]")
        assert page.locator("#rx-problem").inner_text()
        numbers.first.fill("0")
        numbers.last.fill("100")
        page.select_option("dialog.rx-sheet [data-rxf=order]", "diff")
        page.click("dialog.rx-sheet [data-rx=apply]")
        assert not page.locator("dialog.rx-sheet").is_visible()
        page.wait_for_selector(".rx-body:visible table")
        assert not page.errors
    finally:
        c.close()


@pytest.mark.parametrize("width,theme", [(320, "light"), (390, "dark"), (1280, "light")])
def test_sport_picker_reflects_resolved_tabs_and_preserves_book_row(browser, env, monkeypatch, width, theme):
    c, p = open_board(browser, env, monkeypatch, "/#all-sports", {"width": width, "height": 740}, theme)
    p.set_default_timeout(6000)
    try:
        p.wait_for_function("document.querySelectorAll('#hub-sports button[data-hub=sport]').length>=3")
        p.wait_for_timeout(200)
        trigger = p.locator(".rx-sport-list")
        rail = p.locator("#hub-sports")
        book = p.locator("#hub-platform")
        choices = p.locator("dialog.rx-sheet[open] .rx-sports-menu")
        sports = sorted(rail.locator("[data-hub=sport]").evaluate_all("ns=>ns.map(n=>n.dataset.id)"))
        assert "all" in sports
        # the button's first number waits a second (no "1 sport" while the others arrive)
        p.wait_for_function("t => document.querySelector('.rx-sport-list').textContent.trim() === t", arg=f"{len(sports)-1} sports")
        if width < 450:
            board_tools(p)                       # cards-1223: on a phone the app pills stand under the tools button
            assert book.bounding_box()["width"] > 100
            assert book.bounding_box()["y"] >= rail.bounding_box()["y"] + rail.bounding_box()["height"] - 1
            assert book.locator("[data-id=all]").is_visible()
        trigger.click()
        capture(p, f"{width}-{theme}-sports")
        assert sorted(choices.locator("[data-rx=chooseSport]").evaluate_all("ns=>ns.map(n=>n.dataset.rid)")) == sports
        assert choices.locator("[data-rid=all]").count() == 1
        assert choices.locator("section[aria-label=Sports] [data-rid=nba]").count() == 1
        assert choices.locator("section[aria-label=Esports] [data-rid=cs2]").count() == 1
        assert choices.evaluate("n=>n.scrollWidth<=n.clientWidth+1")
        p.keyboard.press("Escape")
        p.wait_for_function("document.activeElement.matches('.rx-sport-list')")
        trigger.click()
        choices.locator("[data-rid=nba]").click()
        p.wait_for_selector('#hub-sports [data-id=nba][aria-pressed=true]')
        assert not choices.is_visible()
        trigger.click()
        assert choices.locator("[data-rid=nba]").get_attribute("aria-pressed") == "true"
        # Inventory changes while the menu is already open. A reservation is not a sport.
        p.evaluate("""() => {
          const tab=document.querySelector('#hub-sports button[data-id=cs2]');
          const check=document.createElement('button');
          check.dataset.reserving='cs2'; check.disabled=true;
          tab.replaceWith(check);
        }""")
        p.wait_for_function("!document.querySelector('.rx-sports-menu [data-rid=cs2]')")
        assert choices.locator("[data-rx=chooseSport]").count() == len(sports) - 1
        assert not p.errors
        no_h_scroll(p)
    finally:
        c.close()
