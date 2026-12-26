"""The local app bridge records messages. No StoreKit or remote calls."""

from tests.test_app_checkout_1225 import paused_checkout
from tests.test_app_journey_1225 import PAY, plan, say, tapped  # noqa: F401
from tests.test_app_tour_1223 import bought, cookie, kit, phone, sells, site, whop  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401

RESTORE = "#dock [data-act=restore]"


def test_restore_blocks_a_rapid_purchase_even_across_a_redraw(phone, sells):
    p = paused_checkout(phone, None)
    restore, pay = p.locator(RESTORE), p.locator(PAY)
    restore.tap()
    for b in (restore, pay):
        assert b.is_disabled() and b.evaluate("b => Number(getComputedStyle(b).opacity) < 1")
        b.tap(force=True)
    p.clock.run_for(750)
    p.locator(".stop[data-id=yearly]").tap()
    assert "$199.99" in pay.inner_text()
    p.clock.run_for(749)
    assert restore.is_disabled() and pay.is_disabled()
    pay.tap(force=True)
    p.clock.run_for(1)
    assert restore.is_enabled() and pay.is_enabled()
    assert [m["action"] for m in bought(p)] == ["restore"]
    pay.evaluate("b => b.click()")
    assert len(bought(p)) == 1
    pay.tap()
    assert [(m["action"], m["plan"]) for m in bought(p)] == [("restore", "monthly"), ("subscribe", "yearly")]


def test_restore_respects_a_pending_order_even_after_releasing_ask_again(phone, sells):
    p = paused_checkout(phone, None)
    tapped(p)
    say(p, "confirm")
    say(p, "pending")
    ask = p.locator("#dock [data-act=ask]")
    p.locator(RESTORE).tap()
    assert ask.is_disabled()
    ask.tap(force=True)
    p.clock.run_for(1500)
    assert ask.is_enabled() and p.locator(PAY).get_attribute("aria-disabled") == "true"
    p.locator(PAY).tap(force=True)
    assert [m["action"] for m in bought(p)] == ["subscribe", "restore"]
    ask.tap()
    assert [m["action"] for m in bought(p)] == ["subscribe", "restore", "subscribe"]


def test_a_failed_restore_check_does_not_delay_a_new_tap(phone, sells, whop):
    p = paused_checkout(phone, cookie(False, "user_restore_check"))
    whop.down = True
    p.locator(RESTORE).tap()
    p.wait_for_selector("#dock .told[role=alert]")
    assert not bought(p) and p.locator(RESTORE).is_enabled() and p.locator(PAY).is_enabled()
    whop.down = False
    tapped(p)
    assert [m["action"] for m in bought(p)] == ["subscribe"]


def test_legacy_purchase_sheet_also_blocks_the_immediate_restore(plan):
    p = plan(direct=False)
    tapped(p)
    assert p.locator(RESTORE).is_disabled() and p.locator(PAY).is_disabled()
    p.locator(RESTORE).tap(force=True)
    assert [m["action"] for m in bought(p)] == ["subscribe"]
