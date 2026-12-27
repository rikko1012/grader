"""Interactive opponent comparisons. The rankings and games are local test data."""
import json
import time

import pytest
import research_index

from tests.test_research_game_views_browser import NBA, OTHER, open_games
from tests.test_research_views_browser import capture, select_view
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401


def ranks(sport, now):
    labels = dict(points="Points", assists="Assists", rebounds="Rebounds", pra="Points + rebounds + assists",
                  blocks="Blocks", turnovers="Turnovers")
    rows = [[team, stat, (4.5 + k) * (5 - (i+k) % 4), 20 + k, 10 + k, 3.5*(4.5 + k), (i+k) % 4+1, 4, "", "", "t"+str(i)]
            for i, team in enumerate(["BOS", "NYK", "MIA", "CHI"]) for k, stat in enumerate(labels)]
    return json.dumps(dict(sport=sport, at=int(time.time()), days=120, source="Test archive", labels=labels,
                           unit="game", min_games=5, min_teams=4, players=[], defense=rows)).encode()


@pytest.mark.parametrize("width", [390, 1280, 320])
def test_open_ranked_props_and_use_radar(browser, env, monkeypatch, width):
    monkeypatch.setattr(research_index, "snapshot", ranks)
    ctx, page = open_games(browser, env, monkeypatch, width)
    try:
        select_view(page, "defense")
        box = page.locator(".rx-compare")
        box.wait_for(timeout=4500)
        assert box.locator(".rx-radar text").count() == 6
        assert "League mean" in box.inner_text()
        assert page.locator(".rx-shortlist").count(), page.locator(".rx-defense").inner_text()
        no_h_scroll(page)
        assert box.evaluate("x=>x.scrollWidth<=x.clientWidth+1")
        assert "PTS" in box.locator(".rx-radar").text_content()
        if width <= 600:
            page.set_viewport_size({"width": width, "height": 1180})
        box.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
        capture(page, f"opponents-{width}", box)
        page.set_viewport_size({"width": width, "height": 844})
        box.locator("[data-rid=assists]").click()
        assert page.locator("[data-rxf=stat]").input_value() == "assists"
        page.locator("[data-rxf=stat]").select_option("points")
        page.locator(".rx-shortlist [data-rx=against]").first.click()
        page.wait_for_selector(".rx-form tbody tr", timeout=3000)
        assert "points" in page.locator(".rx-form").inner_text().lower()
        assert page.locator(".rx-form tbody tr").count()
        assert not page.errors
    finally:
        ctx.close()


def test_the_hint_counts_maps_for_an_esport(browser, env, monkeypatch):
    """afterreview-1225: before the rankings are there the line under "Defense" said "in completed games" for CS2 as well"""
    ctx, page = open_games(browser, env, monkeypatch, 1280)
    try:
        for sport, said in (("cs2", "Per-player production allowed in completed maps."), ("nba", "Per-player production allowed in completed games.")):
            page.evaluate("s => { location.hash = '#/board?sport=' + s; }", sport)
            page.wait_for_function("s => document.querySelector('#hub-rows tr[data-record]')?.dataset.record.startsWith(s)", arg=sport)
            select_view(page, "defense")
            page.wait_for_function("t => document.querySelector('.rx-head')?.innerText.includes('Per-player')")
            assert said in page.locator(".rx-head").first.inner_text()
        assert not page.errors
    finally:
        ctx.close()


@pytest.mark.parametrize("width", [390,1280])
def test_filter_but_never_remove_an_unpriced_game(browser, env, monkeypatch, width):
    ctx, page = open_games(browser, env, monkeypatch, width)
    try:
        page.wait_for_selector(NBA+" .rx-margins")
        assert page.locator(OTHER).count()
        options = page.locator("select[data-rxf=gameSituation]")
        options.select_option("dog")
        assert page.locator(NBA).count() == 1
        assert "7 of 10" in page.locator(NBA+" .rx-cues").inner_text()
        assert page.locator(OTHER).count() == 0
        options.select_option("any")
        assert page.locator(OTHER).count() and page.locator(NBA).count()
        page.locator("select[data-rxf=gameSort]").select_option("total")
        no_h_scroll(page)
        assert not page.errors
    finally:
        ctx.close()
