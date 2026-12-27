"""During a real iPhone launch WebKit is scaled to 0.75, unlike a resized desktop window."""
import pytest

from tests import test_app_native_1223_browser as native
from tests.test_app_native_1223_browser import (
    PLACES, SAME, env, hold, phone, still, webkit  # noqa: F401
)


@pytest.mark.parametrize("w,h", [(320, 568), (375, 667), (390, 844), (440, 932)])
def test_iphone_first_paint_matches_interactive_rows(webkit, phone, monkeypatch, w, h):  # noqa: F811
    make = webkit.new_context
    monkeypatch.setattr(webkit, "new_context", lambda **kw: make(is_mobile=True, device_scale_factor=2, **kw))
    p = phone("/#/board?sport=nba", setup=hold, wait=None, until="commit", w=w, h=h)
    p.wait_for_function("document.getElementById('af-first') && document.documentElement.hasAttribute('data-fe-fit')")
    assert abs(p.evaluate("visualViewport.scale") - .75) < .01
    # Before even the fonts and styles arrive, ask for the top of the first row.
    y = p.evaluate("document.querySelector('#af-first .a-rows>div').getBoundingClientRect().top")
    p.let(but=("/api/upgrade/board", "/api/upgrade/me"))
    p.wait_for_function("window.ScoutV3 && document.fonts.status === 'loaded'")
    first = p.evaluate(PLACES, ["#af-first " + sel for sel in SAME])
    p.let(but=("/api/upgrade/board",))
    p.wait_for_function("!document.getElementById('af-first')")
    still(p)
    current = p.evaluate(PLACES, list(SAME.values()))
    p.let()
    assert y == 180
    for name, a, b in zip(SAME, first, current):
        # Only the sport count changes width when the member data comes back.
        assert isinstance(a, list) and isinstance(b, list), (name, a, b)
        axes = (0, 1, 3) if name == ".a-no" else range(4)
        assert max(abs(a[k] - b[k]) for k in axes) <= 1, (name, a, b)
    assert not p.errors


def test_iphone_slips_tabs_match_first_frame(webkit, phone, monkeypatch):  # noqa: F811
    make = webkit.new_context
    monkeypatch.setattr(webkit, "new_context", lambda **kw: make(is_mobile=True, device_scale_factor=2, **kw))
    native.test_the_other_pages_take_over_without_a_move(phone, "/#/slips?tab=build", {
        ".a-band": ".sb-band",
        ".a-3": ".h-studio-tabs",
        ".a-3 .a-on": '.h-studio-tabs [aria-selected="true"]',
        ".a-3 u": "#hub-studio-tab-n",
    })
