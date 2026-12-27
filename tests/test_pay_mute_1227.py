"""Apple was asked to sell and has not answered: what the plan screen says to another tap, and the question before somebody pays on Whop as well."""
import pytest
from tests.test_app_journey_1225 import AGAIN, NEUTRAL, PAY, SUB, clean, dock, plan, press, MIXED  # noqa: F401
from tests.test_app_tour_1223 import bought, kit, late, phone, sells, site, waits, whop  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401

MUTE = "Apple hasn’t answered yet, so we can’t tell if you were charged. Your board opens by itself once Apple confirms your plan. If nothing happens, close the app and open it again."
TWICE = "Apple may still charge you for the plan you just tapped. Pay on Whop only if you are sure it did not go through."
APP = "Apple hasn’t answered yet, so we can’t tell if you were charged. Tap Restore to check. Restoring never charges you."      # AccessIssue.unanswered in ios/Grader/Purchase.swift


def tell(p, state, attempt=None, text=""):
    return p.evaluate("m => pgPurchase(m)", {"state": state, "text": text, **({"attempt": attempt} if attempt else {})})


def confirmed(plan, **how):
    p = plan(**how)
    p.evaluate("window.pgPurchaseAck = 1")
    p.locator(PAY).tap()
    first = bought(p)[-1]["attempt"]
    tell(p, "checking", first); tell(p, "confirm", first)
    p.evaluate("performance.now = (n => () => n() + 7000)(performance.now.bind(performance))")       # six seconds later
    p.touchscreen.tap(160, 60)
    p.wait_for_function("document.querySelector(\"#dock [data-act='apple']\")?.getAttribute('aria-disabled') !== 'true'")
    p.wait_for_timeout(600)
    return p, first


def note(p):
    return " ".join(p.locator("#dock .told").all_inner_texts()).strip()


@pytest.mark.parametrize("size", [(320, 568), (402, 778)])
def test_a_second_tap_hears_that_apple_has_not_answered(plan, size):
    p, first = confirmed(plan, size=size)
    for _ in range(2):
        p.locator(PAY).tap()
        again = bought(p)[-1]["attempt"]
        assert again != first
        tell(p, "cancelled", again)
        assert note(p) == MUTE and dock(p)[0] == SUB["monthly"] and p.locator("#say").text_content() == MUTE
    clean(p)
    assert p.evaluate(MIXED) == []
    tell(p, "opening", first)
    assert p.locator("#opened h2").inner_text() == "You’re in."


def test_apples_late_no_brings_the_usual_words(plan):
    p, first = confirmed(plan)
    p.locator(PAY).tap(); tell(p, "cancelled", bought(p)[-1]["attempt"])
    assert note(p) == MUTE
    tell(p, "cancelled", first)
    assert note(p) == NEUTRAL and dock(p)[0] == AGAIN
    p.locator(PAY).tap(); tell(p, "cancelled", bought(p)[-1]["attempt"])      # turned away before Apple's sheet: nothing is open any more
    assert note(p) == ""


def test_restore_is_answered_as_well(plan):
    p, first = confirmed(plan)
    tell(p, "cancelled")
    assert note(p) == MUTE
    tell(p, "cancelled")
    assert note(p) == MUTE


def test_an_old_answer_cannot_touch_a_new_tap(plan):
    p, first = confirmed(plan)
    p.locator(PAY).tap(); tell(p, "cancelled", bought(p)[-1]["attempt"])
    p.locator(PAY).tap()
    tell(p, "checking", bought(p)[-1]["attempt"])
    assert tell(p, "cancelled", first) is False and dock(p)[0].startswith("Checking with Apple")


def asked(p):
    return note(p) == TWICE and dock(p) == ["Wait for Apple", "Pay on Whop"]


def stays(p):
    """Taps on ways out are written down instead of followed."""
    p.evaluate("""() => { window.__out = []; document.addEventListener('click', e => { const a = e.target.closest('a[href]');
        if (a && !e.defaultPrevented) { __out.push(a.getAttribute('href')); e.preventDefault(); } }); }""")


@pytest.mark.parametrize("size", [(320, 568), (402, 778)])
def test_paying_on_whop_as_well_is_asked_about_first(plan, size):
    p, first = confirmed(plan, size=size)
    stays(p)
    plus = p.locator("#dock .plus")
    href = plus.get_attribute("href")
    assert note(p) == "" and not asked(p)                       # nothing comes up without a tap
    plus.tap()
    assert asked(p) and p.evaluate("__out") == [] and p.locator("#say").text_content() == TWICE
    clean(p)
    for name in ("Wait for Apple", "Pay on Whop"):
        box = p.locator("#dock .acts").get_by_text(name).bounding_box()
        assert box["y"] >= 0 and box["y"] + box["height"] <= size[1]
    p.get_by_role("button", name="Wait for Apple").tap()
    assert note(p) == MUTE and dock(p)[0] == SUB["monthly"] and p.evaluate("__out") == []
    p.locator("#dock .plus").tap()
    assert asked(p)
    p.locator("#dock [data-sure]").tap()
    assert p.evaluate("__out") == [href]


def test_the_question_holds_for_every_plan_and_after_the_apps_own_words(plan):
    p, first = confirmed(plan)
    stays(p)
    p.locator(PAY).tap()
    tell(p, "failed", bought(p)[-1]["attempt"], APP)
    assert note(p) == APP
    p.locator(".stop[data-id='yearly']").tap()
    assert note(p) == ""
    p.locator("#dock .acts a[data-out]").first.tap()
    assert asked(p) and p.evaluate("__out") == []
    p.locator(".stop[data-id='monthly']").tap()       # another plan is another thought
    assert not asked(p) and p.locator("#dock .plus").count() == 1


@pytest.mark.parametrize("state", ["cancelled", "failed", "opening", "pending"])
def test_the_question_goes_when_apple_answers(plan, state):
    p, first = confirmed(plan)
    stays(p)
    p.locator("#dock .plus").tap()
    assert asked(p)
    tell(p, state, first, "The connection to Apple dropped. Apple hasn’t confirmed a payment. You can try again, or tap Restore if you already paid." if state == "failed" else "")
    assert not asked(p)
    if state in ("cancelled", "failed"):
        p.locator("#dock .plus").tap()
        assert len(p.evaluate("__out")) == 1 and not asked(p)


def test_leaving_the_plans_takes_the_question_away(plan):
    p, first = confirmed(plan)
    p.locator("#dock .plus").tap()
    assert asked(p)
    p.locator("#top [data-act='back']").tap()
    p.wait_for_selector("#tour:not([data-scene='4'])")
    p.evaluate("document.querySelector('#skip')?.click()")
    p.wait_for_selector("#tour[data-scene='4']")
    assert not asked(p)


def test_in_every_other_state_whop_is_one_tap(plan):
    p = plan()
    p.evaluate("window.pgPurchaseAck = 1")
    stays(p)
    p.locator("#dock .plus").tap()
    assert len(p.evaluate("__out")) == 1 and not asked(p)
