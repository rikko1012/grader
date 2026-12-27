"""The way to paying with Apple in the iPhone app (owner, Dec 25: "improve the journey to purchase in app"): from the opening screen to the plans in one
tap, a button that says price, period and Apple, Apple's payment sheet without a second plan screen (an app that sets window.pgDirect), every
answer of it, and the moment after paying. Fixture data, a real Handler, WebKit where it is there. No network, no payment."""
import json

import re

import pytest

import plans
import server
import tour_v2
from tests.test_app_tour_1223 import (HALF, MONTH, PLUS, SIZES, WAIT, bought, clean, cookie, data_of, dock, get, kit, late, phone, picked,  # noqa: F401
                                      sells, site, waits, whop)
from tests.test_upgrade_gate import env  # noqa: F401

PRICES = "pgPrices({monthly: '$19.99', yearly: '$199.99'})"
OWN = {"monthly": "Subscribe for $19.99 a month", "yearly": "Subscribe for $199.99 a year"}      # an app that shows its own purchase screen first
SUB = {"monthly": "Subscribe for $19.99 a month", "yearly": "Subscribe for $199.99 a year"}
QUICK = "(t => { window.setTimeout = (f, ms, ...a) => t(f, ms >= 5000 ? ms / 10 : ms, ...a); })(window.setTimeout.bind(window))"      # the page's own long waits, ten times as fast
BOARD = "/#/board?welcome=1&sports=&apps=&focus=board"
PAY = "#dock [data-act='apple']"
OPEN = "Waiting for approval\nNothing is charged before that"
TOOK = "Apple took the order, but its record couldn't be checked. Tap Restore purchases. That never charges you."
BILL = "Apple is still trying to take your last payment. Check your payment method with Apple."
AGAIN = "Try again for $19.99 a month"
NEUTRAL = "Apple hasn’t confirmed a payment. You can try again, or tap Restore if you already paid."
LATER = "(h => { const now = Date.now.bind(Date); Date.now = () => now() + h * 36e5; })"          # the phone's clock, hours on
WAITED = "(n => { performance.now = () => n() + 7000; })(performance.now.bind(performance))"
# words of the plans printed over words of the list under them, and list rows, sports or logos cut by the edge above the buttons
MIXED = """() => { const box = s => [...document.querySelectorAll(s)].filter(e => e.checkVisibility({opacityProperty: true}) && e.textContent.trim()).map(e => { const g = document.createRange(); g.selectNodeContents(e); return [e.textContent, g.getBoundingClientRect()]; });
  const bad = [], more = document.querySelector('#tour[data-neat] .gets, #tour:not([data-neat]) #more').getBoundingClientRect(), list = [...box('.gets li span'), ...box('.names')], plans = [...box('.stop b, .stop span, .stop small, .stop em'), ...box('.knob span')];
  for (const [a, r] of plans) for (const [b, q] of list) if (Math.min(r.right, q.right) - Math.max(r.left, q.left) > 0 && Math.min(r.bottom, q.bottom) - Math.max(r.top, q.top) > 1) bad.push(a + ' on ' + b);
  for (const [a, r] of plans) for (const [b, q] of plans) if (a !== b && !a.includes(b) && !b.includes(a) && Math.min(r.right, q.right) - Math.max(r.left, q.left) > 0 && Math.min(r.bottom, q.bottom) - Math.max(r.top, q.top) > 4) bad.push(a + ' on ' + b);
  for (const e of document.querySelectorAll('.gets li, .names, .logos')) { const r = e.getBoundingClientRect(); if (r.height && (r.top < more.top - 1 || r.bottom > more.bottom + 1)) bad.push('cut: ' + e.textContent.slice(0, 20)); }
  return bad; }"""
ROOM = [(320, 568), (320, 693), (375, 647), (375, 667), (375, 812), (390, 763), (402, 778), (402, 874), (430, 839)]


@pytest.fixture
def plan(phone, sells):
    """The plan step of an app that opens Apple's payment sheet itself, with the App Store's prices there."""
    make, show = phone

    def go(prices=True, direct=True, state=None, **how):
        p = show(make(state={"step": 4, "calls": {"nfl": "under"}, **(state or {})}, shell="priceless", direct=direct, **how))
        if prices:
            p.evaluate(PRICES)
        return p
    return go


def say(p, state, text=None):
    p.evaluate("m => pgPurchase(m)", {"state": state, **({"text": text} if text else {})})


def press(p):
    """A finger does not ask whether the button is on."""
    p.locator(PAY).tap(force=True)


def tapped(p):
    p.locator(PAY).tap()
    p.wait_for_function("__sent.some(([n, m]) => n === 'buy' && m.action === 'subscribe')")


# ---------------------------------------------------------------- the way there
def test_plan_keys_change_only_the_selected_offer_without_ordering(plan):
    p = plan()
    assert "Auto-build full slips in one tap" in p.locator("#more .gets").text_content()
    assert "Ask Genie about the board or any player" in p.locator("#more .gets").text_content()
    assert "7 ways" not in p.locator("#more").text_content()
    for key, expected in [("ArrowDown", "yearly"), ("ArrowRight", "monthly"),
                          ("ArrowLeft", "yearly"), ("ArrowUp", "monthly"),
                          ("End", "yearly"), ("Home", "monthly")]:
        current = p.locator("#rails [role=radio][aria-checked=true]")
        assert current.get_attribute("tabindex") == "0"
        assert p.locator("#rails [role=radio][tabindex='0']").count() == 1
        current.press(key)
        assert current.get_attribute("data-id") == expected
        assert current.evaluate("el => el === document.activeElement")
        assert p.locator(PAY).inner_text() == SUB[expected]
    assert not p.evaluate("__sent.some(([,m]) => ['subscribe','restore'].includes(m.action))")


def test_from_the_opening_screen_to_apples_sheet_in_two_taps(phone, sells):
    make, show = phone
    p = show(make(shell="priceless", direct=True))
    p.evaluate(PRICES)
    clean(p)
    p.get_by_role("button", name="Plans").tap()
    p.wait_for_selector("#tour[data-scene='4']")
    assert p.locator("h1").inner_text().split("\n") == ["Get today’s board."]
    assert p.locator(".stop[aria-checked='true']").get_attribute("data-id") == "monthly" and dock(p)[0] == SUB["monthly"]
    p.locator(PAY).tap()
    assert bought(p) == [{"action": "subscribe", "plan": "monthly", "next": BOARD}]
    say(p, "cancelled")
    p.locator("#top [data-act='back']").tap()
    p.wait_for_selector("#tour[data-scene='door']")


def test_a_plan_on_whop_that_waits_for_its_payment_is_not_led_to_the_plans(phone, site, sells, monkeypatch):
    import whop_auth
    monkeypatch.setattr(whop_auth, "past_due", lambda user: True)
    make, show = phone
    p = show(make(shell="priceless", session=cookie(False), state={"step": -1}))
    assert p.evaluate("document.documentElement.dataset.account") == "due" and p.locator("#skip").is_hidden()


def test_the_tour_hands_over_to_todays_board(phone, sells):
    make, show = phone
    p = show(make(state={"step": 3, "calls": {"nfl": "under"}}, shell="priceless"))
    assert p.locator("#dock .cta").inner_text() == "Get today’s board"
    p.locator("#dock .cta").tap()
    p.wait_for_selector("#tour[data-scene='4']")
    assert p.locator("h1").inner_text().split("\n") == ["Get today’s board."]


def test_back_never_loses_the_chosen_plan(phone, sells):
    make, show = phone
    p = show(make(shell="priceless"))
    chosen = lambda: p.locator(".stop[aria-checked='true']").get_attribute("data-id")            # noqa: E731
    p.evaluate(PRICES)
    p.locator("#skip").tap(); p.wait_for_selector("#tour[data-scene='4']")
    p.locator("[data-act='plan'][data-id='yearly']").tap()
    p.locator("#top [data-act='back']").tap(); p.wait_for_selector("#tour[data-scene='door']")
    p.locator("#skip").tap(); p.wait_for_selector("#tour[data-scene='4']")
    assert chosen() == "yearly" and dock(p)[0] == OWN["yearly"]
    p.go_back(); p.wait_for_selector("#tour[data-scene='door']")
    p.reload(); p.wait_for_selector("#tour[data-scene='door']")                                  # the phone closed the page meanwhile
    p.locator("#skip").tap(); p.wait_for_selector("#tour[data-scene='4']")
    assert chosen() == "yearly"


def test_back_keeps_the_plan_on_the_websites_tour_as_well(phone, sells):
    make, show = phone
    p = show(make(state={"step": 3}))
    p.evaluate("s => { history.replaceState(s, '', '/tour'); location.reload(); }", p.evaluate("history.state"))
    p.wait_for_url("**/tour"); p.wait_for_selector("#tour[data-scene='3']")
    assert p.evaluate("document.documentElement.dataset.app") is None
    p.locator("#skip").tap(); p.wait_for_selector("#tour[data-scene='4']")
    p.locator("[data-act='plan'][data-id='yearly']").tap()
    p.go_back(); p.wait_for_selector("#tour:not([data-scene='4'])")
    p.locator("#skip").tap(); p.wait_for_selector("#tour[data-scene='4']")
    assert p.locator(".stop[aria-checked='true']").get_attribute("data-id") == "yearly" and p.locator("#dock [data-act='apple']").count() == 0


@pytest.mark.usefixtures("waits")
def test_a_plan_that_was_tapped_stays(plan):
    assert plan().locator(".stop[aria-checked='true']").get_attribute("data-id") == "monthly"
    assert plan(state={"plan": "weekly"}).locator(".stop[aria-checked='true']").get_attribute("data-id") == "weekly"


def test_without_the_plan_in_front_it_is_the_other_one_of_apple(phone, sells, monkeypatch):
    monkeypatch.setenv("PLANS_HIDE", "monthly")            # the owner takes the plan in front away: Weekly is the first one left, and Apple does not sell it
    make, show = phone
    p = show(make(shell="priceless"))
    p.locator("#skip").tap(); p.wait_for_selector("#tour[data-scene='4']")
    p.evaluate("pgPrices({monthly: '$19.99', yearly: '$199.99'})")
    assert p.locator(".stop").count() == 1 and p.locator(".stop[aria-checked='true']").get_attribute("data-id") == "yearly" and dock(p)[0] == OWN["yearly"]


def test_a_whop_account_without_a_plan_gets_the_same_screen(phone, site, sells, whop):
    make, show = phone
    p = show(make(shell="priceless", direct=True, session=cookie(False, "user_new")))
    p.evaluate(PRICES)
    p.locator("[data-act='offers']:visible").tap()
    p.wait_for_selector("#tour[data-scene='4']")
    assert dock(p) == [SUB["monthly"], PLUS.format("$24.99 a month")] and "No membership" not in p.locator(".frame").inner_text()
    clean(p)
    p.wait_for_load_state("networkidle")
    tapped(p)
    assert dock(p)[0].startswith("Checking with Apple") and p.evaluate("document.documentElement.dataset.account") is None


# ---------------------------------------------------------------- what the plan step says
@pytest.mark.parametrize("size", [(402, 874), *SIZES])
def test_the_plan_step_says_price_period_apple_and_how_to_leave(plan, size):
    p = plan(size=size)
    for key, every in (("monthly", "month"), ("yearly", "year")):
        p.locator(f"[data-act='plan'][data-id='{key}']").tap()
        assert dock(p)[0] == SUB[key]
        b, small = p.locator(PAY).bounding_box(), " ".join(p.locator("#dock .fine").inner_text().split())
        assert b["height"] >= 44 and (size[1] < 640 or b["y"] + b["height"] <= size[1])
        p.locator(PAY).scroll_into_view_if_needed()
        assert p.locator(PAY).evaluate("""el => {
          const r = el.getBoundingClientRect();
          return r.top >= 0 && r.bottom <= innerHeight && el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        }""")
        price = {"month": "$19.99 a month", "year": "$199.99 a year"}[every]
        assert small == f"Prop Grader Pro, {price}. Renews through Apple every {every} until you cancel in Settings, at least 24 hours before."
        assert p.locator("#dock .links a").evaluate_all("l => l.map(a => a.getAttribute('href'))") == ["/privacy", "/terms", "/contact"]
        for what in ("#dock [data-act='restore']", "#signin", "#dock [data-out]"):
            assert p.locator(what).count() == 1 and p.locator(what).bounding_box()["height"] >= 44, what
        clean(p)
        assert p.evaluate(HALF) == 0
    page = p.locator(".frame").inner_text().lower()
    peek = p.locator(".peek")
    if peek.count():
        page = page.replace(peek.inner_text().lower(), "")      # a pick's own chance has a percent sign; an offer may not
    for wrong in ("save", "free", "trial", "off", "%", "alerts", "only today", "best value"):
        assert wrong not in page, wrong


@pytest.mark.usefixtures("waits")
def test_a_year_by_the_month_is_apples_price_over_twelve(plan):
    p = plan(prices=False)
    late(p)
    assert p.locator(".stop em").count() == 0              # Whop's year is never spread (plans.py per_month_text)
    p.evaluate(PRICES)
    note = lambda: p.locator(".stop[data-id='yearly'] em").all_inner_texts()                      # noqa: E731
    big, small = p.evaluate("['span', 'em'].map(s => parseFloat(getComputedStyle(document.querySelector('.stop[data-id=yearly] ' + s)).fontSize))")
    assert note() == ["$16.67 a month"] and big > small                                          # rounded up, and what is charged stays the big number
    for year, month in (("$239.88", "$19.99 a month"), ("$1,199.99", "$100.00 a month"), ("199,99\u00a0€", "16,67\u00a0€ a month"), ("$24", None), ("1.200", None), ("9 or 10", None)):
        p.evaluate("y => pgPrices({monthly: '$19.99', yearly: y})", year)
        assert note() == ([month] if month else []), year


@pytest.mark.usefixtures("waits")
def test_weekly_says_that_it_is_whops_and_leads_back_to_apple(plan, monkeypatch):
    monkeypatch.setenv("SCOUT_PAY_APP", "0")               # as it is live: no card form of ours in the app
    assert plan().locator(".stop").evaluate_all("l => l.map(b => b.dataset.id)") == ["monthly", "yearly"]
    p = plan(size=(320, 568), state={"plan": "weekly"})    # tapped before Apple's prices were there: it stays
    assert p.locator(".stop[data-id='weekly'] em").inner_text() == "on Whop"
    assert dock(p) == ["Pay on Whop for $9.99 a week\nIn your browser, with the 1Time Esports plays"]
    assert p.locator("#dock [data-out]").get_attribute("href") == plans.checkout("weekly") and p.locator("#dock [data-act='restore']").count() == 1
    clean(p)
    p.get_by_role("button", name="Or Monthly through Apple for $19.99").tap()
    assert dock(p)[0] == SUB["monthly"] and picked(p) == "$19.99 a month"


# ---------------------------------------------------------------- Apple's price is not there yet, or never
@pytest.mark.usefixtures("waits")
def test_while_apples_price_is_on_its_way_nothing_passes_for_it(plan):
    p = plan(prices=False)
    assert dock(p) == [WAIT, PLUS.format("$24.99 a month")]
    assert "24.99" not in p.locator("#field").inner_text() and "249.99" not in p.locator("#field").inner_text() and "$" not in p.locator("#dock .fine").inner_text()
    clean(p)
    press(p)
    assert bought(p) == [] and dock(p)[0] == WAIT
    p.locator(".stop[data-id='yearly']").tap()
    p.evaluate(PRICES)
    assert dock(p)[0] == SUB["yearly"]                     # it comes in place, on the plan that was chosen


@pytest.mark.usefixtures("waits")
@pytest.mark.parametrize("direct", [False, True])
def test_when_no_price_comes_there_are_still_two_ways_to_pay(plan, direct):
    p = plan(prices=False, direct=direct, once=QUICK)
    late(p)
    assert p.locator("#dock [data-out]").get_attribute("href") == plans.checkout("monthly") and picked(p) == "$24.99 a month"
    assert "price" not in p.locator("#dock button.have[data-act='apple']").inner_text() and "$" not in p.locator("#dock button.have[data-act='apple']").inner_text()
    clean(p)
    p.locator(PAY).tap()
    p.evaluate(PRICES)                                     # the answer comes at that very moment: it is read first, nothing is bought
    p.wait_for_function("document.querySelector('#dock .cta').textContent.startsWith('Subscribe for $19.99')")
    p.wait_for_timeout(1100)
    assert bought(p) == [] and dock(p)[0] == (SUB if direct else OWN)["monthly"]
    q = plan(prices=False, direct=direct, once=QUICK)
    late(q)
    tapped(q)                                              # still nothing: the app opens its own sheet, which loads the plans again
    assert bought(q) == [{"action": "subscribe", "plan": "monthly", "next": BOARD}]


@pytest.mark.usefixtures("waits")
def test_without_apples_price_on_the_screen_the_app_opens_its_own_sheet(plan, monkeypatch):
    """Apple's payment sheet never comes from a screen that names Whop's price and terms: an app that finds nobody to answer to opens its own sheet, with Apple's."""
    monkeypatch.setenv("SCOUT_PAY_APP", "0")
    p = plan(prices=False, once=QUICK, size=(320, 568))
    late(p)
    line = p.locator("#dock button.have[data-act='apple']")
    assert " ".join(line.inner_text().split()) == "Or Prop Grader alone, through Apple"          # the page speaks of the 1Time plays here: not for this one
    clean(p)
    tapped(p)
    assert p.evaluate("typeof window.pgPurchase") == "undefined" and line.count() == 1 and p.locator("#dock [role='alert']").count() == 0
    p.evaluate(PRICES)                                     # the sheet was closed, and Apple's price is there now
    tapped_again = len(bought(p))
    p.locator(PAY).tap()
    assert len(bought(p)) == tapped_again + 1 and p.evaluate("typeof window.pgPurchase") == "function" and dock(p)[0].startswith("Checking with Apple")


def test_an_order_apple_took_is_looked_up_before_anything_else_is_paid(plan):
    for size in ((320, 568), (402, 778)):
        p = plan(size=size)
        tapped(p); say(p, "confirm"); say(p, "failed", "Apple took the order, but its record couldn't be checked. Tap Restore purchases. That never charges you.")
        assert p.locator("#dock .cta").inner_text() == "Restore purchases" and p.locator("#dock [data-out]").count() == 0 and p.locator("#dock [data-act='restore']").count() == 1
        clean(p)
        p.locator("#dock .cta").tap()
        assert bought(p)[-1]["action"] == "restore"


# ---------------------------------------------------------------- Apple's payment sheet, straight from the button
def test_the_button_says_what_goes_on_and_is_not_tapped_twice(plan):
    p = plan()
    b = p.locator(PAY)
    press(p); press(p)
    assert len(bought(p)) == 1 and dock(p)[0] == "Checking with Apple\nOne moment" and b.get_attribute("aria-disabled") == "true"
    say(p, "checking"); press(p)
    assert len(bought(p)) == 1 and dock(p)[0] == "Checking with Apple\nOne moment"
    clean(p)
    assert p.evaluate("[document.querySelector('#rails').inert, document.querySelector('#dock .plus').inert, document.querySelector('#dock .links').inert]") == [True] * 3
    say(p, "confirm")
    assert dock(p)[0] == "Confirm with Apple\nOn Apple’s own sheet"
    clean(p)
    before = p.locator("#dock").inner_text()
    say(p, "cancelled")
    assert dock(p) == [AGAIN, PLUS.format("$24.99 a month")] and p.locator("#dock [role='alert']").count() == 0 and p.locator("#dock .told").inner_text().strip() == NEUTRAL and before != p.locator("#dock").inner_text()
    assert p.evaluate("[document.querySelector('#rails').inert, document.querySelector('#dock .plus').inert]") == [False] * 2
    p.locator(PAY).tap()
    assert len(bought(p)) == 2


@pytest.mark.parametrize("size", [(320, 568), (375, 647), (402, 778)])
def test_a_fault_says_the_sentence_and_the_way_on_works(plan, size):
    p = plan(size=size)
    text = "Prop Grader didn't answer. Check your connection and tap Subscribe again. No <b>purchase</b> was started."
    tapped(p); say(p, "checking"); say(p, "failed", text)
    note = p.locator("#dock [role='alert']")
    assert note.evaluate("""n => {
        const alert = n.getBoundingClientRect(), retry = document.querySelector('#dock [data-act=apple]');
        const r = retry.getBoundingClientRect(), top = document.querySelector('#top').getBoundingClientRect().bottom;
        return alert.top >= top && alert.bottom <= r.top && r.bottom <= innerHeight + 1 &&
          retry.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2));
    }""")
    assert note.inner_text().strip() == text and note.locator("b").count() == 0                  # words, never markup
    assert dock(p)[0] == SUB["monthly"].replace("Subscribe", "Try again") and p.locator("#dock [data-act='restore']").is_visible()
    clean(p)
    assert p.evaluate(HALF) == 0
    p.locator("#dock [data-act='restore']").tap()
    p.locator(PAY).tap()
    assert [m["action"] for m in bought(p)] == ["subscribe", "restore", "subscribe"] and p.locator("#dock [role='alert']").count() == 0
    say(p, "failed", text); p.locator(".stop[data-id='yearly']").tap()
    assert note.count() == 0 and dock(p)[0] == SUB["yearly"]
    p.locator(PAY).tap(); say(p, "failed")                 # without a sentence: we do not know, so we do not say that nothing was bought
    assert "If you were charged, tap Restore purchases." in note.inner_text() and p.locator("#dock .cta").inner_text() == "Restore purchases"


def test_waiting_for_an_approval_offers_no_second_way_to_pay(plan):
    for size in ((320, 568), (402, 778)):
        p = plan(size=size)
        tapped(p); say(p, "confirm"); say(p, "pending")
        assert dock(p) == [OPEN] and p.locator("#dock [data-out], .stop").count() == 0
        assert "Then your board opens here. If it does not, tap Restore purchases." in p.locator("#dock").inner_text()
        clean(p)
        assert p.evaluate(MIXED) == []
    p.reload(); p.wait_for_selector("#tour[data-scene='4']")                                     # and the page remembers it
    p.wait_for_timeout(5300)
    assert dock(p) == [OPEN] and p.locator("#dock [data-out], .stop").count() == 0               # not even when the App Store's price stays away
    p.evaluate(PRICES)
    assert p.locator("#dock [data-out], .stop").count() == 0 and "approve this purchase" in p.locator("#dock").inner_text()
    say(p, "cancelled")
    assert p.locator("#dock [data-out], .stop").count() == 0 and dock(p) == [OPEN]                # Apple's request is still there, whatever came of anything else
    say(p, "opening")                                      # hours later, without a tap
    assert p.locator("#opened h2").inner_text() == "You’re in."


def test_without_a_word_the_button_comes_back(plan):
    p = plan(once=QUICK)
    tapped(p)
    p.wait_for_function("document.querySelector('#dock .cta').textContent.startsWith('Subscribe for')")
    assert p.locator("#dock [role='alert']").inner_text().strip() == "Nothing opened? Tap again."
    assert p.locator("#dock [data-act='restore']").is_visible() and p.locator("#signin").is_visible()      # just when somebody is not sure whether they paid
    clean(p)
    p.locator(PAY).tap(); say(p, "checking")
    p.wait_for_function("document.querySelector('#dock .cta').textContent.startsWith('Subscribe for')")
    q = plan()                                             # Apple's sheet closed and nobody said so: the first touch of the page brings the button back
    tapped(q); say(q, "confirm")
    press(q)                                               # it is said a moment before Apple's sheet can be seen: a finger then says nothing about it
    q.wait_for_timeout(1300); press(q)
    assert dock(q)[0].startswith("Confirm with Apple") and q.locator("#dock .plus").evaluate("a => a.inert") and len(bought(q)) == 1
    q.evaluate(WAITED)
    press(q)
    assert dock(q)[0] == SUB["monthly"] and len(bought(q)) == 1
    q.wait_for_timeout(600)
    q.locator(PAY).tap()
    assert len(bought(q)) == 2


@pytest.mark.parametrize("bad", ["null", "'opening'", "{}", "{state: 'paid'}", "{state: 7}"])
def test_anything_else_from_the_app_changes_nothing(plan, bad):
    p = plan()
    p.evaluate(f"pgPurchase({bad})")
    assert dock(p)[0] == SUB["monthly"] and p.locator("#opened").count() == 0


# ---------------------------------------------------------------- what the page cannot know, it does not say; and nobody is led to pay twice
def out(p):
    """Every way to pay on Whop, and every other plan."""
    return p.locator("#dock [data-out], #dock a[href^='/pay'], .stop").count()


def test_a_closed_sheet_is_not_called_a_purchase_that_did_not_happen(plan):
    """Apple reports "cancelled" also when it refused the sign-in, and a purchase can still come after it."""
    p = plan()
    tapped(p); say(p, "checking"); say(p, "confirm"); say(p, "cancelled")
    said = " ".join(p.locator("body").inner_text().split()) + p.locator("#say").text_content()
    assert "Nothing was bought" not in said and "didn’t buy" not in said and p.locator("#say").text_content() == NEUTRAL == p.locator("#dock .told[role='status']").inner_text().strip()
    clean(p)
    p.locator(PAY).tap()
    assert p.locator("#dock .told").count() == 0
    say(p, "cancelled")                                    # turned away before Apple's sheet was there: the button is back, and that is all
    assert p.locator("#dock .told").count() == 0 and dock(p)[0] == SUB["monthly"]
    say(p, "opening")
    assert p.locator("#opened h2").inner_text() == "You’re in."


@pytest.mark.parametrize("end", ["cancelled", "failed"])
def test_a_request_that_waits_for_approval_outlives_a_second_try(plan, end):
    p = plan(once=QUICK)
    tapped(p); say(p, "confirm"); say(p, "pending")
    p.wait_for_timeout(6500)                               # the page's own long waits are over
    assert dock(p) == [OPEN] and out(p) == 0
    press(p)
    assert len(bought(p)) == 1
    p.get_by_role("button", name="Was it declined? Ask again").tap()       # the only way on for somebody whose request was declined: Apple tells nobody
    assert [m["plan"] for m in bought(p)] == ["monthly"] * 2 and dock(p)[0].startswith("Checking with Apple") and out(p) == 0
    say(p, "confirm"); say(p, end, "Prop Grader didn't answer. Check your connection, then try again. Nothing was bought.")
    assert dock(p) == [OPEN] and out(p) == 0
    assert ("Prop Grader didn't answer" if end == "failed" else "approve this purchase") in p.locator("#dock .told").inner_text()
    assert "Nothing was bought" not in p.locator("body").inner_text()                             # the app's own sentence says so: a request is open, so nobody knows
    clean(p)
    assert p.evaluate(MIXED) == []
    say(p, "opening")
    assert p.locator("#opened h2").inner_text() == "You’re in." and p.evaluate("localStorage.getItem('pgAppleOpen')") is None


def test_a_request_that_waits_is_kept_for_a_day_and_across_a_new_start_of_the_app(plan):
    """Apple keeps it for 24 hours (support.apple.com/105055)."""
    p = plan(state={"plan": "yearly"})
    tapped(p); say(p, "confirm"); say(p, "pending")
    p.evaluate(LATER + "(24)")
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    assert dock(p) == [OPEN] and out(p) == 0
    q = p.context.new_page()                               # a new view of the same app: no session of the old one
    q.goto(p.url); q.wait_for_selector("#tour[data-scene='4']"); q.evaluate(PRICES)
    assert dock(q) == [OPEN] and out(q) == 0 and "approve this purchase" in q.locator("#dock .told").inner_text()
    assert q.locator(".knob").inner_text() == "$199.99 a year" and "$199.99 a year. Renews through Apple every year" in " ".join(q.locator("#dock .fine").inner_text().split())      # it is still about the plan that was ordered
    q.get_by_role("button", name="Ask again").tap()
    assert bought(q)[-1]["plan"] == "yearly"
    say(q, "cancelled"); q.evaluate(LATER + "(48)")
    q.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    assert dock(q) == [SUB["yearly"], PLUS.format("$249.99 a year")] and q.locator(".stop").count() == 2      # and it does not stand for ever


def test_a_request_that_waits_is_known_without_the_phones_storage(plan):
    p = plan(once="Object.defineProperty(window, 'localStorage', {get() { throw new Error('blocked'); }})")
    tapped(p); say(p, "confirm"); say(p, "pending")
    p.locator("#top [data-act='back']").tap(); p.wait_for_selector("#tour[data-scene='3']")
    p.locator("#dock .cta").tap(); p.wait_for_selector("#tour[data-scene='4']")
    assert dock(p) == [OPEN] and out(p) == 0


@pytest.mark.parametrize("state, text", [("pending", ""), ("failed", TOOK), ("failed", BILL)])
def test_the_word_about_a_purchase_stands_whatever_plan_is_on(plan, state, text):
    p = plan()
    tapped(p); say(p, "confirm")
    p.evaluate(WAITED)
    press(p)                                               # the finger is back on the page before Apple's word is
    p.locator(".stop[data-id='yearly']").tap()
    say(p, state, text and text + " Nothing was bought.")
    assert "was bought" not in p.locator("body").inner_text()
    assert (text or "approve this purchase") in p.locator("#dock .told").inner_text() and out(p) == 0 and "Whop" not in p.locator("#dock").inner_text()
    clean(p)
    if state == "failed":
        # An unsettled order has a way to recover, never another checkout.
        goal = "restore" if text == TOOK else "manage"
        assert p.locator("#dock .cta").get_attribute("data-act") == goal
        assert p.locator("#dock [data-act=apple], #dock [data-act=ask]").count() == 0
        p.evaluate(WAITED)  # the brief tap guard after dismissing Apple’s sheet has ended
        p.locator("#dock .cta").tap()
        assert [m["action"] for m in bought(p)] == ["subscribe", goal]
        return
    p.locator("#dock [data-act='ask'], #dock [data-act='apple']:not([aria-disabled])").first.tap()                         # and what is asked again is the plan that was ordered, beside its terms
    assert bought(p)[-1]["plan"] == "monthly" and "$19.99 a month. Renews through Apple every month" in " ".join(p.locator("#dock .fine").inner_text().split())


@pytest.mark.parametrize("text, primary", [(BILL, "manage"), (TOOK, "restore")])
def test_reopen_unsettled_order_has_only_recovery_and_sign_in(plan, text, primary):
    p = plan()
    tapped(p)
    say(p, "checking")
    say(p, "failed", text)
    for reload in (False, True):
        if reload:
            p.reload()
            p.wait_for_selector("#tour[data-scene='4']")
            p.evaluate(PRICES)
        assert p.locator("#dock .cta").get_attribute("data-act") == primary
        assert p.locator("#dock [data-act=restore]").count() == 1
        assert p.locator("#dock [data-act=apple], #dock [data-act=ask], #dock [data-out]").count() == 0
        clean(p)


def test_after_apples_sheet_the_page_does_not_repeat_that_nothing_was_bought(plan):
    p = plan()
    text = "Prop Grader didn't answer. Check your connection, then try again. Nothing was bought."
    tapped(p); say(p, "checking"); say(p, "failed", text)  # Apple's sheet was never there: that is known
    assert p.locator("#dock .told").inner_text().strip() == text
    p.locator(PAY).tap(); say(p, "confirm"); say(p, "failed", "Apple didn't complete this purchase (code 7). Nothing was bought.")
    assert p.locator("#dock .told").inner_text().strip() == "Apple didn't complete this purchase (code 7)."


def test_another_fault_is_told_beside_the_other_plan_as_well(plan):
    p = plan()
    tapped(p); say(p, "confirm"); p.evaluate(WAITED); press(p)
    p.locator(".stop[data-id='yearly']").tap()
    say(p, "failed", "Apple didn't complete this purchase (code 7).")
    assert "(code 7)" in p.locator("#dock .told[role='alert']").inner_text() and p.locator("#dock [data-out]").count() == 1
    clean(p)


@pytest.mark.parametrize("state, text", [("pending", ""), ("failed", TOOK), ("failed", BILL + " Nothing new was bought.")])
def test_the_word_about_a_purchase_stands_while_apples_offer_is_off(plan, monkeypatch, state, text):
    import apple_purchase
    p = plan()
    tapped(p); say(p, "confirm"); say(p, state, text)
    monkeypatch.setattr(apple_purchase, "offered", lambda: False)          # SCOUT_APPLE_OFFER=0
    tour_v2._render.cache_clear()
    server._RESULTS.clear()
    p.reload(); p.wait_for_selector("#tour[data-scene='4']")
    assert "purchases" not in json.loads(p.locator("#pg-tour-data").text_content())
    assert out(p) == 0 and p.locator("#dock .told").count() == 1 and "$" not in p.locator(".frame").inner_text() and "1Time" not in p.locator(".frame").inner_text()
    assert p.locator("#dock [data-act='restore']").count() == 1
    clean(p)


def test_an_order_apple_took_stays_on_the_screen(plan):
    p = plan()
    tapped(p); say(p, "confirm"); say(p, "failed", TOOK)
    assert out(p) == 0
    p.reload(); p.wait_for_selector("#tour[data-scene='4']"); p.evaluate(PRICES)
    assert out(p) == 0 and dock(p)[0] == "Restore purchases" and "tap Restore purchases" in p.locator("#dock .told").inner_text()
    clean(p)


def test_a_payment_apple_still_tries_to_take_leads_to_apple_and_not_to_whop(plan):
    for size in ((320, 568), (402, 778)):
        p = plan(size=size)
        tapped(p); say(p, "confirm"); say(p, "failed", BILL + " Nothing new was bought.")
        assert dock(p)[0] == "Open my Apple subscription" and out(p) == 0 and p.locator("#dock [data-act='restore']").count() == 1
        clean(p)
        assert p.evaluate(MIXED) == []
    p.locator("#dock [data-act='manage']").tap()
    assert bought(p)[-1] == {"action": "manage"}
    p.reload(); p.wait_for_selector("#tour[data-scene='4']"); p.evaluate(PRICES)
    assert dock(p)[0] == "Open my Apple subscription" and out(p) == 0
    say(p, "opening"); p.evaluate("localStorage.removeItem('pgApplePaid')")
    assert p.evaluate("Object.keys(localStorage)") == []


# What the app says with 'failed' since build 8 (ios/Grader/Purchase.swift, AccessIssue.words), word for word. The app's code is not on this branch,
# and the page knows two of these faults by their words: change them there and here together.
SENTENCES = {
    "Restore purchases": ["Apple took the order, but its record couldn’t be checked. Tap Restore purchases. That never charges you.",
                          "You’re subscribed, but another membership is signed in on this phone. Sign out first, then tap Restore purchases. That never charges you."],
    "Open my Apple subscription": ["Apple is still trying to take your last payment. Check your payment method with Apple. Nothing new was bought.",
                                   "Apple is still trying to take your last payment. Check your payment method with Apple."],
    "Try again for $19.99 a month": [
        "Apple’s plans didn’t load. Check your connection, then try again. Nothing was bought.",
        "New Apple subscriptions are paused right now. Please try again later. Nothing was bought.",
        "Prop Grader didn’t answer. Check your connection, then try again. Nothing was bought.",
        "Another membership is signed in on this phone. Sign out first, then subscribe. Nothing was bought.",
        "Another membership is signed in on this phone. Sign out first, then subscribe, or tap Restore if you already paid.",
        "This iPhone doesn’t allow purchases. Check Screen Time in Settings, then try again, or tap Restore if you already paid.",
        "This plan isn’t available in your App Store right now. Tap Restore if you already paid.",
        "Apple didn’t complete this purchase (code 12). Check your Apple Account in Settings, then try again. Nothing was bought.",
        "Apple hasn’t confirmed a payment (code 12). You can try again, or tap Restore if you already paid.",
        "The connection to Apple dropped. Apple hasn’t confirmed a payment. You can try again, or tap Restore if you already paid.",
        "This stopped because your session changed. You can try again, or tap Restore if you already paid.",
        "Apple reports no running Prop Grader plan for this purchase. Check it with Apple, or subscribe again.", NEUTRAL]}


@pytest.mark.parametrize("first", list(SENTENCES))
def test_every_sentence_of_the_app_leads_to_its_own_way_on(plan, first):
    p = plan()
    for text in SENTENCES[first]:
        p.evaluate("localStorage.clear()"); p.reload(); p.wait_for_selector("#tour[data-scene='4']"); p.evaluate(PRICES)
        tapped(p); say(p, "checking"); say(p, "failed", text)
        assert dock(p)[0] == first and (out(p) > 0) is first.startswith("Try again"), text
        assert p.locator("#dock [data-act='restore']").count() == 1, text


@pytest.mark.parametrize("then", ["yearly", "back", "whop"])
def test_only_the_plan_on_the_tapped_button_is_ordered(phone, site, sells, whop, then):
    """A Whop account without a plan is asked about first. Whoever goes elsewhere meanwhile has not said yes to that."""
    make, show = phone
    p = show(make(state={"step": 4}, shell="priceless", direct=True, session=cookie(False, "user_" + then)))
    p.evaluate(PRICES)
    p.wait_for_load_state("networkidle")
    whop.slow = .7
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    assert dock(p)[0] == SUB["monthly"]
    p.locator(PAY).tap()
    p.locator({"back": "#top [data-act='back']", "whop": "#dock [data-out]"}.get(then, f".stop[data-id='{then}']")).tap()
    p.wait_for_timeout(2000)
    assert bought(p) == [] and p.locator("#dock button[disabled]").count() == 0
    if then == "yearly":
        whop.slow = 0
        tapped(p)
        assert [m["plan"] for m in bought(p)] == ["yearly"]


def test_back_from_whop_the_screen_says_what_paying_there_brings(phone, sells):
    make, show = phone
    for size in SIZES:
        for key, price in (("monthly", "$24.99 a month"), ("yearly", "$249.99 a year")):
            p = show(make(size, state={"step": 4, "plan": key, "out": key, "calls": {"nfl": "under"}}, shell="priceless", direct=True))
            p.evaluate(PRICES)
            assert dock(p) == ["I paid, sign me in", SUB[key], PLUS.format(price)]
            clean(p)
            assert p.evaluate(MIXED) == []


def test_a_payment_that_is_due_is_what_the_headline_says(phone, sells, monkeypatch):
    import apple_purchase
    monkeypatch.setattr(apple_purchase, "user_of", lambda value: "apple_x")
    monkeypatch.setattr(apple_purchase, "refused", lambda value: True)
    monkeypatch.setattr(apple_purchase, "session", lambda value: {"ok": False, "user": "apple_x", "name": "Apple member", "billing_provider": "apple", "due": True})
    make, show = phone
    for size in ((320, 568), (402, 778)):
        p = show(make(size, shell="priceless", session="apple.x.y"))
        p.locator("#in .back").tap()
        p.wait_for_function("document.documentElement.dataset.open === ''")
        p.locator("#skip").tap(); p.wait_for_selector("#tour[data-scene='4']")
        assert p.locator("h1").inner_text().split("\n") == ["Apple could not take", "your last payment."] and "replay" not in p.locator(".frame").inner_text()
        clean(p)


def test_a_plan_on_whop_that_waits_for_its_payment_is_sold_no_second_one(phone, site, sells, monkeypatch):
    import whop_auth
    monkeypatch.setattr(whop_auth, "past_due", lambda user: True)
    make, show = phone
    for size in ((320, 568), (402, 778)):
        p = show(make(size, shell="priceless", session=cookie(False), state={"step": 4}))
        assert dock(p) == ["Update your card on Whop"] and out(p) == 0 and p.locator("h1").inner_text().split("\n") == ["Your last payment", "did not go through."]
        assert p.locator("#dock .cta").get_attribute("href") == "https://whop.com/@me/settings/memberships" and "$" not in p.locator(".frame").inner_text()
        clean(p)


def test_a_plan_on_whop_that_waits_for_its_payment_finds_no_way_round_to_the_plans(phone, site, sells, monkeypatch):
    """The walk itself: Back from the sign-in screen, Get started, then Plans at the top right."""
    import whop_auth
    monkeypatch.setattr(whop_auth, "past_due", lambda user: True)
    make, show = phone
    p = show(make(shell="priceless", direct=True, session=cookie(False)))
    p.evaluate(PRICES)
    p.locator("#in .back").tap(); p.wait_for_function("document.documentElement.dataset.open === ''")
    p.locator("#dock [data-act='start']").tap(); p.locator("[data-go=full]").tap(); p.wait_for_selector("#tour[data-scene='0']")
    p.locator("#skip").tap(); p.wait_for_selector("#tour[data-scene='4']")
    assert dock(p) == ["Update your card on Whop"] and out(p) == 0 and p.locator(".stop").count() == 0


# ---------------------------------------------------------------- nothing is printed over anything, nothing is cut in half
@pytest.mark.parametrize("size", ROOM)
def test_the_words_under_the_plans_and_the_list_keep_apart(plan, size):
    p = plan(size=size)
    look = lambda: (clean(p), p.evaluate(MIXED))[1]          # noqa: E731
    for key in ("yearly", "monthly"):
        p.locator(f".stop[data-id='{key}']").tap()
        assert look() == [], key
    assert p.locator(".gets li:visible").count() >= 2
    assert p.evaluate("(b => b.getBoundingClientRect().left - b.closest('a').getBoundingClientRect().left)(document.querySelector('#dock .plus b'))") >= 8
    for text in ("Apple didn't complete this purchase (code 7). Check your Apple Account in Settings, then try again. Nothing was bought.", TOOK, None):
        q = plan(size=size)
        tapped(q); say(q, "confirm"); say(q, "failed", text) if text else say(q, "cancelled")
        clean(q)
        assert q.evaluate(MIXED) == [], text


@pytest.mark.parametrize("size", [(320, 568), (375, 647), (402, 778)])
def test_prices_of_other_countries_fit_and_are_written_as_the_app_store_does(plan, size):
    p = plan(size=size)
    for month, year, spread in (("COP 89,900.00", "COP 899,900.00", "COP 74,991.67 a month"), ("₹1,999.00", "₹19,999.00", "₹1,666.59 a month"), ("89.900,00 COP", "899.900,00 COP", "74.991,67 COP a month"),
                                ("19,99\u00a0€", "199,99\u00a0€", "16,67\u00a0€ a month"), ("$1999.00", "$19999.00", "$1666.59 a month"),
                                ("MX$399.00", "MX$3,999.00", "MX$333.25 a month"), ("CHF 1’111.99", "CHF 11’119.99", "CHF 926.67 a month")):
        p.evaluate("([m, y]) => pgPrices({monthly: m, yearly: y})", [month, year])
        note = p.locator(".stop[data-id='yearly'] em").text_content() if p.locator(".stop[data-id='yearly'] em").count() else None
        assert note == spread
        for key in ("yearly", "monthly"):
            p.locator(f".stop[data-id='{key}']").tap()
            clean(p)
            assert p.evaluate(MIXED) == [], (year, key)
            assert p.evaluate("[...document.querySelectorAll('.stop span, .stop em')].filter(e => e.checkVisibility({visibilityProperty: true}) && (e.scrollWidth > e.clientWidth + 1 || e.offsetHeight > 25)).map(e => e.textContent)") == [], year


# ---------------------------------------------------------------- paid
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("moving", [False, True])
def test_the_moment_after_paying(plan, size, moving):
    p = plan(size=size, moving=moving, once=QUICK)
    tapped(p); say(p, "confirm"); say(p, "opening"); say(p, "opening")
    assert p.locator("#opened").count() == 1 and p.locator("#opened .hello").inner_text().split("\n")[0] == "You’re in." and "Opening today’s board." in p.locator("#opened").inner_text()
    assert p.evaluate("[document.activeElement.id, document.querySelector('.frame').inert]") == ["opened-t", True]
    assert any(m.get("kind") == "medium" for n, m in p.evaluate("new Promise(r => setTimeout(() => r(__sent), 400))"))
    if not moving:                                         # reduced motion: the tag simply is there
        assert p.evaluate("document.querySelector('#opened').getAnimations({subtree: true}).filter(a => a.playState === 'running').length") == 0
    lost = """[...document.querySelectorAll('#opened :is(h2, .hello p, .g, .cta, .fine)')].map(e => e.getBoundingClientRect()).filter(r => r.left < 0 || r.right > innerWidth || r.top < 0 || r.bottom > innerHeight).length"""
    p.wait_for_selector("#opened .cta")                    # a slow board: never a dead screen
    p.wait_for_timeout(300)
    assert p.locator("#opened .cta").bounding_box()["height"] >= 44 and p.evaluate("Math.min(...[...document.querySelectorAll('#opened :is(p, button)')].filter(e => e.textContent).map(e => parseFloat(getComputedStyle(e).fontSize)))") >= 11
    assert p.evaluate(lost) == 0 and "Your plan is active." in p.locator("#opened").inner_text() and "This does not charge you again." in p.locator("#opened").inner_text()
    p.locator("#opened .cta").tap()
    assert [m["action"] for m in bought(p)] == ["subscribe", "restore"]


def test_a_tap_on_open_my_board_is_answered_while_the_app_is_still_busy(plan):
    """The app can need 25 seconds for a paid board and says nothing to a tap meanwhile. The button does, sends one word and is there again."""
    p = plan(once="(t => { window.setTimeout = (f, ms, ...a) => t(f, ms === 8000 ? 300 : ms, ...a); })(window.setTimeout.bind(window))")
    tapped(p); say(p, "confirm"); say(p, "opening")
    b = p.locator("#opened .cta")
    b.tap()
    assert b.inner_text() == "One moment" and b.get_attribute("aria-disabled") == "true"
    b.tap(force=True)
    assert [m["action"] for m in bought(p)] == ["subscribe", "restore"]
    p.wait_for_function("document.querySelector('#opened .cta').textContent === 'Open my board'")
    assert b.get_attribute("aria-disabled") is None
    b.tap()
    assert [m["action"] for m in bought(p)] == ["subscribe", "restore", "restore"]


def test_the_board_opens_by_itself_when_the_sign_in_is_there(plan, site):
    p = plan(once=QUICK)
    p.route("**/auth/me", lambda r: r.fulfill(content_type="application/json", body=json.dumps({"member": True})))
    tapped(p)
    with p.expect_event("load"):                           # a real reload: nothing of the page is waited for, it is gone at once
        say(p, "opening")
    assert p.url.endswith(BOARD) and p.locator("#opened").count() == 0


def test_whoever_paid_and_is_still_here_sees_no_price(plan):
    p = plan()
    tapped(p); say(p, "opening"); say(p, "failed", "Apple access hasn't connected yet. You will not be charged again.")
    for again in (False, True):                            # and after the phone closed the page
        if again:
            p.reload(); p.wait_for_selector("#tour[data-scene='4']"); p.evaluate(PRICES)
        assert p.locator("#opened").count() == 0 and dock(p) == ["Open my board"] and p.locator(".stop, #dock [data-out]").count() == 0
        assert "$" not in p.locator(".frame").inner_text() and p.locator("h1").inner_text().startswith("You’re in.") and p.locator(".frame").evaluate("f => f.inert") is False
        assert (p.locator("#dock [role='alert']").count() == 1) is not again
        clean(p)
    p.locator("#dock .cta").tap()
    assert [m["action"] for m in bought(p)] == ["restore"]


def test_a_plan_that_has_ended_since_can_be_bought_again(phone, sells, monkeypatch):
    """Paid minutes ago and over already, as in Apple's review: the server's word goes before what this phone remembers."""
    import apple_purchase
    monkeypatch.setattr(apple_purchase, "user_of", lambda value: "apple_x")
    monkeypatch.setattr(apple_purchase, "refused", lambda value: True)
    monkeypatch.setattr(apple_purchase, "session", lambda value: {"ok": False, "user": "apple_x", "name": "Apple member", "billing_provider": "apple"})
    make, show = phone
    p = show(make(shell="priceless", direct=True, session="apple.x.y", once="localStorage.setItem('pgApplePaid', Date.now())"))
    p.evaluate(PRICES)
    p.locator("#in [data-act='offers']:visible").tap(); p.wait_for_selector("#tour[data-scene='4']")
    assert dock(p)[0] == SUB["monthly"] and p.locator(".stop").count() == 2


# ---------------------------------------------------------------- the apps on the phones of today, and the switch
def test_an_app_with_its_own_purchase_sheet_behaves_as_before(plan):
    p = plan(direct=False)
    assert p.evaluate("typeof window.pgPurchase") == "undefined"
    for n in (1, 2):                                       # the sheet lies over the page; when it is closed, the page is as it was
        p.locator(PAY).tap()
        assert len(bought(p)) == n and dock(p)[0] == OWN["monthly"] and p.locator(PAY).get_attribute("aria-disabled") is None


def test_the_switch_takes_the_direct_way_away(site, plan, monkeypatch):
    assert data_of(get(site)[2])["direct"] is True
    monkeypatch.setenv("SCOUT_APPLE_DIRECT", "0")
    assert tour_v2.direct_on() is False and "direct" not in data_of(get(site)[2])
    p = plan()
    assert p.evaluate("[window.pgDirect, typeof window.pgPurchase]") == [1, "undefined"]         # so the app opens its own sheet
    p.locator(PAY).tap()
    assert len(bought(p)) == 1 and dock(p)[0] == OWN["monthly"]


def test_without_apple_the_page_knows_nothing_of_it(site):
    assert not {"direct", "purchases", "restore"} & set(data_of(get(site)[2]))


@pytest.mark.parametrize("size", [(402, 778), (320, 568), (375, 647), (430, 839)])
def test_the_headline_can_be_seen_and_the_list_stands_inside_its_box(plan, size):
    """live 2026-12-25 (d2eb4bd0): the headline was see-through and the ticks lay on the edge of their box"""
    p = plan(size=size)
    p.wait_for_timeout(300)
    assert p.locator("h1").inner_text().strip() == "Get today’s board."
    seen = p.evaluate("""() => [...document.querySelectorAll('h1, h1 *')].filter(e => e.getClientRects().length).map(e => { const c = getComputedStyle(e);
      return [c.color, c.webkitTextFillColor, c.backgroundClip]; })""")
    assert all("rgba(0, 0, 0, 0)" not in x[:2] and x[2] != "text" for x in seen), seen
    gap = p.evaluate("""() => { const b = document.querySelector('.gets').getBoundingClientRect(), r = [...document.querySelectorAll('.gets li, .gets svg')].map(e => e.getBoundingClientRect());
      return [Math.min(...r.map(x => x.top)) - b.top, b.bottom - Math.max(...r.map(x => x.bottom))]; }""")
    boxed = p.evaluate("() => { const c = getComputedStyle(document.querySelector('.gets')); return c.backgroundImage !== 'none' || c.boxShadow !== 'none' || c.backgroundColor !== 'rgba(0, 0, 0, 0)'; }")
    assert min(gap) >= (6 if boxed else 0), gap


@pytest.mark.parametrize("size", [(430, 839), (402, 778), (320, 568)])
def test_every_replay_row_remains_reachable_below_the_plans(plan, size):
    p = plan(size=size)
    want = 3
    top = p.locator("#top").bounding_box()
    p.locator(".frame").evaluate("e => e.scrollTop = e.scrollHeight")
    p.wait_for_function("document.querySelector('.frame').scrollTop > 0")
    assert p.locator("#top").bounding_box() == top
    for row in p.locator(".peek .row").all():
        row.evaluate("e => e.scrollIntoView({block:'center'})")
        assert row.evaluate("""e => {
          const r = e.getBoundingClientRect();
          return r.top >= document.querySelector('#top').getBoundingClientRect().bottom &&
            r.bottom <= innerHeight && e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        }""")
    rows = p.evaluate("""() => [...document.querySelectorAll('.peek .row')].filter(e => e.getClientRects().length).map(e => {
      const r = e.getBoundingClientRect(), b = document.querySelector('.peek').getBoundingClientRect(), g = document.querySelector('.gets').getBoundingClientRect(), h = document.querySelector('#head').getBoundingClientRect();
      return {t: e.innerText, in: r.top >= b.top && r.bottom <= b.bottom + 1 && b.top >= g.bottom && b.top >= h.bottom}; })""")
    assert len(rows) == want and all(x["in"] for x in rows), rows
    assert p.locator(".gets li:visible").count() == 3
    if want:
        assert "Replay" in p.locator(".peek .phead").inner_text()
        assert {"Under", "Over"} <= set(re.findall("Under|Over", " ".join(x["t"] for x in rows)))
        assert all(float(n) < 70 for x in rows for n in re.findall(r"([\d.]+)%", x["t"]))
