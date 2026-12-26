"""A fingertip fling can suppress a later Chromium click. Exercise native touch events."""
import pytest

from tests.test_app_tour_1223 import env, phone, site  # noqa: F401


@pytest.fixture
def kit():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except api.Error:
            pytest.skip("Chromium not installed for the touch protocol test")
        yield browser
        browser.close()


def test_each_flick_needs_its_own_tap_to_open_the_new_player(phone):
    make, show = phone
    p = show(make((390, 790), shell="lab", moving=True))
    protocol = p.context.new_cdp_session(p)

    def swipe(start, end):
        rect = p.locator("#cover .sample").bounding_box()
        y = round(rect["y"] + rect["height"] / 2)

        def point(x):
            return [{"x": x, "y": y, "id": 1}]

        protocol.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": point(start)})
        for i in range(1, 9):
            x = round(start + (end - start) * i / 8)
            protocol.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": point(x)})
        protocol.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})

    for target, player, a, b in [("nfl", "Ladd McConkey", 286, 110), ("nba", "Kyrie Irving", 110, 286)]:
        swipe(a, b)
        p.locator(f"#cover[data-sport={target}] .sample").wait_for()
        p.wait_for_function("!document.querySelector('#cover .arena').getAnimations().length")
        assert not p.locator("#cover .inspect").count()
        p.locator("#cover .sample").tap()
        study = p.locator("#cover .inspect")
        study.wait_for(timeout=3000)
        assert player in study.inner_text()
        p.locator("#cover .return").tap()
        p.locator("#cover .sample").wait_for()
        assert not study.count()
    assert not p.context.away
