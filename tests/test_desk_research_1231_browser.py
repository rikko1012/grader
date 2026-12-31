"""Keep market, offer and entry identity through the live browser controls."""
import json
import time
from urllib.parse import urlsplit

import pytest

from tests.test_desk_hub_1231_browser import sample
from tests.test_upgrade_browser import browser, context, env  # noqa: F401


@pytest.fixture
def desk(browser, env, monkeypatch, request):  # noqa: F811
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_TOOLS_NEW", "1")
    monkeypatch.setenv("SCOUT_BOARD_FIRST", "0")
    now = int(time.time())
    data = json.loads(sample(now)[0])
    rows = [r for r in data["records"] if r["market"]["stat"] == "points"]
    data["records"] = rows
    # The alphabetically first quote is a different bet with the opposite model side.
    for r in rows[:]:
        if r["offer"]["platform"] == "fanduel":
            q = dict(r["offer"], platform="prizepicks", platform_label="PrizePicks",
                     offer_id="pp-" + r["player"]["key"], over={"offered": True, "payout": 1},
                     under={"offered": True, "payout": 1})
            rows.append(dict(r, offer=q, scout=dict(r["scout"], side="under", p_over=.4, p_under=.6, projection=20)))
    if getattr(request, "param", "") == "held":
        for r in rows:
            if r["offer"]["platform"] == "prizepicks":
                r["scout"].update(units_model=0, units=0, no_stake="entry_price")
    # Player 2's new BetRivers price is a comparison, with no matching research card.
    start = (now + 7200) * 1000
    quote = ["nba:player:espn:102", "p2", "points", "full_game", 21.5, 2.19, 1.70, "main", start, start]
    batch = {"event": "game1", "book": "betrivers", "label": "BetRivers", "seen": now * 1000, "rows": [quote]}

    def local(route):
        if not route.request.url.startswith(env.url + "/"):
            return route.abort()
        path = urlsplit(route.request.url).path
        if path == "/api/upgrade/desk-prices":
            return route.fulfill(json={"sport": "nba", "v": 1, "groups": [batch]})
        if path == "/api/upgrade/board" and "sport=nba" in route.request.url:
            return route.fulfill(json=data)
        if path == "/api/upgrade/game-books":
            return route.fulfill(json={"sport": "nba", "games": []})
        return route.continue_()

    c = context(browser, env)
    try:
        c.route("**/*", local)
        c.add_init_script("try{localStorage.setItem('scout-tour-v1','seen')}catch{}")
        p = c.new_page()
        p.set_default_timeout(12000)
        p.goto(env.url + "/#/tools?v3=markets&panel=pickem&lg=nba")
        p.locator("[data-field=plan]").select_option("prizepicks|power|2")
        p.locator(".pgd-market-row").first.wait_for()
        yield p
    finally:
        c.close()


def player(page, n):
    return page.get_by_role("button", name=f"Compare Player {n} 21.5 Points", exact=True)


def test_open_only_the_selected_offers_research(desk):
    p = desk
    player(p, 1).click()
    p.locator(".pgd-focus [data-desk=card]").click()
    p.locator("#hub-card:not([hidden])").wait_for()
    assert p.evaluate("GraderBoard.card()") == "nba|prizepicks|pp-p1"
    p.keyboard.press("Escape")
    p.locator(".pgd-nav [data-tab=outliers]").click()
    p.locator("[data-field=basis]").wait_for()
    assert not p.locator("[data-field=basis] option[value=pinnacle]").count()
    # Select Over to disambiguate the two price directions on a player.
    p.locator("[data-desk=filter]").first.click()
    p.locator("[data-field=side]").select_option("over")
    player(p, 2).click()
    assert "BetRivers" in p.locator(".pgd-focus .pgd-proof").inner_text()
    assert not p.locator(".pgd-focus [data-desk=card]:enabled").count()


def test_replacing_a_leg_and_disabling_the_entry_source(desk):
    p = desk
    for n in (1, 2):
        player(p, n).click()
        p.locator("[data-desk=add]").first.click()
    gross = p.locator("[data-field=gross]")
    gross.fill("4.5")
    gross.dispatch_event("change")
    assert "$1.620" in p.locator(".pgd-ticket").inner_text()
    player(p, 1).click()
    p.locator("[data-desk=add][aria-pressed=true]").click()
    player(p, 4).click()
    p.locator("[data-desk=add]").first.click()
    assert gross.input_value() == ""
    assert "$1.080" in p.locator(".pgd-ticket").inner_text()
    p.locator("[data-desk=filter]").first.click()
    p.locator("[data-desk=book-toggle][data-key=prizepicks]").click()
    assert not p.locator(".pgd-ticket [data-desk=remove], .pgd-ticket .pgd-breakdown").count()
    assert p.locator(".pgd-alert").inner_text().strip()


def test_missing_consensus_does_not_choose_over(desk):
    p = desk
    p.locator("[data-desk=source][data-key=market]").click()
    p.locator("[data-desk=filter]").first.click()
    p.locator("[data-desk=book-toggle][data-key=fanduel]").click()
    row = player(p, 1)
    assert not any(x in row.inner_text() for x in ("Over", "Under", "↑", "↓"))
    row.click()
    assert not p.locator(".pgd-focus [data-desk=add]").count()


@pytest.mark.parametrize("desk", ["held"], indirect=True)
def test_zero_units_support_manual_payout_checks_without_recommendations(desk):
    p = desk
    for n in (1, 2):
        card = player(p, n)
        assert "0U" in card.inner_text()
        assert card.locator(".pgd-cell").last.text_content().strip() == "0U"
        assert "Held" not in card.inner_text()
        card.click()
        assert "complete entry" in p.locator(".pgd-focus .pgd-proof").inner_text()
        assert not p.locator("[data-desk=add]").count()
        p.locator("[data-desk=study]").first.click()
    gross = p.locator("[data-field=gross]")
    gross.fill("3.25")
    gross.dispatch_event("change")
    study = p.locator(".pgd-ticket")
    for term in ("All picks hit", "36.0%", "2.78×", "3.25×", "stay at 0U"):
        assert term in study.inner_text()
    assert not study.locator(".is-good, .pgd-breakdown").count()
    assert "ROI" not in study.inner_text()
    assert "0U" in player(p, 1).inner_text()
    p.locator(".pgd-ticket [data-desk=remove]").first.click()
    assert gross.input_value() == ""
    assert not p.locator(".pgd-study").count()


def test_market_desk_describes_calculated_returns_without_claims(desk):
    import re

    def check_copy():
        copy = desk.locator(".pgd").evaluate("""e=>[e.textContent,
            ...[...e.querySelectorAll('[aria-label],[title],[placeholder]')].flatMap(n=>
                ['aria-label','title','placeholder'].map(k=>n.getAttribute(k)||''))].join(' ')""")
        assert not re.search(r"\b(?:profits?|profitable|wins?|winning|guarantee[ds]?)\b", copy, re.I)

    check_copy()
    for panel in ("arbs", "outliers", "odds", "changes", "dfs"):
        desk.locator(f".pgd-nav [data-tab={panel}]").click()
        desk.locator(f".pgd-nav [data-tab={panel}][aria-current]").wait_for()
        if panel == "arbs":
            desk.locator("[data-desk=limits]").first.click()
            for n in (0, 1):
                field = desk.locator(f"[data-field=manual{n}]")
                field.fill("2.1")
                field.dispatch_event("change")
            assert "Over return" in desk.locator(".pgd-manual").inner_text()
        check_copy()
