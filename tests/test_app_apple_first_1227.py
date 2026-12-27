"""Owner, Dec 26, with two pictures of the phone: "The apple should be above and this payment screen takes way too long to load", "Apple should be above pay in
browser". The app's plan step shows what Apple charges from the first moment (tour_v2.APPLE_PRICES), with a button that works, whatever the App Store does;
Whop is never above it. Fixture data, a real Handler. No network, no payment."""
import pytest

import tour_v2
from tests.test_app_journey_1225 import PAY, PRICES, QUICK, SUB, WAITED, plan  # noqa: F401
from tests.test_app_tour_1223 import PLUS, SIZES, bought, clean, data_of, dock, get, kit, phone, picked, sells, site, waits, whop  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401

FIRST = [SUB["monthly"], PLUS.format("$24.99 a month")]


def test_the_price_is_there_at_once_and_stays_when_the_app_store_never_answers(plan):
    p = plan(prices=False)
    assert dock(p) == FIRST and picked(p) == "$19.99 a month"
    assert p.locator(".stop").evaluate_all("l => l.map(b => b.dataset.id)") == ["monthly", "yearly"]
    assert "Prop Grader Pro, billed by Apple." in p.locator(".frame").inner_text()
    p.wait_for_timeout(5600)                               # the five seconds after which Whop used to come first
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    assert dock(p) == FIRST and "Getting Apple" not in p.locator("body").inner_text() and "Pay on Whop in your browser" not in p.locator("body").inner_text()
    p.locator(".stop[data-id='yearly']").tap()
    assert dock(p) == [SUB["yearly"], PLUS.format("$249.99 a year")] and picked(p) == "$199.99 a year"
    assert p.locator(".stop[data-id='yearly'] em").inner_text() == "$16.67 a month"
    clean(p)


def test_a_tap_goes_to_apples_sheet_before_the_app_store_has_named_a_price(plan):
    p = plan(prices=False)
    p.locator(PAY).tap()
    p.wait_for_function("__sent.some(([n, m]) => n === 'buy' && m.action === 'subscribe')", timeout=1500)      # the app counts a tap for two seconds
    assert [(m["action"], m["plan"]) for m in bought(p)] == [("subscribe", "monthly")]
    assert dock(p)[0] == "Checking with Apple\nOne moment"
    p.evaluate("pgPurchase({state: 'confirm'})")
    assert dock(p)[0] == "Confirm with Apple\nOn Apple\u2019s own sheet"
    clean(p)


def test_the_same_price_from_apple_does_not_touch_the_button(plan):
    """The answer comes a second or two later, just when a finger goes down: the button under it must be the same one."""
    p = plan(prices=False)
    p.evaluate(f"window.__b = document.querySelector({PAY!r})")
    p.evaluate(PRICES)
    assert p.evaluate(f"__b.isConnected && __b === document.querySelector({PAY!r})") and dock(p) == FIRST
    p.evaluate("pgPrices({monthly: '$17.99', yearly: '$179.99'})")      # another price in App Store Connect: Apple's word counts
    assert dock(p) == ["Subscribe for $17.99 a month", FIRST[1]] and picked(p) == "$17.99 a month"
    for bad in ("null", "{monthly: '$1'}", "{monthly: 1, yearly: 2}"):
        p.evaluate(f"pgPrices({bad})")
        assert dock(p)[0] == "Subscribe for $17.99 a month"
    clean(p)


def test_after_half_an_hour_the_button_still_works(plan):
    p = plan()
    p.evaluate("(n => { performance.now = () => n() + 31 * 6e4; })(performance.now.bind(performance))")
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    assert dock(p) == FIRST and p.locator(PAY).get_attribute("aria-disabled") is None
    p.locator(PAY).tap()
    p.wait_for_function("__sent.some(([n, m]) => n === 'buy' && m.action === 'subscribe')", timeout=1500)
    clean(p)


@pytest.mark.parametrize("size", [(320, 568), (375, 667), (402, 778), (440, 860)], ids=lambda s: str(s[0]))
def test_apple_stands_above_whop_on_every_phone(plan, size):
    for state in ({}, {"plan": "yearly"}, {"plan": "weekly"}):         # Weekly is sold on Whop only: a kept choice of it opens on Apple's month
        p = plan(prices=False, size=size, state=state)
        assert picked(p) == ("$199.99 a year" if state.get("plan") == "yearly" else "$19.99 a month")
        mine, theirs = p.locator(PAY).bounding_box(), p.locator("#dock [data-out]").bounding_box()
        assert mine["y"] + mine["height"] <= theirs["y"] and mine["height"] >= 44
        clean(p)


def test_only_the_app_that_can_sell_shows_apples_price(phone, sells, site):
    make, show = phone
    p = show(make(state={"step": 4}, shell="lab"))         # an app without Apple's payment sheet
    assert "19.99" not in p.locator("body").inner_text() and p.locator(PAY).count() == 0
    clean(p)


def test_the_page_data_and_the_switch(site, sells, monkeypatch):
    assert data_of(get(site)[2])["listed"] == dict(tour_v2.APPLE_PRICES) == {"monthly": "$19.99", "yearly": "$199.99"}
    monkeypatch.setenv("SCOUT_APPLE_LISTED", "0")
    assert "listed" not in data_of(get(site)[2])


def test_nothing_is_listed_while_apple_sells_nothing(site):
    assert "listed" not in data_of(get(site)[2])
