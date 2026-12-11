"""ns-member-1 in a real browser (phone 390 px and desktop, the redesign members see): with SCOUT_NEWSPORT_MEMBER_WNBA / _VALORANT on in
this test env only, over a fixture snapshot built by the real sports member job, the existing board shows the sport tabs, a lettered
row and a Model estimate row, the research card opens, Valorant reads Maps 1-2 Over only; switches off, no tab. No network.
NS_SHOTS=<folder> keeps the screenshots."""
import os
import re
from pathlib import Path

import pytest

import server
from tests.test_upgrade_browser import browser, env, context, DESK, PHONE, no_h_scroll  # noqa: F401
from tests.test_workspace_newsports_1211 import S, SW, ns, offer, publish  # noqa: F401  (ns is the fixture)

SHOTS = Path(os.environ.get("NS_SHOTS") or "")
BAD = re.compile(r"\bundefined\b|\bNaN\b|\[object|\bhit rate\b|\bunvalidated\b|\bshadow\b|\bpending review\b|\bbeta\b", re.I)


def shot(p, name):
    if SHOTS.parts:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.wait_for_timeout(300)
        p.screenshot(path=str(SHOTS / f"{name}.png"))


def fixture_board(ns, monkeypatch, tmp_path):
    art = S.artifact(tmp_path)                                               # authorises wnba / prizepicks / points / full_game
    publish(ns, monkeypatch, "wnba", [offer(oid="w1", player="Jordan Avery-Holloway"),
                                      offer(oid="w2", stat="rebounds", line=6.5, player="Sam Reyes", team="CCC", opponent="DDD",
                                            teams=["CCC", "DDD"], match="CCC @ DDD")], art=art)
    publish(ns, monkeypatch, "valorant", [offer("valorant", "v1", stat="kills", scope="maps1_2", line=32.5, platform="underdog",
                                                sides=("over",), player="Kaito", team="Paper Rex", opponent="Sentinels",
                                                teams=["Paper Rex", "Sentinels"], match="Paper Rex vs Sentinels")],
            p_over=0.61, platform="underdog", art=art)
    monkeypatch.setenv(SW["wnba"], "1")
    monkeypatch.setenv(SW["valorant"], "1")


def open_board(browser, env, size, sport):
    c = context(browser, env, size)
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    page = c.new_page()
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    page.goto(env.url + f"/#/board?sport={sport}")
    tab = page.locator(f'[data-hub="sport"][data-id="{sport}"]')
    tab.wait_for(timeout=20000)
    tab.click()
    page.locator("#hub-table tr[data-record]").first.wait_for(timeout=15000)
    return c, page


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
def test_new_sport_board_and_card_match_the_existing_sports(browser, env, ns, monkeypatch, tmp_path, size):
    fixture_board(ns, monkeypatch, tmp_path)
    c, page = open_board(browser, env, size, "wnba")
    try:
        tabs = page.locator("#hub-sports").inner_text().upper()          # the redesign upper-cases tab labels
        assert "WNBA" in tabs and "VALORANT" in tabs and "MLB" not in tabs
        table = page.locator("#hub-table").inner_text()
        assert "Jordan Avery-Holloway" in table and "Sam Reyes" in table
        assert "model estimate" in page.locator("#hub-table tr[data-record]").filter(has_text="Sam Reyes").first.inner_text().casefold()
        assert not BAD.search(table), BAD.search(table).group(0)
        no_h_scroll(page)
        shot(page, f"ns-board-wnba-{size['width']}")
        page.locator("#hub-table tr[data-record]").filter(has_text="Jordan Avery-Holloway").locator(".h-player").first.click()
        page.locator("#hub-card-title").wait_for(timeout=10000)
        page.wait_for_function("!document.querySelector('#hub-card .h-detail-loading')||!/Loading/.test(document.querySelector('#hub-card .h-detail-loading').textContent)", timeout=10000)
        card = page.locator("#hub-card").inner_text()
        assert "points" in card.casefold() and not BAD.search(card), card[:400]
        no_h_scroll(page)
        shot(page, f"ns-card-wnba-{size['width']}")
        page.keyboard.press("Escape")
        page.locator('[data-hub="sport"][data-id="valorant"]').click()
        row = page.locator("#hub-table tr[data-record]").filter(has_text="Kaito").first
        row.wait_for(timeout=10000)
        text = row.inner_text()
        assert "maps 1-2" in text.casefold() and not BAD.search(text), text
        no_h_scroll(page)
        shot(page, f"ns-board-valorant-{size['width']}")
        row.locator(".h-player").first.click()
        page.locator("#hub-card-title").wait_for(timeout=10000)
        page.wait_for_function("!document.querySelector('#hub-card .h-detail-loading')||!/Loading/.test(document.querySelector('#hub-card .h-detail-loading').textContent)", timeout=10000)
        card = page.locator("#hub-card").inner_text()
        assert "maps 1-2" in card.casefold() and not BAD.search(card), card[:400]
        assert page.locator("#hub-card .v3p-maps-list, #hub-card [data-v3p-map], #hub-card .v3p-mapdetail").count() == 0   # no CS2 map panel
        adds = page.locator("#hub-card button").filter(has_text=re.compile(r"Add Under", re.I))
        assert all(not adds.nth(i).is_enabled() for i in range(adds.count()))        # Over only: Under can never be added
        assert "view only." in card.casefold() and "not connected" not in card.casefold()   # a Model estimate row: no status words
        no_h_scroll(page)
        shot(page, f"ns-card-valorant-{size['width']}")
        assert not page.errors, page.errors
    finally:
        c.close()


@pytest.mark.parametrize("size", [PHONE, DESK], ids=["390", "1440"])
def test_switches_off_show_no_new_sport_tab(browser, env, ns, monkeypatch, tmp_path, size):
    fixture_board(ns, monkeypatch, tmp_path)
    monkeypatch.delenv(SW["wnba"])
    monkeypatch.delenv(SW["valorant"])
    c = context(browser, env, size)
    c.add_cookies([{"name": server.UI_NEXT_COOKIE, "value": "next", "url": env.url}])
    page = c.new_page()
    try:
        page.goto(env.url + "/#/board")
        page.locator("#hub-sports [data-hub=sport]").first.wait_for(timeout=20000)
        tabs = page.locator("#hub-sports").inner_text().upper().split()
        assert "CS2" in tabs
        for word in ("WNBA", "CBB", "CFB", "MLB", "NHL", "VALORANT", "COD"):
            assert word not in tabs, tabs
        shot(page, f"ns-off-{size['width']}")
    finally:
        c.close()
