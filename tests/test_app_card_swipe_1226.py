"""A fingertip fling can suppress a later Chromium click. Exercise native touch events."""
import pytest

from tests.test_app_first_frame_1225 import paused
from tests.test_app_tour_1223 import env, phone, site  # noqa: F401


@pytest.fixture(scope="module")
def kit():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except api.Error:
            pytest.skip("Chromium not installed for the touch protocol test")
        yield browser
        browser.close()


def swipe(p, start, end, *, resume=None, cancel=False):
    protocol = p.context.new_cdp_session(p)
    rect = p.locator("#cover .sample").bounding_box()
    y = round(rect["y"] + rect["height"] / 2)

    def point(x):
        return [{"x": x, "y": y, "id": 1}]

    protocol.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": point(start)})
    for i in range(1, 9):
        x = round(start + (end - start) * i / 8)
        protocol.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": point(x)})
        if resume and i == 4:
            resume()
    protocol.send("Input.dispatchTouchEvent", {"type": "touchCancel" if cancel else "touchEnd", "touchPoints": []})


def test_each_flick_needs_its_own_tap_to_open_the_new_player(phone):
    make, show = phone
    p = show(make((390, 790), shell="lab", moving=True))
    for target, player, a, b in [("nfl", "Ladd McConkey", 286, 110), ("nba", "Kyrie Irving", 110, 286)]:
        swipe(p, a, b)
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


@pytest.mark.parametrize("when", ["before", "during", "cancel", "twice", "inspect", "inspect_flick", "auto"])
def test_first_swipe_while_the_replay_is_loading(phone, site, when):
    p, resume = paused(phone, site, (390, 790))
    swipe(p, 286, 110, resume=resume if when == "during" else None, cancel=when == "cancel")
    if when == "twice":
        swipe(p, 286, 110)
    if when in {"inspect", "inspect_flick"}:
        p.locator("#cover .sample").tap()
    if when == "inspect_flick":
        swipe(p, 286, 110)
    if when == "auto":
        p.locator("#dock [data-act=auto]").tap()
    if when != "during":
        resume()
    assert not p.evaluate("__sent.some(e => e[0] === 'buy' || e[0] === 'auth')")
    if when == "auto":
        assert p.locator('#tour[data-scene="2"]').is_visible()
        return
    expected = {"cancel": "nba", "twice": "cs2", "inspect_flick": "cs2"}.get(when, "nfl")
    assert p.locator("#cover").get_attribute("data-sport") == expected
    study = p.locator("#cover .inspect")
    if when == "inspect":
        assert "Ladd McConkey" in study.inner_text()
    else:
        assert not study.count()
        p.locator("#cover .sample").tap()
        assert study.is_visible()
