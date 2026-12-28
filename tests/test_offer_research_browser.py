"""Research-only listings must not suggest a numeric forecast."""
import re
import time

import pytest

import grade_every
from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_expansion_main_board import expansion  # noqa: F401
from tests.test_board_first_1222 import board_of, stamp
from tests.test_tennis_baseline_wording_1227 import listing
from tests.test_ui_v3_board_browser import ROW


def open_row(phone, monkeypatch, width):
    monkeypatch.setenv("SCOUT_GRADE_EVERY", "1")
    monkeypatch.setenv("SCOUT_ZERO_UNSUPPORTED_HISTORY", "1")
    monkeypatch.setenv("SCOUT_UNITS_ALL", "1" if width == 390 else "0")
    now = int(time.time())
    r = listing()
    r["player"].update(id="p1", name="Alexander Zverev", team="Alexander Zverev", opponent="Novak Djokovic")
    r["market"].update(stat_label="Total Games", period_label="Full match")
    r["event"].update(lock_utc=stamp(now+3600), start_utc=stamp(now+3600), teams=["Alexander Zverev", "Novak Djokovic"])
    r["offer"].update(offer_id="e-307fe7079c39236f76803b44", revision="r1", seen_at=stamp(now-1), platform_label="PrizePicks")
    r = grade_every.view(r, now=now)
    r['manual_track'] = False  # A research listing without a manual tracking contract.
    assert r["scout"]["validation"]["label"] == "Research only" and not r["slip_ok"]
    assert r["scout"]["side"] is r["scout"]["grade"] is r["scout"]["p_side"] is None
    assert r["scout"]["units"] == 0 and r["scout"].get("projection") is None
    seen = []

    def setup(p):
        def send(route):
            if "sport=tennis" not in route.request.url:
                return route.fallback()
            seen.append(time.time())
            route.fulfill(status=200, body=board_of([r], sport="tennis", board_at=stamp(now)),
                          content_type="application/json")
        p.route(re.compile(r"/api/upgrade/board\?"), send)

    p = phone(w=width, h=820, theme="dark", path="/#/board?sport=tennis", setup=setup, wait=None)
    block = p.locator(ROW).filter(has_text="Alexander Zverev").first
    block.wait_for(state="visible", timeout=10000)
    return p, block, seen


@pytest.mark.parametrize("width", [320, 390, 1300])
def test_no_tennis_prediction_from_a_baseline(phone, expansion, monkeypatch, width):  # noqa: F811
    p, block, seen = open_row(phone, monkeypatch, width)
    text = block.inner_text()
    assert "Alexander Zverev" in text and "22.5" in text and seen
    assert "51.0%" not in text and "Baseline" not in text
    assert "0.5U" not in text and "1U" not in text
    assert not p.errors
