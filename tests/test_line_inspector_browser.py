"""Local v3 member journeys. The Results inspector must not alter the selection rail or request data."""

import os
from pathlib import Path

import pytest

from tests.test_card_factors_browser import FLAGS, WANT
from tests.test_ui_v3_card_layout3_browser import INIT, clean, open3
from tests.test_ui_v3_player_browser import DESK, PHONE, setup
from tests.test_upgrade_browser import browser, context, env  # noqa: F401

PANEL = "#hub-detail .li-study"


@pytest.fixture(autouse=True)
def flags(monkeypatch):
    for key in FLAGS:
        monkeypatch.setenv(key, "1")


def journey(browser, env, monkeypatch, sport, size, theme):  # noqa: F811
    setup(env, monkeypatch, theme)
    c = context(browser, env, size)
    c.route("**/*", lambda r: r.fallback() if r.request.url.startswith(env.url + "/") else r.abort())
    c.add_init_script(INIT % theme)
    p = c.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(env.url + "/#all-sports")
    p.wait_for_selector("#hub-rows tr[data-record]")
    p.wait_for_function("document.querySelector('#hub-sports').textContent.includes('NFL')")
    open3(p, sport, WANT[sport][0])
    panel = p.locator(PANEL)
    panel.wait_for(state="visible")
    assert not panel.evaluate("d => d.open")
    return c, p, panel


def proof(p, panel, name):
    panel.evaluate("node => node.scrollIntoView({block: 'center'})")
    p.wait_for_timeout(240)
    clean(p)
    assert panel.evaluate("d => d.scrollWidth <= d.clientWidth + 1")
    path = os.environ.get("V3_INSPECT_SHOTS")
    if path:
        Path(path).mkdir(exist_ok=True, parents=True)
        p.screenshot(path=str(Path(path) / f"fixture-{name}.png"))


def rail(p):
    return p.locator("#hub-decision").evaluate(
        """node => [node.innerText, node.querySelector('select')?.value,
              Array.from(node.querySelectorAll('button'), b => [b.disabled,b.getAttribute('aria-pressed')])]"""
    )


@pytest.mark.parametrize("size,theme", [(DESK, "dark"), (PHONE, "light")], ids=["desktop", "phone"])
def test_workload_selected_game_and_window(browser, env, monkeypatch, size, theme):  # noqa: F811
    c, p, panel = journey(browser, env, monkeypatch, "nba", size, theme)
    try:
        before = rail(p)
        reads = []
        p.on("request", lambda req: reads.append(req.url) if "/api/upgrade/line?" in req.url else None)
        panel.locator("summary").press("Enter")
        buttons = panel.locator(".li-switch button")
        assert buttons.count() == 3
        assert "0.632" in panel.inner_text() and "0.639" in panel.inner_text()  # 203 / 321 vs 20.5 / 32.1
        buttons.first.press("Space")
        assert "0.683" in panel.inner_text()
        buttons.last.click()
        proof(p, panel, f"nba-{size['width']}-{theme}")
        assert buttons.last.get_attribute("aria-pressed") == "true"
        assert "0.586" in panel.inner_text() and "−7.4%" in panel.inner_text()
        assert rail(p) == before
        assert not reads
        p.locator('#hub-detail [data-v3p-bar="1"]').click()
        assert "Selected" in panel.inner_text() and "31 min" in panel.inner_text()
        assert "0.661" in panel.inner_text()
        p.locator('#hub-detail [data-v3p-n="5"]').click()
        assert "5 games" in panel.inner_text()
        assert "0.675" in panel.inner_text()  # 108 / 160
        assert rail(p) == before
        p.locator('#hub-decision .h-side-toggle button[data-id="over"]').click()
        p.wait_for_function("document.querySelector('.li-study summary')?.textContent.includes('Over 20.5')")
        assert "52.0%" in panel.inner_text() and "48.0%" not in panel.inner_text()
        assert "Under needs" not in panel.inner_text()
        panel.locator("summary").click()
        assert not panel.evaluate("d => d.open")
        clean(p)
    finally:
        c.close()


@pytest.mark.parametrize("sport,theme", [("cs2", "dark"), ("lol", "light")])
def test_series_and_alternate_line(browser, env, monkeypatch, sport, theme):  # noqa: F811
    c, p, panel = journey(browser, env, monkeypatch, sport, PHONE, theme)
    try:
        before = rail(p)
        panel.locator("summary").click()
        proof(p, panel, sport + "-390-" + theme)
        assert rail(p) == before
        if sport == "lol":
            assert "Per-game projection effect" in panel.inner_text()
            assert "+2.1%" in panel.inner_text() and "−1.2%" in panel.inner_text()
            assert "Team win price" in panel.inner_text()
            assert "Book-implied" not in panel.inner_text()
        else:
            assert "19.25" in panel.inner_text()
            assert "Team win price" in panel.inner_text() and "Book-implied" in panel.inner_text()
            sel = p.locator("#hub-card-line")
            alt = sel.locator("option").filter(has_text="34.5").first
            sel.select_option(value=alt.get_attribute("value"))
            p.wait_for_function("document.querySelector('.li-study summary')?.textContent.includes('34.5')")
            assert "17.25" in panel.inner_text() and "19.25" not in panel.inner_text()
            assert "Book-implied · Over 38.5" not in panel.inner_text()
        clean(p)
    finally:
        c.close()
