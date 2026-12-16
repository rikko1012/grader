"""Record colours identify a measure, regardless of its column or whether it won."""
import pytest

from tests.test_upgrade_browser import browser, context, env, no_h_scroll  # noqa: F401
from tests.test_ui_v3_picks_browser import game_books, readable, record_doc, shot, slips_doc, stated_doc, v3_member


def colours(nodes):
    return nodes.evaluate_all("ns => ns.map(n => getComputedStyle(n).color)")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_record_comparison_survives_ties_and_never_labels_slip_counts(browser, env, monkeypatch, theme):
    monkeypatch.setenv("SCOUT_UI_V3", "1")
    monkeypatch.setenv("SCOUT_PUBLIC_RECORD", "1")
    c = context(browser, env, {"width": 320, "height": 840})
    c.add_init_script(f"try{{localStorage.setItem('scout-theme','{theme}')}}catch(e){{}}")
    c.route("https://**", lambda r: r.abort())
    data = stated_doc()
    data["by_letter"][0]["observed"] = data["by_letter"][0]["printed"]
    c.route("**/api/upgrade/stated", lambda r: r.fulfill(json=data))
    c.route("**/api/record?*", lambda r: r.fulfill(json=record_doc()))
    c.route("**/api/record/slips?*", lambda r: r.fulfill(json=slips_doc()))
    p = c.new_page()
    try:
        p.goto(env.url + "/#/record")
        p.wait_for_selector("#hub-record-body .v3c-delta")
        card = p.locator("#hub-record-body .h-record-card").first
        neutral, actual, stated = colours(card.locator(".h-score > div > b"))
        assert len({neutral, actual, stated}) == 3
        scale = card.locator(".h-rel-scale").first
        assert scale.evaluate("""e => {
            const dot = e.querySelector('.actual'), ring = e.querySelector('.stated');
            return dot.style.left === ring.style.left && ring.offsetWidth > dot.offsetWidth;
        }""")
        assert scale.locator(".actual").evaluate("e => getComputedStyle(e).backgroundColor") == actual
        assert stated in scale.locator(".stated").evaluate("e => getComputedStyle(e).boxShadow")
        assert not card.locator(".h-rel-scale").last.locator(".actual").count()
        day = card.locator(".h-calendar-grid details.has-results > summary").first
        assert day.evaluate("""e => {
            const [date, rate, count] = Array.from(e.children, n => n.getBoundingClientRect());
            return date.bottom <= rate.top && rate.bottom <= count.top && e.scrollWidth <= e.clientWidth;
        }""")
        no_h_scroll(p)

        p.goto(env.url + "/record")
        p.wait_for_selector("#record .v3-delta")
        scores = p.locator("#record .scores > div > b")
        assert colours(scores) == [neutral, actual, stated]
        # The tier table reverses the score order.
        assert colours(p.locator("#record .table-wrap").first.locator("thead th"))[2:4] == [stated, actual]
        no_h_scroll(p)
        p.locator("nav.view [data-view=slips]").click()
        p.locator("#record .scores", has_text="Settled slips").wait_for()
        assert colours(scores) == [neutral, neutral, neutral]
        assert set(colours(p.locator("#record .table-wrap td"))) == {neutral}
        no_h_scroll(p)
    finally:
        c.close()


def test_narrow_tools_keep_book_prices_and_alert_controls_readable(browser, env, monkeypatch):
    monkeypatch.setenv("SCOUT_WORKSPACE_V2", "1")
    c, p = v3_member(browser, env, monkeypatch, {"width": 320, "height": 840}, "light",
                     "/#/tools", "#hub-game-prices summary",
                     route=lambda p: p.route("**/api/upgrade/game-books?*", game_books))
    try:
        game = p.locator("#hub-game-prices .h-book-game").first
        game.locator("summary").click()
        cells = game.locator(".h-book-table tbody td:nth-child(2)")
        assert game.locator(".h-book-table thead th:nth-child(2)").evaluate("""e => {
            const text = document.createRange();
            text.selectNodeContents(e);
            return text.getClientRects().length === 1 && e.scrollWidth <= e.clientWidth;
        }""")
        assert cells.all_text_contents() == ["+150", "-170"]
        assert len(set(colours(cells))) == 2
        assert len(set(colours(game.locator(".h-book-table tbody td:nth-child(3)")))) == 1
        readable(p, "#hub-game-prices")
        no_h_scroll(p)
        shot(p, "matchup-tools-320-light")
        p.locator("#hub-tools-alerts [data-id=alerts]").click()
        p.wait_for_selector("#hub-alerts-section:not([hidden]) #hub-alerts-body h2")
        readable(p, "#hub-alerts-section")
        no_h_scroll(p)
        shot(p, "matchup-alerts-320-light")
        assert not p.errors
    finally:
        c.close()
