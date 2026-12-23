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

        assert "60.4%" in p.locator(".ring-wrap").get_attribute("aria-label")
        p.locator("[data-act='home-app'][data-id='prizepicks']").first.tap()
        assert "Lean" in p.locator(".ring-wrap").inner_text()
        p.locator("[data-act='quick'][data-id='slips']").tap()
        p.locator("[data-act='mode'][data-id='corr']").tap()
        assert "Why these go together" in p.locator("#stage").inner_text()
        p.locator("[data-act='tab'][data-id='edge']").tap()
        p.locator("[data-act='home-app'][data-id='prizepicks']").first.tap()
        assert "Under 5.0" in p.locator(".chart-head").inner_text()
        p.locator("[data-act='back']").tap()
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
        p.locator("[data-act='sport'][data-id='nba']").tap()
        p.locator("[data-act='app'][data-id='underdog']").tap()
        assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        p.locator("[data-act='build-preview']").tap()

        # Step 4: 4-pillar product showcase (Auto-Build default -> Line Edge -> Graded Cards -> Alerts + AI)
        p.wait_for_selector("#tour[data-step='4'] h1", timeout=5000)
        p.locator("[data-act='mode'][data-id='top']").tap()
        p.locator("[data-act='slip-mode'][data-id='3']").tap()
        p.locator("[data-act='generate']").tap()
        assert p.locator(".slip-leg").count() == 3
        assert all("NBA" in leg and "Lean" not in leg for leg in p.locator(".slip-leg").all_inner_texts())
        p.locator("[data-act='tab'][data-id='edge']").tap()
        assert "No matching replay" in p.locator("#stage").inner_text()
        assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        p.locator("[data-act='tab'][data-id='board']").tap()
        p.locator("[data-act='expand'][data-id='nba']").tap()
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


def test_public_builds_obey_scope_and_conflict_rules():
    from pathlib import Path
    source = json.loads(Path("web/v3/landing-multi3.json").read_text(encoding="utf8"))
    assert not tour_v2._tour_slips(source, ("dota",), {"underdog"})
    assert not tour_v2._tour_slips(source, ("nba",), {"kalshi"})
    for app in ("prizepicks", "underdog"):
        pools = tour_v2._tour_slips(source, ("nba","nfl","cs2"), {app})
        assert set(pools) == {app}
        pool = pools[app]
        for key, combos in pool["options"].items():
            sports, size = key.split("/")
            assert len({frozenset(ids) for ids in combos}) == len(combos)
            for ids in combos:
                legs = [pool["legs"][i] for i in ids]
                assert len(legs) == len({l["match"] for l in legs}) == int(size)
                assert len({l["name"] for l in legs}) == len(legs)
                assert all(l["sport"] in sports.split(",") and l["grade"][0] in "AB" for l in legs)
