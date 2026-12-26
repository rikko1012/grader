"""Check text and touch targets inside each view, including the smallest iPhone."""
import json

import pytest

from tests.test_app_tour_1223 import clean, env, kit, phone, site  # noqa: F401


def start(phone, size):
    make, show = phone
    return show(make(size, shell="lab"))


@pytest.mark.parametrize("size", [(320, 568), (375, 647), (390, 763), (402, 778)])
def test_more_keeps_full_names_beside_the_next_arrow(phone, size):
    p = start(phone, size)
    players = json.loads(p.locator("#pg-tour-data").text_content())["door"]
    p.locator("#cover .more-players").tap()
    name = p.locator("#who .who-t b")
    arrow = p.locator("#who .advance")
    for player in players:
        assert name.text_content() == player["name"]
        assert name.evaluate("""el => el.scrollWidth <= el.clientWidth + 1 &&
            el.scrollHeight <= el.clientHeight + 1"""), player["name"]
        assert arrow.bounding_box()["width"] >= 44
        arrow.tap()


@pytest.mark.parametrize("size", [(320, 568), (375, 647), (393, 790)])
def test_auto_build_choices_stay_put_on_pick_details(phone, size):
    p = start(phone, size)
    p.locator("#dock [data-act=auto]").tap()
    choices = p.locator(".modes")
    modes = choices.locator("[data-act=generate]")
    assert modes.count() == 4
    for mode in modes.all():
        mode.tap()
        before = choices.bounding_box()
        picks = p.locator("#slip [data-act=leg]")
        assert picks.count() == 3
        for pick in picks.all():
            pick.tap()
            assert pick.get_attribute("aria-expanded") == "true"
            assert choices.bounding_box() == before
            assert p.locator("#more").evaluate("el => el.scrollHeight <= el.clientHeight + 1")
        picks.last.tap()
        assert choices.bounding_box() == before


def test_smallest_matchup_rows_and_labels_fit(phone):
    p = start(phone, (320, 568))
    p.locator("#cover [data-act=edition][data-id=cs2]").tap()
    p.locator("#cover .sample").tap()
    rows = p.locator("#cover .versus > div")
    assert rows.count() == 6
    assert rows.evaluate_all("rows => rows.every(row => row.getBoundingClientRect().height >= 44)")
    assert p.locator("#cover .inspect").evaluate("el => el.scrollHeight <= el.clientHeight + 1")
    clean(p)  # All five opponent buttons are at least 44px tall and all labels are at least 11px.


def test_short_phone_has_room_for_the_chart_hint(phone):
    p = start(phone, (375, 647))
    for sport in ("nba", "nfl"):
        p.locator(f"#cover [data-act=edition][data-id={sport}]").tap()
        p.locator("#cover .sample").tap()
        hint = p.locator("#cover .hint")
        assert hint.is_visible() and "Slide across the bars" in hint.inner_text()
        assert p.locator("#cover .inspect").evaluate("el => el.scrollHeight <= el.clientHeight + 1")
        p.locator("#cover .return").tap()
