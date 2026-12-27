"""A tour preview must retire a tap that hasn't reached Apple's sheet yet."""
import pytest

import whop_auth
from tests.test_app_checkout_1225 import hold_logout, pause_reply
from tests.test_app_journey_1225 import BOARD, PAY, PRICES, QUICK, plan, tapped  # noqa: F401
from tests.test_app_tour_1223 import bought, cookie, kit, late, phone, sells, site, waits, whop  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401


@pytest.mark.parametrize("action,preview", [("apple", "coverage"), ("restore", "question")])
def test_opening_a_preview_retires_a_waiting_apple_tap(plan, whop, action, preview):
    mine = cookie(False, "user_preview")
    p = plan(session=mine)
    p.wait_for_load_state("networkidle")
    pause_reply(p, "/auth/apple/check")
    p.locator(f"#dock [data-act={action}]").tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    p.locator(f".plan-try[data-act={preview}]").tap()
    p.wait_for_selector("dialog[open]")
    p.evaluate("releaseReply()")
    p.wait_for_load_state("networkidle")
    assert not bought(p) and not whop_auth.session_ended(mine)
    assert p.locator("dialog[open]").is_visible()
    p.keyboard.press("Escape")
    tapped(p)
    assert bought(p) == [{"action": "subscribe", "plan": "monthly", "next": BOARD}]


def test_a_preview_during_logout_keeps_the_result_but_not_the_order(plan, whop):
    p = plan(session=cookie(False, "user_preview_logout"))
    p.wait_for_load_state("networkidle")
    hold_logout(p)
    p.locator(".plan-try[data-act=question]").tap()
    p.wait_for_selector("dialog[open]")
    p.evaluate("oldLogout()")
    p.wait_for_function("!('account' in document.documentElement.dataset)")
    assert p.locator("dialog[open]").is_visible() and not bought(p)


@pytest.mark.usefixtures("waits")
def test_no_price_sheet_does_not_open_after_visitor_tries_auto_build(plan):
    p = plan(prices=False, once=QUICK, size=(320, 568))
    late(p)
    p.locator(PAY).tap()
    p.locator(".plan-try[data-act=planBuild]").tap()
    p.wait_for_selector("dialog[open]")
    p.keyboard.press("Escape")
    p.wait_for_timeout(1000)  # past the 900ms grace period for an unquoted plan
    assert not bought(p)
    p.evaluate(PRICES)
    tapped(p)
    assert bought(p) == [{"action": "subscribe", "plan": "monthly", "next": BOARD}]


def test_quote_replacing_a_preview_opener_preserves_keyboard_focus(plan):
    p = plan(prices=False)
    opener = p.locator(".plan-try[data-act=planBuild]")
    opener.press("Enter")
    p.wait_for_selector("dialog[open]")
    p.evaluate(PRICES)
    p.keyboard.press("Escape")
    p.wait_for_function("document.activeElement?.dataset.act === 'planBuild'")
    assert not bought(p)


@pytest.mark.usefixtures("waits")
def test_in_app_payment_link_retires_an_unquoted_apple_tap(plan, monkeypatch):
    import tour_v2
    monkeypatch.setattr(tour_v2, "pay_on", lambda: True)
    p = plan(prices=False, once=QUICK)
    late(p)
    p.locator(PAY).tap()
    # The fixture intercepts navigation, as if the new document were still loading.
    p.locator('#dock .cta[href^="/pay?"]').tap()
    p.wait_for_timeout(1000)
    assert p.context.away == ["/pay?plan=monthly&from=app"]
    assert not bought(p)
    p.evaluate(PRICES)
    tapped(p)
    assert bought(p) == [{"action": "subscribe", "plan": "monthly", "next": BOARD}]
