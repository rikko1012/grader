"""Use the local member page to test real keyboard and tap navigation."""
import os
from pathlib import Path
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, line, stamp
from tests.test_every_track_1223_browser import find
from tests.test_ui_v3_board_browser import ROW


def setup(page):
    now = time.time()

    def offer(i, stat, label, name="Níkola Jokić", team="DEN", period="full_game", book="underdog"):
        return line(i, now, stat=stat, player=name, player__name=name, player__team=team,
                    player__aka=["Joker"] if team == "DEN" else [],
                    player__opponent="NYK" if team == "DEN" else "DEN", event__label="DEN @ NYK",
                    market__stat_label=label, period=period, book=book,
                    market__period_label="Full game" if period == "full_game" else "1st quarter")

    body = board_of([
        offer(1, 'points', 'Points'),
        offer(2, 'pr', 'Pts + Rebs'),
        offer(3, 'assists', 'Assists', period='first_quarter'),
        offer(4, 'pp_3667b89283deb190', 'Fantasy Score', book='prizepicks'),
        offer(5, 'ud_7540d786231be34e', 'Fantasy Points'),
        offer(6, 'points', 'Points', name="C. O’Neal", team="NYK"),
        offer(7, 'assists', 'Assists', name="C. O’Neal", team="NYK"),
        offer(8, 'pra', 'Pts + Rebs + Asts'),
    ], board_at=stamp(now))

    def serve(route):
        if parse_qs(urlsplit(route.request.url).query).get("sport") == ["nba"]:
            return route.fulfill(status=200, content_type="application/json", body=body)
        route.fallback()

    page.route(re.compile(r"/api/upgrade/board[?]"), serve)


def capture(page, name):
    if dest := os.environ.get("SEARCH_SHOTS"):
        page.screenshot(path=Path(dest) / f"{name}.png")


@pytest.mark.parametrize("width,theme", [(320, "dark"), (390, "light"), (1280, "dark")])
def test_member_search(phone, width, theme, monkeypatch):
    monkeypatch.setenv("SCOUT_GENIE", "1")
    p = phone(path="/#/board?sport=nba", w=width, theme=theme, setup=setup, wait=".rx-markets-open")
    field = p.locator("#hub-q")
    for query, expected in [
        ("joker nba pts", "u1"),
        ("n. jokic pts + rebounds", "u2"),
        ("1q Jokic AST", "u3"),
        ("oneal nyk ast", "u7"),
        ("knicks assists", "u7"),
        ("nba denver pra", "u8"),
    ]:
        find(p, query)
        p.wait_for_function("""([sel,key])=>{
            const rows=document.querySelectorAll(sel);
            return rows.length===1 && rows[0].dataset.record===key;
        }""", arg=[ROW, f"nba|underdog|{expected}"])
    capture(p, f"athlete-{width}")
    field.press("ArrowDown")
    assert p.locator(f"{ROW} .h-player").first.evaluate("e=>document.activeElement===e")
    p.keyboard.press("ArrowUp")
    assert field.evaluate("e=>document.activeElement===e")
    find(p, "best nba overs")
    p.wait_for_selector(".h-gq-ask")
    assert p.locator(ROW).count() > 1
    find(p, "")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not p.errors


@pytest.mark.parametrize("width,theme", [(320, "dark"), (390, "light"), (1280, "dark")])
def test_market_search(phone, width, theme):
    p = phone(path="/#/board?sport=nba", w=width, theme=theme, setup=setup, wait=".rx-markets-open")
    p.locator(".rx-markets-open").click()
    modal = p.locator('dialog[data-kind="markets"]')
    field = modal.get_by_role("searchbox")
    rows = modal.locator(".rx-market-results [data-rx=market]")
    field.fill("NBA fantasy")
    assert rows.count() == 2
    field.press("Enter")
    assert modal.is_visible()
    field.fill("NBA pp fantasy")
    assert rows.count() == 1
    assert modal.locator("#rx-market-total").text_content() == "1 matching market"
    assert rows.first.get_attribute("data-rid") == "nba|pp_3667b89283deb190"
    field.press("ArrowDown")
    assert rows.first.evaluate("e=>document.activeElement===e")
    p.keyboard.press("ArrowUp")
    assert field.evaluate("e=>document.activeElement===e")
    field.fill("points")
    assert rows.count() == 1
    field.fill("nba pts + rebs")
    assert rows.count() == 1 and rows.first.get_attribute("data-rid") == "nba|pr"
    capture(p, f"market-{width}")
    assert modal.evaluate("e=>e.scrollWidth<=e.clientWidth")
    if width == 390:
        rows.first.tap()
    else:
        field.press("Enter")
    modal.wait_for(state="hidden")
    assert p.locator("#hub-stat").input_value() == "nba|pr"
    assert p.locator(ROW).count() == 1 and "Pts + Rebs" in p.locator(ROW).first.inner_text()
    assert not p.errors


def test_full_name_cannot_come_from_the_matchup_and_another_player(phone, monkeypatch):
    monkeypatch.setenv("SCOUT_GENIE", "1")
    now = time.time()
    def matchup(page):
        offers = [
            line(i, now, stat="points", player=name, player__name=name, player__team=team,
                 player__opponent=other, event__label="Orlando vs New York", market__stat_label="Points", book="underdog")
            for i, (name, team, other) in enumerate([
                ("Orlando Robinson", "NYK", "ORL"), ("Mitchell Robinson", "ORL", "NYK")
            ], 1)
        ]
        body = board_of(offers, board_at=stamp(now))
        def serve(route):
            if parse_qs(urlsplit(route.request.url).query).get("sport") == ["nba"]:
                return route.fulfill(status=200, content_type="application/json", body=body)
            return route.fallback()
        page.route(re.compile(r"/api/upgrade/board[?]"), serve)

    p = phone(path="/#/board?sport=nba", w=390, theme="dark", setup=matchup, wait=ROW)
    for query, count in [("Robinson", 2), ("Orlando Robinson", 1), ("Orlando points", 2), ("orlando  róbinson", 1)]:
        find(p, query)
        p.wait_for_function("([row,n])=>document.querySelectorAll(row).length===n", arg=[ROW, count], timeout=4500)
        if count == 1:
            assert "Orlando Robinson" in p.locator(ROW).first.inner_text()
    assert not p.errors


def test_board_search_uses_current_offers_and_respects_app_filter(phone, monkeypatch):
    from tests.test_member_navigation_1226_browser import app

    monkeypatch.setenv("SCOUT_GENIE", "1")
    p = phone(path="/#/board?sport=nba", w=320, theme="light", setup=setup, wait=".rx-markets-open")
    p.set_default_timeout(4500)

    def expect(query, key):
        find(p, query)
        p.wait_for_function("""([sel,key])=>{
            const rows=document.querySelectorAll(sel);
            return key?rows.length===1&&rows[0].dataset.record===key:rows.length===0;
        }""", arg=[ROW, key], timeout=4500)

    expect("PP fantasy score", "nba|prizepicks|p4")
    expect("Underdog Jokić fantasy score", "nba|underdog|u5")
    expect("UD 1Q AST", "nba|underdog|u3")
    assert p.locator('#hub-platform [data-id="all"]').get_attribute("aria-pressed") == "true"
    find(p, "")
    app(p, "underdog")
    expect("PP fantasy score", "")
    assert p.locator('#hub-platform [data-id="underdog"]').get_attribute("aria-pressed") == "true"
    expect("UD fantasy score", "nba|underdog|u5")
    p.keyboard.press("ArrowDown")
    assert p.locator(f"{ROW} .h-player").first.evaluate("e=>document.activeElement===e")
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not p.errors
