"""Study gestures and modal Escape, using only the local replay and mock phone."""
import pytest

from tests.test_app_tour_1223 import env, kit, phone, site  # noqa: F401


def study(phone, sport="nba"):
    make, show = phone
    p = show(make((393, 790), shell="lab"))
    if sport != "nba":
        p.locator(f"#cover [data-act=edition][data-id={sport}]").tap()
    p.evaluate("__sent.length = 0")
    p.locator("#cover .sample").tap()
    assert p.evaluate("__sent.some(([k,m]) => k === 'research' && m.action === 'haptic')")
    return p, p.locator("#cover .histogram")


def bar(chart, game):
    box = chart.locator(".game").nth(game - 1).bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def test_escape_dismisses_genie_before_leaving_the_study(phone):
    p, chart = study(phone)
    chart.press("End")
    last = chart.get_attribute("aria-valuetext")
    trigger = "#top button[data-act=question]"
    p.locator(trigger).tap()
    dialog = p.locator("dialog.ask-replay")
    dialog.locator("#ask-query").focus()
    p.keyboard.press("Escape")
    dialog.wait_for(state="detached")
    p.wait_for_selector(trigger + ":focus")
    assert p.evaluate("history.state.pgTour.expanded")
    assert chart.get_attribute("aria-valuetext") == last
    p.keyboard.press("Escape")
    p.wait_for_selector("#cover .sample:focus")
    p.wait_for_function("!history.state.inside")
    assert not p.context.away


@pytest.mark.parametrize("sport", ["nba", "nfl"])
def test_tap_and_horizontal_scrub_select_games_but_vertical_drag_does_not(phone, sport):
    p, chart = study(phone, sport)
    assert chart.evaluate("g => getComputedStyle(g).touchAction") == "pan-y"
    p.touchscreen.tap(*bar(chart, 3))
    assert chart.get_attribute("aria-valuenow") == "3"
    p.touchscreen.tap(*bar(chart, 3))
    assert chart.get_attribute("aria-valuenow") == "0"

    chart.press("ArrowRight")
    first = chart.get_attribute("aria-valuetext")
    x, y = bar(chart, 2)
    # A vertical swipe might start with a short sideways movement.
    for dx, dy in [(3, 20), (11, 4)]:
        p.mouse.move(x, y)
        p.mouse.down()
        assert chart.get_attribute("aria-valuenow") == "1"
        p.mouse.move(x + dx, y + dy)
        p.mouse.move(x + 35, y + 45)
        p.mouse.up()
        assert chart.get_attribute("aria-valuetext") == first
    p.mouse.move(x, y)
    p.mouse.down()
    p.mouse.move(*bar(chart, 4), steps=4)
    assert chart.get_attribute("aria-valuenow") == "4"
    p.mouse.up()
    assert chart.get_attribute("aria-valuenow") == "4"
    assert not p.context.away


@pytest.mark.parametrize("cancel", ["pointercancel", "lostpointercapture"])
def test_interrupted_scrub_restores_the_previous_game(phone, cancel):
    p, chart = study(phone)
    chart.press("End")
    previous = chart.get_attribute("aria-valuetext")
    chart.evaluate("""g => g.addEventListener('pointerdown', e => {
        g.dataset.pointer = e.pointerId;
    }, {once:true})""")
    p.mouse.move(*bar(chart, 2))
    p.mouse.down()
    p.mouse.move(*bar(chart, 5))
    assert chart.get_attribute("aria-valuenow") == "5"
    # Deliver the system interruption to the same pointer as the real drag.
    chart.evaluate("""(g, type) => g.dispatchEvent(new PointerEvent(type, {
        bubbles:true, pointerId:+g.dataset.pointer, isPrimary:true
    }))""", cancel)
    p.mouse.up()
    assert chart.get_attribute("aria-valuetext") == previous
    assert p.locator("#cover .counts").inner_text() == previous
    assert chart.locator(".game").last.get_attribute("data-focus") is not None
    p.touchscreen.tap(*bar(chart, 2))
    assert chart.get_attribute("aria-valuenow") == "2"
    assert not p.context.away
