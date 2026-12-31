"""Typing the actual whole-entry return must not consume the next action."""
import pytest

from tests.test_desk_research_1231_browser import desk, browser, env, player  # noqa: F401


@pytest.mark.parametrize("desk", ["held"], indirect=True)
def test_held_entry_return_retains_focus_and_accepts_next_action(desk):  # noqa: F811
    p = desk
    p.set_viewport_size({"width": 390, "height": 660})
    for n in (1, 2):
        player(p, n).click()
        p.locator(".pgd-focus [data-desk=study]").first.click()
    entry = p.locator(".pgd-ticket")
    assert entry.evaluate("x => { const r=x.getBoundingClientRect(); return r.top >= 0 && r.top < innerHeight; }")
    gross = p.locator("[data-field=gross]")
    gross.fill("4.125")
    assert gross.evaluate("el=>el===document.activeElement")
    assert "4.125×" in entry.inner_text()
    market = p.locator("[data-desk=source][data-key=market]")
    market.click()
    assert market.get_attribute("aria-pressed") == "true"
    assert "4.125×" in entry.inner_text()
    assert "ROI" not in entry.inner_text()
    assert not entry.locator(".is-good, .pgd-breakdown").count()
    gross.fill("1")
    assert "3×" not in p.locator(".pgd-tiers").inner_text()
    assert "Enter" in p.locator(".pgd-tiers").inner_text()
    assert "Entered" not in entry.inner_text()
    gross.fill("3.75")
    entry.locator("[data-desk=remove]").first.click()
    assert gross.input_value() == ""
    assert "3×" in p.locator(".pgd-tiers").inner_text()
    assert "Entry check · 1 of 2" in entry.inner_text()
