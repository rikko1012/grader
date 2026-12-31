"""Only a second clean, empty team-price response can skip the board paint."""
from tests.test_app_speed_1222_browser import PHONE, _open, members  # noqa: F401
from tests.test_speed_pages_1217_browser import big  # noqa: F401
from tests.test_upgrade_browser import browser, env  # noqa: F401


def test_shared_team_poll_only_skips_empty_to_empty(browser, members, monkeypatch):
    c, p, _ = _open(browser, members, PHONE, "1", monkeypatch, "teamquiet")
    try:
        def paints(events, error=False):
            p.evaluate("""([events, error]) => {
                window.__paints=0;
                window.ScoutV3.teamPrices.changed("cs2", {
                    doc:{sport:"cs2", events}, error, due:Date.now()+60000
                });
            }""", [events, error])
            p.wait_for_timeout(260)
            return p.evaluate("window.__paints")

        paints({})
        assert paints({}) == 0
        assert paints({"one": {"prices": [110, -120]}}) > 0
        assert paints({}) > 0  # withdrawal
        assert paints({}) == 0
        assert paints({}, error=True) > 0
        assert paints({}) > 0  # recovery
        assert paints({}) == 0
        assert not p.errs, p.errs
    finally:
        c.close()
