"""Opening the app on an account screen must not move actions under a finger."""
import time

import pytest

import server
import tour_v2
from tests.test_app_tour_1223 import bought, env, kit, phone, site  # noqa: F401


@pytest.mark.parametrize("account", ["none", "due", "apple-ended", "apple-due", "apple-back", "known"])
@pytest.mark.parametrize("size,shell,restore", [
    ((402, 778), "apple", True),
    ((320, 568), "apple", True),
    ((320, 568), "lab", True),      # The app has no Apple purchase bridge.
    ((320, 568), "apple", False),   # The server cannot check purchases.
])
def test_account_actions_stay_put_until_restore_is_ready(phone, site, monkeypatch, account, size, shell, restore):
    make, _ = phone
    known = account == "known"
    once = "localStorage.setItem('pgDoor', JSON.stringify({in:1,on:new Date().toISOString()}))" if known else ""
    ctx = make(size, shell=shell, once=once)
    monkeypatch.setattr(tour_v2, "restore_on", lambda: restore)
    raw = tour_v2.app_page(server.web_file, account=False if known else account).decode()
    cut = raw.index('<script type="application/json"')
    html = raw[:cut] + '<script src="/wait-for-data.js"></script>' + raw[cut:]
    page = ctx.new_page()
    waiting, errors = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route(site.base + "/", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=html))
    page.route(site.base + "/wait-for-data.js", lambda r: waiting.append(r))
    page.goto(site.base + "/", wait_until="commit")
    page.wait_for_selector("#in #whop")
    page.wait_for_function("document.fonts.status === 'loaded' && document.fonts.check('800 20px PGHead')")
    # The existing controls can paint before the browser asks for the held
    # script. Wait for the interception itself before inspecting the first frame.
    deadline = time.monotonic() + 5
    while not waiting and time.monotonic() < deadline:
        page.wait_for_timeout(20)
    assert waiting and not page.locator("#pg-tour-data").count()
    if known:
        assert page.locator("#in-title").inner_text() == "Welcome back"

    def actions():
        return page.locator("#in .go :is(a,button):not(.rest):visible").evaluate_all(
            "els => els.map(e => [e.innerText, e.getBoundingClientRect().toJSON()])")

    button = page.locator("#in .go .rest")
    assert button.is_hidden()
    before = actions()
    assert before
    waiting.pop().fulfill(content_type="text/javascript", body="/* resume */")
    page.wait_for_load_state()
    assert not errors and not ctx.away and not bought(page)
    assert actions() == before
    enabled = restore and shell == "apple" and account != "apple-back"      # there the first button is the restore
    assert button.is_visible() == enabled
    if enabled:
        # app.js also clears this flag if a later message cannot reach the bridge.
        page.evaluate("delete document.documentElement.dataset.restore")
    assert not button.count() or button.evaluate("e => e.offsetHeight") == 0
