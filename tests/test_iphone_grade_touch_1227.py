"""Tap the edges of grade and research controls at the installed iPhone scale."""
import pytest

from tests.test_app_frame_1222_browser import app, env, webkit  # noqa: F401
from tests.test_ui_v3_board_browser import ROW


def open_phone(webkit, app, monkeypatch, w, h, theme):
    make = webkit.new_context
    monkeypatch.setattr(webkit, "new_context", lambda **kw: make(is_mobile=True, device_scale_factor=2, **kw))
    phone = app(w=w, h=h, theme=theme)
    assert abs(phone.evaluate("visualViewport.scale") - .75) < .01
    return phone


# The hit box can be larger than its icon. Test what responds at each edge.
def target(n):
    return n.evaluate("""n => {
        const r=n.getBoundingClientRect(), z=visualViewport.scale;
        const x=(r.left+r.width/2)*z, y=(r.top+r.height/2)*z;
        const hit=(a,b) => n.contains(document.elementFromPoint((x+a)/z,(y+b)/z));
        return {x,y,whole:[[-21,0],[21,0],[0,21],[0,-21]].every(([a,b])=>hit(a,b)),
                name:n.getAttribute('aria-label')||n.textContent, size:[r.width*z,r.height*z]};
    }""")


@pytest.mark.parametrize("w,h,theme", [(320, 568, "light"), (360, 844, "dark"), (375, 667, "dark"), (390, 844, "light"), (440, 932, "dark")])
def test_tap_to_see_grade_evidence(webkit, app, monkeypatch, w, h, theme):  # noqa: F811
    p = open_phone(webkit, app, monkeypatch, w, h, theme)
    pos = target(p.locator(ROW + " .h-player").first)
    p.touchscreen.tap(pos["x"], pos["y"])
    grade = p.locator("#hub-detail>#hub-decision>.h-dec-chance [aria-label*='Show the evidence']").first
    grade.wait_for(state="visible")
    p.wait_for_function("!!document.querySelector('#hub-detail>.h-card-head')?.__v3Card?.doc?.record")
    g = target(grade)
    assert g["whole"], g
    # Keep the 44-point target inside its column around the smaller visible badge.
    assert grade.evaluate("""el => {
        const cell = el.closest(".h-dec-pick") || el.parentElement;
        const box = cell.getBoundingClientRect(), chip = el.getBoundingClientRect();
        const center = chip.left + chip.width / 2, half = 22 / visualViewport.scale;
        return cell.scrollWidth <= cell.clientWidth + 1 &&
            center - half >= box.left - 1 && center + half <= box.right + 1;
    }"""), g
    p.touchscreen.tap(g["x"]+20, g["y"])
    p.wait_for_selector('#hub-detail [data-v3p-tab="evidence"][aria-selected="true"]')
    assert not p.errors


@pytest.mark.parametrize("w,h", [(320, 568), (375, 667), (390, 844), (440, 932)])
def test_board_buttons_are_separate_at_phone_scale(webkit, app, monkeypatch, w, h):  # noqa: F811
    p = open_phone(webkit, app, monkeypatch, w, h, "dark")
    for sel in ('.rx-tabs>[data-rid=board]', '.rx-tabs>[data-rid=form]', '.rx-actions>button[data-rx=filters]'):
        control = target(p.locator('#hub-board-section ' + sel).first)
        assert control["whole"], control
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    assert not p.errors


@pytest.mark.parametrize("w,h", [(568, 320), (667, 375), (736, 414)])
def test_landscape_toolbar_edges_hit_only_the_expected_control(webkit, app, monkeypatch, w, h):  # noqa: F811
    p = open_phone(webkit, app, monkeypatch, w, h, "dark")
    p.wait_for_selector(".rx-markets-nav button")
    p.wait_for_selector(".sc-v3-tabs")
    # The visible button can be smaller than its touch area. Probe the four
    # edges on the actual page, including the boundary between toolbar rows.
    for selector in (".sc-v3-bar .sc-iconbtn", ".rx-sport-list", "#hub-sports>button", ".rx-book-list",
                     ".rx-tabs>button", ".rx-actions>button", ".pg-board-tools", ".rx-markets-nav button"):
        controls = p.locator(selector + ":visible").all()
        assert controls, selector
        for button in controls:
            pos = target(button)
            assert pos["whole"], (selector, pos)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    for pane, dx, dy in (("form", 20, 0), ("community", 0, -20), ("board", 0, 20)):
        sel = f".rx-tabs>button[data-rid={pane}]"
        pos = target(p.locator(sel))
        p.touchscreen.tap(pos["x"] + dx, pos["y"] + dy)
        p.wait_for_selector(sel + "[aria-pressed=true]")

    # Even on a short screen, scrolling the board clears the persistent dock.
    footer = p.locator(ROW + " .h-star").first
    footer.evaluate("e => e.scrollIntoView({block:'center', behavior:'instant'})")
    assert footer.evaluate("""e => {
        const r=e.getBoundingClientRect(), dock=document.querySelector('.sc-v3-tabs').getBoundingClientRect();
        return r.bottom<=dock.top && e.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
    }""")
    p.set_viewport_size({"width": h, "height": w})
    p.wait_for_function("matchMedia('(orientation:portrait)').matches")
    # Rotation preserves the board's scroll position. Return to the toolbar.
    tab = p.locator(".rx-tabs>button[data-rid=community]")
    tab.evaluate("e => e.scrollIntoView({block:'center', behavior:'instant'})")
    assert target(tab)["whole"]
    assert not p.errors
