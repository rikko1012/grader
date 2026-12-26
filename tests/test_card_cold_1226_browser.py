"""Exercise the mounted Lines block with one delayed local response."""
import time

from tests.test_card_books_1222_browser import PHONE, browser, clean, env, l3_page, open3, setup  # noqa: F401
from tests.test_ui_v3_card_layout3_browser import tab3


def test_visible_card_keeps_its_results_and_reads_lines_after_the_server_wait(browser, env, monkeypatch):
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    monkeypatch.setenv("SCOUT_CARDS_READY", "0")
    setup(env, monkeypatch, "dark")
    c, p = l3_page(browser, env, PHONE)
    calls = []

    def serve(route):
        calls.append((time.monotonic(), route.request.url))
        if len(calls) == 1:
            return route.fulfill(status=503, headers={"Retry-After": "6"}, json={"error": "lines_unavailable"})
        return route.continue_()

    p.route("**/api/upgrade/card-lines**", serve)
    try:
        open3(p, "nba", "Karl Anders")
        panel = p.locator("#hub-detail > .v3p-lines")
        panel.get_by_text("Book lines are delayed.", exact=False).wait_for()
        selected = p.locator("#hub-detail").get_attribute("data-id")
        tab3(p, "lines")
        tab3(p, "results")
        assert len(calls) == 1
        panel.locator(".bl-row", has_text="FanDuel").first.wait_for(timeout=18000)
        assert len(calls) == 2 and calls[1][0] - calls[0][0] >= 5.99 and calls[0][1] == calls[1][1]
        assert p.locator("#hub-detail").get_attribute("data-id") == selected
        assert "PrizePicks" in panel.inner_text() and "Underdog" in panel.inner_text()
        assert "delayed" not in panel.inner_text()
        clean(p)
    finally:
        c.close()
