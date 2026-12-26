"""Local Whop and app stand-ins. Retain any Apple command across the member reload."""

import pytest

import whop_auth
from tests.test_app_journey_1225 import PAY, plan  # noqa: F401
from tests.test_app_tour_1223 import bought, cookie, kit, phone, sells, site, whop  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401


@pytest.mark.parametrize("trigger", ["return", "subscribe"])
def test_a_five_second_paid_answer_opens_without_login_or_apple(plan, whop, trigger):
    mine = cookie(False, "user_slow_paid_" + trigger)
    p = plan(session=mine)
    p.wait_for_load_state("networkidle")
    assert p.evaluate("document.documentElement.dataset.account") == "none"
    p.evaluate("""() => {
        const bridge = webkit.messageHandlers.pgPurchase, post = bridge.postMessage;
        bridge.postMessage = m => {
            if (m.action !== 'prices') sessionStorage.setItem('unexpectedApple', m.action);
            post(m);
        };
    }""")
    auth_requests = []
    p.on("request", lambda r: auth_requests.append(r.url) if "/auth/login" in r.url or "/auth/logout" in r.url else None)
    whop.paid, whop.slow = True, 5
    with p.expect_navigation(wait_until="domcontentloaded", timeout=12000):
        if trigger == "return":
            p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        else:
            pay = p.locator(PAY)
            pay.tap()
            p.wait_for_selector("#dock [data-act=apple]:disabled")
            pay.tap(force=True)
            assert not bought(p)
    assert not p.locator("#in").count() and not p.locator(PAY).count()
    assert p.evaluate("fetch('/auth/me').then(r => r.json()).then(a => a.member)") is True
    assert not whop_auth.session_ended(mine) and not auth_requests
    assert p.evaluate("sessionStorage.getItem('unexpectedApple')") is None and not bought(p)
