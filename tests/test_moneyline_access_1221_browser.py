"""League navigation and fresh inventory using local board and moneyline fixtures."""
import pytest

from tests.test_upgrade_browser import browser, context, env, no_h_scroll  # noqa: F401
from tests.test_ui_v3_views_browser import payloads, shot
from tests.test_ui_v3_moneylines_states_browser import Feeds, open_page, expansion_doc


@pytest.mark.parametrize(("width", "theme"), [(320, "dark"), (390, "light"), (430, "dark"), (1280, "light")])
def test_sportsbooks_without_espn_leagues(browser, env, monkeypatch, width, theme):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    monkeypatch.setenv("SCOUT_TOUR", "0")
    c = context(browser, env, {"width": width, "height": 844})
    c.add_init_script(f"localStorage.setItem('scout-theme','{theme}')")
    rich, me, errors = [], [], []

    def esports_only(route):
        response = route.fetch()
        doc = response.json()
        doc["sports"] = {"cs2": True}
        me.append(True)
        route.fulfill(response=response, json=doc)

    def unexpected(route):
        rich.append(True)
        route.fulfill(status=404, json={})

    c.route("**/api/upgrade/me*", esports_only)
    c.route("**/api/upgrade/game-books?*", unexpected)
    feeds = Feeds(payloads())
    feeds.mode.update(nba=404, nfl=404)
    c.route("**/api/moneyline-games?*", feeds.handle)
    c.route("**/api/moneylines", feeds.handle)
    p = c.new_page()
    p.set_default_timeout(8000)
    p.on("pageerror", lambda e: errors.append(str(e)))
    try:
        p.goto(env.url + "/#/books")
        link = p.locator("#hub-books-section .h-ml-entry")
        link.wait_for()
        assert me and p.locator("#hub-book-board").is_hidden()
        no_h_scroll(p)
        shot(p, f"entry-{width}")
        link.click()
        p.wait_for_selector("#v3-ml-section .v3x-division[aria-label=CS2] .v3x-ml")
        assert "v3=moneylines" in p.evaluate("location.hash")
        assert p.locator("[data-v3x-sport=nba]").is_hidden()
        assert not rich and not errors
        no_h_scroll(p)
        shot(p, f"games-{width}")
    finally:
        c.close()


def test_late_price_arrival_withdrawal_search_and_recovery(browser, env, monkeypatch):
    docs = payloads()
    soccer, _ = expansion_doc("soccer")
    monkeypatch.setenv("SCOUT_RESEARCH_1220", "1")
    c, p, f = open_page(browser, env, monkeypatch, {"width": 390, "height": 844},
                        docs=docs, mode={"soccer": soccer, "nba": "hang"})
    p.set_default_timeout(7000)
    try:
        p.wait_for_selector(".v3x-division[aria-label=Soccer] .v3x-ml")
        p.wait_for_timeout(1650)
        f.mode["nba"] = docs["nba"]
        refresh = p.locator("[data-v3x=ml-refresh]")
        refresh.click()
        p.wait_for_selector(".v3x-division[aria-label=NBA] .v3x-ml")
        assert p.locator("#v3-ml-title").bounding_box()["y"] >= 0
        shot(p, "late-arrival")
        pill = p.locator("[data-v3x-sport=soccer]")
        pill.click()
        search = p.locator("#v3-ml-section input[type=search]")
        search.fill("NoSuchClub")
        p.wait_for_selector(".v3x-ml-list .v3x-empty")
        assert pill.get_attribute("aria-pressed") == "true"
        search.fill("")
        p.wait_for_selector(".v3x-division[aria-label=Soccer] .v3x-ml")
        f.mode["soccer"] = dict(soccer, games=[])
        refresh.click()
        pill.wait_for(state="hidden")
        assert p.locator("[data-v3x-sport=all]").get_attribute("aria-pressed") == "true"
        assert not p.locator(".v3x-division[aria-label=Soccer] .v3x-ml").count()
        f.mode["soccer"] = soccer
        refresh.click()
        pill.wait_for()
        assert not p.errors
    finally:
        for route in f.hung:
            try:
                route.abort()
            except Exception:
                pass
        c.close()
