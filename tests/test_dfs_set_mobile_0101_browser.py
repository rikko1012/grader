"""A temporary board outage cannot silently replace a phone member's requested build size."""
import re

from tests.test_dfs_dual_0101_browser import REFRESH, SLOTS, assert_lineup, local, publish, settle
from tests.test_dfs_renewal_0101_browser import ACTIONS, SAVE
from tests.test_upgrade_browser import env  # noqa: F401


def test_mobile_board_502_removes_export_then_renews_three_lineup_settings(tmp_path, env, monkeypatch):
    board = publish(tmp_path, monkeypatch, "ok")
    route = re.compile(r"/api/upgrade/desk\?sport=nba$")
    with local(env, monkeypatch, "webkit", 390, board) as (page, requests):
        assert_lineup(page, "draftkings", 8)
        show = page.locator("[data-desk=lineup]:visible").first
        count = page.get_by_label("Number of lineups", exact=True)
        if not count.is_visible():
            show.click()
        count.select_option("3")
        unique = page.get_by_label("Minimum unique players", exact=True)
        exposure = page.get_by_label("Maximum exposure", exact=True)
        unique.select_option("2")
        exposure.select_option("85")
        assert count.input_value() == "3"
        close = page.locator(".pgd-sheet-top [data-desk=hide]")
        if close.is_visible():
            close.click()
        page.route(route, lambda req: req.fulfill(status=502, content_type="text/plain", body="retry"))
        with page.expect_response(lambda r: route.search(r.url) and r.status == 502):
            page.locator(REFRESH).click()
        page.locator(".pgd-imported").wait_for(state="detached")
        assert not page.locator(ACTIONS + ",.pgq,.pgd-slot,.pgd-focus").count()
        assert "rechecking" in page.locator(".pgd").inner_text().lower()
        page.unroute(route)
        # Re-entry has no click or local file import. Wait for the same contest.
        page.locator(".pgd-imported").first.wait_for(state="attached", timeout=19000)
        settle(page)
        if not count.is_visible():
            show.click()
        assert count.input_value() == "3"
        assert unique.input_value() == "2"
        assert exposure.input_value() == "85"
        # No stale one-lineup fallback for these stricter constraints.
        assert not page.locator(SAVE + "," + SLOTS).count()
        assert not any(method == "POST" and path.endswith("/desk") for method, path, *_ in requests)
        assert sum(path.endswith("/desk") and query.get("desk_mode") == ["slate"]
                   for _, path, query, *_ in requests) >= 2
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
