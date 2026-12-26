"""Pause the real app HTML after first paint, before the replay data and tour JS."""
import json
import re

import pytest

import tour_v2
from tests.test_app_tour_1223 import clean, env, get, kit, phone, site  # noqa: F401


def paused(phone, site, size):
    make, _ = phone
    ctx = make(size, shell="lab")
    p = ctx.new_page()
    errors, waiting = [], []
    p.on("pageerror", lambda e: errors.append(str(e)))
    # Hold the parser at exactly the point a slow connection has delivered
    # all of the initial UI but none of the interactive tour.
    raw = get(site)[2].decode()
    cut = raw.index('<script type="application/json"')
    html = raw[:cut] + '<script src="/wait-for-data.js"></script>' + raw[cut:]
    p.route(site.base + "/", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=html))
    p.route(site.base + "/wait-for-data.js", lambda r: waiting.append(r))
    p.goto(site.base + "/", wait_until="commit")
    p.wait_for_selector("#cover .athlete")
    p.evaluate("""() => {
      window.first = document.querySelector('#cover .athlete');
      window.startButton = document.querySelector('#dock .cta');
    }""")
    p.wait_for_function("first.naturalWidth > 0 && document.fonts.check('800 20px PGHead') && document.fonts.status === 'loaded'")
    assert waiting and p.evaluate("!window.pgCover && !document.getElementById('pg-tour-data')")

    def finish():
        waiting.pop().fulfill(content_type="text/javascript", body="/* resume */")
        p.wait_for_load_state()
        assert not errors
        assert p.url == site.base + "/" and not ctx.away
        assert p.locator("#cover").count() == 1
        assert p.locator("[aria-busy=true]").count() == 0
    return p, finish


@pytest.mark.parametrize("size", [(320, 568), (393, 790)])
def test_same_cover_and_same_buttons_before_and_after_launch(phone, site, size):
    p, finish = paused(phone, site, size)
    assert p.locator("#head").is_hidden() and p.locator("#field").is_hidden()
    assert "Six straight unders." in p.locator("#cover .hook").inner_text()
    assert p.locator("#cover .stamp").inner_text() == "B"
    assert p.locator("#cover .rightnote b").inner_text() == "56.0%"
    q = "#cover .athlete,#cover .sample,#cover .editions,#cover .hook,#dock .cta"
    boxes = lambda: p.locator(q).evaluate_all("els => els.map(e => e.getBoundingClientRect().toJSON())")  # noqa: E731
    before = boxes()
    assert before[-1]["bottom"] <= size[1]
    finish()
    assert p.evaluate("first === document.querySelector('#cover .athlete') && startButton === document.querySelector('#dock .cta')")
    assert boxes() == before


@pytest.mark.parametrize("tap,expected", [
    ("#cover .storylink", "#cover .histogram"),
    ("#cover [data-id=nfl]", "#cover[data-sport=nfl]"),
    ("#dock [data-act=start]", "#tour[data-scene='0']"),
    ("#dock [data-act=auto]", "#tour[data-scene='2']"),
    ("#dock a[data-login]", "html[data-open=in] #in"),
])
def test_early_navigation_tap_is_honored_once(phone, site, tap, expected):
    p, finish = paused(phone, site, (393, 790))
    p.locator(tap).tap()
    assert p.locator(tap).get_attribute("aria-busy") == "true"
    finish()
    p.wait_for_selector(expected)
    assert not p.evaluate("__sent.some(e => e[0] === 'buy' || e[0] === 'auth')")


def test_early_taps_are_discarded_when_leaving_and_only_latest_can_run(phone, site):
    p, finish = paused(phone, site, (375, 647))
    p.locator("#dock [data-act=start]").tap()
    p.locator("#cover [data-id=cs2]").tap()
    assert p.locator("[aria-busy=true]").count() == 1
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    finish()
    assert p.locator('#cover[data-sport=nba] .hook').is_visible()


def test_missing_or_changed_evidence_cannot_get_the_cover(site):
    raw = get(site)[2].decode()
    data = json.loads(re.search(r'id="pg-tour-data">(.*?)</script>', raw, re.S)[1])
    assert tour_v2._poster("show {run}", data) == "show Six"
    p = data["props"]["nba"]
    for key, change in [("vals", [0] * 9), ("vals", [0] * 9 + [3]), ("proj", 5), ("lines", [])]:
        saved, p[key] = p[key], change
        assert not tour_v2._poster("do not show", data)
        p[key] = saved
    del data["covers"]["nba"]
    assert not tour_v2._poster("do not show", data)


def test_swiping_across_the_grade_switches_players_without_opening_the_chart(phone):
    make, show = phone
    p = show(make((393, 790)))
    grade = p.locator("#cover .sample")
    box = grade.bounding_box()
    y = box["y"] + box["height"] / 2
    p.mouse.move(box["x"] + box["width"] * .8, y)
    p.mouse.down()
    p.mouse.move(box["x"] + box["width"] * .2, y, steps=6)
    p.mouse.up()
    assert p.locator("#cover").get_attribute("data-sport") == "nfl"
    # Some devices first click the capture surface and then the grade.
    for target in (p.locator('#cover .arena'), grade):
        target.evaluate("el => el.dispatchEvent(new MouseEvent('click', {bubbles: true, detail: 1}))")
    assert grade.is_visible() and not p.locator("#cover .inspect").count()
    grade.tap()
    assert p.locator("#cover .histogram").is_visible()


@pytest.mark.parametrize("release", ["loading", "halfway", "hidden"])
def test_swiping_the_first_portrait_never_becomes_a_click(phone, site, release):
    p, finish = paused(phone, site, (390, 790))
    rect = p.locator("#cover .arena").bounding_box()
    y = rect["y"] + rect["height"] / 2
    p.mouse.move(285, y)
    p.mouse.down()
    p.mouse.move(192, y, steps=4)
    if release == "halfway":
        finish()
    if release == "hidden":
        p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.mouse.move(100, y, steps=4)
    p.mouse.up()
    if release != "halfway":
        finish()
    assert p.locator("#cover").get_attribute("data-sport") == ("nba" if release == "hidden" else "nfl")
    assert not p.locator("#cover .inspect").count()
