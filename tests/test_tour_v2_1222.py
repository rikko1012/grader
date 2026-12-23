"""Server + Playwright mobile tests for /tour (interactive product tour to purchase)."""
import json
import re
from urllib.request import urlopen

import pytest

import plans
import server
import tour_v2
from tests.test_upgrade_browser import browser  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401


def test_tour_server_renders_real_plans_examples_and_no_banned_words(env):
    with urlopen(env.base + "/tour", timeout=5) as r:
        assert r.status == 200
        body = r.read().decode("utf-8")
    assert "hit rate" not in body.lower()
    assert "pg-tour-data" in body
    m = re.search(r'<script type="application/json" id="pg-tour-data">(.*?)</script>', body, re.S)
    assert m
    data = json.loads(m.group(1))
    assert set(data["examples"]) >= {"nfl", "nba", "cs2"}
    assert [p["key"] for p in data["plans"]] == list(plans.DEFAULT_SHOWN)
    for p in data["plans"]:
        assert p["url"].startswith("https://whop.com/checkout/")


def test_tour_mobile_full_flow_390px(browser, env):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    errors = []
    p = ctx.new_page()
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 and "/book-logos/" not in r.url else None)
    try:
        assert p.goto(env.base + "/tour?utm_source=meta").status == 200
        p.wait_for_selector("#tour[data-step='0'] h1")
        assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

        # Step 0 -> toggle line on welcome card -> Step 1
        books = p.locator("[data-act='home-app']")
        if books.count() >= 2:
            books.nth(1).tap()
            assert books.nth(1).get_attribute("aria-pressed") == "true"
        p.locator("[data-act='next']").tap()

        # Step 1: pain points
        p.wait_for_selector("#tour[data-step='1'] h1")
        p.locator("[data-act='pain']").nth(0).tap()
        p.locator("[data-act='pain']").nth(2).tap()
        assert "fix" in p.locator("[data-act='next']").inner_text().lower()
        p.locator("[data-act='next']").tap()

        # Step 2: personalized fix bridge
        p.wait_for_selector("#tour[data-step='2'] h1")
        assert "2 of 5" in p.locator("#stage").inner_text()
        p.locator("[data-act='next']").tap()

        # Step 3: sports & apps -> kinetic board builder -> Step 4
        p.wait_for_selector("#tour[data-step='3'] h1")
        p.locator("[data-act='sport']").first.tap()
        p.locator("[data-act='app']").first.tap()
        assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        p.locator("[data-act='build-preview']").tap()

        # Step 4: 4-pillar product showcase (Auto-Build default -> Line Edge -> Graded Cards -> Alerts + AI)
        p.wait_for_selector("#tour[data-step='4'] h1", timeout=5000)
        p.locator("[data-act='slip-mode'][data-id='3f']").tap()
        p.locator("[data-act='tab'][data-id='edge']").tap()
        assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        p.locator("[data-act='tab'][data-id='board']").tap()
        p.locator("[data-act='expand'][data-id='nfl']").tap()
        assert p.locator(".bars-box").count() >= 1
        p.locator("[data-act='bar']").first.tap()
        p.locator("[data-act='tab'][data-id='tools']").tap()
        assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        p.locator("[data-act='next']").tap()

        # Step 5: purchase plans with UTM forwarding
        p.wait_for_selector("#tour[data-step='5'] h1")
        href_wk = p.locator("#dock a.cta").get_attribute("href")
        assert "plan_4zOzRl7roBDFf" in href_wk and "utm_source=meta" in href_wk
        p.locator("[data-act='plan'][data-id='monthly']").tap()
        href_mo = p.locator("#dock a.cta").get_attribute("href")
        assert "plan_8d2GVuU7671mD" in href_mo and "$24.99/mo" in p.locator("#dock a.cta").inner_text()
        assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    finally:
        ctx.close()
    assert not errors, errors
