"""The installed iPhone board is intentionally scaled. Check touch sizes in screen points."""
import pytest

from tests.test_app_size_1224_browser import opened, one_pixel_is_one_pixel, three_quarters  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_launch_feel_browser import engines  # noqa: F401
from tests.test_ui_qol_1216_browser import member_flags  # noqa: F401
from tests.test_upgrade_browser import env  # noqa: F401


def tap(page, target, edge=False):
    # WebKit's touchscreen accepts device coordinates even when its CSS page is wider.
    xy = target.evaluate("""(n, edge) => {
      const b = n.getBoundingClientRect(), k = visualViewport.scale;
      return [(edge ? b.right - 2 : b.x + b.width / 2) * k, (b.y + b.height / 2) * k];
    }""", edge)
    page.touchscreen.tap(*xy)


def check_targets(group, count):
    boxes = group.evaluate_all("""els => els.map(el => {
      const r = el.getBoundingClientRect(), k = visualViewport.scale;
      const hit = el.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2));
      return [el.getAttribute('aria-label') || el.textContent.trim(), r.x, r.right, r.width*k, r.height*k, hit];
    })""")
    assert len(boxes) == count, boxes
    assert all(w >= 44 and h >= 44 and hit for _, _, _, w, h, hit in boxes), boxes
    order = sorted(boxes, key=lambda box: box[1])
    assert all(left[2] <= right[1]+.01 for left, right in zip(order, order[1:])), boxes


@pytest.mark.parametrize("w,h,theme", [(320, 568, "dark"), (390, 774, "light"), (440, 868, "dark")])
def test_installed_controls_match_their_touch_areas(engines, env, expansion, monkeypatch, w, h, theme):  # noqa: F811
    monkeypatch.setenv("SCOUT_TOUR", "1")  # Include the fourth header icon. opened() marks the tour seen.
    context, page = opened(engines("webkit"), env, w, h, theme=theme)
    try:
        page.wait_for_selector("html[data-app-feel][data-pg-iphone][data-fe-fit]")
        page.evaluate("document.fonts.ready")
        check_targets(page.locator(".sc-v3-bar .sc-iconbtn:visible"), 4)
        check_targets(page.locator(".sc-v3-tabs a:visible"), 5)
        row = page.locator("#hub-rows tr.pg-card:not(.is-sub):has(.h-prop-toggle)").first
        check_targets(row.locator(".h-c-compare button"), 5)
        # On a full comparison the age can reach the button's right edge.
        # Measure the remaining space to the props text in screen points.
        gap = row.evaluate("""row => {
          const label = document.createRange();
          label.selectNodeContents(row.querySelector('.h-prop-toggle'));
          const books = row.querySelector('.h-compare').getBoundingClientRect();
          return (label.getBoundingClientRect().left - books.right) * visualViewport.scale;
        }""")
        assert round(gap, 1) >= 6, gap
        assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
        toggle, star = row.locator(".h-prop-toggle"), row.locator(".h-star")
        tap(page, toggle, edge=True)
        page.wait_for_selector("#hub-rows tr.pg-card.is-sub", timeout=5000)
        assert toggle.get_attribute("aria-expanded") == "true"
        assert star.get_attribute("aria-pressed") == "false"
        page.evaluate("window.__felt=[]")
        tap(page, star, edge=True)
        page.wait_for_selector("#hub-rows tr.pg-card .h-star[aria-pressed=true]", timeout=5000)
        assert toggle.get_attribute("aria-expanded") == "true"
        assert page.evaluate("window.__felt") == [{"action": "haptic", "kind": "light"}]
        tap(page, row.locator(".h-player"))
        page.wait_for_selector("#hub-card-title")
        page.wait_for_timeout(650)
        check_targets(page.locator("#hub-detail .v3p-head :is(.h-back,.h-star,.h-share)"), 3)
        tap(page, page.locator("#hub-detail .v3p-head .h-back"))
        page.wait_for_function("document.querySelector('#hub-card').hidden")
        page.wait_for_timeout(450)
        assert toggle.get_attribute("aria-expanded") == "true"
        tap(page, page.locator('.sc-v3-bar [data-v3="search"]'))
        page.wait_for_function("document.activeElement.id === 'hub-q'")
        check_targets(page.locator("#hub-q"), 1)
        assert not page.errors
    finally:
        context.close()
