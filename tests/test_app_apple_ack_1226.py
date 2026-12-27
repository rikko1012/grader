"""WebKit with an offline mock of PurchasePage.tell on existing and ack-aware shells."""
import pytest

from tests.test_app_journey_1225 import BILL, BOARD, PAY, PRICES, QUICK, WAITED, plan, say, tapped  # noqa: F401
from tests.test_app_tour_1223 import bought, kit, phone, sells, site  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401

ACK = "window.pgPurchaseAck = 1;"
BACK = "#top [data-act=back]"


def tell(p, attempt, state, text=""):
    return p.evaluate("m => window.pgPurchase(m) !== false",
                      {"state": state, "text": text, "attempt": attempt})


@pytest.mark.parametrize("reply", ["checking", "confirm", "cancelled"])
def test_leaving_checkout_rejects_a_delayed_sale_or_sheet_fallback(plan, reply):
    p = plan(once=ACK)
    tapped(p)
    first = bought(p)[0]["attempt"]
    if reply != "checking":
        assert tell(p, first, "checking")
    p.locator(BACK).tap()
    p.wait_for_selector("#tour[data-scene='3']")
    assert not tell(p, first, reply)
    assert not tell(p, first, "cancelled")
    assert not p.locator("#rails").evaluate("r => r.inert")
    assert p.locator("#tour").get_attribute("data-scene") == "3"


def test_a_late_attempt_cannot_use_a_new_plan_tap(plan):
    p = plan(once=ACK + QUICK)
    tapped(p)
    old = bought(p)[0]["attempt"]
    p.wait_for_selector("#dock [role=alert]")  # old native operation outlives the page timer
    p.locator(".stop[data-id=yearly]").tap()
    p.locator(PAY).tap()
    current = bought(p)[1]["attempt"]
    assert old != current and bought(p)[1]["plan"] == "yearly"
    assert not tell(p, old, "confirm")
    assert not tell(p, old, "cancelled")
    assert "Checking with Apple" in p.locator(PAY).inner_text()
    # Native busy reply for the new request. The original must remain rejected.
    assert tell(p, current, "cancelled")
    assert not tell(p, old, "confirm")
    assert "$199.99 a year" in p.locator(PAY).inner_text()


def test_a_new_store_price_requires_a_new_confirmation_tap(plan):
    p = plan(once=ACK)
    tapped(p)
    first = bought(p)[0]["attempt"]
    assert tell(p, first, "checking")
    p.evaluate("pgPrices({monthly:'$15.99',yearly:'$159.99'})")
    assert not tell(p, first, "confirm")
    p.locator(PAY).tap()
    second = bought(p)[1]["attempt"]
    assert tell(p, second, "checking") and tell(p, second, "confirm")
    p.locator(BACK).tap()
    assert tell(p, second, "opening")
    assert p.locator("#opened").is_visible()


def test_a_departed_sale_never_blocks_billing_or_paid_delivery(plan):
    p = plan(once=ACK)
    tapped(p)
    first = bought(p)[0]["attempt"]
    p.locator(BACK).tap()
    assert not tell(p, first, "confirm")
    assert tell(p, first, "failed", BILL)
    assert p.evaluate("Boolean(localStorage.getItem('pgAppleDue'))")
    assert tell(p, first, "opening")
    assert p.locator("#opened").is_visible()


def test_existing_shell_keeps_the_price_visible_until_it_answers(phone, sells):
    make, show = phone
    p = show(make(shell="priceless", direct=True))
    p.locator("#skip").tap()
    p.evaluate(PRICES)
    tapped(p)
    assert bought(p) == [{"action": "subscribe", "plan": "monthly", "next": BOARD}]
    say(p, "checking")
    assert p.locator(BACK).evaluate("b => b.inert")
    p.evaluate("history.back()")
    p.wait_for_timeout(180)
    assert p.locator("#tour").get_attribute("data-scene") == "4"
    assert "Checking with Apple" in p.locator(PAY).inner_text()
    say(p, "cancelled")
    p.locator(BACK).tap()
    p.wait_for_function("document.querySelector('#tour').dataset.scene !== '4'")


@pytest.mark.parametrize("original,busy_first", [("monthly", True), ("yearly", False)])
def test_pending_stays_on_the_plan_apple_received(plan, original, busy_first):
    p = plan(once=ACK, state={"plan": original})
    other = "yearly" if original == "monthly" else "monthly"
    tapped(p)
    first = bought(p)[0]["attempt"]
    assert tell(p, first, "checking") and tell(p, first, "confirm")
    # Back from Apple's sheet with no answer yet. A new tap can cross the native busy reply.
    p.evaluate(WAITED)
    p.locator(PAY).tap(force=True)
    p.locator(f".stop[data-id='{other}']").tap()
    p.evaluate(WAITED)
    p.locator(PAY).tap()
    assert [a["plan"] for a in bought(p)] == [original, other]
    second = bought(p)[1]["attempt"]
    if busy_first:
        assert tell(p, second, "cancelled")
    assert tell(p, first, "pending")
    assert not tell(p, second, "cancelled")
    assert not tell(p, second, "confirm")
    assert p.evaluate("localStorage.pgAppleOpen.split(' ')[1]") == original
    assert not p.locator("#dock [data-out]").count()
    price = "$199.99 a year" if original == "yearly" else "$19.99 a month"
    assert price in p.locator("#dock .fine").inner_text()
    p.locator(PAY).tap(force=True)
    assert len(bought(p)) == 2
    p.locator("#dock [data-act=ask]").tap()
    assert [a["plan"] for a in bought(p)] == [original, other, original]
    retry = bought(p)[2]["attempt"]
    assert tell(p, retry, "checking")
    assert tell(p, first, "opening")  # the approval overtook the retry
    assert not tell(p, retry, "confirm")
    assert tell(p, first, "pending")  # a replay cannot undo fulfilment
    assert p.locator("#opened").is_visible()
    assert p.evaluate("!!localStorage.pgApplePaid && !localStorage.pgAppleOpen")
    assert len(bought(p)) == 3


def test_reloaded_checkout_cannot_reuse_the_old_pages_first_tap(plan):
    p = plan(once=ACK)
    tapped(p)
    old = bought(p)[0]["attempt"]
    assert tell(p, old, "checking")
    p.reload()
    p.wait_for_selector("#tour[data-scene='4']")
    p.evaluate(PRICES)
    p.locator(".stop[data-id=yearly]").tap()
    tapped(p)
    current = bought(p)[0]["attempt"]
    assert old != current and len(current.encode()) <= 64
    assert not tell(p, old, "checking")
    assert not tell(p, old, "confirm")
    assert not tell(p, old, "cancelled")
    assert tell(p, current, "checking") and tell(p, current, "confirm")
    assert tell(p, current, "pending")
    assert p.evaluate("localStorage.pgAppleOpen.split(' ')[1]") == "yearly"
    assert len(bought(p)) == 1
