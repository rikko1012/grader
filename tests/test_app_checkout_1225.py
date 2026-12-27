"""Checkout transitions in an iPhone web view. The local fixture supplies every
HTTP response, and the simulated app only records commands and reports states."""

from datetime import datetime, timezone

import pytest

from tests.test_app_journey_1225 import BOARD, PAY, PRICES, QUICK, plan, say, tapped  # noqa: F401
from tests.test_app_tour_1223 import bought, choose_path, clean, cookie, kit, late, phone, sells, site, waits, whop  # noqa: F401
from tests.test_upgrade_gate import env  # noqa: F401

DELIVERY_FAILURE = "You’re subscribed, but your board didn’t open yet. Opening it again never charges you."


def pause_reply(page, path):
    """Hold just one local response until the next user or store action."""
    page.evaluate("""path => {
        const fetchNow = window.fetch.bind(window);
        window.fetch = (url, ...args) => {
            if (url !== path) return fetchNow(url, ...args);
            window.fetch = fetchNow;
            return fetchNow(url, ...args).then(response =>
                new Promise(resolve => { window.releaseReply = () => resolve(response); }));
        };
    }""", path)


def age_quote(p, seconds, clock="Date"):
    p.evaluate("""([clock, ms]) => {
        const source = clock === 'Date' ? Date : performance, now = source.now.bind(source);
        source.now = () => now() + ms;
    }""", [clock, seconds * 1000])


def quotes(p):
    return p.evaluate("__sent.filter(([name,m]) => name === 'buy' && m.action === 'prices').length")


@pytest.mark.usefixtures("waits")
@pytest.mark.parametrize("event,clock", [("visibilitychange", "Date"), ("pageshow", "performance")])
def test_returning_to_an_expired_quote_requires_a_new_tap_at_the_updated_price(plan, event, clock):
    p = plan(state={"plan": "yearly"})
    assert quotes(p) == 1
    age_quote(p, 1801, clock)
    back = "document.dispatchEvent(new Event('visibilitychange'))" if event == "visibilitychange" else (
        "dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
    p.evaluate(back)
    p.evaluate(back)
    assert quotes(p) == 2
    p.locator(PAY).tap(force=True)
    p.evaluate("pgPrices({monthly: '$18.99'})")  # partial response never revalidates the old annual quote
    p.locator(PAY).tap(force=True)
    assert bought(p) == []
    p.evaluate("pgPrices({monthly: '$18.99', yearly: '$189.99'})")
    assert "$189.99 a year" in p.locator(PAY).inner_text() and "$189.99" in p.locator("#dock .fine").inner_text()
    assert bought(p) == [] and quotes(p) == 2
    tapped(p)
    assert bought(p) == [{"action": "subscribe", "plan": "yearly", "next": BOARD}]


@pytest.mark.usefixtures("waits")
def test_an_expired_quote_on_an_open_screen_waits_then_falls_back_safely(plan):
    p = plan(once=QUICK)
    age_quote(p, 1900)
    p.locator(PAY).tap()
    assert quotes(p) == 2 and bought(p) == []
    late(p)
    assert "$19.99" not in p.locator(".frame").inner_text()
    assert p.locator("#dock [data-act=restore]").is_visible() and bought(p) == []
    p.evaluate(PRICES)
    assert bought(p) == [] and "$19.99 a month" in p.locator(PAY).inner_text()
    tapped(p)


def paid_on_other_device(p, whop, mine, act):
    import whop_auth
    before = whop.asked
    assert before > 0
    whop.paid = True
    logouts = []
    p.on("request", lambda r: logouts.append(r.url) if r.url.endswith("/auth/logout") else None)
    # Record the local answer before the board reload discards the old page's network responses.
    p.evaluate("""() => {
        const fetchNow = window.fetch.bind(window);
        window.fetch = async (...args) => {
            const reply = await fetchNow(...args);
            if (args[0] === '/auth/apple/check') {
                const answer = await reply.clone().json();
                sessionStorage.setItem('testWhopCheck', JSON.stringify(answer));
                window.finishPreflight?.();
            }
            return reply;
        };
    }""")
    with p.expect_response("**/auth/apple/check"):
        p.locator(f"#dock [data-act={act}]").tap()
    p.wait_for_function("!document.querySelector('#in')")
    assert p.evaluate("JSON.parse(sessionStorage.getItem('testWhopCheck')).member") is True and whop.asked > before
    assert not whop_auth.session_ended(mine) and not logouts and not bought(p)


@pytest.mark.parametrize("act", ["apple", "restore"])
def test_a_whop_payment_after_preflight_is_checked_again_before_sign_out(plan, whop, act):
    mine = cookie(False, "user_paid_elsewhere")
    p = plan(session=mine)
    p.wait_for_load_state("networkidle")
    paid_on_other_device(p, whop, mine, act)


def test_an_inflight_preflight_cannot_clear_a_tap_after_payment(plan, whop):
    mine = cookie(False, "user_inflight")
    p = plan(session=mine)
    p.wait_for_load_state("networkidle")
    pause_reply(p, "/auth/apple/check")
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    p.wait_for_function("typeof window.releaseReply === 'function'")
    p.evaluate("window.finishPreflight = window.releaseReply; delete window.releaseReply")
    paid_on_other_device(p, whop, mine, "apple")


@pytest.mark.parametrize("interruption", ["price", "cancelled"])
def test_an_interrupted_membership_check_cannot_sign_out_or_place_an_order(plan, whop, interruption):
    import whop_auth
    mine = cookie(False, "user_changed")
    p = plan(session=mine)
    p.wait_for_load_state("networkidle")
    pause_reply(p, "/auth/apple/check")
    p.locator(PAY).tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    if interruption == "price":
        p.evaluate("pgPrices({monthly: '$15.99', yearly: '$159.99'})")
    else:
        say(p, "cancelled")
    p.evaluate("releaseReply()")
    p.wait_for_load_state("networkidle")
    assert bought(p) == [] and not whop_auth.session_ended(mine)
    assert p.evaluate("document.documentElement.dataset.account") == "none"
    tapped(p)
    assert bought(p) == [{"action": "subscribe", "plan": "monthly", "next": BOARD}]


@pytest.mark.parametrize("act", ["apple", "restore"])
def test_backgrounding_during_the_fresh_whop_check_cancels_the_tap(plan, whop, act):
    import whop_auth
    mine = cookie(False, "user_leaving")
    p = plan(session=mine)
    p.wait_for_load_state("networkidle")
    pause_reply(p, "/auth/apple/check")
    p.locator(f"#dock [data-act={act}]").tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    p.evaluate("""() => {
        for (const hidden of [true, false]) {
            Object.defineProperty(document, 'hidden', {configurable: true, value: hidden});
            document.dispatchEvent(new Event('visibilitychange'));
        }
        releaseReply();
    }""")
    p.wait_for_load_state("networkidle")
    assert p.evaluate("document.documentElement.dataset.account") == "none"
    assert not whop_auth.session_ended(mine) and bought(p) == []


@pytest.mark.usefixtures("waits")
def test_returning_while_waiting_for_prices_frees_the_next_restore_tap(plan, whop):
    p = plan(prices=False, once=QUICK, session=cookie(False, "user_waiting_for_price"))
    late(p)
    p.wait_for_load_state("networkidle")
    pause_reply(p, "/auth/apple/check")
    p.locator(PAY).tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    with p.expect_request("**/auth/apple/check"):
        p.locator("#dock [data-act=restore]").tap()
    p.evaluate("releaseReply()")
    p.wait_for_function("__sent.some(([n,m]) => n === 'buy' && m.action === 'restore')")
    assert [m["action"] for m in bought(p)] == ["restore"]


@pytest.mark.parametrize("act,slow,when", [
    ("apple", 1.2, "settled"), ("restore", 1.2, "settled"),
    ("apple", .8, "arrive"), ("apple", .8, "return"),
])
def test_a_slow_fresh_whop_check_still_completes_one_tap(phone, sells, whop, act, slow, when):
    # Playwright may need long enough to tap that the page's automatic check has already started.
    # Count only requests from the user's first tap onwards, including any caused by their double tap.
    record = """(() => {
        window.checks = {settled: false, tapping: false, count: 0};
        addEventListener('click', () => { checks.tapping = true; }, {capture: true, once: true});
        const local = window.fetch.bind(window);
        window.fetch = async (url, options) => {
            const check = url === '/auth/apple/check';
            if (check && checks.tapping) checks.count++;
            const response = await local(url, options);
            if (check) checks.settled = true;
            return response;
        };
    })()"""
    whop.slow = slow if when == "arrive" else 0
    make, show = phone
    ctx = make(state={"step": 4, "calls": {"nfl": "under"}}, shell="priceless", direct=True,
               session=cookie(False, "user_whop_" + when), once=record)
    if when == "settled":
        ctx.clock.install()
    p = show(ctx)
    p.evaluate(PRICES)
    if when != "arrive":
        p.wait_for_function("checks.settled")
        p.wait_for_load_state("networkidle")
        whop.slow = slow
    if when == "return":
        p.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    if when == "settled":
        # The server still waits 1.2 s. Advance the phone by that exact delay between the
        # tap and the reply, so a busy test machine cannot consume the rest of the gesture.
        ctx.clock.pause_at(datetime.fromtimestamp(p.evaluate("Date.now()") / 1000 + 2, tz=timezone.utc))
        pause_reply(p, "/auth/apple/check")
    button = p.locator(f"#dock [data-act={act}]")
    button.tap()
    button.tap(force=True)
    if when == "settled":
        p.wait_for_function("typeof window.releaseReply === 'function'")
        assert bought(p) == []
        ctx.clock.run_for(round(1000 * slow))
        p.evaluate("window.releaseReply()")
    p.wait_for_function("__sent.some(([name,m]) => name === 'buy' && m.action !== 'prices')")
    assert [m["action"] for m in bought(p)] == ["subscribe" if act == "apple" else "restore"]
    assert p.evaluate("checks.count") == 1 and p.evaluate("document.documentElement.dataset.account") is None


@pytest.mark.parametrize("answer", [
    {"clear": True}, {"clear": False, "member": False}, {"clear": True, "member": False, "past_due": True},
])
def test_a_prior_clear_check_cannot_overrule_an_uncertain_or_overdue_tap(plan, whop, answer):
    import whop_auth
    mine = cookie(False, "user_uncertain")
    p = plan(session=mine)
    p.wait_for_load_state("networkidle")
    assert whop.asked and not whop_auth.session_ended(mine)
    p.route("**/auth/apple/check", lambda r: r.fulfill(json=answer), times=1)
    if answer.get("past_due"):
        with p.expect_navigation():
            p.locator(PAY).tap()
    else:
        p.locator(PAY).tap()
        p.wait_for_selector("#dock .told")
    assert not whop_auth.session_ended(mine) and not bought(p)


@pytest.mark.parametrize("act", ["apple", "restore"])
def test_a_clear_answer_after_the_native_gesture_expires_requires_one_explicit_tap(plan, whop, act):
    p = plan(session=cookie(False, "user_late_clear"))
    p.wait_for_load_state("networkidle")
    whop.slow = 2.2
    before = whop.asked
    button = p.locator(f"#dock [data-act={act}]")
    button.tap()
    p.wait_for_selector("#dock .told")
    assert p.evaluate("document.documentElement.dataset.account") is None
    label = "Subscribe" if act == "apple" else "Restore purchases"
    assert label in p.locator("#dock .told").inner_text()
    assert not bought(p) and whop.asked == before + 1
    button.tap()
    assert [m["action"] for m in bought(p)] == ["subscribe" if act == "apple" else "restore"]


@pytest.mark.parametrize("change_plan", [False, True])
def test_expiry_of_the_last_error_cannot_cancel_a_fresh_tap(plan, whop, change_plan):
    p = plan(session=cookie(False, "user_expiry"), once=QUICK)
    p.wait_for_load_state("networkidle")
    whop.down = True
    p.locator(PAY).tap()
    p.wait_for_selector("#dock .told")
    whop.down = False
    if change_plan:
        p.locator(".stop[data-id=yearly]").tap()
    pause_reply(p, "/auth/apple/check")
    p.locator(PAY).tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    p.wait_for_timeout(720)  # the previous 6-second alert expires after 600ms with QUICK
    p.evaluate("releaseReply()")
    p.wait_for_function("__sent.some(([n,m]) => n === 'buy' && m.action === 'subscribe')")
    assert [m["plan"] for m in bought(p)] == ["yearly" if change_plan else "monthly"]


def paused_checkout(phone, mine, size=(402, 778)):
    make, show = phone
    ctx = make(state={"step": 4}, shell="priceless", direct=True, session=mine, size=size)
    ctx.clock.install()
    p = show(ctx)
    p.evaluate(PRICES)
    p.wait_for_load_state("networkidle")
    ctx.clock.pause_at(datetime.fromtimestamp(p.evaluate("Date.now()") / 1000 + 2, tz=timezone.utc))
    return p


@pytest.mark.parametrize("act,hold,reprice", [
    ("apple", 250, False), ("apple", 600, False), ("restore", 600, False), ("apple", 600, True),
])
def test_press_across_the_six_second_message_expiry(phone, sells, whop, act, hold, reprice):
    """Release the same press after the temporary message has disappeared."""
    import whop_auth
    mine = cookie(False, "user_press")
    p = paused_checkout(phone, mine, size=(320, 568) if hold == 600 else (402, 778))
    whop.down = True
    p.locator(PAY).tap()
    p.wait_for_selector("#dock .told")
    whop.down = False
    before = whop.asked
    p.clock.run_for(6000 - hold // 2)
    button = p.locator(f"#dock [data-act={act}]")
    # Restore is further down the scrollable plan page on a short phone.
    # Use the original on-screen touch point through expiry, with no re-targeting.
    button.scroll_into_view_if_needed()
    box = button.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def under_finger():
        return button.evaluate("(b, xy) => b.contains(document.elementFromPoint(...xy))", [x, y])

    assert under_finger()
    p.mouse.move(x, y)
    assert p.locator("#dock .told").is_visible()
    p.mouse.down()
    p.clock.run_for(hold)
    assert not p.locator("#dock .told").count() and not bought(p)
    assert under_finger()
    if reprice:
        p.evaluate("pgPrices({monthly: '$17.99', yearly: '$179.99'})")
    p.mouse.up()
    if reprice:
        p.wait_for_load_state("networkidle")
        assert whop.asked == before and not whop_auth.session_ended(mine) and not bought(p)
        assert "$17.99" in button.inner_text()
        button.tap()
    p.wait_for_function("__sent.some(([n,m]) => n === 'buy' && m.action !== 'prices')")
    assert [m["action"] for m in bought(p)] == ["subscribe" if act == "apple" else "restore"]
    assert whop.asked == before + 1 and whop_auth.session_ended(mine)


def test_expiring_whop_alert_restores_apples_pending_status(phone, sells, whop):
    import whop_auth
    mine = cookie(False, "user_pending_alert")
    p = paused_checkout(phone, mine)
    say(p, "pending")
    status = p.locator("#dock .told[role=status]")
    original = status.inner_text()
    whop.down = True
    p.locator("#dock [data-act=restore]").tap()
    p.wait_for_selector("#dock .told[role=alert]")
    p.clock.run_for(6000)
    assert status.inner_text() == original and p.locator(PAY).get_attribute("aria-disabled") == "true"
    assert not bought(p) and not whop_auth.session_ended(mine)


def hold_logout(p):
    """Leave the fixture account intact while a fake sign-out is in flight."""
    p.evaluate("""() => {
        const local = window.fetch.bind(window);
        window.fetch = (url, options) => {
            if (url !== '/auth/logout') return local(url, options);
            window.fetch = local;
            window.logoutSignal = options.signal;
            return new Promise(r => { window.oldLogout = () => r({type: 'opaqueredirect'}); });
        };
    }""")
    p.locator(PAY).tap()
    p.wait_for_function("typeof window.oldLogout === 'function'")


@pytest.mark.parametrize("change", ["account", "back"])
def test_a_sign_out_reply_cannot_act_after_the_page_or_account_changed(plan, whop, change):
    mine = cookie(False, "user_interrupted_logout")
    p = plan(session=mine)
    p.wait_for_load_state("networkidle")
    hold_logout(p)
    if change == "back":
        p.evaluate("""() => {
            dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}));
            dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));
        }""")
        assert p.evaluate("logoutSignal.aborted")
    else:
        p.evaluate("document.documentElement.dataset.account = 'due'")
    p.evaluate("oldLogout()")
    p.wait_for_function("!document.querySelector('#dock [data-act=apple]').disabled")
    assert p.evaluate("document.documentElement.dataset.account") == ("none" if change == "back" else "due")
    assert not bought(p)


def test_a_stalled_logout_can_be_retried_and_its_late_reply_has_no_authority(plan, whop):
    import whop_auth
    mine = cookie(False, "user_hung_logout")
    p = plan(session=mine)
    p.wait_for_load_state("networkidle")
    hold_logout(p)
    p.wait_for_selector("#dock .told")
    assert "too long" in p.locator("#dock .told").inner_text()
    assert p.evaluate("logoutSignal?.aborted") and not whop_auth.session_ended(mine)
    before = whop.asked
    pause_reply(p, "/auth/apple/check")
    p.locator(PAY).tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    p.evaluate("oldLogout()")
    assert p.evaluate("document.documentElement.dataset.account") == "none"
    assert whop.asked > before and not bought(p)
    p.evaluate("releaseReply()")
    p.wait_for_function("__sent.some(([n,m]) => n === 'buy' && m.action === 'subscribe')")
    assert len(bought(p)) == 1 and whop_auth.session_ended(mine)


@pytest.mark.parametrize("tool, size", [("auto", (320, 568)), ("compare", (402, 778))])
def test_a_shortcut_allows_cancelling_switching_plans_and_restoring_paid_access(phone, sells, tool, size):
    make, show = phone
    p = show(make(size=size, shell="priceless", direct=True))
    choose_path(p, tool)
    assert p.locator("#tour").get_attribute("data-scene") == {"auto": "2", "compare": "1"}[tool]
    assert bought(p) == []
    p.locator("#skip").tap()
    p.locator(".stop[data-id=yearly]").tap()
    p.evaluate(PRICES)
    assert bought(p) == []
    clean(p)
    tapped(p)
    say(p, "confirm")
    say(p, "cancelled")
    clean(p)
    p.locator(".stop[data-id=monthly]").tap()
    p.locator(PAY).tap()
    say(p, "confirm")
    say(p, "opening")
    say(p, "failed", DELIVERY_FAILURE)
    clean(p)
    p.locator("#dock [data-act=restore]").tap()
    assert bought(p) == [
        {"action": "subscribe", "plan": "yearly", "next": BOARD},
        {"action": "subscribe", "plan": "monthly", "next": BOARD},
        {"action": "restore", "plan": "monthly", "next": BOARD},
    ]
    assert p.context.away == []


@pytest.mark.usefixtures("waits")
def test_a_fresh_visit_keeps_the_weekly_choice_when_prices_arrive(phone, sells, monkeypatch):
    """No saved history entry. The visitor deliberately chose Weekly while Apple was slow."""
    monkeypatch.setenv("SCOUT_PAY_APP", "0")
    make, show = phone
    p = show(make(shell="priceless", direct=True, once=QUICK))
    p.locator("#skip").tap()
    late(p)
    p.locator(".stop[data-id=weekly]").tap()
    p.evaluate(PRICES)
    assert p.locator(".stop[aria-checked=true]").get_attribute("data-id") == "weekly"
    assert "$9.99 a week" in p.locator("#dock [data-out]").inner_text()
    assert bought(p) == [] and not p.locator(PAY).count()
    p.locator("#dock [data-act='plan'][data-id=monthly]").tap()
    tapped(p)
    assert bought(p) == [{"action": "subscribe", "plan": "monthly", "next": BOARD}]


def test_localized_digits_stay_in_the_store_price_on_the_selected_plan(plan):
    p = plan(prices=False)
    p.locator(".stop[data-id=yearly]").tap()
    prices = {"monthly": "١٩٫٩٩ SAR", "yearly": "١٩٩٫٩٩ SAR"}
    p.evaluate("prices => pgPrices(prices)", prices)
    for key, amount in prices.items():
        assert p.locator(f".stop[data-id={key}] span").text_content() == amount
    assert prices["yearly"] in p.locator(PAY).text_content()
    assert prices["yearly"] in p.locator("#dock .fine").text_content()
    assert not p.locator(".stop[data-id=yearly] em").count()  # no guessed conversion
    tapped(p)
    assert bought(p) == [{"action": "subscribe", "plan": "yearly", "next": BOARD}]


@pytest.mark.usefixtures("waits")
@pytest.mark.parametrize("quoted", [False, True])
def test_a_new_price_during_logout_requires_a_new_tap(plan, whop, quoted):
    """A tap without a price, or at a different price, never opens Apple's confirmation directly."""
    p = plan(prices=quoted, once=QUICK, session=cookie(False, "user_price"))
    if not quoted:
        late(p)
    p.wait_for_load_state("networkidle")
    pause_reply(p, "/auth/logout")
    p.locator(PAY).tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    p.evaluate("pgPrices({monthly: '$17.99', yearly: '$179.99'}); releaseReply()")
    p.wait_for_function("!document.documentElement.dataset.account")
    assert bought(p) == []
    assert "$17.99 a month" in p.locator(PAY).inner_text()
    tapped(p)
    assert bought(p) == [{"action": "subscribe", "plan": "monthly", "next": BOARD}]


def test_dismissing_sign_in_abandons_the_pending_whop_redirect(plan):
    p = plan()
    p.locator("#signin").tap()
    pause_reply(p, "/auth/me")
    p.locator("#whop").tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    p.locator("#in .back").tap()
    p.wait_for_function("document.documentElement.dataset.open === ''")
    p.evaluate("releaseReply()")
    p.wait_for_function("!document.querySelector('#whop').hasAttribute('aria-busy')")
    assert p.context.away == [] and p.evaluate("localStorage.getItem('pgDoor')") is None
    p.locator("#signin").tap()
    with p.expect_response("**/auth/login?*"):
        p.locator("#whop").tap()
    assert p.evaluate("localStorage.getItem('pgDoor')") is not None
    assert p.context.away == ["/auth/login?next=%2F%23%2Fboard"]
    assert bought(p) == []


@pytest.mark.parametrize("out, link", [("", "#signin"), ("monthly", "#dock [data-login]")])
def test_whop_sign_in_cannot_interrupt_an_active_apple_order(plan, out, link):
    p = plan(state={"out": out})
    tapped(p)
    login = p.locator(link)
    for state in ("asked", "checking", "confirm"):
        if state != "asked":
            say(p, state)
        login.tap(force=True)
        assert p.evaluate("document.documentElement.dataset.open") == ""
        assert login.evaluate("a => !!a.closest('[inert]')")
    assert p.context.away == [] and len(bought(p)) == 1
    say(p, "cancelled")
    login.tap()
    p.wait_for_function("document.documentElement.dataset.open === 'in'")
    with p.expect_request("**/auth/login?*"):
        p.locator("#whop").tap()


def test_a_late_apple_reply_stops_whop_sign_in_until_the_order_ends(plan):
    p = plan(once=QUICK)
    tapped(p)
    p.wait_for_function("!document.querySelector('#dock [data-act=apple]').hasAttribute('aria-disabled')")
    p.locator("#signin").tap()  # the first response timed out, so sign-in is available again
    pause_reply(p, "/auth/me")
    p.locator("#whop").tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    say(p, "checking")
    p.evaluate("releaseReply()")
    p.locator("#whop").tap(force=True)
    assert p.context.away == [] and p.evaluate("localStorage.getItem('pgDoor')") is None
    say(p, "failed", "Apple’s plans didn’t load. Check your connection, then try again.")
    with p.expect_request("**/auth/login?*"):
        p.locator("#whop").tap()


@pytest.mark.parametrize("where", ["#dock", "#in"])
def test_a_double_tap_restores_once_and_a_later_tap_can_retry(plan, where):
    p = plan()
    if where == "#in":
        p.locator("#signin").tap()
    restore = p.locator(f"{where} [data-act=restore]")
    restore.tap()
    restore.tap(force=True)
    assert [m["action"] for m in bought(p)] == ["restore"]
    p.wait_for_timeout(1650)
    restore.tap()
    assert [m["action"] for m in bought(p)] == ["restore", "restore"]
    assert all(m["next"] == BOARD for m in bought(p))


def test_restore_replaces_a_waiting_sign_in_before_whop_finishes_checking(phone, sells, whop):
    """While Restore is checking this account, an older request must not open Whop over it."""
    make, show = phone
    p = show(make(shell="priceless", direct=True, session=cookie(False, "user_restore")))
    pause_reply(p, "/auth/me")
    p.locator("#whop").tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    p.evaluate("window.finishSignIn = window.releaseReply; delete window.releaseReply")
    pause_reply(p, "/auth/apple/check")
    p.locator("#in [data-act=restore]").tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    p.evaluate("finishSignIn(); releaseReply()")
    p.wait_for_function("__sent.some(([name, msg]) => name === 'buy' && msg.action === 'restore')")
    assert p.context.away == [] and p.evaluate("localStorage.getItem('pgDoor')") is None
    assert [m["action"] for m in bought(p)] == ["restore"]


@pytest.mark.parametrize("where", ["#in", "#dock"])
def test_whop_billing_retry_requires_explicit_sign_out_before_apple_restore(phone, sells, monkeypatch, where):
    import whop_auth
    monkeypatch.setattr(whop_auth, "past_due", lambda user: True)
    make, show = phone
    state = {"step": 4} if where == "#dock" else None
    p = show(make((320, 568), shell="priceless", direct=True, session=cookie(False, "user_retry"), state=state))
    requests, prompts = [], []

    def intercept_logout(route):
        # Build 11 handles a top-level navigation itself. Never contact even the local logout endpoint.
        requests.append(route.request.is_navigation_request())
        route.fulfill(status=204, body="")

    def decline(dialog):
        prompts.append(dialog.message)
        dialog.dismiss()

    p.route("**/auth/logout", intercept_logout)
    restore = p.locator(f"{where} [data-act=restore]")
    assert restore.inner_text() == "Sign out to restore Apple purchases"
    clean(p)
    if where == "#in":
        assert p.locator("#whop").inner_text() == "Use another Whop account"
        pause_reply(p, "/auth/me")
        p.locator("#whop").tap()
        p.wait_for_function("typeof window.releaseReply === 'function'")
    p.once("dialog", decline)
    restore.evaluate("b => b.click()")   # a script cannot request sign-out
    assert prompts == []
    restore.tap()
    if where == "#in":
        p.evaluate("releaseReply()")
        p.wait_for_function("!document.querySelector('#whop').hasAttribute('aria-busy')")
    assert len(prompts) == 1 and "Whop" in prompts[0] and "Apple" in prompts[0]
    assert requests == [] and bought(p) == [] and p.context.away == []
    assert p.evaluate("document.documentElement.dataset.account") == "due"
    assert p.locator(f"{where} .cta:visible").first.inner_text() == "Update your card on Whop"
    p.once("dialog", lambda d: d.accept())
    with p.expect_response("**/auth/logout"):
        restore.tap()
    assert requests == [True] and bought(p) == [] and p.context.away == []


def inactive_apple_account(monkeypatch, due=False):
    import apple_purchase
    monkeypatch.setattr(apple_purchase, "user_of", lambda value: "apple_x")
    monkeypatch.setattr(apple_purchase, "refused", lambda value: True)
    monkeypatch.setattr(apple_purchase, "session", lambda value: {
        "ok": False, "user": "apple_x", "name": "Apple member", "billing_provider": "apple", "due": due})
    return "apple.x.y"


@pytest.mark.parametrize("account", ["apple-due", "due"])
def test_a_past_due_account_takes_priority_over_an_earlier_paid_marker(phone, sells, monkeypatch, account):
    import whop_auth
    if account == "apple-due":
        session = inactive_apple_account(monkeypatch, due=True)
    else:
        monkeypatch.setattr(whop_auth, "past_due", lambda user: True)
        session = cookie(False, "user_due")
    make, show = phone
    p = show(make(shell="priceless", direct=True, session=session, state={"step": 4},
                  once="localStorage.setItem('pgApplePaid', Date.now() + ' yearly')"))
    assert p.evaluate("document.documentElement.dataset.account") == account
    if account == "apple-due":
        assert p.locator("#dock .cta").get_attribute("data-act") == "manage"
    else:
        assert p.locator("#dock .cta").get_attribute("href") == "https://whop.com/@me/settings/memberships"
    assert not p.locator("#dock [data-out], #dock [data-act=apple], .stop").count()
    assert bought(p) == []


def test_an_expired_subscriber_who_just_paid_can_retry_delivery_without_paying_again(phone, sells, monkeypatch):
    make, show = phone
    p = show(make(shell="priceless", direct=True, session=inactive_apple_account(monkeypatch)))
    p.evaluate(PRICES)
    p.locator("#in [data-act=offers]:visible").tap()
    p.locator(".stop[data-id=yearly]").tap()
    tapped(p)
    say(p, "confirm")
    say(p, "opening")
    say(p, "failed", DELIVERY_FAILURE)
    assert not p.locator("#dock [data-out], #dock [data-act=apple], .stop").count()
    p.locator("#dock [data-act=restore]").tap()
    assert [m["action"] for m in bought(p)] == ["subscribe", "restore"]


@pytest.mark.parametrize("act", ["apple", "restore"])
def test_five_seconds_at_whop_needs_one_fresh_tap_and_never_starts_apple_in_the_background(plan, whop, act):
    import whop_auth
    mine = cookie(False, "user_five_seconds_" + act)
    p = plan(session=mine)
    p.wait_for_load_state("networkidle")
    whop.slow = 5
    button = p.locator(f"#dock [data-act={act}]")
    button.tap()
    p.wait_for_selector("#dock .told", timeout=12500)
    assert not bought(p)
    assert "again to continue with Apple" in p.locator("#dock .told").inner_text()
    assert whop_auth.session_ended(mine)
    assert p.evaluate("document.documentElement.dataset.account") is None
    button.tap()
    assert [m["action"] for m in bought(p)] == ["subscribe" if act == "apple" else "restore"]


@pytest.mark.parametrize("act", ["apple", "restore"])
def test_two_timeouts_explain_the_next_step_and_neither_late_reply_can_sign_out(phone, sells, whop, act):
    import whop_auth
    from tests.test_app_tour_1223 import CHECK
    mine = cookie(False, "user_two_timeouts")
    p = paused_checkout(phone, mine, size=(320, 568))
    button = p.locator(f"#dock [data-act={act}]")
    for attempt in (1, 2):
        pause_reply(p, "/auth/apple/check")
        button.tap()
        p.wait_for_function("typeof window.releaseReply === 'function'")
        p.clock.fast_forward(1100)
        assert button.is_disabled() and "Checking Whop" in button.inner_text()
        p.clock.fast_forward(19000)
        p.wait_for_selector("#dock .told[role=alert]")
        p.evaluate("releaseReply(); delete window.releaseReply")
        assert not whop_auth.session_ended(mine) and not bought(p)
        message = p.locator("#dock .told").inner_text()
        assert ("Tap again." if attempt == 1 else "Try again in a minute.") in message
        assert p.locator("#signin").is_visible() and button.is_enabled()
        p.clock.run_for(64)
        assert p.evaluate(CHECK) == []
    button.tap()
    p.wait_for_function("__sent.some(([n,m]) => n === 'buy' && m.action !== 'prices')")
    assert [m["action"] for m in bought(p)] == ["subscribe" if act == "apple" else "restore"]


def test_changing_yearly_plan_frees_the_first_tap_on_the_new_price(plan, whop):
    p = plan(session=cookie(False, "user_switch_yearly"))
    p.wait_for_load_state("networkidle")
    pause_reply(p, "/auth/apple/check")
    p.locator(PAY).tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    p.locator(".stop[data-id=yearly]").tap()
    with p.expect_request("**/auth/apple/check", timeout=3000):
        p.locator(PAY).tap()
    p.evaluate("releaseReply()")
    p.wait_for_function("__sent.some(([n,m]) => n === 'buy' && m.action === 'subscribe')")
    assert bought(p) == [{"action": "subscribe", "plan": "yearly", "next": BOARD}]


@pytest.mark.parametrize("where", ["#dock", "#in"])
def test_first_sign_in_tap_replaces_an_unfinished_membership_check(plan, whop, where):
    import whop_auth
    mine = cookie(False, "user_switch_login")
    p = plan(session=mine)
    p.wait_for_load_state("networkidle")
    if where == "#in":
        p.locator("#signin").tap()
    pause_reply(p, "/auth/apple/check")
    p.locator(f"{where} [data-act=restore]").tap()
    p.wait_for_function("typeof window.releaseReply === 'function'")
    if where == "#dock":
        p.locator("#signin").tap()
    with p.expect_response("**/auth/login?*", timeout=3000):
        p.locator("#whop").tap()
    p.evaluate("releaseReply()")
    assert not whop_auth.session_ended(mine) and not bought(p)
    assert p.context.away == ["/auth/login?next=%2F%23%2Fboard"]


def test_an_unanswered_restore_is_immediately_retryable(phone, sells, whop):
    p = paused_checkout(phone, cookie(False, "user_retry_restore"))
    whop.down = True
    button = p.locator("#dock [data-act=restore]")
    button.tap()
    p.wait_for_selector("#dock .told")
    assert not bought(p)
    whop.down = False
    p.clock.fast_forward(450)
    with p.expect_request("**/auth/apple/check", timeout=3000):
        button.tap()
    p.wait_for_function("__sent.some(([n,m]) => n === 'buy' && m.action === 'restore')")
    assert [m["action"] for m in bought(p)] == ["restore"]
