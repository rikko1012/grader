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
    rect = p.locator("#cover .sample").bounding_box()
    y = round(rect["y"] + rect["height"] / 2)
    drag(p, (start, y), (end, y), resume=resume, cancel=cancel)


def drag(p, start, end, *, resume=None, cancel=False):
    protocol = p.context.new_cdp_session(p)

    def point(i):
        x, y = (round(a + (b - a) * i / 8) for a, b in zip(start, end))
        return [{"x": x, "y": y, "id": 1}]

    protocol.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": point(0)})
    for i in range(1, 9):
        protocol.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": point(i)})
        if resume and i == 4:
            resume()
    protocol.send("Input.dispatchTouchEvent", {"type": "touchCancel" if cancel else "touchEnd", "touchPoints": []})
    protocol.detach()


def test_dragging_up_on_the_chart_scrolls_the_study_without_selecting_a_game(phone):
    make, show = phone
    p = show(make((320, 568), shell="lab"))
    p.locator("#cover .card-grade").tap()
    pane = p.locator("#cover .inspect")
    chart = pane.get_by_role("slider", name="Game history")
    assert chart.get_attribute("aria-valuenow") == "0"
    cta, back = p.locator("#dock .continue-study"), pane.locator(".return")
    fixed = cta.bounding_box(), back.bounding_box()
    box = chart.bounding_box()
    x = box["x"] + box["width"] / 2
    y = min(box["y"] + box["height"] - 12, fixed[0]["y"] - 30)
    assert chart.evaluate("(e, [x,y]) => e.contains(document.elementFromPoint(x,y))", [x, y])
    drag(p, (x, y), (x + 3, y - 170))
    p.wait_for_function("document.querySelector('#cover .inspect').scrollTop > 60")
    assert chart.get_attribute("aria-valuenow") == "0" and not chart.locator("[data-focus]").count()
    assert pane.locator(".counts").inner_text() == "7 of 10 below 2.5"
    assert cta.bounding_box() == fixed[0]
    assert back.bounding_box() == pytest.approx(fixed[1], abs=1)  # sticky header's one-pixel border
    assert p.evaluate("!scrollY && !document.querySelector('#cover').scrollTop")
    assert p.locator("#cover").get_attribute("data-sport") == "nba"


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
        assert p.locator("#dock .tools").is_hidden()
        p.locator("#dock [data-act=start]").tap()
        assert p.locator("#dock [data-act=start]").get_attribute("aria-busy") == "true"
    if when != "during":
        resume()
    assert not p.evaluate("__sent.some(e => e[0] === 'buy' || e[0] === 'auth')")
    if when == "auto":
        menu = p.locator("dialog.tour-path[open]")
        assert menu.count() == 1
        menu.locator("[data-go=auto]").tap()
        assert p.locator('#tour[data-scene="2"]').is_visible()
        assert p.locator(".modes [aria-pressed=true]").get_attribute("data-id") == "top"
        assert p.locator("#slip .rn b").all_text_contents() == ["Jayson Kent", "Dean Wade", "IceBerg"]
        assert not p.evaluate("__sent.some(e => e[0] === 'buy' || e[0] === 'auth')")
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
