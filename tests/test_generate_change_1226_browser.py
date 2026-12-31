"""A stale slate is built once more by itself, never twice, and never masquerades as a dropped connection."""
import pytest
from tests.test_build_modes_browser import WIDE, done, fx, names, studio  # noqa: F401
from tests.test_ui_v3_browser import PHONE
from tests.test_upgrade_browser import browser, env, no_h_scroll  # noqa: F401


@pytest.mark.parametrize("size", [WIDE, PHONE])
def test_changed_line_is_specific_and_leaves_new_press_available(browser, fx, monkeypatch, size):
    c, p = studio(browser, fx, monkeypatch, size)
    try:
        requests = []
        def reply(route):
            requests.append(True)
            route.fulfill(status=503, content_type="application/json",
                          body='{"code":"lines_changed","error":"private-debug-label"}')
        p.route("**/api/upgrade/generate?*", reply)
        submit = p.locator("#hub-generate")
        text = done(p, submit.click)
        assert "Lines changed" in text and "Generate slips" in text
        assert "private-debug-label" not in text and submit.is_enabled()
        assert requests == [True, True]            # one repeat, never a third
        no_h_scroll(p)
    finally:
        c.close()
