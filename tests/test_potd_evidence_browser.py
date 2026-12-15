"""Confirm the daily explanation with the live member shell and frozen fixture data."""

import os
from pathlib import Path

import pytest

import potd
from tests.test_potd_browser import DESK, PHONE, page, pick
from tests.test_upgrade_browser import browser, env  # noqa: F401


@pytest.mark.parametrize("size", [PHONE, DESK])
def test_member_can_verify_the_daily_pick_without_private_fields(browser, env, monkeypatch, size):  # noqa: F811
    monkeypatch.setenv("SCOUT_POTD", "1")
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("UI_NEXT", "1")
    potd.reset()
    p = pick()
    p["selection"] = {
        "policy": "potd-evidence-2",
        "eligible": 46,
        "rank": 1,
        "restricted": False,
        "support": 6,
        "decisions": 9,
        "pushes": 1,
        "group_n": 120,
        "read_rev": "private-v1",
    }
    potd.freeze("cs2", p)
    c, tab = page(browser, env, size)
    try:
        summary = tab.locator(".pd-proof summary")
        summary.focus()
        summary.press("Enter")
        panel = tab.locator(".pd-proof")
        panel.locator("p").first.wait_for()
        copy = panel.inner_text()
        assert "6 of 9" in copy and "1 push" in copy and "120" in copy
        assert "Ranked 1 of 46" in copy and "private-v1" not in copy and "payout" in copy
        assert tab.locator(".pd-dots i.is-for").count() == 6
        assert tab.evaluate("document.documentElement.scrollWidth - innerWidth") <= 1
        if out := os.environ.get("AB_SHOTS"):
            tab.locator(".pd-card").screenshot(
                path=str(Path(out) / f"fixture-selection-{size['width']}.png")
            )
        summary.click()
        assert not tab.locator(".pd-proof[open]").count()
        assert not tab.errors
    finally:
        c.close()
        potd.reset()
