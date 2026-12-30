"""A local research choice should not look like reopening the player."""
from datetime import datetime, timezone

import pytest

import workspace_api
from tests.test_card_switch_1223_browser import card, engines, env, flags, others, press, settled  # noqa: F401
from tests.test_player_splits_browser import switches  # noqa: F401
from tests.workspace_fixture import iso


@pytest.mark.parametrize("view", ["app", "desk"])
@pytest.mark.parametrize("sport", ["nba", "cs2"])
def test_tapping_inside_a_card_keeps_controls_and_position(card, view, sport):  # noqa: F811
    page = card(view, sport, settle=1100, ahead=False)
    page.set_default_timeout(6000)
    box = page.locator("#hub-detail")
    box.evaluate("""b => {
      window.__reads.length = 0;
      window.pinned = ['.h-card-head', '#hub-card-line', '.h-side-toggle', '.v3p-tabs3__in',
        '[data-v3p-tab="results"]'].map(s => b.querySelector(s));
      window.cardFrames = [];
      const watch = () => {
        if (!b.isConnected || b.hasAttribute('data-v3wait') || b.querySelector('.h-detail-loading') ||
           !pinned.every(n => n && n.isConnected)) cardFrames.push(b.dataset.v3tab);
        if (window.watchLocal) requestAnimationFrame(watch);
      };
      window.watchLocal = true;
      watch();
    }""")

    def choose(selector, *, anchor=True):
        item = box.locator(selector).first
        item.evaluate("n => n.scrollIntoView({block:'center', inline:'center'})")
        page.wait_for_timeout(100)
        original = item.element_handle()
        y = original.bounding_box()["y"]
        if view == "app":
            item.tap()
        else:
            item.click()
        page.wait_for_timeout(140)
        assert original.evaluate("n => n.isConnected"), selector
        if anchor:
            assert abs(original.bounding_box()["y"] - y) <= 2, selector
        return original

    def tab(name):
        choose(f'[data-v3p-tab="{name}"]', anchor=False)
        assert box.get_attribute("data-v3tab") == name

    choose('[data-v3p-bar="2"]')
    button = choose('[data-v3p-n="5"]')
    assert button.get_attribute("aria-pressed") == "true"
    assert box.locator("[data-v3p-bar]").count() == 5
    choose('[data-v3p-n="5"]')
    field = box.locator("[data-split-line]").element_handle()
    before = float(field.input_value())
    choose("[data-split-action=raise]")
    assert float(field.input_value()) > before
    side = choose(".h-side-toggle [aria-pressed=false]")
    assert side.get_attribute("aria-pressed") == "true"
    tab("lines")
    tab("lines")
    tab("results")
    if sport == "nba":
        tab("study")
        choose('[data-study-action="span"][aria-pressed=true]')
        old = box.locator(".pgs").inner_text()
        sample = choose('[data-study-action="span"][aria-pressed=false]')
        assert sample.get_attribute("aria-pressed") == "true"
        assert box.locator(".pgs").inner_text() != old
        tab("conditions")
    else:
        tab("maps")
        tile = choose("[data-v3p-map]:enabled")
        state = tile.get_attribute("aria-pressed")
        choose("[data-v3p-map]:enabled")
        assert tile.get_attribute("aria-pressed") != state

    assert not page.evaluate("(window.watchLocal = false, cardFrames)")
    reads = [r.split("?")[0] for r in page.evaluate("__reads")]
    assert not set(reads).intersection({"line", "player-research", "player-maps"}), reads
    # A different market must update its quote and research without tearing
    # down the controls. A slow response must never revert to the first offer.
    new_id = others(page)[-1]
    page.evaluate("window.__lag = 250")
    press(page, new_id)
    settled(page, new_id, 250)
    assert page.evaluate("pinned.every(n => n.isConnected)")
    assert box.locator("#hub-card-line").input_value() == new_id
    assert box.locator(".h-player-markets [aria-pressed=true]").first.get_attribute("data-id") == new_id
    assert not page.errors


def test_price_update_keeps_the_live_picker_and_current_tab(card, env):  # noqa: F811
    page = card("app", "cs2", ahead=False)
    box = page.locator("#hub-detail")
    rid = box.get_attribute("data-id")
    tab = box.locator('[data-v3p-tab="lines"]').first.element_handle()
    tab.tap()
    page.wait_for_function("document.getElementById('hub-detail').dataset.v3tab === 'lines'")
    picker = box.locator("#hub-card-line").element_handle()
    row = next(r for r in env.rows if r["id"] == rid.split("|")[-1])
    changed = row["line"] + 1
    row.update(line=changed, graded_line=changed, open_line=row["line"],
               p=0.571, updated_at=iso(datetime.now(timezone.utc)))
    workspace_api.reset()
    page.evaluate("document.querySelector('#u-hub [data-hub=refresh]').click()")
    page.wait_for_function("""line => {
      const s = document.getElementById('hub-card-line');
      return s?.selectedOptions[0]?.textContent.includes(line) &&
        document.querySelector('.v3p-sel3 h4')?.textContent === 'Over ' + line;
    }""", arg=str(changed), timeout=20000)
    assert picker.evaluate("n => n.isConnected && n.value") == rid
    assert tab.evaluate("n => n.isConnected && n.getAttribute('aria-selected')") == "true"
    assert not page.errors
