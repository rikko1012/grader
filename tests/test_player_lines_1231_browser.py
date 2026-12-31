"""The Lines tab distinguishes missing comparisons from missing offers."""
import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401


@pytest.mark.parametrize("mode", ["full", "partial", "missing-prop", "missing-endpoint"])
def test_lines_comparison_coverage(phone, mode):
    served = []

    def edge(route):
        served.append(mode)
        if mode == "missing-endpoint":
            return route.fulfill(status=404, json={"error": "unavailable"})
        doc = route.fetch().json()
        # No comparative edge is measured in this sample. Valid prices remain
        # visible and a missing comparison must not deny a quoted side.
        doc["why"] = "unmeasured"
        if mode == "missing-prop":
            doc["props"] = {}
        else:
            for prop in doc["props"].values():
                quote = dict(book="underdog", label="Underdog", line=16.5, price="1.90", needs=0.534522)
                prop.clear()
                prop.update(over=quote)
                if mode == "full":
                    prop.update(under=quote, n=2)
        route.fulfill(json=doc)

    def setup(page):
        # Isolate the comparison fallback from the optional live card-lines overlay.
        page.route("**/api/upgrade/card-lines?*", lambda r: r.fulfill(status=404, json={}))
        page.route("**/api/upgrade/market-edge?sport=cs2*", edge)

    p = phone("/#/board?sport=cs2", w=390, h=844, setup=setup)
    p.locator('#hub-rows tr[data-record^="cs2|"] .h-player').first.click()
    card = p.locator("#hub-detail")
    card.locator(".v3p-picker3 select").select_option("lines")
    card.locator(".h-line-shop tbody tr").first.wait_for()
    assert served
    best = card.locator(".h-best-lines")
    if mode in ("missing-endpoint", "missing-prop"):
        assert best.count() == 0
        assert card.locator(".h-line-shop tbody tr").count() > 0
        return
    text = best.inner_text()
    assert "Market edge" not in text
    assert "No book lists this side now" not in text
    if mode == "partial":
        assert text.count("1.90") == text.count("53.5%") == 1
        assert "No comparison available" in text and "Across" not in text
    else:
        assert text.count("1.90") == text.count("53.5%") == 2
        assert "Across 2 books" in text
