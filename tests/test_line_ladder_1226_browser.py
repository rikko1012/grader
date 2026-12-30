"""Phone and desktop check of the same documents returned by the member card."""
from pathlib import Path
import json
import os
import re
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_app_native_1223_browser import env, phone, webkit  # noqa: F401
from tests.test_board_first_1222 import board_of, stamp
from tests.test_ui_v3_board_browser import ROW
from tests.test_market_ladders_1226 import slate, doc
from tests import test_fantasy_parts_view_1226 as sample
import workspace_listings as listings


def open_prices(phone, monkeypatch, width, normal=True, change=None):
    monkeypatch.setenv("SCOUT_CARD_LAYOUT", "3")
    monkeypatch.setenv("SCOUT_PERIOD_LISTINGS", "1")
    monkeypatch.setattr(listings, "pulled_on", lambda: False)
    now = int(time.time())
    monkeypatch.setattr(sample, "NOW", now)
    view = listings.build("nba", None, slate(standard=normal), now)
    rec, = json.loads(view["body"])["records"]
    bid = rec["offer"]["offer_id"]
    first = doc(view, bid)
    docs = {e["offer_id"]: doc(view, e["offer_id"]) for e in first["price_ladder"]}
    docs[bid] = first
    if change:
        change(rec, first)
    body = board_of([rec], sport="nba", board_at=stamp(now))

    def setup(p):
        def serve(route):
            url = urlsplit(route.request.url)
            qs = parse_qs(url.query)
            if qs.get("sport") != ["nba"]:
                return route.fallback()
            if url.path.endswith("/board"):
                return route.fulfill(status=200, body=body, content_type="application/json")
            chosen = qs["id"][0]
            if chosen not in docs:
                return route.fulfill(status=404, json={"missing":True})
            route.fulfill(status=200, json=docs[chosen])
        p.route(re.compile(r"/api/upgrade/(?:line|board)[?]"), serve)
    p = phone(w=width, h=844, theme="light" if width == 320 else "dark", path="/#/board?sport=nba", setup=setup, wait=None)
    try:
        if not normal:
            p.locator('#hub-empty [data-hub="include-alts"]').tap(timeout=7500)
        p.locator(ROW+" .h-player").first.click(timeout=25000)
    except Exception:
        print(p.errors[:3], p.asked[-10:], p.locator("body").inner_text()[:500])
        shot(p, width, "board")
        raise
    p.locator("#hub-detail .v3p-top2 .v3p-fantasy:visible").first.wait_for(state="visible", timeout=10000)
    return p


def shot(p, width, phase):
    out = os.environ.get("SCORE_RENDER_DIR")
    if out:
        p.screenshot(path=str(Path(out) / f"ladder-{width}-{phase}.png"))


@pytest.mark.parametrize("width,normal", [(390, True), (320, False), (1280, True)])
def test_open_demon_and_compare_same_game_log(phone, monkeypatch, width, normal):
    p = open_prices(phone, monkeypatch, width, normal)
    box = p.locator("#hub-detail")
    prices = box.locator(".v3p-ladder")
    try:
        prices.locator("summary").wait_for(state="visible", timeout=5000)
        if normal:
            prices.locator("summary").click()
        rows = prices.locator(".v3p-ladder__rung")
        pick = prices.locator('[data-ladder-side="under"]')
        held = pick.element_handle()
        pick.click()
        assert held.evaluate("n => n.isConnected && n.getAttribute('aria-pressed')") == "true"
        pick.click()
        assert held.evaluate("n => n.isConnected")
        assert rows.count() == 2 + int(normal)
        assert "Goblin" not in prices.inner_text()
        assert "1 push" in rows.last.inner_text()
        assert "3 of 3 decided" in rows.last.get_attribute("aria-label")
        assert prices.evaluate("el=>[el,...el.querySelectorAll('summary,.v3p-ladder__rung')].every(n=>n.scrollWidth<=n.clientWidth+1)")
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
        prices.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
        p.wait_for_timeout(200)
        shot(p, width, "opened")
        wanted = rows.last.get_attribute("data-id")
        y = prices.bounding_box()["y"]
        rows.last.click()
        p.wait_for_function("""id => document.querySelector('#hub-detail').dataset.id===id &&
            document.querySelector('#hub-detail .v3p-ladder details[open] [aria-current]')""", arg=wanted, timeout=7000)
        assert "43.6" in prices.locator("[aria-current]").inner_text()
        assert "Fantasy breakdown" in box.inner_text()
        assert box.locator(".v3p-ladder").count() == 1
        assert not box.locator('.v3p-dock [data-hub="add"]:visible').count()
        assert abs(y - prices.bounding_box()["y"]) < 140
        shot(p, width, "selected")
        prices.locator('[data-ladder-side="over"]').click()
        assert "Goblin" in prices.inner_text()
        assert "43.6" not in prices.locator(".v3p-ladder__rows").inner_text()
        assert not p.errors
    except Exception:
        shot(p, width, "error")
        print("Errors:",p.errors[:3], "card:",box.inner_text()[:740])
        raise


def test_wrong_app_expired_or_without_offer_id_cannot_be_selected(phone, monkeypatch):
    def adjust(r, first):
        rows = first["price_ladder"]
        rows[0]["platform"] = "underdog"
        rows[1].pop("offer_id")
        rows[2]["expires_at"] = stamp(time.time()-120)
    p = open_prices(phone, monkeypatch, 390, change=adjust)
    prices = p.locator("#hub-detail .v3p-ladder")
    prices.locator("summary").click()
    prices.locator('[data-ladder-side="over"]').click()
    assert prices.locator("[data-ladder-open]").count() == 0
    assert prices.locator(".v3p-ladder__rung").count() == 2
    assert "30.5" in prices.inner_text() and "43.6" not in prices.inner_text()
    assert not p.errors


def test_compare_shows_actual_over_choices_for_an_under_pick_without_changing_the_pick(phone, monkeypatch):
    def under(r, first):
        for row in (r, first["record"]):
            row["scout"].update(side="under", p_side=.58, p_under=.58, p_over=.42)
        first["price_ladder"] = [x for x in first["price_ladder"] if x["over"]]
        for x in first["price_ladder"]:
            x["under"] = False

    p = open_prices(phone, monkeypatch, 390, change=under)
    box = p.locator("#hub-detail")
    original = box.get_attribute("data-id")
    prices = box.locator(".v3p-ladder")
    prices.locator("summary").tap()
    assert prices.locator('[data-ladder-side=over]').get_attribute("aria-pressed") == "true"
    assert "Goblin" in prices.inner_text() and "Demon" in prices.inner_text()
    prices.locator("[data-ladder-side=under]").tap()
    assert prices.locator('[data-ladder-side=under]').get_attribute("aria-pressed") == "true"
    assert prices.locator(".v3p-ladder__rung").count() == 1
    assert box.get_attribute("data-id") == original and not p.errors
