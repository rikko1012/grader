"""Exercise the actual rendered member app. Synthetic test boards only."""
import os
from pathlib import Path

import pytest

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
