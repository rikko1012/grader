"""A fresh board and current salary publication must both return before a rebuild."""
import re
import pytest
from tests.test_dfs_renewal_0101_browser import ACTIONS, SAVE, pin_first
from tests.test_dfs_dual_0101_browser import REFRESH, SLOTS, assert_lineup, local, publish, settle
from tests.test_upgrade_browser import env  # noqa: F401

SETTINGS = re.compile(r"/api/upgrade/desk\?sport=nba$")


@pytest.mark.parametrize("failure", ["drop", 500])
def test_no_prices_or_exports_during_board_outage_then_restore_same_lock(tmp_path, env, monkeypatch, failure):
    board = publish(tmp_path, monkeypatch, "ok")
    with local(env, monkeypatch, "chromium", 1340, board) as (p, requests):
        assert_lineup(p, "draftkings", 8)
        pin = pin_first(p)
        def missing(route):
            if failure == "drop":
                return route.abort("connectionreset")
            return route.fulfill(status=failure, content_type="text/plain", body="retry")
        p.route(SETTINGS, missing)
        p.locator(REFRESH).click()
        p.locator(SAVE).wait_for(state="detached")
        assert not p.locator(ACTIONS + ",.pgq,.pgd-slot,.pgd-focus").count()
        assert "rechecking" in p.locator(".pgd").inner_text().lower()
        # No user action follows. A fresh GET and matching contest are mandatory.
        p.unroute(SETTINGS)
        pin.wait_for(state="attached", timeout=15500)
        settle(p)
        assert pin.get_attribute("aria-pressed") == "true"
        assert not any(m == "POST" and path.endswith("/desk") for m, path, *_ in requests)
        assert sum(path.endswith("/desk") and query.get("desk_mode") == ["slate"]
                   for _, path, query, _ in requests) >= 2
        # A deliberate lock can leave automatic building turned off.
        # Rebuild the lineup only when needed.
        if not p.locator(SLOTS).count():
            p.locator("[data-desk=solve]:visible:enabled").first.click()
        assert_lineup(p, "draftkings", 8)
        assert pin.get_attribute("aria-pressed") == "true"
