"""Small member cards keep separate touch targets even on a long player row."""
import os
from pathlib import Path

import pytest

from tests.test_every_track_1223_browser import env  # noqa: F401
from tests.test_genie_everywhere_browser import engines, expansion, page_env, site  # noqa: F401
from tests.test_upgrade_browser import no_h_scroll


def shot(page, name):
    if out := os.getenv("PHONE_CARD_SHOTS"):
        Path(out).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(out) / f"{name}-{page.name}.png"))


@pytest.mark.parametrize("engine,theme,width", [("chromium", "dark", 320), ("webkit", "light", 320)])
def test_compact_card_actions_do_not_steal_adjacent_taps(site, engine, theme, width, monkeypatch):  # noqa: F811
    # Cover the default 75% app and the unscaled 320px phone.
    monkeypatch.setenv("SCOUT_APP_SCALE", ".75" if engine == "chromium" else "1")
    p = site("/#/board?sport=nba", engine, theme, width)
    row = p.locator("#hub-rows tr.pg-card:not(.is-sub):has(.h-prop-toggle)").first
    row.wait_for()
    p.evaluate("document.fonts.ready")
    props, star = row.locator(".h-prop-toggle"), row.locator(".h-star")
    # Adding the asynchronously loaded book prices can replace the initial
    # card. Ask the engine to wait for a tappable target, including scrolling
    # and a fresh lookup after a replacement, before measuring its hit area.
    props.tap(trial=True, timeout=5500)
    no_h_scroll(p)
    layout_width = p.evaluate("document.documentElement.clientWidth")
    shot(p, "compact")
    controls = row.locator(".h-c-compare button").evaluate_all("""els => els.map(b=>{
      const r=b.getBoundingClientRect();
      return [b.dataset.hub, r.left, r.right, r.width, r.height];
    })""")
    # Genie shares the row with compare, player props, star and add.
    assert len(controls) == 5 and controls[2][0] == "ask-card", controls
    assert all(w >= 44 and h >= 44 for _, _, _, w, h in controls), controls
    assert all(0 <= a[2] <= b[1]+.01 and b[2] <= layout_width for a,b in zip(controls, controls[1:])), controls
    assert star.get_attribute("aria-pressed") == "false"
    # An actual tap just inside the right edge used to star the player instead.
    region = props.bounding_box()
    p.touchscreen.tap(region["x"]+region["width"]-2, region["y"]+region["height"]/2)
    p.wait_for_selector("#hub-rows tr.pg-card.is-sub", timeout=5500)
    assert props.get_attribute("aria-expanded") == "true"
    assert star.get_attribute("aria-pressed") == "false"
    shot(p, "expanded")
    await_star = "#hub-rows tr.pg-card .h-star[aria-pressed=true]"
    star.tap()
    p.wait_for_selector(await_star, timeout=5500)
    assert props.get_attribute("aria-expanded") == "true"
    star.tap()
    p.wait_for_selector(await_star, state="detached", timeout=5500)
    props.tap()
    p.wait_for_selector("#hub-rows tr.pg-card.is-sub", state="detached", timeout=5500)
    assert props.get_attribute("aria-expanded") == "false"
    # The portrait area and name both lead to the same player detail.
    face = row.locator(".h-c-player > .u-face").bounding_box()
    name = row.locator(".pc-name").inner_text()
    p.touchscreen.tap(face["x"]+face["width"]/2, face["y"]+face["height"]/2)
    p.wait_for_selector("#hub-card-title", timeout=6500)
    assert name in p.locator("#hub-card-title").inner_text()
    no_h_scroll(p)
    shot(p, "opened")
    p.locator("#hub-detail [data-hub=card-close]:visible").first.tap(timeout=5500)
    row.wait_for(timeout=5500)
    assert not p.errors
