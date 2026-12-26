"""The recorded NBA and NFL studies share their chart and the sports grade scale."""
import json

import pytest

from sports.model import grade_policy
from tests.test_app_cover_1225 import LAYOUT
from tests.test_app_tour_1223 import clean, env, kit, phone, site  # noqa: F401


def assert_study(p, chance, grade):
    panel = p.locator("#cover .inspect")
    assert p.locator("#cover").evaluate(LAYOUT) == []
    # The full explanation must be readable at the end of the study, including the last line.
    assert panel.evaluate("""e => {
        const y = e.scrollTop;
        e.scrollTop = e.scrollHeight;
        const bottom = document.querySelector('#dock').getBoundingClientRect().top;
        const top = Math.max(...[...e.querySelectorAll('.source,.return')].map(el => el.getBoundingClientRect().bottom));
        const verdict = e.querySelector('.verdict'), r = verdict.getBoundingClientRect();
        const text = document.createRange();
        text.selectNodeContents(verdict.querySelector('.whygrade'));
        const lines = [...text.getClientRects()].filter(b => b.width && b.height);
        const visible = r.top >= top - 1 && r.bottom <= bottom + 1 && lines.length && lines.every(b =>
          b.left >= r.left - 1 && b.right <= r.right + 1 && b.top >= r.top - 1 && b.bottom <= r.bottom + 1);
        e.scrollTop = y;
        return visible;
    }""")
    assert p.locator("#cover .hint").is_visible()
    scale = p.locator("#cover .grade-scale")
    assert scale.locator(".current").inner_text().split()[0] == grade
    assert f"{chance:.1f}%, grade {grade}." in scale.get_attribute("aria-label")
    assert scale.evaluate("""e => [...e.children].every(c => c.scrollWidth <= c.clientWidth + 1)""")
    assert scale.evaluate("e => parseFloat(e.style.getPropertyValue('--forecast'))") == pytest.approx((chance - 50) * 100 / 15)
    for letter, cutoff in grade_policy.BANDS:
        assert f"{letter} starts at {cutoff * 100:g}%" in scale.get_attribute("aria-label")
    clean(p)


@pytest.mark.parametrize("size,top,bottom", [
    ((320, 568), 0, 0), ((375, 647), 0, 0), ((393, 790), 0, 0),
    ((393, 852), 59, 34), ((430, 932), 0, 0),
])
def test_ten_games_stay_put_while_the_active_window_or_line_changes(phone, site, size, top, bottom):
    make, show = phone
    ctx = make(size, shell="lab")
    if top:
        def screen(route):
            response = route.fetch()
            body = response.body().replace(b"env(safe-area-inset-top)", f"{top}px".encode())
            body = body.replace(b"env(safe-area-inset-bottom)", f"{bottom}px".encode())
            route.fulfill(response=response, body=body)
        ctx.route(site.base + "/", screen)
    p = show(ctx)
    values = json.loads(p.locator("#pg-tour-data").text_content())["props"]["nba"]["vals"]
    p.locator("#cover .sample").tap()
    chart = p.locator("#cover .histogram")
    panel = p.locator("#cover .inspect")
    if size == (320, 568):
        assert panel.evaluate("e => e.scrollHeight > e.clientHeight")
    rule = chart.locator(".rule").bounding_box()
    bars = chart.locator("i")
    before = bars.evaluate_all("nodes => nodes.map(b => b.getBoundingClientRect().toJSON())")
    for n in (10, 6, 5):
        p.locator(f"#cover [data-act=games][data-id='{n}']").tap()
        assert_study(p, 56.0, "B")
        assert "An A starts at 60%." in p.locator("#cover .whygrade").inner_text()
        assert chart.locator(".rule").bounding_box() == rule
        assert bars.evaluate_all("nodes => nodes.map(b => b.getBoundingClientRect().toJSON())") == before
        assert chart.locator(".history[aria-hidden=true]").count() == 10 - n
        assert [int(v) for v in chart.locator(".game b").all_text_contents()] == values[-n:]
        assert chart.get_attribute("aria-valuemax") == str(n)
    # Inactive bars never speak or count as the first selected game.
    chart.evaluate("e => e.scrollIntoView({block:'center', behavior:'instant'})")
    for selector, index in [(".history", 0), (".game", 1)]:
        box = chart.locator(selector).first.bounding_box()
        p.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        assert chart.get_attribute("aria-valuenow") == str(index)
    chart.press("End")
    assert chart.get_attribute("aria-valuetext") == f"Game 5 of 5 · {values[-1]:g} · Under 2.5"
    # A vertical drag starting over a different game must leave the selected game alone.
    assert chart.evaluate("e => /auto|manipulation|pan-y/.test(getComputedStyle(e).touchAction)")
    first = chart.locator(".game").first.bounding_box()
    x, y = first["x"] + first["width"] / 2, first["y"] + first["height"] / 2
    p.mouse.move(x, y)
    p.mouse.down()
    p.mouse.move(x + 2, y - 24, steps=4)
    p.mouse.up()
    assert chart.get_attribute("aria-valuenow") == "5"
    assert chart.get_attribute("aria-valuetext") == f"Game 5 of 5 · {values[-1]:g} · Under 2.5"
    p.locator("#cover .return").tap()
    p.locator("#cover [data-act=edition][data-id=nfl]").tap()
    p.locator("#cover .sample").tap()
    assert_study(p, 60.4, "A")
    assert not chart.locator("i.tie").count()
    heights = bars.evaluate_all("nodes => nodes.map(b => b.offsetHeight)")
    p.locator("#cover [data-id=prizepicks]").tap()
    assert_study(p, 50.9, "Lean")
    assert chart.locator("i.tie b").all_text_contents() == ["5", "5"]
    assert bars.evaluate_all("nodes => nodes.map(b => b.offsetHeight)") == heights
    assert not p.context.away
